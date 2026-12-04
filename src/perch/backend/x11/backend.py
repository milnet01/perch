"""``X11Backend`` — the concrete :class:`WindowBackend` for any EWMH-compliant WM.

One of the two v1 backends, and complete: transport lifecycle (``start`` /
``stop`` via :class:`Xlib.display.Display`), a :data:`Capabilities`
declaration matching ``docs/04-backend-x11.md``, :meth:`list_outputs` via
XRandR, the EWMH root queries, window enumeration and identity extraction,
the event loop, the commands (``set_geometry`` / ``set_state`` /
``close_window``) and hotkey registration.

The end-to-end tests against a live WM are in
``tests/backend/x11/test_live_openbox.py``; the rest of that directory runs
without a display.
"""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSocketNotifier, Qt, QTimer
from Xlib import X as _X
from Xlib import display as _display
from Xlib import error as _xerror

from perch.backend.base import (
    BackendDisconnected,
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

from .ewmh import (
    WM_STATE_ADD,
    WM_STATE_REMOVE,
    AtomTable,
    build_active_window_message,
    build_change_state_message,
    build_close_message,
    build_moveresize_message,
    build_wm_desktop_message,
    build_wm_state_message,
    desktop_from_wire,
    desktop_to_wire,
)
from .hotkeys import (
    HotkeyBusyError,
    HotkeyParseError,
    ParsedHotkey,
    compute_numlock_mask,
    compute_scrolllock_mask,
    grab_hotkey,
    keycode_for,
    normalise_modifier_state,
    parse_portable_accel,
    ungrab_hotkey,
)
from .identity import read_window_info, read_window_state
from .outputs import apply_workarea, list_outputs

if TYPE_CHECKING:
    from Xlib.display import Display
    from Xlib.xobject.drawable import Window

log = logging.getLogger(__name__)

_X11_CAPABILITIES = Capabilities(
    can_set_position=True,
    can_set_size=True,
    can_set_monitor=True,  # via coordinate math; no dedicated API
    can_set_desktop=True,
    can_set_state=True,
    can_enumerate_windows=True,
    can_observe_geometry=True,
    can_observe_outputs=True,
    can_register_hotkeys=True,
    can_preplace_windows=False,  # X11 has no pre-map placement primitive
    notes=(
        "X11/EWMH via python-xlib + in-tree EWMH helper. "
        "override_redirect windows are ignored. "
        "i3 tiled windows ignore geometry writes; Perch skips them."
    ),
)


class X11Backend(WindowBackend):
    """EWMH-compliant backend.

    Single ``Display`` connection; no threads. All methods are async on the
    interface but synchronous in effect — the work they do is fast enough to
    run on the event loop without a thread pool. Errors from ``python-xlib``
    (``BadWindow``, ``BadMatch``, ``BadAccess``) are normalised to the
    :mod:`perch.backend` error taxonomy at the boundary.
    """

    def __init__(self, display_name: str | None = None) -> None:
        super().__init__()
        # ``display_name`` is ``None`` for $DISPLAY; tests pass an explicit
        # ":NN" against an Xvfb instance.
        self._display_name: str | None = display_name
        self._d: Display | None = None
        self._atoms: AtomTable | None = None
        self._connected: bool = False
        # WindowId string → Xlib Window handle. Populated during enumeration
        # and used by every command that targets a specific window. IDs are
        # the int X resource cast to str to keep the interface type stable
        # (OutputName/WindowId are both ``str``).
        self._windows: dict[WindowId, Window] = {}
        # Cached last-seen info per window so PropertyNotify / ConfigureNotify
        # can decide "was this a *real* change?" without re-querying every
        # property. Saves about 6 round-trips per ConfigureNotify event.
        self._info_cache: dict[WindowId, WindowInfo] = {}
        # Cached output snapshot so we can diff on RRScreenChangeNotify.
        self._outputs_cache: dict[OutputName, OutputInfo] = {}
        # The QSocketNotifier that wakes us on readable X11 socket data.
        self._notifier: QSocketNotifier | None = None
        # Debounce timer for XRandR events — a single hot-plug typically fires
        # RRScreenChangeNotify + several RRCrtcChangeNotify + RROutputChange
        # within ~50 ms; we coalesce into one output-diff pass after 200 ms
        # quiet (matches the doc).
        self._randr_debounce: QTimer | None = None
        # RandR extension-event codes, populated after init_extension('RANDR').
        self._rr_screen_change: int | None = None
        self._rr_crtc_change: int | None = None
        self._rr_output_change: int | None = None
        # Hotkey bookkeeping.
        # callback_id → (keycode, base_mods, parsed_accel_for_unregister)
        self._hotkeys: dict[str, tuple[int, int, ParsedHotkey]] = {}
        # Reverse lookup used in the KeyPress handler: (keycode, base_mods) →
        # callback_id. Base mods have lock bits stripped so the table key is
        # invariant across CapsLock / NumLock state.
        self._hotkey_lookup: dict[tuple[int, int], str] = {}
        # NumLock / ScrollLock masks, resolved once at start().
        self._numlock_mask: int = 0
        self._scrolllock_mask: int = 0
        # keycode → timestamp of its last KeyRelease. X autorepeat emits a
        # KeyRelease and KeyPress sharing one timestamp; a genuine re-press
        # never does (docs/04-backend-x11.md §Hotkeys).
        self._key_release_times: dict[int, int] = {}

    @classmethod
    def is_available(cls) -> bool:
        """Probe: is an X display reachable from this process?

        The X11 backend is the fallback for any session that still exposes
        ``$DISPLAY`` — native X11 sessions, XWayland, and most remote X11
        setups. Wayland-native backends are preferred by
        :func:`perch.backend.select` and probe first.
        """
        import os

        return bool(os.environ.get("DISPLAY"))

    # ── Lifecycle ───────────────────────────────────────────────────────────
    async def start(self) -> None:
        if self._connected:
            return
        try:
            self._d = _display.Display(self._display_name)
        except (
            _xerror.DisplayError,
            _xerror.ConnectionClosedError,
            ConnectionError,
            OSError,
            OverflowError,
        ) as exc:
            # DisplayNameError / DisplayConnectionError both subclass
            # Xlib.error.DisplayError; OSError covers "no such file" when the
            # X socket is missing entirely; OverflowError surfaces when a
            # malformed display number overflows python-xlib's TCP-port math
            # (``:99999`` → port 105999, which does not fit). All four mean
            # "no usable transport." BackendUnavailable is the public surface
            # the core watches for to trigger the UI-only fallback path
            # (see docs/03-backend-interface.md §Backend selection).
            #
            # ConnectionClosedError is the server accepting the socket and
            # then resetting it *during* the setup handshake — a session
            # ending as Perch starts, or a just-launched Xvfb. It subclasses
            # Exception alone, NOT OSError, so it is not covered by any of
            # the others and has to be named: python-xlib wraps the
            # underlying ConnectionResetError in it and re-raises.
            raise BackendUnavailable(f"cannot open display: {exc!s}") from exc

        try:
            self._connect_handshake()
        except (_xerror.ConnectionClosedError, OSError) as exc:
            # Same failure, a few milliseconds later: the connection opened
            # and dropped before the handshake finished. The backend never
            # came up, so this is BackendUnavailable rather than
            # BackendDisconnected — but a half-open display, notifier and
            # timer would be left behind, so tear them down first.
            self._teardown()
            raise BackendUnavailable(f"display went away: {exc!s}") from exc

        self._connected = True
        try:
            # Prime the caches so the first live event can diff against
            # something. These are the first round-trips on the new
            # connection and can hit the same reset.
            infos = await self.list_windows()
            outs = await self.list_outputs()
        except (_xerror.ConnectionClosedError, OSError) as exc:
            self._teardown()
            raise BackendUnavailable(f"display went away: {exc!s}") from exc
        self._info_cache = {i.id: i for i in infos}
        self._outputs_cache = {o.name: o for o in outs}
        self.backend_connected.emit()

    def _connect_handshake(self) -> None:
        """Subscribe to the events we need and wire the socket to Qt.

        Split out of :meth:`start` so the whole handshake sits under one
        connection-loss handler.
        """
        assert self._d is not None
        self._atoms = AtomTable(self._d)
        # Subscribe to the root-level changes: SubstructureNotify for window
        # lifecycle (Create/Map/Unmap/Destroy reparented under root),
        # PropertyChange for _NET_CLIENT_LIST / _NET_CURRENT_DESKTOP /
        # _NET_NUMBER_OF_DESKTOPS / _NET_WORKAREA updates.
        root = self._d.screen().root
        try:
            root.change_attributes(
                event_mask=_X.SubstructureNotifyMask | _X.PropertyChangeMask
            )
        except _xerror.BadAccess as exc:
            raise BackendDisconnected(
                f"cannot subscribe to root events: {exc!s}"
            ) from exc

        # Subscribe to RandR events. init_extension assigns the extension-
        # event codes into d.extension_event.* (they are not static).
        self._init_randr_subscription()

        # Resolve NumLock's mod bit once — it drives the lock-mask fan-out
        # for every future XGrabKey call.
        self._numlock_mask = compute_numlock_mask(self._d)
        self._scrolllock_mask = compute_scrolllock_mask(self._d)

        self._d.flush()

        # Wire Qt's event loop to the X socket. _drain() pumps every event
        # that's readable — level-triggered QSocketNotifier can fire once per
        # readable wakeup and we cover multiple queued events.
        self._notifier = QSocketNotifier(
            self._d.fileno(), QSocketNotifier.Type.Read
        )
        self._notifier.activated.connect(self._on_socket_readable)

        # Debounce timer for XRandR — single-shot, re-armed on each event.
        self._randr_debounce = QTimer()
        self._randr_debounce.setSingleShot(True)
        self._randr_debounce.setInterval(200)
        self._randr_debounce.setTimerType(Qt.TimerType.CoarseTimer)
        self._randr_debounce.timeout.connect(self._on_randr_debounce_fired)

    async def stop(self) -> None:
        if not self._connected:
            return
        self._teardown()
        self.backend_disconnected.emit("x11 stop")

    def _teardown(self) -> None:
        """Release the display, the notifier and the timer.

        Shared by :meth:`stop` and by :meth:`start`'s connection-loss
        handlers, which have the same state to release but must not emit
        ``backend_disconnected`` — nothing ever connected.
        """
        self._connected = False
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier.deleteLater()
            self._notifier = None
        if self._randr_debounce is not None:
            self._randr_debounce.stop()
            self._randr_debounce.deleteLater()
            self._randr_debounce = None
        if self._d is not None:
            # Display.close() can raise OSError on a socket already torn down
            # by the server (pathological shutdown race), and
            # ConnectionClosedError when it was the server that dropped it.
            # Neither is actionable; teardown must not throw.
            with contextlib.suppress(OSError, _xerror.ConnectionClosedError):
                self._d.close()
            self._d = None
        self._atoms = None
        self._info_cache.clear()
        # The grabs died with the connection; a later start() begins empty.
        self._hotkeys.clear()
        self._hotkey_lookup.clear()
        self._outputs_cache.clear()
        self._key_release_times.clear()

    @property
    def capabilities(self) -> Capabilities:
        return _X11_CAPABILITIES

    # ── Queries ─────────────────────────────────────────────────────────────
    async def list_windows(self) -> list[WindowInfo]:
        d = self._require_connected()
        atoms = self._require_atoms()
        outputs = await self.list_outputs()

        # _NET_CLIENT_LIST is a WINDOW[] CARDINAL/32 on root.
        root = d.screen().root
        try:
            prop = root.get_full_property(atoms["_NET_CLIENT_LIST"], _X.AnyPropertyType)
        except _xerror.BadWindow:
            # Only possible if the root window itself was destroyed, which
            # would be a session exit — let the error bubble through stop().
            return []
        if prop is None or prop.format != 32 or not prop.value:
            self._windows.clear()
            return []

        seen: set[str] = set()
        infos: list[WindowInfo] = []
        new_table: dict[WindowId, Window] = {}
        for wid_int in prop.value:
            wid_int = int(wid_int)
            win = d.create_resource_object("window", wid_int)
            info = read_window_info(d, atoms, win, outputs)
            if info is None:
                continue
            wid_str = str(wid_int)
            seen.add(wid_str)
            new_table[wid_str] = win
            infos.append(info)

            # Subscribe to property changes so we get updates for this window.
            catch = _xerror.CatchError(_xerror.BadWindow, _xerror.BadMatch)
            win.change_attributes(
                event_mask=_X.PropertyChangeMask | _X.StructureNotifyMask,
                onerror=catch,
            )
        d.flush()

        self._windows = new_table
        return infos

    async def get_window(self, wid: WindowId) -> WindowInfo:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._windows.get(wid)
        if win is None:
            raise UnknownWindow(f"no window with id {wid!r}")
        outputs = await self.list_outputs()
        info = read_window_info(d, atoms, win, outputs)
        if info is None:
            # Window died between list_windows() and get_window(). Drop the
            # stale handle so the next caller gets a clean miss.
            self._windows.pop(wid, None)
            raise UnknownWindow(f"window {wid!r} no longer exists")
        return info

    async def list_outputs(self) -> list[OutputInfo]:
        d = self._require_connected()
        outputs = list_outputs(d)
        workarea = self._read_workarea()
        if workarea is not None:
            outputs = apply_workarea(outputs, workarea)
        return outputs

    async def current_desktop(self) -> DesktopIndex:
        d = self._require_connected()
        atoms = self._require_atoms()
        root = d.screen().root
        prop = root.get_full_property(atoms["_NET_CURRENT_DESKTOP"], _X.AnyPropertyType)
        if prop is None or prop.format != 32 or not prop.value:
            return 0
        return desktop_from_wire(int(prop.value[0]))

    async def desktop_count(self) -> int:
        d = self._require_connected()
        atoms = self._require_atoms()
        root = d.screen().root
        prop = root.get_full_property(atoms["_NET_NUMBER_OF_DESKTOPS"], _X.AnyPropertyType)
        if prop is None or prop.format != 32 or not prop.value:
            return 1
        return int(prop.value[0])

    # ── Commands ───────────────────────────────────────────────────────────
    async def set_geometry(
        self,
        wid: WindowId,
        geom: Geometry,
        monitor: OutputName | None = None,
        desktop: DesktopIndex | None = None,
    ) -> None:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._windows.get(wid)
        if win is None:
            raise UnknownWindow(f"no window with id {wid!r}")

        # ``geom`` is already root-absolute (docs/03 §Coordinate system) and
        # ``monitor`` never offsets it: X11 has no "move to output N"
        # primitive, so the core computes the position on the target output
        # and the monitor is only validated here.
        if monitor is not None and monitor not in self._outputs_cache:
            raise UnknownOutput(f"no output named {monitor!r}")
        target_x = geom.x
        target_y = geom.y

        root = d.screen().root

        # Desktop first, then geometry — ``docs/07-rules-engine.md`` §Apply
        # order step 2, and the order the KWin backend already used. A window
        # manager is free to re-place a window when its desktop changes, so
        # the placement has to be the last word. Both go out before the flush,
        # so a pager-style "send to desktop N and place at (x, y)" still lands
        # as one batch from the user's perspective.
        if desktop is not None:
            desk_msg = build_wm_desktop_message(
                win, atoms, desktop_to_wire(desktop)
            )
            root.send_event(
                desk_msg,
                event_mask=_X.SubstructureRedirectMask
                | _X.SubstructureNotifyMask,
            )

        # Routed through the WM for correct decoration-aware placement
        # (StaticGravity → client-area coords).
        msg = build_moveresize_message(
            win, atoms, target_x, target_y, geom.w, geom.h
        )
        root.send_event(
            msg,
            event_mask=_X.SubstructureRedirectMask | _X.SubstructureNotifyMask,
        )

        d.flush()

    async def set_state(self, wid: WindowId, state: WindowState) -> None:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._windows.get(wid)
        if win is None:
            raise UnknownWindow(f"no window with id {wid!r}")

        root = d.screen().root
        ev_mask = _X.SubstructureRedirectMask | _X.SubstructureNotifyMask

        if state is WindowState.MINIMIZED:
            # ICCCM: WM_CHANGE_STATE client message with IconicState=3 is the
            # wire-level equivalent of libX11's XIconifyWindow.
            root.send_event(build_change_state_message(win, atoms), event_mask=ev_mask)
            d.flush()
            return

        # Compute the add/remove pairs against the standard triple (MAXIMIZED_*,
        # FULLSCREEN). This keeps transitions idempotent: going NORMAL from
        # any state clears every sticky bit.
        fs = atoms["_NET_WM_STATE_FULLSCREEN"]
        mh = atoms["_NET_WM_STATE_MAXIMIZED_HORZ"]
        mv = atoms["_NET_WM_STATE_MAXIMIZED_VERT"]

        if state is WindowState.FULLSCREEN:
            msg = build_wm_state_message(win, atoms, WM_STATE_ADD, fs)
            root.send_event(msg, event_mask=ev_mask)
            # Clear any lingering maximised state so the transition is clean.
            root.send_event(
                build_wm_state_message(win, atoms, WM_STATE_REMOVE, mh, mv),
                event_mask=ev_mask,
            )
        elif state is WindowState.MAXIMIZED:
            root.send_event(
                build_wm_state_message(win, atoms, WM_STATE_ADD, mh, mv),
                event_mask=ev_mask,
            )
            root.send_event(
                build_wm_state_message(win, atoms, WM_STATE_REMOVE, fs),
                event_mask=ev_mask,
            )
        elif state is WindowState.NORMAL:
            # Remove everything.
            root.send_event(
                build_wm_state_message(win, atoms, WM_STATE_REMOVE, mh, mv),
                event_mask=ev_mask,
            )
            root.send_event(
                build_wm_state_message(win, atoms, WM_STATE_REMOVE, fs),
                event_mask=ev_mask,
            )
            # Clearing those bits does nothing to an iconified window: the
            # WM has unmapped it and _NET_WM_STATE_HIDDEN is the WM's to set.
            # _NET_ACTIVE_WINDOW is the de-iconify request (wm-spec §5.7),
            # and without it can_set_state=True over-claims — NORMAL could
            # never undo MINIMIZED. Sent only when the window really is
            # iconified, because activating also raises and focuses: doing
            # that unconditionally would make applying a layout shuffle the
            # focus across every window it touches.
            if read_window_state(atoms, win) is WindowState.MINIMIZED:
                root.send_event(
                    build_active_window_message(win, atoms), event_mask=ev_mask
                )
        else:
            raise BackendUnsupported(f"unknown WindowState: {state!r}")
        d.flush()

    async def close_window(self, wid: WindowId) -> None:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._windows.get(wid)
        if win is None:
            raise UnknownWindow(f"no window with id {wid!r}")

        # If the window advertises WM_DELETE_WINDOW in WM_PROTOCOLS, the
        # polite path is an ICCCM client message. Otherwise fall back to a
        # hard kill.
        if self._supports_delete_protocol(win, atoms):
            # Send directly to the target window (not routed through root).
            msg = build_close_message(win, atoms)
            win.send_event(msg, event_mask=0, propagate=False)
        else:
            # No ICCCM close protocol. XKillClient would work, but it is not
            # a close request: it tears down the client's whole connection,
            # taking every other window that client owns with it and offering
            # no save prompt. docs/03-backend-interface.md scopes close_window
            # to a request, so refuse rather than destroy.
            raise BackendUnsupported(
                f"window {wid!r} does not advertise WM_DELETE_WINDOW; "
                "X11 offers no way to request its close"
            )
        d.flush()

    def _supports_delete_protocol(
        self, win: Window, atoms: AtomTable
    ) -> bool:
        try:
            prop = win.get_full_property(atoms["WM_PROTOCOLS"], _X.AnyPropertyType)
        except (_xerror.BadWindow, _xerror.BadMatch):
            return False
        if prop is None or prop.format != 32:
            return False
        delete_atom = atoms["WM_DELETE_WINDOW"]
        return any(int(a) == delete_atom for a in prop.value)

    # ── Hotkeys (required; may raise BackendUnsupported) ───────────────────
    async def register_hotkey(self, accel: str, callback_id: str) -> None:
        d = self._require_connected()
        # Check the new key fully before touching the old binding, so a bad
        # replacement leaves the working one in place.
        try:
            parsed = parse_portable_accel(accel)
            keycode_for(d, parsed)
        except HotkeyParseError as exc:
            raise BackendUnsupported(
                f"cannot register hotkey {accel!r}: {exc!s}"
            ) from exc
        # The contract treats register_hotkey as idempotent replacement.
        previous = self._hotkeys.get(callback_id)
        if previous is not None:
            await self.unregister_hotkey(callback_id)
        try:
            keycode = grab_hotkey(
                d, parsed, self._numlock_mask, self._scrolllock_mask
            )
        except (HotkeyBusyError, HotkeyParseError) as exc:
            if previous is not None:
                self._grab_again(callback_id, previous[2])
            if isinstance(exc, HotkeyParseError):
                raise BackendUnsupported(
                    f"cannot register hotkey {accel!r}: {exc!s}"
                ) from exc
            # A non-fatal backend warning as well as the raise, so the core
            # can prompt for a different accelerator.
            self.backend_error.emit(
                f"hotkey unavailable: {accel!r} is already grabbed"
            )
            raise BackendUnsupported(
                f"hotkey unavailable: {accel!r} is already grabbed"
            ) from exc
        self._hotkeys[callback_id] = (keycode, parsed.modifiers, parsed)
        self._hotkey_lookup[(keycode, parsed.modifiers)] = callback_id

    def _grab_again(self, callback_id: str, parsed: ParsedHotkey) -> None:
        """Restore a binding a failed replacement released; best effort."""
        if self._d is None:
            return
        try:
            keycode = grab_hotkey(
                self._d, parsed, self._numlock_mask, self._scrolllock_mask
            )
        except (HotkeyBusyError, HotkeyParseError) as exc:
            log.warning("could not restore hotkey %s: %s", callback_id, exc)
            return
        self._hotkeys[callback_id] = (keycode, parsed.modifiers, parsed)
        self._hotkey_lookup[(keycode, parsed.modifiers)] = callback_id

    async def unregister_hotkey(self, callback_id: str) -> None:
        d = self._require_connected()
        entry = self._hotkeys.pop(callback_id, None)
        if entry is None:
            return
        keycode, mods, _parsed = entry
        self._hotkey_lookup.pop((keycode, mods), None)
        ungrab_hotkey(
            d, keycode, mods, self._numlock_mask, self._scrolllock_mask
        )

    # ── Event loop ─────────────────────────────────────────────────────────
    def _init_randr_subscription(self) -> None:
        """Select RandR events on the root and remember their event codes."""
        from Xlib.ext import randr

        d = self._d
        if d is None:
            return
        root = d.screen().root
        try:
            root.xrandr_select_input(
                randr.RRScreenChangeNotifyMask
                | randr.RRCrtcChangeNotifyMask
                | randr.RROutputChangeNotifyMask
            )
        except (AttributeError, _xerror.BadAccess) as exc:
            # No RandR on this server. python-xlib binds the xrandr_* methods
            # onto the drawable only once the extension is present, so an
            # absent extension surfaces as AttributeError rather than the
            # protocol error — and an unhandled one killed start() outright.
            # Degrade instead: hot-plug is blind, but the backend runs.
            log.warning("randr unavailable, output hot-plug disabled: %s", exc)
            return
        # Xlib assigns extension-event codes during init_extension('RANDR'),
        # accessed via the dynamic d.extension_event namespace.
        ee = d.extension_event
        self._rr_screen_change = getattr(ee, "ScreenChangeNotify", None)
        self._rr_crtc_change = getattr(ee, "CrtcChangeNotify", None)
        self._rr_output_change = getattr(ee, "OutputChangeNotify", None)

    def _on_socket_readable(self, _fd: int) -> None:
        """QSocketNotifier slot: drain every queued X event."""
        d = self._d
        if d is None:
            return
        try:
            while d.pending_events():
                event = d.next_event()
                self._dispatch(event)
        except (_xerror.ConnectionClosedError, OSError) as exc:
            # The X server went away mid-drain — stop the backend cleanly.
            self._connected = False
            log.warning("x11 connection lost while draining events: %s", exc)
            self.backend_disconnected.emit(f"x11 disconnected: {exc!s}")

    def _dispatch(self, event: Any) -> None:
        """Route an X event to the matching handler."""
        etype = event.type
        # RandR extension events (codes assigned at init time).
        if etype == self._rr_screen_change:
            self._on_randr_event()
            return
        if etype == self._rr_crtc_change or etype == self._rr_output_change:
            self._on_randr_event()
            return
        if etype == _X.PropertyNotify:
            self._on_property_notify(event)
            return
        if etype == _X.ConfigureNotify:
            self._on_configure_notify(event)
            return
        if etype == _X.KeyPress:
            self._on_key_press(event)
            return
        if etype == _X.KeyRelease:
            self._on_key_release(event)
            return
        if etype == _X.DestroyNotify:
            # The window is provably gone: window_closed is terminal and safe.
            self._on_window_gone(event)
            return
        if etype == _X.UnmapNotify:
            # An unmap is NOT a close. ICCCM has the WM unmap a client to
            # iconify it, so treating this as a destroy emitted the terminal
            # window_closed for a window still in _NET_CLIENT_LIST — after
            # which nothing ever re-added it (reconcile only fires on a
            # _NET_CLIENT_LIST PropertyNotify, and minimising does not change
            # that property), so every later call raised UnknownWindow.
            # Let the client list decide instead: it is the same authority
            # _on_property_notify uses, and it drops only what is really gone.
            self._reconcile_client_list()
            return
        # MapNotify intentionally not handled — EWMH WMs emit
        # PropertyNotify(_NET_CLIENT_LIST) as soon as a window is fully
        # managed, and our reconcile runs off that. Wiring MapNotify as a
        # parallel trigger fires window_opened too early (before WM_CLASS /
        # _NET_WM_STATE are set), producing spurious "empty app_id" events
        # followed by a correction — verified against Openbox 3.6.1.
        #
        # Everything else (FocusIn/Out, Visibility, KeyPress when no hotkey
        # is grabbed, …) is not our concern.

    def _on_randr_event(self) -> None:
        if self._randr_debounce is not None:
            self._randr_debounce.start()

    def _on_randr_debounce_fired(self) -> None:
        """Refresh outputs and emit add/remove/change signals for the diff."""
        if not self._connected:
            return
        # Build a fresh snapshot.
        try:
            outs = list_outputs(self._d) if self._d is not None else []
        except _xerror.XError as exc:
            # RandR request failed mid-run; leave the cache alone.
            log.warning("output refresh failed, keeping the last snapshot: %s", exc)
            return
        workarea = self._read_workarea()
        if workarea is not None:
            outs = apply_workarea(outs, workarea)
        new = {o.name: o for o in outs}
        old = self._outputs_cache
        # Diff.
        for name, info in new.items():
            if name not in old:
                self.output_added.emit(info)
            elif info != old[name]:
                self.output_changed.emit(info)
        for name in old:
            if name not in new:
                self.output_removed.emit(name)
        self._outputs_cache = new

    def _on_property_notify(self, event: Any) -> None:
        """Handle PropertyNotify: root-level client-list / desktop changes,
        or per-window title / state / type updates."""
        d = self._d
        atoms = self._atoms
        if d is None or atoms is None:
            return
        root = d.screen().root
        if event.window.id == root.id:
            self._on_root_property_change(event.atom)
            return
        # Per-window property changes — re-read identity and emit
        # window_changed if anything visible has changed.
        wid_str = str(event.window.id)
        win = self._windows.get(wid_str)
        if win is None:
            return
        outputs = list(self._outputs_cache.values())
        info = read_window_info(d, atoms, win, outputs)
        if info is None:
            # Window died; clean up and emit closed.
            self._drop_window(wid_str)
            return
        cached = self._info_cache.get(wid_str)
        if cached != info:
            self._info_cache[wid_str] = info
            self.window_changed.emit(info)

    def _on_root_property_change(self, atom: int) -> None:
        atoms = self._atoms
        if atoms is None:
            return
        # Only reconcile on atoms we care about; ignore others to save work.
        if atom == atoms["_NET_CLIENT_LIST"]:
            # Reconcile is synchronous and fast (one property read + a small
            # diff). Running it inline keeps the event-dispatch ordering
            # deterministic: window_closed fires before any window_opened
            # from the same _NET_CLIENT_LIST update.
            self._reconcile_client_list()

    def _reconcile_client_list(self) -> None:
        """Read _NET_CLIENT_LIST, diff against cached windows, emit signals."""
        d = self._d
        atoms = self._atoms
        if d is None or atoms is None:
            return
        root = d.screen().root
        try:
            prop = root.get_full_property(
                atoms["_NET_CLIENT_LIST"], _X.AnyPropertyType
            )
        except _xerror.XError as exc:
            # Perch tracks windows off this property alone. Losing it means
            # the window list silently stops updating, so say so.
            log.warning("cannot read _NET_CLIENT_LIST, window list is stale: %s", exc)
            return
        now_ids = (
            [int(v) for v in prop.value] if prop is not None and prop.format == 32 else []
        )
        now_str = {str(i) for i in now_ids}
        outputs = list(self._outputs_cache.values())

        # Gone first so the event ordering matches the docs (closed is terminal).
        for wid in list(self._info_cache):
            if wid not in now_str:
                self._drop_window(wid)

        # New arrivals.
        for wid_int in now_ids:
            wid_str = str(wid_int)
            if wid_str in self._info_cache:
                continue
            win = d.create_resource_object("window", wid_int)
            info = read_window_info(d, atoms, win, outputs)
            if info is None:
                continue
            self._windows[wid_str] = win
            self._info_cache[wid_str] = info
            catch = _xerror.CatchError(_xerror.BadWindow, _xerror.BadMatch)
            win.change_attributes(
                event_mask=_X.PropertyChangeMask | _X.StructureNotifyMask,
                onerror=catch,
            )
            self.window_opened.emit(info)
        d.flush()

    def _on_configure_notify(self, event: Any) -> None:
        """Geometry change reported by the server."""
        wid_str = str(event.window.id)
        win = self._windows.get(wid_str)
        d = self._d
        atoms = self._atoms
        if win is None or d is None or atoms is None:
            return
        outputs = list(self._outputs_cache.values())
        info = read_window_info(d, atoms, win, outputs)
        if info is None:
            self._drop_window(wid_str)
            return
        cached = self._info_cache.get(wid_str)
        changed = (
            cached is None
            or cached.geometry != info.geometry
            or cached.monitor != info.monitor
            or cached.desktop != info.desktop
        )
        if changed:
            self._info_cache[wid_str] = info
            self.geometry_changed.emit(
                info.id, info.geometry, info.monitor, info.desktop
            )

    def _on_key_press(self, event: Any) -> None:
        keycode = int(event.detail)
        # Autorepeat: the server emits KeyRelease + KeyPress with one shared
        # timestamp, so a press matching the last release of the same key is
        # the key still being held rather than a new press. Without this a
        # held snap hotkey re-applies at the autorepeat rate.
        if self._key_release_times.get(keycode) == int(event.time):
            return
        base_mods = normalise_modifier_state(
            int(event.state), self._numlock_mask, self._scrolllock_mask
        )
        cb_id = self._hotkey_lookup.get((keycode, base_mods))
        if cb_id is not None:
            self.hotkey_fired.emit(cb_id)

    def _on_key_release(self, event: Any) -> None:
        # Remembered only so the next KeyPress can tell autorepeat from a
        # deliberate re-press. Bounded by the number of grabbed keys.
        self._key_release_times[int(event.detail)] = int(event.time)

    def _on_window_gone(self, event: Any) -> None:
        wid_str = str(event.window.id)
        if wid_str in self._info_cache:
            self._drop_window(wid_str)

    def _drop_window(self, wid: WindowId) -> None:
        self._windows.pop(wid, None)
        self._info_cache.pop(wid, None)
        self.window_closed.emit(wid)

    # ── Internals ──────────────────────────────────────────────────────────
    def _require_connected(self) -> Display:
        if not self._connected or self._d is None:
            raise BackendDisconnected("X11Backend.start() has not been called")
        return self._d

    def _require_atoms(self) -> AtomTable:
        if self._atoms is None:
            raise BackendDisconnected("X11Backend.start() has not been called")
        return self._atoms

    def _read_workarea(self) -> Geometry | None:
        """Read ``_NET_WORKAREA`` and return the current desktop's rect.

        Returns ``None`` when the WM does not advertise a workarea (Openbox
        in its default config does; i3 notably does not). Callers fall back
        to each output's full geometry.
        """
        d = self._d
        atoms = self._atoms
        if d is None or atoms is None:
            return None
        root = d.screen().root
        prop = root.get_full_property(atoms["_NET_WORKAREA"], _X.AnyPropertyType)
        if prop is None or prop.format != 32 or len(prop.value) < 4:
            return None
        # _NET_WORKAREA is (x, y, w, h) per desktop. We read the current
        # desktop's slice — most EWMH WMs don't vary it per desktop in
        # practice, but the spec allows it.
        cur = 0
        cur_prop = root.get_full_property(
            atoms["_NET_CURRENT_DESKTOP"], _X.AnyPropertyType
        )
        if cur_prop is not None and cur_prop.format == 32 and cur_prop.value:
            cur = int(cur_prop.value[0])
        base = cur * 4
        if base + 4 > len(prop.value):
            base = 0
        x, y, w, h = (int(v) for v in prop.value[base : base + 4])
        return Geometry(x, y, w, h)
