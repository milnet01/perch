"""``KWinBackend`` — the concrete :class:`WindowBackend` for Plasma 6 Wayland.

Complete:

* Transport lifecycle: ``start`` acquires the session-bus name, exports the
  :class:`PerchKWin1` service, loads the bundled JS script, and awaits the
  script's ``ScriptReady`` notification; ``stop`` undoes each step.
* :attr:`capabilities` matches ``docs/05-backend-kwin.md``.
* Enumeration queries (``list_windows`` / ``list_outputs`` / ``get_window`` /
  ``current_desktop`` / ``desktop_count``) round-trip through the
  long-poll dispatcher.
* Event routing: the backend is its own :class:`~service.EventSink`,
  translating JSON payloads into :mod:`perch.backend.types` dataclasses
  and emitting the standard :class:`WindowBackend` Qt signals.

* Commands (``set_geometry`` / ``set_state`` / ``close_window``) and hotkey
  registration, the latter over KGlobalAccel or the XDG GlobalShortcuts
  portal — see :mod:`perch.backend.kwin.hotkeys`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication

from perch.backend.base import (
    BackendDisconnected,
    BackendError,
    BackendUnavailable,
    BackendUnsupported,
    UnknownOutput,
    UnknownWindow,
    WindowBackend,
)
from perch.backend.types import (
    Capabilities,
    DesktopIndex,
    Geometry,
    OutputInfo,
    OutputName,
    WindowId,
    WindowInfo,
    WindowState,
)
from perch.logging_privacy import redact_payload, summarize_keys

from . import PLUGIN_ID, SCRIPT_LOAD_NAME, SERVICE_NAME
from .hotkeys import (
    HotkeyBusyError,
    HotkeyParseError,
    HotkeyProvider,
    choose_provider,
)
from .install import ensure_installed
from .protocol import (
    decode_output_entry,
    decode_window_info,
    op_batch,
    op_close_window,
    op_query_active_window,
    op_query_current_desktop,
    op_query_desktop_count,
    op_query_outputs,
    op_query_window,
    op_query_windows,
    op_set_desktop,
    op_set_frame_geometry,
    op_set_full_screen,
    op_set_maximize_mode,
    op_set_minimized,
)
from .scripting import (
    KWIN_SCRIPTING_OBJ,
    KWIN_SERVICE,
    KWinScript,
    KWinScripting,
    load_and_run_script,
    unload_script_if_loaded,
)
from .service import POLL_CEILING_SECONDS, PerchKWin1

log = logging.getLogger("perch.backend.kwin")


#: How long we'll wait for the JS script's ``ScriptReady`` ping after calling
#: ``run()``. Matches the ceiling used in the M2.5 spike.
SCRIPT_READY_TIMEOUT_S = 5.0

#: Default timeout for a single ``execute`` round-trip (query or command).
#: A query that takes longer than this on a non-stressed KWin is almost
#: always a symptom of a dead script rather than a slow one.
COMMAND_TIMEOUT_S = 5.0

#: A script polls again at once after each reply, so no ``PollCommand`` for
#: longer than the heartbeat ceiling plus this margin means its poll chain
#: is broken; the backend then reloads it.
POLL_WATCHDOG_S = POLL_CEILING_SECONDS + 5.0

#: How many closed window ids are remembered, so late reports for them are
#: dropped (``window_closed`` is terminal, docs/03 §Event ordering).
CLOSED_IDS_KEPT = 256


#: Releases what a ``_BusSetup`` claimed.
_ReleaseName = Callable[[], Awaitable[None]]
_BusSetup = Callable[[str], Awaitable[_ReleaseName | None]]
#: The unique bus name of ``org.kde.KWin``'s current owner.
_KWinOwner = Callable[[], Awaitable[str]]
_ScriptingFactory = Callable[[], Awaitable["KWinScripting"]]
_ScriptInstaller = Callable[[], Path]
#: Yields ``(old_owner, new_owner)`` each time ``org.kde.KWin`` changes hands.
_OwnerChanges = Callable[[], AsyncIterator[tuple[str, str]]]


_CAPABILITIES = Capabilities(
    can_set_position=True,
    can_set_size=True,
    can_set_monitor=True,
    can_set_desktop=True,
    can_set_state=True,
    can_enumerate_windows=True,
    can_observe_geometry=True,
    can_observe_outputs=True,
    can_register_hotkeys=True,
    can_preplace_windows=False,
    notes=(
        "KWin scripting on Plasma >= 6 via bundled script + "
        "GlobalShortcuts portal (KGlobalAccel fallback when the portal "
        "is unavailable). Pre-paint placement is not implemented; a "
        "window is placed a few milliseconds after KWin adds it, so a "
        "brief first-frame jump is possible."
    ),
)


class KWinBackend(WindowBackend):
    """KWin / Plasma 6 Wayland backend.

    Instantiable with no arguments for production use. Every keyword
    argument replaces one piece that needs a live session bus or KWin, so
    tests can run without either.
    """

    def __init__(
        self,
        *,
        load_name: str = SCRIPT_LOAD_NAME,
        bus_setup: _BusSetup | None = None,
        scripting_factory: _ScriptingFactory | None = None,
        script_installer: _ScriptInstaller | None = None,
        hotkey_provider: HotkeyProvider | None = None,
        kwin_owner_changes: _OwnerChanges | None = None,
        kwin_owner: _KWinOwner | None = None,
    ) -> None:
        super().__init__()
        self._load_name = load_name
        self._bus_setup = bus_setup or _default_bus_setup
        self._scripting_factory = scripting_factory or _default_scripting_factory
        self._script_installer = script_installer or ensure_installed
        self._hotkey_provider: HotkeyProvider | None = hotkey_provider
        self._kwin_owner_changes = kwin_owner_changes or _default_kwin_owner_changes
        self._kwin_owner = kwin_owner or _default_kwin_owner
        self._release_name: _ReleaseName | None = None
        self._watch_task: asyncio.Task[None] | None = None
        self._poll_watch_task: asyncio.Task[None] | None = None
        self._reloading = False

        self._service: PerchKWin1 | None = None
        self._scripting: KWinScripting | None = None
        self._per_script: KWinScript | None = None
        self._script_id: int | None = None
        self._connected: bool = False

        # The last snapshot seen of each open window, from events and
        # queries. Only used to drop repeated reports; get_window always
        # asks KWin. list_windows replaces it, and losing KWin empties it.
        self._windows: dict[WindowId, WindowInfo] = {}
        # Windows closed lately, newest last: reports about them are dropped.
        self._closed: deque[WindowId] = deque(maxlen=CLOSED_IDS_KEPT)
        # Outputs as of the latest list_outputs; set_geometry checks a
        # monitor name against it.
        self._outputs: dict[OutputName, OutputInfo] = {}
        # Outputs as last announced through the output signals. The diff
        # runs against this, never against _outputs, which any query
        # rewrites. None until the first list_outputs seeds it: before then
        # nobody holds a list to keep current.
        self._emitted_outputs: dict[OutputName, OutputInfo] | None = None
        # One reconcile at a time; a change during one runs it once more.
        self._reconcile_task: asyncio.Task[None] | None = None
        self._reconcile_again = False
        # Window signals held back until a reconcile announces the output
        # they name (docs/03 §Event ordering), in arrival order.
        self._held: list[Callable[[], None]] = []
        # Background tasks we spawn from sync event handlers — held so the
        # asyncio runtime doesn't GC them mid-flight.
        self._bg_tasks: set[asyncio.Task[None]] = set()

    @classmethod
    def is_available(cls) -> bool:
        """Cheap env probe: are we in a KDE/Plasma Wayland session?

        Stricter than :func:`_probe_session_env` on purpose: that probe
        refuses only a session that is clearly NOT Plasma Wayland and lets
        an unset ``XDG_CURRENT_DESKTOP`` through, while this one says yes
        only when ``KDE`` is actually named — so :func:`perch.backend.select`
        never picks KWin on a guess. No side-effects on the D-Bus session.
        """
        session_type = os.environ.get("XDG_SESSION_TYPE", "")
        current_desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
        if session_type and session_type != "wayland":
            return False
        if current_desktop and "KDE" not in current_desktop:
            return False
        # With no env at all we can't be sure; report unavailable so select()
        # falls through rather than attempting a bus round-trip speculatively.
        return "KDE" in current_desktop

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def start(self) -> None:
        try:
            await self._start()
        except BaseException as exc:
            # Anything after the bus name is acquired leaves state OUTSIDE this
            # process — the exported service, and worse, a JS script loaded and
            # running inside the user's KWin that nothing then owns. stop() is
            # idempotent and None-guarded throughout, so unwinding here is safe
            # however far start() got.
            with contextlib.suppress(Exception):
                await self.stop()
            if isinstance(exc, Exception) and not isinstance(exc, BackendError):
                # docs/03 §Errors: nothing outside the taxonomy leaves a
                # backend. The installer, the script loader and the hotkey
                # provider each raise their own types.
                raise BackendUnavailable(f"KWin backend failed to start: {exc}") from exc
            raise

    async def _start(self) -> None:
        _probe_session_env()
        try:
            self._release_name = await self._bus_setup(SERVICE_NAME)
        except Exception as exc:
            raise BackendUnavailable(f"could not acquire {SERVICE_NAME}: {exc}") from exc

        self._service = PerchKWin1(self)
        try:
            self._service.kwin_owner = await self._kwin_owner()
        except Exception as exc:
            raise BackendUnavailable(f"KWin is not on the session bus: {exc}") from exc
        await self._service.export()

        self._scripting = await self._scripting_factory()
        # A Perch before PERC-0097 loaded under the package id; unload that
        # too, or its script would keep polling beside the new one.
        await self._load_script(also_unload=PLUGIN_ID)

        if self._hotkey_provider is None:
            self._hotkey_provider = await choose_provider(self._emit_hotkey_fired)
        else:
            # Caller-supplied provider (tests, or a user swapping in a
            # custom implementation). Wire our on_fired sink either way —
            # a second start() on an already-started provider is allowed
            # and simply re-binds the callback.
            await self._hotkey_provider.start(self._emit_hotkey_fired)

        self._connected = True
        self.backend_connected.emit()
        self._watch_task = asyncio.create_task(self._watch_kwin())
        self._poll_watch_task = asyncio.create_task(self._watch_polls())

    async def _load_script(self, also_unload: str | None = None) -> None:
        """Load the bundled script into KWin and wait for its ``ScriptReady``.

        Unloads first whatever is loaded under the load name: a crashed
        Perch's script, or the one being replaced.
        """
        assert self._service is not None and self._scripting is not None
        await unload_script_if_loaded(self._scripting, self._load_name)
        if also_unload is not None:
            await unload_script_if_loaded(self._scripting, also_unload)
        main_js = self._script_installer()
        self._script_id, self._per_script = await load_and_run_script(
            self._scripting, main_js, self._load_name
        )
        try:
            await asyncio.wait_for(
                self._service.script_ready.wait(), timeout=SCRIPT_READY_TIMEOUT_S
            )
        except TimeoutError as exc:
            raise BackendUnavailable(
                f"KWin script did not signal ScriptReady within {SCRIPT_READY_TIMEOUT_S}s"
            ) from exc
        # The script polls before it says ScriptReady; start the watchdog's
        # clock here either way.
        self._service.last_poll_at = asyncio.get_running_loop().time()

    async def _watch_kwin(self) -> None:
        """Follow ``org.kde.KWin`` across a crash or restart (docs/05 §Lifecycle 3).

        The script lives inside KWin, so it dies with it, and every command
        would then time out while the tray still said connected.
        """
        try:
            async for old_owner, new_owner in self._kwin_owner_changes():
                if self._service is not None:
                    self._service.kwin_owner = new_owner or None
                if not new_owner:
                    self._on_kwin_lost("KWin went away")
                elif new_owner != old_owner:
                    await self._reload_script("KWin restarted")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("watching org.kde.KWin failed; a KWin restart will not be recovered")

    async def _watch_polls(self) -> None:
        """Reload a script whose poll chain broke while KWin stayed up.

        KWin runs no callback when a ``PollCommand`` reply is an error, and
        the script then stops asking for commands. The script re-polls on its
        own after a while; this catches a script that does not.
        """
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(POLL_WATCHDOG_S)
            service = self._service
            if (
                self._connected
                and service is not None
                and service.polls_in_flight == 0
                and loop.time() - service.last_poll_at > POLL_WATCHDOG_S
            ):
                log.warning("the KWin script stopped polling; reloading it")
                await self._reload_script("the KWin script stopped responding")

    def _on_kwin_lost(self, reason: str) -> None:
        if not self._connected:
            return
        self._connected = False
        self._windows.clear()
        if self._service is not None:
            self._service.invalidate_polls()
            self._service.reset_completion_state(reason)
        self.backend_disconnected.emit(reason)

    async def _reload_script(self, reason: str) -> None:
        """Re-install and re-run the script, into a new KWin or the same one."""
        if self._service is None or self._scripting is None or self._reloading:
            return
        self._reloading = True
        try:
            self._on_kwin_lost(reason)
            self._service.expect_new_script()
            try:
                await self._load_script()
            except Exception as exc:
                log.error("could not reload the KWin script: %s", exc)
                self.backend_error.emit(
                    QCoreApplication.translate(
                        "perch.backend",
                        "Perch lost its connection to KWin and could not reconnect: {err}",
                    ).format(err=str(exc))
                )
                return
            self._connected = True
            self.backend_connected.emit()
        finally:
            self._reloading = False

    async def stop(self) -> None:
        # Deliberately NOT gated on _connected, which start() sets only on its
        # last line: every earlier failure would otherwise skip this entirely
        # and leave the bus name held and the KWin script loaded. Every branch
        # below is None-guarded, so this is safe to call at any point.
        was_connected = self._connected
        self._connected = False

        # Cancel before anything else is torn down, so no background task
        # runs against a half-stopped backend.
        tasks = [
            t
            for t in (self._watch_task, self._poll_watch_task, *self._bg_tasks)
            if t is not None
        ]
        self._watch_task = self._poll_watch_task = self._reconcile_task = None
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._bg_tasks.clear()

        if self._hotkey_provider is not None:
            try:
                await self._hotkey_provider.stop()
            except Exception as exc:
                log.debug("hotkey provider stop: %s", exc)
            self._hotkey_provider = None

        if self._service is not None:
            # Must invalidate before unloading so orphan PollCommand handlers
            # don't consume the next command queued for a future instance.
            self._service.invalidate_polls()

        if self._scripting is not None:
            await unload_script_if_loaded(self._scripting, self._load_name)

        if self._service is not None:
            self._service.reset_completion_state()

        self._windows.clear()
        self._held.clear()
        self._emitted_outputs = None
        self._service = None
        self._scripting = None
        self._per_script = None
        self._script_id = None
        if self._release_name is not None:
            release, self._release_name = self._release_name, None
            try:
                await release()
            except Exception as exc:
                log.warning("could not release %s: %s", SERVICE_NAME, exc)
        if was_connected:
            # Only announce a disconnect if there was a connection to lose;
            # unwinding a failed start() must not emit one.
            self.backend_disconnected.emit("stopped")

    # ── Capabilities ──────────────────────────────────────────────────────

    @property
    def capabilities(self) -> Capabilities:
        return _CAPABILITIES

    # ── Enumeration ────────────────────────────────────────────────────────

    async def _call(
        self,
        cmd: dict[str, Any],
        *,
        wid: WindowId | None = None,
        monitor: OutputName | None = None,
    ) -> dict[str, Any]:
        """Send one command; return its result, or raise a taxonomy error.

        docs/03 §Errors: a timeout, a lost script and a refused command all
        leave as :class:`BackendError` subtypes. Error text names the
        command and the script's error kind, never the result, which can
        carry window titles.
        """
        self._require_connected()
        assert self._service is not None
        what = str(cmd.get("op", "batch"))
        try:
            result = await self._service.execute(cmd, timeout=COMMAND_TIMEOUT_S)
        except TimeoutError as exc:
            raise BackendError(
                f"KWin did not answer {what} within {COMMAND_TIMEOUT_S}s"
            ) from exc
        if not isinstance(result, dict) or not result.get("ok"):
            kind = str(result.get("error", "")) if isinstance(result, dict) else ""
            if wid is not None and isinstance(result, dict):
                self._translate_error(wid, kind, monitor=monitor, batch=result.get("batch"))
            raise BackendError(f"KWin refused {what}: {kind or 'malformed result'}")
        return result

    async def list_windows(self) -> list[WindowInfo]:
        result = await self._call(op_query_windows())
        payloads = result.get("windows")
        infos: list[WindowInfo] = []
        for entry in payloads if isinstance(payloads, list) else []:
            info = _decode_window(entry, "list_windows")
            if info is not None:
                infos.append(info)
        # A full list: anything missing from it has closed.
        self._windows = {info.id: info for info in infos}
        return infos

    async def get_window(self, wid: WindowId) -> WindowInfo:
        result = await self._call(op_query_window(wid), wid=wid)
        info = _decode_window(result.get("window"), "get_window")
        if info is None:
            raise BackendError("get_window: KWin sent a malformed window")
        self._windows[info.id] = info
        return info

    async def get_active_window(self) -> WindowInfo | None:
        """Query KWin for the currently-focused normal window.

        Returns ``None`` when the JS side reports ``workspace.activeWindow``
        as null or a non-``normalWindow`` (e.g. focus on the desktop, a
        menu, a tooltip).
        """
        result = await self._call(op_query_active_window())
        payload = result.get("window")
        if payload is None:
            return None
        info = _decode_window(payload, "get_active_window")
        if info is None:
            raise BackendError("get_active_window: KWin sent a malformed window")
        self._windows[info.id] = info
        return info

    async def list_outputs(self) -> list[OutputInfo]:
        result = await self._call(op_query_outputs())
        raw = result.get("outputs")
        outputs: list[OutputInfo] = []
        for entry in raw if isinstance(raw, list) else []:
            try:
                decoded = decode_output_entry(entry)
            except (AttributeError, ValueError, TypeError) as exc:
                log.debug(
                    "list_outputs: skipping malformed entry (%s): %s",
                    summarize_keys(entry),
                    exc,
                )
                continue
            outputs.append(
                OutputInfo(
                    name=decoded["name"],
                    geometry=decoded["geometry"],
                    # Plasma 6 doesn't expose per-output work-area via the
                    # scripting API; we default to the full geometry.
                    # docs/05-backend-kwin.md §Outputs.
                    work_area=decoded["geometry"],
                    scale=decoded["scale"],
                    refresh_mhz=decoded["refresh_mhz"],
                    # KWin's notion of "primary" is not reliably exposed by
                    # the scripting API; first-listed output is the de-facto
                    # primary on every Plasma configuration I've seen.
                    is_primary=not outputs,
                    is_connected=True,
                )
            )
        self._outputs = {o.name: o for o in outputs}
        if self._emitted_outputs is None:
            self._emitted_outputs = dict(self._outputs)
        return outputs

    async def current_desktop(self) -> DesktopIndex:
        result = await self._call(op_query_current_desktop())
        raw = result.get("desktop")
        if isinstance(raw, int):
            return raw
        return 0

    async def desktop_count(self) -> int:
        result = await self._call(op_query_desktop_count())
        raw = result.get("count")
        if isinstance(raw, int) and raw > 0:
            return raw
        return 1

    # ── Commands ───────────────────────────────────────────────────────────

    async def set_geometry(
        self,
        wid: WindowId,
        geom: Geometry,
        monitor: OutputName | None = None,
        desktop: DesktopIndex | None = None,
    ) -> None:
        self._require_connected()
        if monitor is not None and monitor not in self._outputs:
            # Hit the wire once in case the cache is stale before we raise.
            await self.list_outputs()
            if monitor not in self._outputs:
                raise UnknownOutput(monitor)

        ops: list[dict[str, Any]] = []
        if desktop is not None:
            ops.append(op_set_desktop(wid, desktop))
        ops.append(op_set_frame_geometry(wid, geom, output=monitor))
        await self._call(op_batch(ops) if len(ops) > 1 else ops[0], wid=wid, monitor=monitor)

    async def set_state(self, wid: WindowId, state: WindowState) -> None:
        ops: list[dict[str, Any]] = []
        if state is WindowState.FULLSCREEN:
            # Fullscreen supersedes everything.
            ops = [
                op_set_minimized(wid, False),
                op_set_full_screen(wid, True),
            ]
        elif state is WindowState.MAXIMIZED:
            ops = [
                op_set_minimized(wid, False),
                op_set_full_screen(wid, False),
                op_set_maximize_mode(wid, vertical=True, horizontal=True),
            ]
        elif state is WindowState.MINIMIZED:
            ops = [op_set_minimized(wid, True)]
        elif state is WindowState.NORMAL:
            ops = [
                op_set_full_screen(wid, False),
                op_set_minimized(wid, False),
                op_set_maximize_mode(wid, vertical=False, horizontal=False),
            ]
        else:  # pragma: no cover — enum exhausted above
            raise BackendUnsupported(f"unknown window state: {state!r}")
        await self._call(op_batch(ops) if len(ops) > 1 else ops[0], wid=wid)

    async def close_window(self, wid: WindowId) -> None:
        await self._call(op_close_window(wid), wid=wid)

    async def register_hotkey(self, accel: str, callback_id: str) -> None:
        self._require_connected()
        if self._hotkey_provider is None:
            raise BackendUnsupported("no hotkey provider available")
        try:
            await self._hotkey_provider.register(callback_id, accel)
        except (HotkeyParseError, HotkeyBusyError) as exc:
            # Per docs/03: non-fatal hotkey conflicts become a backend_error
            # signal *and* re-raise — as a taxonomy type, the same one the
            # X11 backend raises — so the caller can redisplay their UI.
            message = QCoreApplication.translate(
                "perch.backend", "Hotkey unavailable: {err}"
            ).format(err=str(exc))
            self.backend_error.emit(message)
            raise BackendUnsupported(message) from exc

    async def unregister_hotkey(self, callback_id: str) -> None:
        self._require_connected()
        if self._hotkey_provider is None:
            return
        await self._hotkey_provider.unregister(callback_id)

    async def set_hotkeys(self, bindings: Mapping[str, tuple[str, str]]) -> dict[str, str]:
        # The portal binds a whole set per session, so the set goes to the
        # provider in one piece rather than one register_hotkey at a time.
        self._require_connected()
        if self._hotkey_provider is None:
            return {cb: "no hotkey provider available" for cb in bindings}
        failures = await self._hotkey_provider.bind_all(bindings)
        for reason in failures.values():
            self.backend_error.emit(
                QCoreApplication.translate("perch.backend", "Hotkey unavailable: {err}").format(
                    err=reason
                )
            )
        return failures

    def _emit_hotkey_fired(self, callback_id: str) -> None:
        """Sink for the hotkey provider's ``on_fired`` callback."""
        self.hotkey_fired.emit(callback_id)

    # ── Error translation ─────────────────────────────────────────────────

    def _translate_error(
        self,
        wid: WindowId,
        kind: str,
        *,
        monitor: OutputName | None = None,
        batch: Any = None,
    ) -> None:
        """Raise the right backend-taxonomy exception for a script error kind.

        Called from :meth:`_call`, which raises a generic BackendError if
        nothing matches so an unknown code is never swallowed.
        When a batched op fails, ``batch`` carries the per-op results so we
        can surface the first failure rather than the top-level 'ok' flag.
        """
        if isinstance(batch, list):
            for sub in batch:
                if isinstance(sub, dict) and not sub.get("ok"):
                    self._translate_error(
                        wid, str(sub.get("error", "")), monitor=monitor
                    )
                    # If the sub-error wasn't mappable, keep trying the rest.
        if kind == "unknown_window":
            raise UnknownWindow(wid)
        if kind == "unknown_output":
            raise UnknownOutput(monitor or "")

    # ── EventSink: service → Qt signals ────────────────────────────────────

    def on_window_added(self, payload: dict[str, Any]) -> None:
        info = _decode_window(payload, "WindowAdded", level=logging.WARNING)
        if info is None:
            return
        with contextlib.suppress(ValueError):
            self._closed.remove(info.id)  # an id KWin reused
        self._windows[info.id] = info

        def emit() -> None:
            self.window_opened.emit(info)
            self.geometry_changed.emit(info.id, info.geometry, info.monitor, info.desktop)

        self._emit_window_event(info.monitor, emit)

    def on_window_removed(self, payload: dict[str, Any]) -> None:
        wid = payload.get("id")
        if not isinstance(wid, str):
            return
        self._windows.pop(wid, None)
        self._closed.append(wid)
        self._emit_window_event(None, lambda: self.window_closed.emit(wid))

    def on_window_geometry_changed(self, payload: dict[str, Any]) -> None:
        info = _decode_window(payload, "WindowGeometryChanged")
        if info is None or info.id in self._closed:
            return
        previous = self._windows.get(info.id)
        self._windows[info.id] = info
        if (
            previous is None
            or previous.geometry != info.geometry
            or previous.monitor != info.monitor
            or previous.desktop != info.desktop
        ):
            self._emit_window_event(
                info.monitor,
                lambda: self.geometry_changed.emit(
                    info.id, info.geometry, info.monitor, info.desktop
                ),
            )

    def on_window_properties_changed(self, payload: dict[str, Any]) -> None:
        info = _decode_window(payload, "WindowPropertiesChanged")
        if info is None or info.id in self._closed:
            return
        if self._windows.get(info.id) == info:
            return
        self._windows[info.id] = info
        self._emit_window_event(info.monitor, lambda: self.window_changed.emit(info))

    def _emit_window_event(self, monitor: OutputName | None, emit: Callable[[], None]) -> None:
        """Emit now, or hold until the output the event names is announced.

        docs/03 §Event ordering: output events come before window events
        naming the output. Once one event is held, later ones queue behind
        it, so order is kept.
        """
        unknown = (
            bool(monitor)
            and self._emitted_outputs is not None
            and monitor not in self._emitted_outputs
        )
        if not unknown and not self._held:
            emit()
            return
        self._held.append(emit)
        if unknown:
            self._schedule_reconcile()

    def on_outputs_changed(self) -> None:
        # The D-Bus call that got us here returns at once; the re-query
        # runs in a task.
        self._schedule_reconcile()

    def _schedule_reconcile(self) -> None:
        if self._reconcile_task is not None and not self._reconcile_task.done():
            self._reconcile_again = True
            return
        self._reconcile_task = asyncio.create_task(self._reconcile_outputs())
        self._bg_tasks.add(self._reconcile_task)
        self._reconcile_task.add_done_callback(self._bg_tasks.discard)

    async def _reconcile_outputs(self) -> None:
        """Re-query outputs and announce each difference, once."""
        try:
            while True:
                self._reconcile_again = False
                try:
                    fresh = await self.list_outputs()
                except BackendError as exc:
                    log.warning("outputs reconciliation failed: %s", exc)
                    return
                self._announce_outputs({o.name: o for o in fresh})
                if not self._reconcile_again:
                    return
        finally:
            held, self._held = self._held, []
            for emit in held:
                emit()

    def _announce_outputs(self, fresh: dict[OutputName, OutputInfo]) -> None:
        prev = self._emitted_outputs or {}
        self._emitted_outputs = dict(fresh)
        for name, info in fresh.items():
            if name not in prev:
                self.output_added.emit(info)
            elif prev[name] != info:
                self.output_changed.emit(info)
        for name in prev.keys() - fresh.keys():
            self.output_removed.emit(name)

    def on_script_ready(self, payload: dict[str, Any]) -> None:
        version = payload.get("version")
        log.info("KWin script ready (version=%r)", version)

    # ── Internal helpers ───────────────────────────────────────────────────

    def _require_connected(self) -> None:
        if not self._connected or self._service is None:
            raise BackendDisconnected(
                "KWinBackend is not connected; call start() first"
            )


# ── Dependency-injection indirection (for tests) ───────────────────────────


async def _default_bus_setup(service_name: str) -> _ReleaseName:
    """Open the session bus, claim ``service_name`` and return its release.

    Each start() opens a fresh connection and stop() releases the name, so
    a name already held means another process: a second Perch. Swallowing
    that let this copy believe it owned the service while every command
    timed out, so it is raised.
    """
    from sdbus import (
        request_default_bus_name_async,
        sd_bus_open_user,
        set_default_bus,
    )

    bus = sd_bus_open_user()
    set_default_bus(bus)
    await request_default_bus_name_async(service_name)

    async def release() -> None:
        msg = bus.new_method_call_message(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ReleaseName",
        )
        msg.append_data("s", service_name)
        await bus.call_async(msg)

    return release


async def _default_kwin_owner() -> str:
    from sdbus_async.dbus_daemon import FreedesktopDbus

    return await FreedesktopDbus().get_name_owner(KWIN_SERVICE)


async def _default_kwin_owner_changes() -> AsyncIterator[tuple[str, str]]:
    from sdbus_async.dbus_daemon import FreedesktopDbus

    async for name, old_owner, new_owner in FreedesktopDbus().name_owner_changed.catch():
        if name == KWIN_SERVICE:
            yield old_owner, new_owner


async def _default_scripting_factory() -> KWinScripting:
    return KWinScripting.new_proxy(KWIN_SERVICE, KWIN_SCRIPTING_OBJ)


# ── Environment probe ──────────────────────────────────────────────────────


def _probe_session_env() -> None:
    """Raise :class:`BackendUnavailable` if this is clearly not Plasma 6 Wayland.

    Heuristic — the compositor's D-Bus services are the only authoritative
    signal, but testing them means talking to the bus first, which is
    exactly what we want to avoid when a dev is just running ``pytest`` on
    a non-KDE machine. We fall back to the environment:

    * ``XDG_SESSION_TYPE`` == ``wayland``
    * ``XDG_CURRENT_DESKTOP`` contains ``KDE``
    * ``KDE_SESSION_VERSION`` >= 6 (the script uses the Plasma 6 API)

    If one is clearly violated we raise. An unset variable passes; on a
    machine without KWin the first KWin call (the owner lookup or
    ``loadScript``) then fails.
    """
    session_type = os.environ.get("XDG_SESSION_TYPE", "")
    current_desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    plasma = os.environ.get("KDE_SESSION_VERSION", "").strip()
    if plasma.isdigit() and int(plasma) < 6:
        raise BackendUnavailable(
            f"KWinBackend requires Plasma 6 (KDE_SESSION_VERSION={plasma!r})"
        )
    if session_type and session_type != "wayland":
        raise BackendUnavailable(
            f"KWinBackend requires a Wayland session (XDG_SESSION_TYPE={session_type!r})"
        )
    if current_desktop and "KDE" not in current_desktop.upper():
        raise BackendUnavailable(
            f"KWinBackend requires a KDE/Plasma desktop "
            f"(XDG_CURRENT_DESKTOP={current_desktop!r})"
        )


def _decode_window(
    payload: Any, where: str, level: int = logging.DEBUG
) -> WindowInfo | None:
    """Decode a window snapshot from the script; log and return None if malformed."""
    if not isinstance(payload, dict):
        log.log(level, "%s: skipping malformed window (%s)", where, summarize_keys(payload))
        return None
    try:
        return decode_window_info(payload)
    except (KeyError, ValueError, TypeError) as exc:
        log.log(level, "%s: malformed payload %r: %s", where, redact_payload(payload), exc)
        return None


__all__ = [
    "COMMAND_TIMEOUT_S",
    "POLL_WATCHDOG_S",
    "SCRIPT_READY_TIMEOUT_S",
    "KWinBackend",
]
