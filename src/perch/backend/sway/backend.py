"""``SwayBackend`` — :class:`WindowBackend` over the i3-IPC socket at ``$SWAYSOCK``.

Authoritative design: ``docs/06-backend-stubs.md`` §Sway.

Key design points:

* The i3 IPC protocol is stable; Sway has not broken it in any 1.x release.
  We use the async :class:`i3ipc.aio.Connection` client — version pin lives
  in ``pyproject.toml`` under the ``sway`` extra.
* Sway is tiling-first. ``can_set_position = False`` reflects the fact that
  position writes only work on floating windows; the core's rules engine
  admits this in ``docs/07-rules-engine.md``. Users who want Perch to move
  specific windows on Sway set them ``floating enable`` in their Sway config.
* ``WindowState.MAXIMIZED`` has no direct Sway equivalent. We raise
  :class:`BackendUnsupported` and let the reducer substitute work-area
  geometry (see ``docs/07-rules-engine.md`` §Apply order).
* Sway owns hotkeys in its config; there is no runtime grab API. Users bind
  keys to ``swaymsg exec perch-cli ...`` invocations in their Sway config.
"""

from __future__ import annotations

import contextlib
import logging
import os
from typing import TYPE_CHECKING, Any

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
    WindowType,
    with_a_primary,
)

if TYPE_CHECKING:
    from i3ipc.aio import Connection as _AioConnection
    from i3ipc.con import Con as _Con

log = logging.getLogger("perch.backend.sway")


_CAPABILITIES = Capabilities(
    can_set_position=False,  # floating-only; tiled windows snap to their container
    can_set_size=True,
    can_set_monitor=True,
    can_set_desktop=True,
    can_set_state=True,
    can_enumerate_windows=True,
    # False until the i3-IPC window/output subscriptions exist: start() does
    # not subscribe, so nothing would ever be emitted (PERC-0044).
    can_observe_geometry=False,
    can_observe_outputs=False,
    can_register_hotkeys=False,  # Sway owns hotkeys via its config
    can_preplace_windows=False,
    notes=(
        "Sway/wlroots stub. Does not yet observe window or output changes, "
        "so windows are not restored when they open. "
        "Geometry applies only to floating windows; "
        "tiled windows snap to their container. MAXIMIZED state is "
        "unsupported (core substitutes work-area geometry). Hotkeys go "
        "through the user's Sway config, not Perch."
    ),
)


def _env_sockpath() -> str | None:
    """Return ``$SWAYSOCK`` if set and non-empty, else ``None``."""
    path = os.environ.get("SWAYSOCK")
    return path if path else None


class SwayBackend(WindowBackend):
    """Sway / wlroots backend over i3-IPC.

    Cheap to construct. ``start()`` opens the i3 connection, reads the tree
    and emits ``backend_connected``; it does not yet subscribe to any event
    stream, which is why the observation capabilities are False.
    ``stop()`` tears the connection down.
    """

    def __init__(self) -> None:
        super().__init__()
        self._conn: _AioConnection | None = None
        self._connected: bool = False
        self._windows: dict[WindowId, WindowInfo] = {}
        self._outputs: dict[OutputName, OutputInfo] = {}
        self._workspaces: list[dict[str, Any]] = []
        self._floating: set[WindowId] = set()

    @classmethod
    def is_available(cls) -> bool:
        return _env_sockpath() is not None

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def start(self) -> None:
        sock = _env_sockpath()
        if sock is None:
            raise BackendUnavailable("SWAYSOCK is not set; no Sway session detected")
        try:
            from i3ipc.aio import Connection
        except ImportError as exc:
            raise BackendUnavailable(
                "i3ipc is not installed; `pip install 'perch[sway]'` to enable SwayBackend"
            ) from exc

        try:
            self._conn = await Connection(socket_path=sock, auto_reconnect=False).connect()
        except OSError as exc:
            raise BackendUnavailable(f"cannot connect to Sway IPC at {sock!r}: {exc}") from exc

        await self._prime_tree()
        self._connected = True
        self.backend_connected.emit()

    async def stop(self) -> None:
        was_connected = self._connected
        self._connected = False
        if self._conn is not None:
            _close(self._conn)
            self._conn = None
        self._windows.clear()
        self._outputs.clear()
        self._workspaces.clear()
        if was_connected:
            self.backend_disconnected.emit("stopped")

    @property
    def capabilities(self) -> Capabilities:
        return _CAPABILITIES

    # ── Queries ────────────────────────────────────────────────────────────

    async def list_windows(self) -> list[WindowInfo]:
        self._require_connected()
        await self._prime_tree()
        return list(self._windows.values())

    async def get_window(self, wid: WindowId) -> WindowInfo:
        self._require_connected()
        if wid not in self._windows:
            await self._prime_tree()
        try:
            return self._windows[wid]
        except KeyError:
            raise UnknownWindow(f"no Sway window with id {wid!r}") from None

    async def get_active_window(self) -> WindowInfo | None:
        """The focused window in Sway's tree, or None.

        An empty workspace holds focus itself, which is no window.
        """
        tree = await self._ipc("get_tree")
        con = tree.find_focused()
        if con is None or not _is_managed(con):
            return None
        return _decode_window(con)

    async def list_outputs(self) -> list[OutputInfo]:
        raw = await self._ipc("get_outputs")
        outs: list[OutputInfo] = []
        for o in raw:
            if not getattr(o, "active", False):
                continue
            rect = getattr(o, "rect", None)
            if rect is None:
                continue
            geom = Geometry(x=rect.x, y=rect.y, w=rect.width, h=rect.height)
            outs.append(
                OutputInfo(
                    name=o.name,
                    geometry=geom,
                    # Sway IPC does not expose work-area separately; panels
                    # live outside the managed area. Downstream code treats
                    # geometry as the best-effort work area.
                    work_area=geom,
                    scale=float(getattr(o, "scale", 1.0) or 1.0),
                    # Sway reports refresh in mHz already. current_mode is an
                    # i3ipc OutputMode object (no .get), or None.
                    refresh_mhz=_refresh_mhz(getattr(o, "current_mode", None)),
                    is_primary=bool(getattr(o, "primary", False)),
                    is_connected=True,
                )
            )
        outs = with_a_primary(outs)  # Sway marks none
        self._outputs = {o.name: o for o in outs}
        return outs

    # Desktop N is workspace number N+1, as windows report it: the count is
    # the highest number, the current desktop the focused one's number - 1.
    # A named-only workspace (num -1) is desktop 0, as for a window on it.

    async def current_desktop(self) -> DesktopIndex:
        workspaces = await self._ipc("get_workspaces")
        for ws in workspaces:
            if getattr(ws, "focused", False):
                num = getattr(ws, "num", -1)
                return num - 1 if isinstance(num, int) and num > 0 else 0
        return 0

    async def desktop_count(self) -> int:
        workspaces = await self._ipc("get_workspaces")
        nums = [getattr(ws, "num", -1) for ws in workspaces]
        return max([1, *(n for n in nums if isinstance(n, int) and n > 0)])

    # ── Commands ───────────────────────────────────────────────────────────

    async def set_geometry(
        self,
        wid: WindowId,
        geom: Geometry,
        monitor: OutputName | None = None,
        desktop: DesktopIndex | None = None,
    ) -> None:
        self._require_connected()
        # Read the tree fresh: whether the window floats decides the commands,
        # and the user can float or tile it at any time.
        await self._prime_tree()
        if wid not in self._windows:
            raise UnknownWindow(f"no Sway window with id {wid!r}")

        if monitor is not None:
            if monitor not in self._outputs:
                await self.list_outputs()
            if monitor not in self._outputs:
                raise UnknownOutput(f"no Sway output named {monitor!r}")

        # Criteria: `[con_id=N]` is Sway's selector for a specific managed
        # window. WindowId is the con.id rendered as a decimal string.
        sel = f"[con_id={wid}]"
        cmds: list[str] = []

        if desktop is not None:
            cmds.append(f"{sel} move container to workspace number {desktop + 1}")
        if monitor is not None:
            cmds.append(f"{sel} move container to output {monitor}")

        # Position and size apply only to floating windows; Sway refuses
        # `move position` on a tiled one, which failed the whole request
        # after the workspace move had already gone through. A tiled window
        # keeps the place its container gives it (docs/06 §Sway); it is not
        # floated for the user.
        if wid in self._floating:
            cmds.append(f"{sel} resize set {geom.w}px {geom.h}px")
            cmds.append(f"{sel} move position {geom.x}px {geom.y}px")

        if cmds:
            await self._run_commands(cmds)
        # The next lookup reads the tree again.
        self._windows.pop(wid, None)

    async def set_state(self, wid: WindowId, state: WindowState) -> None:
        self._require_connected()
        if wid not in self._windows:
            await self._prime_tree()
        if wid not in self._windows:
            raise UnknownWindow(f"no Sway window with id {wid!r}")

        sel = f"[con_id={wid}]"

        if state is WindowState.MAXIMIZED:
            # Sway has no "maximize" in its model — tiled windows already
            # fill their container; floating windows don't have a maximize
            # toggle. The reducer substitutes work-area geometry.
            raise BackendUnsupported(
                "Sway has no MAXIMIZED equivalent; core substitutes work-area geometry"
            )
        if state is WindowState.FULLSCREEN:
            await self._run_commands([f"{sel} fullscreen enable"])
            return
        if state is WindowState.MINIMIZED:
            await self._run_commands([f"{sel} move scratchpad"])
            return
        if state is WindowState.NORMAL:
            await self._run_commands([f"{sel} fullscreen disable"])
            return
        raise BackendUnsupported(f"unknown window state: {state!r}")  # pragma: no cover

    async def close_window(self, wid: WindowId) -> None:
        self._require_connected()
        if wid not in self._windows:
            await self._prime_tree()
        if wid not in self._windows:
            raise UnknownWindow(f"no Sway window with id {wid!r}")
        await self._run_commands([f"[con_id={wid}] kill"])

    async def register_hotkey(self, accel: str, callback_id: str) -> None:
        raise BackendUnsupported(
            "Sway owns hotkeys via its config; bind keys to 'swaymsg exec perch ...' "
            "in your Sway config instead."
        )

    async def unregister_hotkey(self, callback_id: str) -> None:
        # No-op to match the "not supported" story from register_hotkey —
        # the core is allowed to call unregister during shutdown regardless.
        return

    # ── Internal helpers ───────────────────────────────────────────────────

    async def _ipc(self, method: str, *args: Any) -> Any:
        """Call the i3-IPC connection; losing Sway is a disconnect.

        Nothing listens on the socket between calls, so a Sway that exits
        is only seen at the next call.
        """
        self._require_connected()
        assert self._conn is not None
        try:
            return await getattr(self._conn, method)(*args)
        except (OSError, EOFError) as exc:
            self._connected = False
            _close(self._conn)
            self._conn = None
            self.backend_disconnected.emit(f"Sway IPC connection lost: {exc}")
            raise BackendDisconnected(f"Sway IPC connection lost: {exc}") from exc

    async def _run_commands(self, cmds: list[str]) -> None:
        """Run one or more i3-IPC commands; raise :class:`BackendError` on failure."""
        # ";" starts a new command with its own criteria; after a "," the
        # criteria no longer parse, and Sway rejected every multi-command call.
        joined = "; ".join(cmds)
        replies = await self._ipc("command", joined)
        for reply in replies:
            if not getattr(reply, "success", True):
                err = getattr(reply, "error", None) or "unspecified failure"
                raise BackendError(f"sway command failed ({err!r}): {joined}")

    async def _prime_tree(self) -> None:
        """Pull the full tree and rebuild ``_windows``."""
        if not self._connected:  # start()'s own first read
            assert self._conn is not None
            tree = await self._conn.get_tree()
        else:
            tree = await self._ipc("get_tree")
        # Every view, tiled or floating. i3ipc's leaves() keeps only
        # type "con", and Sway's floating views are "floating_con".
        managed = [con for con in tree.descendants() if _is_managed(con)]
        self._windows = {str(con.id): _decode_window(con) for con in managed}
        self._floating = {str(con.id) for con in managed if con.type == "floating_con"}

    def _require_connected(self) -> None:
        if not self._connected or self._conn is None:
            raise BackendDisconnected("SwayBackend is not connected; call start() first")


# ── i3ipc-con helpers (isolated so they can be unit-tested on stubs) ──────


def _refresh_mhz(mode: Any) -> int:
    refresh = getattr(mode, "refresh", None)
    return refresh if isinstance(refresh, int) and refresh > 0 else 0


def _close(conn: Any) -> None:
    """Close an i3ipc.aio connection's two sockets.

    i3ipc 2.2.1 has no close(): main_quit() only ends main(), which Perch
    never runs, so the sockets and the loop's reader on the event socket
    stayed open after stop().
    """
    loop = getattr(conn, "_loop", None)
    fd = getattr(conn, "_sub_fd", None)
    if loop is not None and isinstance(fd, int):
        with contextlib.suppress(Exception):
            loop.remove_reader(fd)
    for name in ("_cmd_socket", "_sub_socket"):
        sock = getattr(conn, name, None)
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()


def _is_managed(con: _Con) -> bool:
    """Leaf filter: include normal toplevel windows, exclude scratchpad placeholders."""
    # ``type == "con"`` and a pid → it's a managed client window. Sway also
    # uses "floating_con" for floating windows; both count.
    con_type = getattr(con, "type", "")
    if con_type not in ("con", "floating_con"):
        return False
    pid = getattr(con, "pid", None)
    return pid is not None


def _decode_window(con: _Con) -> WindowInfo:
    """Build a :class:`WindowInfo` from an ``i3ipc.Con``."""
    # Outer geometry, title bar included: ``rect`` leaves out the title bar
    # (``deco_rect``, above it), while ``move position`` places the outer
    # edge, so reading ``rect`` alone moved a window down by its title bar
    # on every restore.
    rect = con.rect
    deco = getattr(con, "deco_rect", None)
    title = deco.height if deco is not None and deco.height > 0 else 0
    geom = Geometry(x=rect.x, y=rect.y - title, w=rect.width, h=rect.height + title)

    # Sway reports Wayland clients with ``app_id``; XWayland clients with
    # ``window_class``. Prefer app_id; fall back to class.
    app_id = (getattr(con, "app_id", None) or "").lower()
    wm_class = getattr(con, "window_class", "") or ""
    if not app_id and wm_class:
        app_id = wm_class.lower()

    # Walk up the ancestry once: workspace and output both appear on the
    # way to the root, at known types. Sway workspaces can be named-only
    # (``num == -1``); those are reported as desktop 0.
    monitor = ""
    desktop: DesktopIndex = 0
    node: _Con | None = getattr(con, "parent", None)
    while node is not None:
        node_type = getattr(node, "type", "")
        if node_type == "workspace":
            num = getattr(node, "num", -1)
            if isinstance(num, int) and num > 0:
                desktop = num - 1
        elif node_type == "output":
            monitor = getattr(node, "name", "") or ""
        node = getattr(node, "parent", None)

    state = WindowState.NORMAL
    if getattr(con, "fullscreen_mode", 0):
        state = WindowState.FULLSCREEN
    # ``scratchpad_state`` on the i3ipc object tells us if the window is
    # in the hidden scratchpad — the closest Sway equivalent to minimised.
    if getattr(con, "scratchpad_state", "none") not in ("none", None):
        state = WindowState.MINIMIZED

    return WindowInfo(
        id=str(con.id),
        app_id=app_id,
        wm_class=wm_class,
        title=getattr(con, "name", "") or "",
        pid=getattr(con, "pid", None),
        type=WindowType.NORMAL,
        state=state,
        geometry=geom,
        monitor=monitor,
        desktop=desktop,
    )


__all__ = ["SwayBackend"]
