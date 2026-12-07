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
import functools
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Concatenate

from PySide6.QtCore import QSocketNotifier, Qt, QTimer
from Xlib import X as _X
from Xlib import Xatom as _Xatom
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
    WindowType,
)

from . import outputs as _outputs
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
    decode_text_property,
    desktop_from_wire,
    desktop_to_wire,
)
from .geometry import client_area_from_frame, read_frame_extents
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
from .identity import (
    has_wm_state,
    is_i3_floating,
    is_iconified,
    monitor_for,
    read_frame_geometry,
    read_window_info,
)

if TYPE_CHECKING:
    from Xlib.display import Display
    from Xlib.xobject.drawable import Window

log = logging.getLogger(__name__)

# Window properties read_window_info reads, by name; a PropertyNotify for any
# other atom (_NET_WM_USER_TIME changes on every key press in some apps)
# changes nothing Perch reports. WM_NAME, WM_CLASS, WM_TRANSIENT_FOR and
# WM_NORMAL_HINTS are predefined atoms and are added in _watched_atoms.
_WATCHED_ATOM_NAMES = (
    "_NET_WM_NAME",
    "_NET_WM_PID",
    "_NET_WM_DESKTOP",
    "_NET_WM_STATE",
    "_NET_WM_WINDOW_TYPE",
    "_NET_FRAME_EXTENTS",
    "WM_WINDOW_ROLE",
)

# Focusable windows in _NET_CLIENT_LIST that are not the user's to place.
_NOT_USER_WINDOWS = frozenset({WindowType.DESKTOP, WindowType.DOCK})

# Electron and Chromium set WM_CLASS after the window is listed. A window
# with none is reported as opened once it has one, re-read this often, at
# most this many times (~2 s), then opened as it is (docs/04 §Edge cases).
_CLASS_RETRY_INTERVAL_MS = 400
_CLASS_RETRIES = 5

# Steam configures its window before the WM has claimed it; its moves are
# not reported until _NET_WM_STATE appears, or this long after it opened.
_STEAM_CLAIM_TIMEOUT_S = 2.0


def _drains_after[**P, T](
    method: Callable[Concatenate[X11Backend, P], Coroutine[Any, Any, T]],
) -> Callable[Concatenate[X11Backend, P], Coroutine[Any, Any, T]]:
    """Dispatch any events the method's round-trips left in python-xlib's queue.

    python-xlib reads every event that arrives while it waits for a reply
    into its own queue. The socket is then empty, so QSocketNotifier never
    wakes for them, and they would sit there until some later event did.
    """

    async def wrapper(self: X11Backend, /, *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await method(self, *args, **kwargs)
        finally:
            self._schedule_drain()

    functools.update_wrapper(wrapper, method)
    return wrapper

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
        # Last-seen info per window: what each event is diffed against, and
        # what list_windows and get_active_window answer from once start()
        # has filled it (_primed).
        self._info_cache: dict[WindowId, WindowInfo] = {}
        self._primed: bool = False
        # Interned at first use: see _watched_atoms.
        self._watched: frozenset[int] | None = None
        # A drain is queued for events python-xlib read during a reply.
        self._drain_scheduled: bool = False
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
        # The running WM's name, read at start(); "i3" turns on its quirk.
        self._wm_name: str = ""
        # Listed windows with no WM_CLASS yet → re-reads left (see
        # _CLASS_RETRIES). Not in _info_cache: not opened yet.
        self._awaiting_class: dict[WindowId, int] = {}
        self._class_timer: QTimer | None = None
        # Steam windows the WM has not claimed → when the wait ends.
        self._steam_unclaimed: dict[WindowId, float] = {}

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
        self._primed = True
        self.backend_connected.emit()
        self._schedule_drain()

    def _connect_handshake(self) -> None:
        """Subscribe to the events we need and wire the socket to Qt.

        Split out of :meth:`start` so the whole handshake sits under one
        connection-loss handler.
        """
        assert self._d is not None
        self._atoms = AtomTable(self._d)
        # Subscribe to the root-level changes: SubstructureNotify for window
        # lifecycle (Create/Map/Unmap/Destroy reparented under root),
        # PropertyChange for _NET_CLIENT_LIST (the window list) and
        # _NET_WORKAREA / _NET_CURRENT_DESKTOP (each output's work area).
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
        self._wm_name = self._read_wm_name()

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
        self._watched = None
        self._primed = False
        self._info_cache.clear()
        # The grabs died with the connection; a later start() begins empty.
        self._hotkeys.clear()
        self._hotkey_lookup.clear()
        self._outputs_cache.clear()
        self._key_release_times.clear()
        if self._class_timer is not None:
            self._class_timer.stop()
            self._class_timer.deleteLater()
            self._class_timer = None
        self._awaiting_class.clear()
        self._steam_unclaimed.clear()
        self._wm_name = ""

    @property
    def capabilities(self) -> Capabilities:
        return _X11_CAPABILITIES

    # ── Queries ─────────────────────────────────────────────────────────────
    @_drains_after
    async def list_windows(self) -> list[WindowInfo]:
        self._require_connected()
        if self._primed:
            # Kept current by the event handlers since start() filled it.
            return list(self._info_cache.values())
        return self._read_all_windows()

    def _read_all_windows(self) -> list[WindowInfo]:
        """Read every window in _NET_CLIENT_LIST and subscribe to its events."""
        d = self._require_connected()
        atoms = self._require_atoms()
        outputs = self._snapshot_outputs()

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

        infos: list[WindowInfo] = []
        new_table: dict[WindowId, Window] = {}
        for wid_int in prop.value:
            wid_int = int(wid_int)
            win = d.create_resource_object("window", wid_int)
            # Subscribe before reading, so a change landing between the two
            # still arrives as an event.
            self._subscribe(win)
            info = read_window_info(d, atoms, win, outputs)
            if info is None:
                continue
            new_table[str(wid_int)] = win
            infos.append(info)
        d.flush()

        self._windows = new_table
        return infos

    @_drains_after
    async def get_window(self, wid: WindowId) -> WindowInfo:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._require_window(wid)
        info = read_window_info(d, atoms, win, self._snapshot_outputs())
        if info is None:
            # Window died between list_windows() and get_window(). Drop the
            # stale handle so the next caller gets a clean miss.
            self._windows.pop(wid, None)
            raise UnknownWindow(f"window {wid!r} no longer exists")
        return info

    @_drains_after
    async def get_active_window(self) -> WindowInfo | None:
        """The window named by root's ``_NET_ACTIVE_WINDOW``, from the cache.

        A window outside _NET_CLIENT_LIST (the desktop, a panel the WM does
        not list) is not in the cache and reads as no focus.
        """
        d = self._require_connected()
        atoms = self._require_atoms()
        prop = d.screen().root.get_full_property(
            atoms["_NET_ACTIVE_WINDOW"], _X.AnyPropertyType
        )
        if prop is None or prop.format != 32 or not prop.value:
            return None
        info = self._info_cache.get(str(int(prop.value[0])))
        if info is None or info.type in _NOT_USER_WINDOWS:
            return None
        return info

    @_drains_after
    async def list_outputs(self) -> list[OutputInfo]:
        self._require_connected()
        return self._snapshot_outputs()

    @_drains_after
    async def current_desktop(self) -> DesktopIndex:
        d = self._require_connected()
        atoms = self._require_atoms()
        root = d.screen().root
        prop = root.get_full_property(atoms["_NET_CURRENT_DESKTOP"], _X.AnyPropertyType)
        if prop is None or prop.format != 32 or not prop.value:
            return 0
        return desktop_from_wire(int(prop.value[0]))

    @_drains_after
    async def desktop_count(self) -> int:
        d = self._require_connected()
        atoms = self._require_atoms()
        root = d.screen().root
        prop = root.get_full_property(atoms["_NET_NUMBER_OF_DESKTOPS"], _X.AnyPropertyType)
        if prop is None or prop.format != 32 or not prop.value:
            return 1
        return int(prop.value[0])

    # ── Commands ───────────────────────────────────────────────────────────
    @_drains_after
    async def set_geometry(
        self,
        wid: WindowId,
        geom: Geometry,
        monitor: OutputName | None = None,
        desktop: DesktopIndex | None = None,
    ) -> None:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._require_window(wid)

        # ``geom`` is already root-absolute (docs/03 §Coordinate system) and
        # ``monitor`` never offsets it: X11 has no "move to output N"
        # primitive, so the core computes the position on the target output
        # and the monitor is only validated here.
        if monitor is not None and monitor not in self._outputs_cache:
            raise UnknownOutput(f"no output named {monitor!r}")

        # ``geom`` is the outer frame. _NET_MOVERESIZE_WINDOW with
        # NorthWestGravity takes the frame's corner but the client's size.
        try:
            extents = read_frame_extents(win, atoms["_NET_FRAME_EXTENTS"])
        except (_xerror.BadWindow, _xerror.BadMatch) as exc:
            raise UnknownWindow(f"window {wid!r} no longer exists") from exc
        client = client_area_from_frame(geom.x, geom.y, geom.w, geom.h, extents)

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

        if self._wm_name == "i3" and not is_i3_floating(atoms, win):
            # i3 ignores _NET_MOVERESIZE_WINDOW on a tiled window: its
            # container decides. The desktop move above still applies.
            log.debug("i3: %s is tiled, geometry not sent", wid)
            d.flush()
            return

        # Routed through the WM, which owns the frame. i3 puts the client's
        # corner at (x, y) whatever the gravity, so it gets the client's.
        x, y = (client.x, client.y) if self._wm_name == "i3" else (geom.x, geom.y)
        msg = build_moveresize_message(
            win, atoms, x, y, max(1, client.w), max(1, client.h)
        )
        root.send_event(
            msg,
            event_mask=_X.SubstructureRedirectMask | _X.SubstructureNotifyMask,
        )

        d.flush()

    @_drains_after
    async def set_state(self, wid: WindowId, state: WindowState) -> None:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._require_window(wid)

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
            if is_iconified(atoms, win):
                root.send_event(
                    build_active_window_message(win, atoms), event_mask=ev_mask
                )
        else:
            raise BackendUnsupported(f"unknown WindowState: {state!r}")
        d.flush()

    @_drains_after
    async def close_window(self, wid: WindowId) -> None:
        d = self._require_connected()
        atoms = self._require_atoms()
        win = self._require_window(wid)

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
    @_drains_after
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

    @_drains_after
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
            # The X server went away mid-drain. Release the display, notifier
            # and timer here: stop() returns early once disconnected, so
            # nothing else would.
            log.warning("x11 connection lost while draining events: %s", exc)
            self._teardown()
            self.backend_disconnected.emit(f"x11 disconnected: {exc!s}")

    def _dispatch(self, event: Any) -> None:
        """Route an X event to the matching handler."""
        etype = event.type
        # RandR extension events (codes assigned at init time).
        if etype in (
            self._rr_screen_change,
            self._rr_crtc_change,
            self._rr_output_change,
        ):
            self._schedule_output_refresh()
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
            # Only for windows Perch tracks: a reparenting WM's frames are
            # root children too, and their unmaps say nothing new.
            if str(event.window.id) in self._info_cache:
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

    def _schedule_output_refresh(self) -> None:
        if self._randr_debounce is not None:
            self._randr_debounce.start()

    def _refresh_outputs_if_pending(self) -> None:
        """Run a debounced output refresh now, before a window event.

        A window event resolves its monitor against the output cache, and
        docs/03 has output events come before window events that name a new
        output; waiting out the debounce would break both.
        """
        timer = self._randr_debounce
        if timer is not None and timer.isActive():
            timer.stop()
            self._on_randr_debounce_fired()

    def _on_randr_debounce_fired(self) -> None:
        """Refresh outputs and emit add/remove/change signals for the diff."""
        if not self._connected:
            return
        try:
            outs = self._snapshot_outputs()
        except _xerror.XError as exc:
            # RandR request failed mid-run; leave the cache alone.
            log.warning("output refresh failed, keeping the last snapshot: %s", exc)
            return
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
        self._schedule_drain()

    def _on_property_notify(self, event: Any) -> None:
        """Handle PropertyNotify: root-level client-list / work-area changes,
        or a change to a property a window's info is read from."""
        d = self._d
        atoms = self._atoms
        if d is None or atoms is None:
            return
        root = d.screen().root
        if event.window.id == root.id:
            self._on_root_property_change(event.atom)
            return
        wid_str = str(event.window.id)
        win = self._windows.get(wid_str)
        if win is None or event.atom not in self._watched_atoms():
            return
        if wid_str in self._awaiting_class:
            self._check_class(wid_str, give_up=False)
            return
        self._refresh_outputs_if_pending()
        outputs = list(self._outputs_cache.values())
        info = read_window_info(d, atoms, win, outputs)
        if info is None:
            # Window died; clean up and emit closed.
            self._drop_window(wid_str)
            return
        cached = self._info_cache.get(wid_str)
        if cached is not None and self._steam_unclaimed_now(wid_str, win):
            info = replace(
                info,
                geometry=cached.geometry,
                monitor=cached.monitor,
                desktop=cached.desktop,
            )
        self._update_window(info)

    def _on_root_property_change(self, atom: int) -> None:
        atoms = self._atoms
        if atoms is None:
            return
        if atom == atoms["_NET_CLIENT_LIST"]:
            # Reconcile is synchronous and fast (one property read + a small
            # diff). Running it inline keeps the event-dispatch ordering
            # deterministic: window_closed fires before any window_opened
            # from the same _NET_CLIENT_LIST update.
            self._reconcile_client_list()
        elif atom in (atoms["_NET_WORKAREA"], atoms["_NET_CURRENT_DESKTOP"]):
            # Each output's work area is cut from the current desktop's
            # _NET_WORKAREA (_read_workarea), so either change can move it.
            self._schedule_output_refresh()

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
        if prop is None or prop.format != 32:
            # The property is gone, as while a WM restarts. That says nothing
            # about which windows exist, so keep the list until it returns
            # rather than reporting every window closed.
            log.warning("_NET_CLIENT_LIST is missing, keeping the window list")
            return
        self._refresh_outputs_if_pending()
        now_ids = [int(v) for v in prop.value]
        now_str = {str(i) for i in now_ids}
        outputs = list(self._outputs_cache.values())

        # Gone first so the event ordering matches the docs (closed is terminal).
        for wid in list(self._info_cache):
            if wid not in now_str:
                self._drop_window(wid)
        for wid in list(self._awaiting_class):
            if wid not in now_str:
                self._forget_unopened(wid)

        # New arrivals.
        for wid_int in now_ids:
            wid_str = str(wid_int)
            if wid_str in self._info_cache or wid_str in self._awaiting_class:
                continue
            win = d.create_resource_object("window", wid_int)
            # Subscribe before reading, so a change landing between the two
            # still arrives as an event.
            self._subscribe(win)
            info = read_window_info(d, atoms, win, outputs)
            if info is None:
                continue
            self._windows[wid_str] = win
            if not (info.app_id or info.wm_class):
                self._await_class(wid_str)
                continue
            self._open(info)
        d.flush()

    def _open(self, info: WindowInfo) -> None:
        """Cache a newly listed window and report it opened."""
        self._info_cache[info.id] = info
        win = self._windows.get(info.id)
        atoms = self._atoms
        if (
            "steam" in (info.app_id, info.wm_class.lower())
            and win is not None
            and atoms is not None
            and not has_wm_state(atoms, win)
        ):
            self._steam_unclaimed[info.id] = time.monotonic() + _STEAM_CLAIM_TIMEOUT_S
        self.window_opened.emit(info)

    def _steam_unclaimed_now(self, wid: WindowId, win: Window) -> bool:
        """True while a Steam window's geometry is not to be reported.

        Steam configures its window before the WM has claimed it, and those
        positions are not where the user put it. The wait ends when the WM
        sets _NET_WM_STATE, or after _STEAM_CLAIM_TIMEOUT_S for a WM that
        never does.
        """
        deadline = self._steam_unclaimed.get(wid)
        if deadline is None:
            return False
        atoms = self._atoms
        if time.monotonic() >= deadline or (
            atoms is not None and has_wm_state(atoms, win)
        ):
            del self._steam_unclaimed[wid]
            return False
        return True

    def _await_class(self, wid: WindowId) -> None:
        """Hold back a window with no WM_CLASS until it has one."""
        self._awaiting_class[wid] = _CLASS_RETRIES
        if self._class_timer is None:
            timer = QTimer()
            timer.setInterval(_CLASS_RETRY_INTERVAL_MS)
            timer.timeout.connect(self._on_class_retry)
            self._class_timer = timer
        if not self._class_timer.isActive():
            self._class_timer.start()

    def _on_class_retry(self) -> None:
        for wid in list(self._awaiting_class):
            self._awaiting_class[wid] -= 1
            self._check_class(wid, give_up=self._awaiting_class[wid] <= 0)
        if not self._awaiting_class and self._class_timer is not None:
            self._class_timer.stop()
        self._schedule_drain()

    def _check_class(self, wid: WindowId, *, give_up: bool) -> None:
        """Re-read a held-back window; open it once it has a WM_CLASS, or
        with none when ``give_up``."""
        d = self._d
        atoms = self._atoms
        win = self._windows.get(wid)
        if d is None or atoms is None or win is None:
            self._forget_unopened(wid)
            return
        self._refresh_outputs_if_pending()
        info = read_window_info(d, atoms, win, list(self._outputs_cache.values()))
        if info is None:
            self._forget_unopened(wid)
            return
        if info.app_id or info.wm_class or give_up:
            del self._awaiting_class[wid]
            self._open(info)

    def _forget_unopened(self, wid: WindowId) -> None:
        """Drop a held-back window; it was never reported, so nor is its close."""
        self._awaiting_class.pop(wid, None)
        self._windows.pop(wid, None)

    def _on_configure_notify(self, event: Any) -> None:
        """Geometry change reported by the server: re-read the geometry only."""
        wid_str = str(event.window.id)
        win = self._windows.get(wid_str)
        cached = self._info_cache.get(wid_str)
        d = self._d
        atoms = self._atoms
        if win is None or cached is None or d is None or atoms is None:
            return
        if self._steam_unclaimed_now(wid_str, win):
            return
        self._refresh_outputs_if_pending()
        geom = read_frame_geometry(d, atoms, win)
        if geom is None:
            self._drop_window(wid_str)
            return
        outputs = list(self._outputs_cache.values())
        self._update_window(
            replace(cached, geometry=geom, monitor=monitor_for(geom, outputs))
        )

    def _update_window(self, info: WindowInfo) -> None:
        """Store ``info`` and report what changed since the cached copy.

        Geometry, monitor and desktop go out as geometry_changed, the only
        event Perch records a placement from (docs/03); every other field as
        window_changed, first, so a new state (maximised, say) is known
        before the geometry it brought.
        """
        cached = self._info_cache.get(info.id)
        self._info_cache[info.id] = info
        placed = (
            cached is None
            or cached.geometry != info.geometry
            or cached.monitor != info.monitor
            or cached.desktop != info.desktop
        )
        if cached is None or replace(
            info,
            geometry=cached.geometry,
            monitor=cached.monitor,
            desktop=cached.desktop,
        ) != cached:
            self.window_changed.emit(info)
        if placed:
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
        elif wid_str in self._awaiting_class:
            self._forget_unopened(wid_str)

    def _drop_window(self, wid: WindowId) -> None:
        self._windows.pop(wid, None)
        self._info_cache.pop(wid, None)
        self._steam_unclaimed.pop(wid, None)
        self.window_closed.emit(wid)

    # ── Internals ──────────────────────────────────────────────────────────
    def _schedule_drain(self) -> None:
        """Queue a drain when python-xlib holds events the socket no longer shows."""
        d = self._d
        if d is None or self._drain_scheduled:
            return
        try:
            # Non-blocking: reads whatever the socket has, then counts.
            pending = d.pending_events()
        except (_xerror.ConnectionClosedError, OSError):
            # The notifier's drain sees the same loss and reports it.
            return
        if pending:
            self._drain_scheduled = True
            QTimer.singleShot(0, self._drain_now)

    def _drain_now(self) -> None:
        self._drain_scheduled = False
        self._on_socket_readable(-1)

    def _watched_atoms(self) -> frozenset[int]:
        if self._watched is None:
            atoms = self._require_atoms()
            self._watched = frozenset(
                [atoms[name] for name in _WATCHED_ATOM_NAMES]
                + [
                    _Xatom.WM_NAME,
                    _Xatom.WM_CLASS,
                    _Xatom.WM_TRANSIENT_FOR,
                    _Xatom.WM_NORMAL_HINTS,
                ]
            )
        return self._watched

    def _subscribe(self, win: Window) -> None:
        """Ask for a window's property and structure events.

        A no-reply request: a window already gone fails later, through the
        error handler, so the CatchError swallows it.
        """
        catch = _xerror.CatchError(_xerror.BadWindow, _xerror.BadMatch)
        win.change_attributes(
            event_mask=_X.PropertyChangeMask | _X.StructureNotifyMask,
            onerror=catch,
        )

    def _snapshot_outputs(self) -> list[OutputInfo]:
        """Read the outputs now, each with its work area applied."""
        d = self._require_connected()
        outs = _outputs.list_outputs(d)
        workarea = self._read_workarea()
        if workarea is not None:
            outs = _outputs.apply_workarea(outs, workarea)
        return outs

    def _require_window(self, wid: WindowId) -> Window:
        win = self._windows.get(wid)
        if win is None:
            raise UnknownWindow(f"no window with id {wid!r}")
        return win

    def _require_connected(self) -> Display:
        if not self._connected or self._d is None:
            raise BackendDisconnected("X11Backend.start() has not been called")
        return self._d

    def _require_atoms(self) -> AtomTable:
        if self._atoms is None:
            raise BackendDisconnected("X11Backend.start() has not been called")
        return self._atoms

    def _read_wm_name(self) -> str:
        """The running WM's name: ``_NET_WM_NAME`` of the
        ``_NET_SUPPORTING_WM_CHECK`` window, or "" when it has none."""
        d = self._d
        atoms = self._atoms
        if d is None or atoms is None:
            return ""
        root = d.screen().root
        try:
            prop = root.get_full_property(
                atoms["_NET_SUPPORTING_WM_CHECK"], _X.AnyPropertyType
            )
            if prop is None or prop.format != 32 or not prop.value:
                return ""
            check = d.create_resource_object("window", int(prop.value[0]))
            name = check.get_full_property(atoms["_NET_WM_NAME"], atoms["UTF8_STRING"])
        except (_xerror.BadWindow, _xerror.BadMatch):
            return ""
        if name is None:
            return ""
        return decode_text_property(name.value, utf8=True)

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
