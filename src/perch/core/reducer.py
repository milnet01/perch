"""The event reducer — glues backend events, the rules engine, live state,
and ``state.json`` persistence together.

Architecturally this is the *only* module with an opinion on execution
order: the engine and resolver below it are pure, and the state store only
loads and writes ``state.json``; the reducer turns events into backend
calls and decides when the persistent state changes.

Flow on a ``window_opened`` event::

    info → identity → evaluate(engine) → resolve(action) → backend.set_...
                                                         → state_store.record_window
                                                         → mark_dirty (debounced flush)

Feedback-loop prevention follows ``docs/07-rules-engine.md``
§Feedback-loop prevention: after every ``set_geometry`` call the reducer
records the geometry it *expects* to see echoed back, and the matching
``geometry_changed`` event is dropped so Perch never fights itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from perch.backend.base import (
    BackendError,
    BackendUnsupported,
    UnknownOutput,
    UnknownWindow,
    WindowBackend,
)
from perch.backend.types import (
    DesktopIndex,
    Geometry,
    OutputInfo,
    OutputName,
    WindowId,
    WindowInfo,
    WindowState,
)
from perch.config.schema import Config

from .engine import (
    ApplyActionDecision,
    Decision,
    RestoreLastSeen,
    TriggerEvent,
    evaluate,
    layout_entry_index,
)
from .exclusions import is_builtin_excluded, is_main_window, is_user_excluded
from .identity import UNKNOWN_IDENTITY, compute_identity
from .layouts import Layout, LayoutEntry, capture_entries
from .profiles import (
    Profile,
    compute_topology_key,
    profile_output_names,
    select_profile,
)
from .resolver import ResolveError, resolve_action
from .state_store import StateStore

log = logging.getLogger(__name__)

TOPOLOGY_DEBOUNCE_SECONDS = 0.3

#: How many evaluations the Rules trace keeps (docs/08-ui.md §Sections, Rules).
TRACE_LENGTH = 50


@dataclass(frozen=True, slots=True)
class TraceEntry:
    """One rule evaluation, as the Settings dialog's Rules trace shows it.

    ``dry_run`` is True when dry run held back a ``[[rules]]`` decision, so
    it was logged and not carried out; ``paused`` when Pause Perch was on.
    The title is kept in memory for the dialog only and is never logged
    (docs/08-ui.md §Logging and privacy).
    """

    when: datetime
    identity: str
    title: str
    trigger: TriggerEvent
    decision: Decision
    dry_run: bool
    paused: bool


class Reducer:
    """Event-driven glue between backend + engine + state.

    Public handler methods (``handle_*``) are directly callable; tests
    drive the reducer synchronously. In the live app, :meth:`bind_signals`
    wires the same handlers to the backend's Qt signals via
    ``qasync.asyncSlot``.
    """

    def __init__(
        self,
        backend: WindowBackend,
        config: Config,
        state_store: StateStore,
        *,
        topology_debounce_seconds: float = TOPOLOGY_DEBOUNCE_SECONDS,
        notify_skipped: Callable[[list[str]], None] | None = None,
        on_active_changed: Callable[[Reducer], None] | None = None,
        on_windows_changed: Callable[[Reducer], None] | None = None,
    ) -> None:
        self.backend = backend
        self.config = config
        self.state_store = state_store
        self.topology_debounce_seconds = topology_debounce_seconds

        self.active_profile: Profile | None = None
        self.active_layout: Layout | None = None
        # Active layout with the current profile's ``[[profiles.override]]``
        # entries applied. Recomputed whenever either input changes; the
        # engine consults this, not ``active_layout``.
        self._effective_layout: Layout | None = None
        self.current_desktop: DesktopIndex = 0
        self._outputs: dict[OutputName, OutputInfo] = {}
        self._topology_key: str = ""
        # False from the moment a topology change starts until its apply pass
        # finishes. A pass cancelled by the next output event leaves it False,
        # so the replacement runs even when it computes the same key.
        self._topology_settled: bool = True

        # When True, ``_execute`` drops EVERY placement decision — rule
        # matches, layout-entry placement, and last-seen restore — so no
        # window is moved automatically. This is the "Pause Perch" panic
        # toggle, exposed via the tray's middle-click + menu item. Manual
        # snap bypasses the reducer and is unaffected. See docs/08-ui.md
        # §Menu structure.
        self.paused: bool = False

        # Dry run (docs/07-rules-engine.md §Dry-run mode): a decision from a
        # [[rules]] entry is traced and logged but not carried out. Layouts
        # and last-seen restore are unaffected. Set by the Settings dialog
        # only, and switched off when it closes; never saved.
        self.dry_run: bool = False
        # The last TRACE_LENGTH evaluations, oldest first, and the callables
        # told of each new one (the dialog's Rules trace). Plain callables,
        # so the core needs no Qt.
        self.trace: deque[TraceEntry] = deque(maxlen=TRACE_LENGTH)
        self.trace_listeners: list[Callable[[TraceEntry], None]] = []

        # The reducer caches the most recent :class:`WindowInfo` per window so
        # ``geometry_changed`` (which carries only wid/geom/monitor/desktop)
        # can still compute an identity for the state.json write.
        self._windows: dict[WindowId, WindowInfo] = {}

        # Feedback-loop guard: the next ``geometry_changed`` for a window is
        # dropped if it matches this value, and the value is cleared either way.
        self._expected_geometry: dict[WindowId, Geometry] = {}
        # The source of the decision last applied to each window, so a
        # window_changed does not re-apply the same one (docs/07 §Reactive
        # evaluation). Kept until the window closes.
        self._applied_source: dict[WindowId, str] = {}
        # "Revert layout" (docs/09 §Revert layout): each window
        # the last layout activation moved, as it was just before the move. Held in
        # RAM only; None when there is nothing to revert.
        self._revert_to: dict[WindowId, WindowInfo] | None = None
        self._topology_task: asyncio.Task[None] | None = None

        # One apply pass at a time (docs/01 §Failure modes).
        self._pass_lock = asyncio.Lock()
        # While a pass runs: the ids closed since it listed the windows, and
        # whether each listed window is the first of its app (one scan per
        # pass, not one per window). Both None outside a pass.
        self._closed_in_pass: set[WindowId] | None = None
        self._pass_first_of_app: dict[WindowId, bool] | None = None

        # ``docs/09-layouts-profiles.md`` §Apply semantics step 4: entries
        # skipped because their target output is absent are reported once
        # per apply pass, not per window; a lone window event only logs. The
        # core builds no user-facing string — wording and translation belong
        # to the UI.
        self.notify_skipped = notify_skipped
        # Called after the active profile, layout or pause flag may have
        # changed, so the tray header and ticks follow the reducer. Like
        # notify_skipped, it keeps Qt out of the core.
        self.on_active_changed = on_active_changed
        # Called when the set of managed windows, or a name or title the tray
        # shows for one, may have changed, so the tray's Windows menu follows.
        self.on_windows_changed = on_windows_changed

    # ── Startup ────────────────────────────────────────────────────────────
    async def start(self) -> None:
        """Snapshot the world, activate a profile, evaluate open windows."""
        outputs = await self.backend.list_outputs()
        self._outputs = {o.name: o for o in outputs}
        self._topology_key = compute_topology_key(outputs)
        self.active_profile = select_profile(
            self.config.profiles, self._topology_key
        )
        self._adopt_profile_default_layout()
        self._recompute_effective_layout()
        self._save_active()
        self.current_desktop = await self.backend.current_desktop()
        await self._evaluate_all_open_windows()

    async def stop(self) -> None:
        """Cancel the debounce task (if any) and write pending state."""
        if self._topology_task is not None and not self._topology_task.done():
            self._topology_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._topology_task
        await self.state_store.close()

    # ── Window-event handlers ──────────────────────────────────────────────
    async def handle_window_opened(
        self, info: WindowInfo, *, trigger: TriggerEvent = TriggerEvent.OPENED
    ) -> None:
        self._track(info)
        decision = self._decide(info, trigger)
        # docs/07 §Reactive evaluation: a window_changed re-applies only when
        # a different rule or layout now matches, so a tab switch does not
        # pull back a window the user moved. A change that matches nothing
        # keeps the remembered source, so switching back does not re-apply.
        if (
            trigger is TriggerEvent.CHANGED
            and isinstance(decision, ApplyActionDecision)
            and self._applied_source.get(info.id) == decision.source
        ):
            log.debug("same decision on change, not re-applied: %s", info.id)
            self._record(info, trigger, decision, acted=False)
            return
        self._record(info, trigger, decision, acted=True)
        await self._execute(info, compute_identity(info), decision)
        self._note_applied(info.id, decision)

    def _note_applied(self, wid: WindowId, decision: Decision) -> None:
        """Remember the rule or layout that placed ``wid``.

        Not while paused: nothing was placed then, and remembering the
        source would stop the next change after resuming from placing it.
        """
        if (
            isinstance(decision, ApplyActionDecision)
            and not self.paused
            and not self._held_by_dry_run(decision)
        ):
            self._applied_source[wid] = decision.source

    def _held_by_dry_run(self, decision: Decision) -> bool:
        """True when dry run keeps ``decision`` from being carried out."""
        return (
            self.dry_run
            and isinstance(decision, ApplyActionDecision)
            and not decision.from_layout
        )

    # ── Managed windows (the tray's Windows menu) ──────────────────────────
    def managed_windows(self) -> tuple[WindowInfo, ...]:
        """The open windows Perch manages: every one no exclusion covers."""
        return tuple(w for w in self._windows.values() if self._is_managed(w))

    def _is_managed(self, window: WindowInfo) -> bool:
        return not is_builtin_excluded(window) and not is_user_excluded(
            window, self.config.exclusions
        )

    def _track(self, info: WindowInfo, *, notify: bool = True) -> bool:
        """Cache ``info``, and move its saved position off an old app name.
        Return whether anything the tray shows changed, and with ``notify``
        tell it so."""
        old = self._windows.get(info.id)
        self._windows[info.id] = info
        self._adopt_old_record(info)
        changed = old is None or (old.app_id, old.wm_class, old.title, old.type) != (
            info.app_id,
            info.wm_class,
            info.title,
            info.type,
        )
        if changed and notify:
            self._windows_changed()
        return changed

    def _adopt_old_record(self, info: WindowInfo) -> None:
        """Move a position saved under the app's old name to its new one.

        Not for a dialog or an excluded window: another app may share the old
        name and still need the record (docs/02 §Identity keying).
        """
        if info.old_app_id and is_main_window(info) and self._is_managed(info):
            self.state_store.rename_window(
                f"app:{info.old_app_id}", compute_identity(info)
            )

    def _windows_changed(self) -> None:
        if self.on_windows_changed is not None:
            self.on_windows_changed(self)

    def _decide(self, info: WindowInfo, trigger: TriggerEvent) -> Decision:
        identity = compute_identity(info)
        owns_last_seen = (
            self.state_store.get_last_seen(identity) is not None
            and self._is_first_of_app(info)
        )
        decision = evaluate(
            info,
            trigger,
            rules=self.config.rules,
            user_exclusions=self.config.exclusions,
            active_layout=self._effective_layout,
            active_profile_name=(
                self.active_profile.name if self.active_profile else None
            ),
            active_layout_name=(
                self.active_layout.name if self.active_layout else None
            ),
            current_desktop=self.current_desktop,
            owns_last_seen=owns_last_seen,
            restore_on_open=self.config.general.restore_on_open,
        )
        log.debug(
            "evaluate(%s, %s) → %r", identity, trigger.value, decision
        )
        return decision

    def _record(
        self,
        info: WindowInfo,
        trigger: TriggerEvent,
        decision: Decision,
        *,
        acted: bool,
    ) -> None:
        """Add an evaluation to the Rules trace and tell its listeners.

        ``acted`` is False when the reducer itself left the decision alone (the
        same rule already placed the window, another window took the layout
        entry, or the pass applies only one source): dry run held nothing
        back then. Pause wins over dry run, so a paused entry is never
        flagged as dry run.
        """
        entry = TraceEntry(
            when=datetime.now(UTC),
            identity=compute_identity(info),
            title=info.title,
            trigger=trigger,
            decision=decision,
            dry_run=acted and not self.paused and self._held_by_dry_run(decision),
            paused=self.paused,
        )
        self.trace.append(entry)
        for listener in list(self.trace_listeners):
            # A display must never stop a window being placed.
            try:
                listener(entry)
            except Exception:
                log.exception("rules trace listener failed")

    def _is_first_of_app(self, info: WindowInfo) -> bool:
        """True unless an earlier-opened main window shares ``info``'s identity.

        Last-seen geometry is one record per application. Only the app's
        first open window owns it: a second window restored onto the first
        would hide it, and a compose window moved while the main window is
        open would overwrite the main window's record. During an apply pass
        the answer comes from the pass's window list, in the backend's
        opening order; otherwise from the windows this reducer tracks.
        """
        if self._pass_first_of_app is not None:
            first = self._pass_first_of_app.get(info.id)
            if first is not None:
                return first
        return _first_of_app(self._windows.values()).get(info.id, True)

    async def handle_window_changed(self, info: WindowInfo) -> None:
        """Re-evaluate this window under the current rules and layout.

        The filtering is the backend's, not this method's: ``docs/03``
        declares ``window_changed`` a title / type / state signal, and a
        move arrives on ``geometry_changed`` instead. That split is what
        the feedback-loop guard relies on (``docs/07-rules-engine.md``
        §Reactive evaluation); this method re-evaluates whatever it is
        handed.
        """
        await self.handle_window_opened(info, trigger=TriggerEvent.CHANGED)

    def handle_window_closed(self, wid: WindowId) -> None:
        if self._closed_in_pass is not None:
            self._closed_in_pass.add(wid)
        self._expected_geometry.pop(wid, None)
        known = self._windows.pop(wid, None) is not None
        self._applied_source.pop(wid, None)
        if known:
            self._windows_changed()

    def handle_geometry_changed(
        self,
        wid: WindowId,
        geometry: Geometry,
        monitor: OutputName,
        desktop: DesktopIndex,
    ) -> None:
        """Update state.json on a user-initiated geometry change.

        Drops the event when it matches what Perch itself just wrote —
        that's Perch's own round-trip echoing back, not a user action. The
        expectation lasts for one event: a set that sent no echo (the window
        was already there) must not swallow a later user move to that spot.
        """
        expected = self._expected_geometry.pop(wid, None)
        if expected is not None and expected == geometry:
            return
        info = self._windows.get(wid)
        if info is None:
            # The window closed between the event and here, or opened-without-
            # an-info (shouldn't happen; backends emit window_opened before
            # geometry_changed per docs/03). Drop — there's no identity to key on.
            return
        if not self._outputs:
            # Every monitor is off: the compositor is parking windows on a
            # stand-in screen, which is not where they belong (docs/09
            # §Edge cases).
            log.debug("not remembering %s: no monitor is connected", wid)
            return
        self._remember(info, geometry, monitor, desktop)

    # ── Output / topology handlers ─────────────────────────────────────────
    async def handle_output_added(self, info: OutputInfo) -> None:
        self._outputs[info.name] = info
        self._schedule_topology_recompute()

    async def handle_output_removed(self, name: OutputName) -> None:
        self._outputs.pop(name, None)
        self._schedule_topology_recompute()

    async def handle_output_changed(self, info: OutputInfo) -> None:
        self._outputs[info.name] = info
        self._schedule_topology_recompute()

    def _schedule_topology_recompute(self) -> None:
        """Coalesce rapid reconfigure events into one evaluation, run
        ``topology_debounce_seconds`` after the last of them."""
        if self._topology_task is not None and not self._topology_task.done():
            self._topology_task.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._topology_task = loop.create_task(self._debounced_recompute())

    async def _debounced_recompute(self) -> None:
        try:
            await asyncio.sleep(self.topology_debounce_seconds)
        except asyncio.CancelledError:
            return
        await self.recompute_topology()

    async def recompute_topology(self) -> None:
        """Recompute topology key + active profile; re-evaluate open windows.

        Exposed publicly so tests can bypass the debounce delay.
        """
        outputs = list(self._outputs.values())
        if not outputs:
            # Every monitor off (a screen powered down) is not a new setup:
            # keep the old key, so the same monitors coming back changes
            # nothing and moves no window (docs/09 §Edge cases).
            log.info("no monitor connected; leaving windows where they are")
            return
        new_key = compute_topology_key(outputs)
        if new_key == self._topology_key and self._topology_settled:
            return
        self._topology_settled = False
        self._topology_key = new_key
        self.active_profile = select_profile(self.config.profiles, new_key)
        self._adopt_profile_default_layout()
        self._recompute_effective_layout()
        self._save_active()
        await self.reapply()
        self._topology_settled = True

    # ── Layout activation ──────────────────────────────────────────────────
    async def activate_layout(self, name: str | None) -> None:
        """Switch to a named layout (or deactivate with ``None``).

        Per ``docs/09-layouts-profiles.md`` §Activating / deactivating,
        activation moves only the windows the layout places: rules and
        last-seen restore are not re-run. Each window it moves is noted as it
        was, for :meth:`revert_layout`; a later activation replaces the
        note. Deactivating moves nothing and keeps the note.
        """
        if name is None:
            self.active_layout = None
        else:
            layout = self.config.layouts.get(name)
            if layout is None:
                raise ValueError(f"unknown layout {name!r}")
            self.active_layout = layout
        self._recompute_effective_layout()
        self._save_active()
        if name is not None:
            before: dict[WindowId, WindowInfo] = {}
            try:
                await self._evaluate_all_open_windows(
                    only_source=f"layout:{name}", before=before
                )
            finally:
                self._revert_to = before or None
                self._report_active()

    @property
    def can_revert(self) -> bool:
        """Whether "Revert layout" has windows to put back."""
        return self._revert_to is not None

    async def revert_layout(self) -> None:
        """Put back the windows the last layout activation moved, and switch
        the layout off (docs/09 §Revert layout).

        A window closed since is skipped. Runs while paused too: like a
        snap, it is the user moving windows, not Perch. Waits for a running
        apply pass, so an activation still moving windows is noted first.
        When the window list cannot be read, nothing changes.
        """
        async with self._pass_lock:
            try:
                windows = await self.backend.list_windows()
            except BackendError as exc:
                log.warning("revert layout: could not list windows: %s", exc)
                return
            before, self._revert_to = self._revert_to, None
            self.active_layout = None
            self._recompute_effective_layout()
            self._save_active()
            for window in windows:
                old = (before or {}).get(window.id)
                if old is None:
                    continue
                try:
                    await self._put_back(window, old)
                except BackendError as exc:
                    log.warning("revert layout: %s not put back: %s", window.id, exc)

    async def _put_back(self, window: WindowInfo, old: WindowInfo) -> None:
        was_maximized = old.state is WindowState.MAXIMIZED
        if window.state is WindowState.MAXIMIZED:
            if was_maximized and window.monitor == old.monitor:
                return
            await self._set_state_safe(window, WindowState.NORMAL)
        # A desktop only when it changed, so a backend that cannot set one
        # still restores the rest (as in _apply_action).
        desktop = old.desktop if old.desktop != window.desktop else None
        await self._set_geometry_safe(window, old.geometry, old.monitor, desktop)
        if was_maximized:
            await self._set_state_safe(
                window, WindowState.MAXIMIZED, fallback_monitor=old.monitor
            )

    async def capture_layout(self) -> tuple[LayoutEntry, ...]:
        """Entries for "Save current as new layout…": the open main windows
        Perch manages, where they are now (docs/09 §"Save current as layout")."""
        windows = [
            w
            for w in await self.backend.list_windows()
            if self._is_managed(w) and is_main_window(w)
        ]
        return capture_entries(windows, self._outputs.values())

    async def reapply(self) -> None:
        """Re-evaluate every open window under the current profile + layout.

        A user trigger (``USER_TRIGGER``), not a window event — wired to the
        "Reapply rules now" tray action and reused by
        :meth:`recompute_topology` once it has updated active state.
        Unlike ``recompute_topology`` it does not gate on the topology key:
        the user asked for a re-apply, so every open window is re-evaluated.
        """
        await self._evaluate_all_open_windows()

    async def _evaluate_all_open_windows(
        self,
        only_source: str | None = None,
        before: dict[WindowId, WindowInfo] | None = None,
    ) -> None:
        """Re-evaluate every open window as one apply pass.

        The pass is the unit ``docs/09-layouts-profiles.md`` §Apply
        semantics step 4 reports on: entries skipped for an absent output
        are listed in a single notification at the end, rather than one
        per window. Passes run one at a time; a pass cancelled mid-way (a
        monitor change) releases the next. With ``only_source``, only
        decisions from that source are carried out. With ``before``, each
        window about to be moved is recorded there as it was.
        """
        async with self._pass_lock:
            skipped: list[str] = []
            self._closed_in_pass = set()
            try:
                await self._run_pass(
                    only_source, skipped, self._closed_in_pass, before
                )
            finally:
                self._closed_in_pass = None
                self._pass_first_of_app = None
        if skipped and self.notify_skipped is not None:
            self.notify_skipped(skipped)

    async def _run_pass(
        self,
        only_source: str | None,
        skipped: list[str],
        closed: set[WindowId],
        before: dict[WindowId, WindowInfo] | None = None,
    ) -> None:
        windows = [w for w in await self.backend.list_windows() if w.id not in closed]
        # One tray update for the whole list, not one per window.
        changed = [self._track(window, notify=False) for window in windows]
        if any(changed):
            self._windows_changed()
        self._pass_first_of_app = _first_of_app(windows)
        decisions = {w.id: self._decide(w, TriggerEvent.USER_TRIGGER) for w in windows}
        left_alone = await self._layout_entry_losers(windows, decisions)
        for window in windows:
            decision = decisions[window.id]
            if window.id in closed or (
                only_source is not None
                and not (
                    isinstance(decision, ApplyActionDecision)
                    and decision.source == only_source
                )
            ):
                self._record(
                    window, TriggerEvent.USER_TRIGGER, decision, acted=False
                )
                continue
            self._record(
                window,
                TriggerEvent.USER_TRIGGER,
                decision,
                acted=window.id not in left_alone,
            )
            if window.id in left_alone:
                # Noted as placed by the layout, so a title change does not
                # hand the entry to this window on top of the winner.
                log.debug("layout: %s left alone, entry taken", window.id)
            else:
                moved = await self._execute(
                    window, compute_identity(window), decision, skipped
                )
                if moved and before is not None:
                    before.setdefault(window.id, window)
            self._note_applied(window.id, decision)

    async def _layout_entry_losers(
        self, windows: list[WindowInfo], decisions: dict[WindowId, Decision]
    ) -> set[WindowId]:
        """Windows that must NOT take their layout entry this pass.

        docs/09 §Apply semantics step 2: when several windows would take
        one entry, the focused one gets it, else the first in ``windows``;
        the rest are left alone. Only windows whose decision came from the
        layout compete — a rule's claim comes first.
        """
        layout = self._effective_layout
        if layout is None:
            return set()
        groups: dict[int, list[WindowInfo]] = {}
        for window in windows:
            decision = decisions[window.id]
            if not (
                isinstance(decision, ApplyActionDecision) and decision.from_layout
            ):
                continue
            index = layout_entry_index(layout, window)
            if index is not None:
                groups.setdefault(index, []).append(window)
        contested = [group for group in groups.values() if len(group) > 1]
        if not contested:
            return set()
        try:
            active = await self.backend.get_active_window()
        except BackendError:
            active = None  # e.g. BackendUnsupported: first match wins
        losers: set[WindowId] = set()
        for group in contested:
            ids = [w.id for w in group]
            winner = active.id if active is not None and active.id in ids else ids[0]
            losers.update(i for i in ids if i != winner)
        return losers

    # ── Pause Perch ────────────────────────────────────────────────────────
    def toggle_pause(self) -> bool:
        """Flip the pause flag and return the new value.

        When paused, :meth:`_execute` drops every placement decision, so
        no window is moved automatically. The tray menu wires middle-click
        + the "Pause Perch" menu item to this method.
        """
        self.paused = not self.paused
        log.info("pause %s", "enabled" if self.paused else "disabled")
        self._report_active()
        return self.paused

    # ── Profile default layout ────────────────────────────────────────────
    def _adopt_profile_default_layout(self) -> None:
        """Activate the layout the newly-active profile declares.

        ``docs/09-layouts-profiles.md`` §Activation step 2: activating a
        profile applies its ``default_layout`` too. A profile that declares
        none leaves the current layout alone — step 3 keeps layouts working
        under the implicit unnamed profile, so a topology change must not
        silently drop one the user activated by hand.
        """
        if self.active_profile is None:
            return
        name = self.active_profile.default_layout
        if name is None:
            return
        layout = self.config.layouts.get(name)
        if layout is None:
            # The config loader rejects a profile naming an unknown layout,
            # so this only fires if the two fall out of step.
            log.warning(
                "profile %r declares unknown default_layout %r; ignoring",
                self.active_profile.name, name,
            )
            return
        if self.active_layout is None or self.active_layout.name != name:
            # The note describes windows before a layout now replaced.
            self._revert_to = None
        self.active_layout = layout

    # ── Config reload ──────────────────────────────────────────────────────
    def set_config(self, config: Config) -> None:
        """Swap in a just-saved config (``docs/08-ui.md`` §When a save takes effect).

        The active profile and layout are re-resolved by NAME against the
        new config, and one that was deleted is dropped. Nothing is
        reapplied: windows already placed stay put until their next trigger.
        """
        self.config = config
        if self.active_profile is not None:
            self.active_profile = next(
                (p for p in config.profiles if p.name == self.active_profile.name),
                None,
            )
        if self.active_layout is not None:
            self.active_layout = config.layouts.get(self.active_layout.name)
        self._recompute_effective_layout()
        self._save_active()
        # New exclusions change which windows the tray lists.
        self._windows_changed()

    def _save_active(self) -> None:
        """Record the active profile and layout in state.json (a write is
        scheduled when either changed) and report them to the app."""
        self.state_store.set_active(
            profile=self.active_profile.name if self.active_profile else None,
            layout=self.active_layout.name if self.active_layout else None,
        )
        self._report_active()

    def _report_active(self) -> None:
        if self.on_active_changed is not None:
            self.on_active_changed(self)

    # ── Effective layout (base layout + profile overrides) ────────────────
    def _recompute_effective_layout(self) -> None:
        if self.active_layout is None:
            self._effective_layout = None
            return
        if self.active_profile is None:
            self._effective_layout = self.active_layout
            return
        overrides = tuple(
            entry
            for override in self.active_profile.overrides
            if override.layout == self.active_layout.name
            for entry in override.windows
        )
        self._effective_layout = self.active_layout.with_overrides(overrides)

    # ── Decision execution ─────────────────────────────────────────────────
    async def _execute(
        self,
        window: WindowInfo,
        identity: str,
        decision: Decision,
        skipped: list[str] | None = None,
    ) -> bool:
        """Carry out ``decision``; return whether a backend call moved or
        resized the window (Revert layout notes only those)."""
        if self.paused:
            # "Pause Perch" panic toggle — suppress every placement
            # decision (rules, layouts, last-seen restore) so no window is
            # moved automatically. Manual snap bypasses the reducer, so it
            # stays live. See docs/08-ui.md §Menu structure.
            log.debug("placement suppressed (paused): %s", identity)
            return False
        if self._held_by_dry_run(decision):
            assert isinstance(decision, ApplyActionDecision)
            log.info("dry run: %s would apply to %s", decision.source, identity)
            return False
        if isinstance(decision, RestoreLastSeen):
            return await self._restore_last_seen(window, identity)
        if isinstance(decision, ApplyActionDecision):
            return await self._apply_action(window, identity, decision, skipped)
        return False  # Ignore

    async def _restore_last_seen(
        self, window: WindowInfo, identity: str
    ) -> bool:
        record = self.state_store.get_last_seen(identity)
        if record is None:
            return False
        return await self._set_geometry_safe(
            window, record.geometry, record.monitor, record.desktop
        )

    async def _apply_action(
        self,
        window: WindowInfo,
        identity: str,
        decision: ApplyActionDecision,
        skipped: list[str] | None = None,
    ) -> bool:
        """``skipped`` collects layout entries skipped for an absent output
        (the apply pass's list); a lone window event passes none."""
        action, source = decision.action, decision.source
        try:
            placement = resolve_action(
                action,
                window,
                list(self._outputs.values()),
                self.config.snaps,
                profile_outputs=(
                    profile_output_names(self.active_profile.topology)
                    if self.active_profile is not None
                    else None
                ),
            )
        except ResolveError as exc:
            log.warning("resolve failed for %s: %s", identity, exc)
            if skipped is not None and decision.from_layout:
                skipped.append(f"{identity}: {exc}")
            return False

        target_monitor = placement.monitor or window.monitor
        # docs/07 §Apply order step 2: a desktop only when the rule sets one,
        # so a backend without can_set_desktop still places the window.
        target_desktop = placement.desktop

        moved = False
        if placement.unmaximize_first:
            moved |= await self._set_state_safe(window, WindowState.NORMAL)

        if placement.geometry is not None:
            moved |= await self._set_geometry_safe(
                window, placement.geometry, target_monitor, target_desktop
            )
        elif placement.monitor is not None or placement.desktop is not None:
            # Monitor / desktop moves without a geometry: pass through the
            # window's current geometry so the backend has something to place.
            moved |= await self._set_geometry_safe(
                window, window.geometry, target_monitor, target_desktop
            )

        if placement.maximized is True:
            moved |= await self._set_state_safe(
                window,
                WindowState.MAXIMIZED,
                fallback_monitor=target_monitor,
                fallback_desktop=target_desktop,
                source=source,
            )
        return moved

    # ── Backend wrappers with fallback ─────────────────────────────────────
    async def _set_geometry_safe(
        self,
        window: WindowInfo,
        geometry: Geometry,
        monitor: OutputName,
        desktop: DesktopIndex | None,
    ) -> bool:
        """Place ``window``; False when the backend refused or the window or
        output is gone."""
        self._expected_geometry[window.id] = geometry
        try:
            await self.backend.set_geometry(
                window.id, geometry, monitor=monitor, desktop=desktop
            )
        except UnknownWindow:
            # Raced with a close event — discard the expectation and move on.
            self._expected_geometry.pop(window.id, None)
            return False
        except UnknownOutput as exc:
            log.warning(
                "set_geometry: %s (window=%s); skipping placement", exc, window.id
            )
            self._expected_geometry.pop(window.id, None)
            return False
        except BackendUnsupported as exc:
            log.warning(
                "set_geometry: backend rejected request (%s); skipping", exc
            )
            self._expected_geometry.pop(window.id, None)
            return False

        self._remember(
            window, geometry, monitor, desktop if desktop is not None else window.desktop
        )
        return True

    async def _set_state_safe(
        self,
        window: WindowInfo,
        state: WindowState,
        *,
        fallback_monitor: OutputName | None = None,
        fallback_desktop: DesktopIndex | None = None,
        source: str | None = None,
    ) -> bool:
        """Set ``state``; False when nothing changed."""
        try:
            await self.backend.set_state(window.id, state)
        except BackendUnsupported as exc:
            if state is WindowState.MAXIMIZED:
                # docs/02-state-format.md §Apply actions: fall back to the
                # work area of the *resolved target* monitor — the window's
                # own monitor is where it sat before this action moved it —
                # and name the rule in the log line.
                monitor = fallback_monitor or window.monitor
                desktop = (
                    fallback_desktop
                    if fallback_desktop is not None
                    else window.desktop
                )
                log.debug(
                    "set_state MAXIMIZED unsupported (%s); %s falls back to "
                    "the work area of %s",
                    exc, source or "placement", monitor,
                )
                output = self._outputs.get(monitor)
                if output is not None:
                    return await self._set_geometry_safe(
                        window, output.work_area, monitor, desktop
                    )
                return False
            log.warning("set_state failed: %s", exc)
            return False
        except UnknownWindow:
            return False
        return True

    # ── state.json writes ──────────────────────────────────────────────────
    def _remember(
        self,
        window: WindowInfo,
        geometry: Geometry,
        monitor: OutputName,
        desktop: DesktopIndex,
    ) -> None:
        """Record this window's geometry, unless it must not be remembered.

        Three kinds never reach ``state.json``. One the exclusion layer covers
        (``docs/07-rules-engine.md`` §Evaluation order): Perch does not manage
        it, so restoring it later would be exactly the thing the exclusion
        asked Perch not to do. One whose identity is
        :data:`~perch.core.identity.UNKNOWN_IDENTITY`, which every window
        missing both ``app_id`` and ``wm_class`` shares — remembering under it
        would have unrelated windows overwrite each other. And a dialog, or any
        window but its app's first open main window: the record is the app's
        main window, and a secondary window would overwrite it.
        """
        identity = compute_identity(window)
        if identity == UNKNOWN_IDENTITY:
            log.debug(
                "not remembering window %s: reports no app_id or wm_class",
                window.id,
            )
            return
        if is_builtin_excluded(window) or is_user_excluded(
            window, self.config.exclusions
        ):
            log.debug("not remembering excluded window %s", identity)
            return
        if not is_main_window(window) or not self._is_first_of_app(window):
            log.debug("not remembering secondary window %s", window.id)
            return
        self.state_store.record_window(identity, geometry, monitor, desktop)
        self.state_store.mark_dirty()

    # ── Signal binding (live app only; tests drive handlers directly) ──────
    def bind_signals(self) -> None:
        """Wire backend signals to ``handle_*`` methods.

        Uses ``qasync.asyncSlot`` for async handlers so exceptions raised
        from them propagate to the asyncio loop's exception handler rather
        than being silently dropped by ``asyncio.ensure_future``.
        """
        import qasync  # local import: avoids a hard qasync dep in pure-core tests

        self.backend.window_opened.connect(
            qasync.asyncSlot(object)(self._on_window_opened)
        )
        self.backend.window_changed.connect(
            qasync.asyncSlot(object)(self._on_window_changed)
        )
        self.backend.window_closed.connect(self.handle_window_closed)
        self.backend.geometry_changed.connect(self.handle_geometry_changed)
        self.backend.output_added.connect(
            qasync.asyncSlot(object)(self._on_output_added)
        )
        self.backend.output_removed.connect(
            qasync.asyncSlot(str)(self._on_output_removed)
        )
        self.backend.output_changed.connect(
            qasync.asyncSlot(object)(self._on_output_changed)
        )

    # ── asyncSlot trampolines ──────────────────────────────────────────────
    # bind_signals wraps these, not the handle_* methods, so each looks up
    # its handler when the signal fires rather than when it was bound.
    async def _on_window_opened(self, info: WindowInfo) -> None:
        await self.handle_window_opened(info)

    async def _on_window_changed(self, info: WindowInfo) -> None:
        await self.handle_window_changed(info)

    async def _on_output_added(self, info: OutputInfo) -> None:
        await self.handle_output_added(info)

    async def _on_output_removed(self, name: OutputName) -> None:
        await self.handle_output_removed(name)

    async def _on_output_changed(self, info: OutputInfo) -> None:
        await self.handle_output_changed(info)


def _first_of_app(windows: Iterable[WindowInfo]) -> dict[WindowId, bool]:
    """For each of ``windows`` (in opening order): is no earlier main window
    of the same identity open? One scan, so a pass stays linear."""
    claimed: set[str] = set()
    first: dict[WindowId, bool] = {}
    for window in windows:
        identity = compute_identity(window)
        first[window.id] = identity not in claimed
        if is_main_window(window):
            claimed.add(identity)
    return first
