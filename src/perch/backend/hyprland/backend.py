"""``HyprlandBackend`` — :class:`WindowBackend` over ``hyprctl -j`` + ``.socket2.sock``.

Authoritative design: ``docs/06-backend-stubs.md`` §Hyprland.

Key design points:

* **Queries** shell out to ``hyprctl -j <query>`` (JSON output). More robust
  than parsing the plain-text query socket; Hyprland's IPC text format has
  shifted in minor releases.
* **Events** come from the ``.socket2.sock`` asyncio stream, one
  ``EVENT_NAME>>DATA\n`` line at a time, wrapped in a defensive try/except
  + ``log.debug`` for unknown events. Phase 2 research found at least one
  field-order shift around Hyprland 0.40, so defensive parsing is
  mandatory, not optional.
* **Minimum version:** Hyprland ≥ 0.40. ``start()`` invokes
  ``hyprctl version -j`` and refuses to proceed below that floor, or when
  the version cannot be read — unknown wire-format events are worse than a
  clean "unsupported" message.
* **Commands** name the window they act on. Hyprland 0.57 replaced its
  dispatcher language with Lua (``hl.dsp.window.move({...})``); older
  versions take ``movewindowpixel exact X Y,address:0x…``. The version read
  at start picks the language. All of one call's commands go in one
  ``hyprctl --batch`` process.
* Like Sway: geometry applies cleanly only to floating windows; hotkeys
  live in the user's Hyprland config.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
from collections.abc import Coroutine
from dataclasses import replace
from pathlib import Path
from typing import Any

from perch import hostenv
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
)
from perch.logging_privacy import summarize_keys
from perch.tasks import spawn

log = logging.getLogger("perch.backend.hyprland")

#: Minimum Hyprland version we support. Below this, ``start()`` raises
#: :class:`BackendUnavailable`. Rationale: the ``.socket2.sock`` event
#: format shifted around 0.40; anything below gets rejected rather than
#: dispatched to unknown-shape events.
MIN_HYPRLAND_VERSION = (0, 40, 0)

#: From this version ``hyprctl dispatch`` takes Lua (``hl.dsp.*``) only.
LUA_DISPATCH_VERSION = (0, 57, 0)

#: Events that can change a client Perch reports. ``activewindow`` /
#: ``activewindowv2`` are focus only, which Perch does not track.
_WINDOW_EVENTS = frozenset({
    "openwindow", "closewindow", "movewindow", "movewindowv2", "windowtitle",
    "windowtitlev2", "fullscreen", "changefloatingmode",
})
_OUTPUT_EVENTS = frozenset({"monitoradded", "monitoraddedv2", "monitorremoved",
                            "monitorremovedv2", "configreloaded"})

HYPRLAND_SIGNATURE_ENV = "HYPRLAND_INSTANCE_SIGNATURE"
HYPRLAND_RUNTIME_DIR_ENV = "XDG_RUNTIME_DIR"


_CAPABILITIES = Capabilities(
    can_set_position=True,
    can_set_size=True,
    can_set_monitor=True,
    can_set_desktop=True,
    can_set_state=True,
    can_enumerate_windows=True,
    can_observe_geometry=True,
    can_observe_outputs=True,
    can_register_hotkeys=False,
    can_preplace_windows=False,
    notes=(
        "Hyprland ≥ 0.40 via `hyprctl -j` queries + `.socket2.sock` event "
        "stream. Event parsing is defensive — unknown events are logged "
        "and skipped. Like Sway, geometry applies cleanly only to floating "
        "windows. Hotkeys go through the user's Hyprland config."
    ),
)



#: Hyprland's instance signature is used as a path component under
#: ``$XDG_RUNTIME_DIR`` and, on older versions, under ``/tmp``. It comes
#: from the environment, so it is validated before it is joined: a value
#: containing ``/`` or ``..`` would walk out of the runtime directory and
#: point the socket probe at an attacker-chosen path.
_SIGNATURE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _signature() -> str | None:
    sig = os.environ.get(HYPRLAND_SIGNATURE_ENV)
    if not sig:
        return None
    if not _SIGNATURE_RE.match(sig) or sig in (".", ".."):
        log.warning(
            "%s is not a plausible instance signature; ignoring it",
            HYPRLAND_SIGNATURE_ENV,
        )
        return None
    return sig


def _socket_paths() -> tuple[Path, Path] | None:
    """Return ``(.socket.sock, .socket2.sock)`` if the env is plausible.

    Hyprland since 0.39.x puts its runtime sockets under
    ``$XDG_RUNTIME_DIR/hypr/$HIS/``. Older versions used ``/tmp/hypr/$HIS``;
    we check both so ``is_available`` stays honest across versions.
    """
    sig = _signature()
    if sig is None:
        return None
    runtime = os.environ.get(HYPRLAND_RUNTIME_DIR_ENV)
    candidates: list[Path] = []
    if runtime:
        candidates.append(Path(runtime) / "hypr" / sig)
    # Read-only probe of Hyprland's own legacy socket directory; Perch
    # creates nothing here, so the temp-file-race class does not apply.
    candidates.append(Path("/tmp") / "hypr" / sig)  # nosec B108
    for base in candidates:
        cmd = base / ".socket.sock"
        evt = base / ".socket2.sock"
        if cmd.exists() and evt.exists():
            return (cmd, evt)
    return None


def _parse_version(raw: str) -> tuple[int, int, int] | None:
    """Extract ``(major, minor, patch)`` from a Hyprland version string.

    ``hyprctl version -j`` returns a ``tag`` like ``"v0.40.0"`` or
    ``"v0.41.2-4-g1234abc"``; ``version`` is a human string. We parse the
    first ``vMAJOR.MINOR.PATCH`` we find. Returns ``None`` if nothing matches.
    """
    m = re.search(r"v?(\d+)\.(\d+)\.(\d+)", raw)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


class HyprlandBackend(WindowBackend):
    """Hyprland backend over ``hyprctl -j`` + ``.socket2.sock``.

    Cheap to construct. ``start()`` verifies the compositor version, primes
    the window/output caches, and spawns the event-loop task that reads
    ``.socket2.sock`` line by line.
    """

    def __init__(self) -> None:
        super().__init__()
        self._connected: bool = False
        # True only while start() primes the caches, so the query methods'
        # connection guard passes for start()'s own calls and nobody else's.
        self._priming: bool = False
        # _windows is the lookup cache any query refreshes; _announced is
        # what the event stream has reported, which only the event refresh
        # changes, so a query landing between two events cannot hide a
        # window_opened.
        self._windows: dict[WindowId, WindowInfo] = {}
        self._announced: dict[WindowId, WindowInfo] = {}
        self._outputs: dict[OutputName, OutputInfo] = {}
        self._monitor_names: dict[int, str] = {}
        self._monitor_workspace: dict[str, int] = {}
        self._current_workspace: DesktopIndex = 0
        self._desktop_count: int = 1
        self._lua: bool = False
        # One event refresh at a time; events arriving during one ask for
        # one more, however many arrive (PERC-0226).
        self._refresh_task: asyncio.Task[None] | None = None
        self._refresh_again: bool = False
        self._event_task: asyncio.Task[None] | None = None
        self._event_reader: asyncio.StreamReader | None = None
        self._event_writer: asyncio.StreamWriter | None = None
        # Background tasks spawned from the sync event dispatcher. Held in
        # a set so the asyncio runtime doesn't GC them mid-flight; the
        # done-callback discards them on completion.
        self._bg_tasks: set[asyncio.Task[None]] = set()

    @classmethod
    def is_available(cls) -> bool:
        if _signature() is None:
            return False
        return shutil.which("hyprctl") is not None

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def start(self) -> None:
        if shutil.which("hyprctl") is None:
            raise BackendUnavailable("hyprctl not found on PATH")
        paths = _socket_paths()
        if paths is None:
            raise BackendUnavailable(
                "Hyprland IPC sockets not found; "
                f"check {HYPRLAND_SIGNATURE_ENV} and {HYPRLAND_RUNTIME_DIR_ENV}"
            )
        _, evt_sock = paths  # cmd socket not used by the stub; queries go via hyprctl

        version = await self._probe_version()
        minv = ".".join(str(x) for x in MIN_HYPRLAND_VERSION)
        if version is None:
            raise BackendUnavailable(
                f"cannot read the Hyprland version; Perch needs {minv} or later"
            )
        if version < MIN_HYPRLAND_VERSION:
            v = ".".join(str(x) for x in version)
            raise BackendUnavailable(
                f"Hyprland {v} is below the minimum supported {minv}"
            )
        self._lua = version >= LUA_DISPATCH_VERSION

        # Prime caches. _priming lets the query methods' connection guard pass
        # while start() populates them, without opening the guard to callers.
        self._priming = True
        try:
            await self.list_outputs()
            self._announced = {w.id: w for w in await self.list_windows()}
            await self._refresh_workspaces()
        finally:
            self._priming = False

        # Open the event stream.
        try:
            self._event_reader, self._event_writer = await asyncio.open_unix_connection(
                path=str(evt_sock)
            )
        except OSError as exc:
            raise BackendUnavailable(
                f"cannot open Hyprland event socket {evt_sock}: {exc}"
            ) from exc
        self._event_task = asyncio.create_task(self._event_loop())

        self._connected = True
        self.backend_connected.emit()

    async def stop(self) -> None:
        # After the event socket closed, _connected is already False but the
        # writer and tasks are still open; they are released all the same.
        was_connected = self._connected
        self._connected = False
        for task in (self._refresh_task, *self._bg_tasks):
            if task is not None:
                task.cancel()
        for task in (self._refresh_task, *list(self._bg_tasks)):
            if task is not None:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self._refresh_task = None
        if self._event_task is not None:
            self._event_task.cancel()
            try:
                await self._event_task
            except asyncio.CancelledError:
                pass  # we issued the cancel; expected
            except Exception as exc:  # pragma: no cover — live-only path
                log.warning("hyprland event task shutdown raised: %s", exc)
            self._event_task = None
        if self._event_writer is not None:
            try:
                self._event_writer.close()
                await self._event_writer.wait_closed()
            except Exception as exc:  # pragma: no cover — tear-down
                log.debug("hyprland event writer close: %s", exc)
            self._event_writer = None
        self._event_reader = None
        self._windows.clear()
        self._announced.clear()
        self._outputs.clear()
        if was_connected:
            self.backend_disconnected.emit("stopped")

    @property
    def capabilities(self) -> Capabilities:
        return _CAPABILITIES

    # ── Queries ────────────────────────────────────────────────────────────

    async def list_windows(self) -> list[WindowInfo]:
        self._require_connected_or_priming()
        raw = await self._run_hyprctl_json("clients")
        if not isinstance(raw, list):
            return []
        infos: list[WindowInfo] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            try:
                info = _decode_client(entry, self._monitor_names)
            except (KeyError, TypeError, ValueError) as exc:
                log.debug(
                    "list_windows: skipping malformed client (%s): %s",
                    summarize_keys(entry),
                    exc,
                )
                continue
            infos.append(info)
        self._windows = {i.id: i for i in infos}
        return infos

    async def get_window(self, wid: WindowId) -> WindowInfo:
        self._require_connected_or_priming()
        if wid not in self._windows:
            await self.list_windows()
        try:
            return self._windows[wid]
        except KeyError:
            raise UnknownWindow(f"no Hyprland window with id {wid!r}") from None

    async def get_active_window(self) -> WindowInfo | None:
        """The focused client from ``hyprctl -j activewindow``, or None.

        Hyprland answers ``{}`` when nothing is focused.
        """
        self._require_connected()
        raw = await self._run_hyprctl_json("activewindow")
        if not isinstance(raw, dict) or "address" not in raw:
            return None
        try:
            return _decode_client(raw, self._monitor_names)
        except (KeyError, TypeError, ValueError) as exc:
            log.debug(
                "get_active_window: malformed window (%s): %s",
                summarize_keys(raw),
                exc,
            )
            return None

    async def list_outputs(self) -> list[OutputInfo]:
        self._require_connected_or_priming()
        raw = await self._run_hyprctl_json("monitors")
        if not isinstance(raw, list):
            return []
        entries = [e for e in raw if isinstance(e, dict)]
        # Hyprland has no primary output; the lowest id stands in, so the
        # answer does not move with focus.
        ids = [e["id"] for e in entries if isinstance(e.get("id"), int)]
        primary_id = min(ids) if ids else None
        outs: list[OutputInfo] = []
        names: dict[int, str] = {}
        workspaces: dict[str, int] = {}
        for entry in entries:
            try:
                out = _decode_monitor(entry, primary=entry.get("id") == primary_id)
                outs.append(out)
                if isinstance(entry.get("id"), int):
                    names[entry["id"]] = out.name
                active = entry.get("activeWorkspace")
                if isinstance(active, dict) and isinstance(active.get("id"), int):
                    workspaces[out.name] = active["id"]
            except (KeyError, TypeError, ValueError) as exc:
                log.debug(
                    "list_outputs: skipping malformed monitor (%s): %s",
                    summarize_keys(entry),
                    exc,
                )
                continue
        self._outputs = {o.name: o for o in outs}
        self._monitor_names = names
        self._monitor_workspace = workspaces
        return outs

    async def current_desktop(self) -> DesktopIndex:
        self._require_connected_or_priming()
        await self._refresh_workspaces()
        return self._current_workspace

    async def desktop_count(self) -> int:
        self._require_connected_or_priming()
        await self._refresh_workspaces()
        return max(1, self._desktop_count)

    async def _refresh_workspaces(self) -> None:
        raw = await self._run_hyprctl_json("workspaces")
        if isinstance(raw, list):
            # Hyprland's workspace ids are 1-based and sparse; desktop N is
            # workspace N+1 everywhere, so the count is the highest id, not
            # how many exist (workspaces 1 and 3 make three desktops).
            ids = [w.get("id") for w in raw if isinstance(w, dict)]
            self._desktop_count = max([1, *(i for i in ids if isinstance(i, int) and i > 0)])
        active = await self._run_hyprctl_json("activeworkspace")
        if isinstance(active, dict):
            wid = active.get("id")
            if isinstance(wid, int) and wid > 0:
                self._current_workspace = wid - 1

    # ── Commands ───────────────────────────────────────────────────────────

    async def set_geometry(
        self,
        wid: WindowId,
        geom: Geometry,
        monitor: OutputName | None = None,
        desktop: DesktopIndex | None = None,
    ) -> None:
        self._require_connected()
        if wid not in self._windows:
            await self.list_windows()
        if wid not in self._windows:
            raise UnknownWindow(f"no Hyprland window with id {wid!r}")

        if monitor is not None:
            if monitor not in self._outputs:
                await self.list_outputs()
            if monitor not in self._outputs:
                raise UnknownOutput(f"no Hyprland output named {monitor!r}")

        # A window reaches a monitor by joining the workspace shown there;
        # no dispatcher moves a named window to a monitor directly. An
        # explicit desktop wins.
        workspace: int | None = desktop + 1 if desktop is not None else None
        if workspace is None and monitor is not None:
            workspace = self._monitor_workspace.get(monitor)

        cmds: list[str] = []
        if workspace is not None:
            cmds.append(self._cmd_workspace(wid, workspace))
        # Resize first: Hyprland resizes a floating window about its centre,
        # which would undo a move made before it. Like Sway, these apply
        # cleanly only to floating windows; tiled ones snap back.
        cmds.append(self._cmd_resize(wid, geom.w, geom.h))
        cmds.append(self._cmd_move(wid, geom.x, geom.y))
        await self._run_hyprctl_batch(cmds)
        # The next lookup reads it fresh rather than refetching every client
        # here, once per window of a Reapply (PERC-0226).
        self._windows.pop(wid, None)

    async def set_state(self, wid: WindowId, state: WindowState) -> None:
        self._require_connected()
        if wid not in self._windows:
            await self.list_windows()
        if wid not in self._windows:
            raise UnknownWindow(f"no Hyprland window with id {wid!r}")

        if state is WindowState.MINIMIZED:
            # Hyprland has no "minimise"; the closest idiom is the special
            # (scratchpad) workspace. There is no way back to the previous
            # workspace from it: callers pair NORMAL with a set_geometry()
            # naming the target workspace.
            await self._run_hyprctl_batch([self._cmd_workspace(wid, "special")])
            return
        # Hyprland's fullscreen state: 0 none, 1 maximised (bars stay),
        # 2 fullscreen.
        level = {
            WindowState.NORMAL: 0,
            WindowState.MAXIMIZED: 1,
            WindowState.FULLSCREEN: 2,
        }[state]
        await self._run_hyprctl_batch(await self._cmds_fullscreen(wid, level))

    async def close_window(self, wid: WindowId) -> None:
        self._require_connected()
        if wid not in self._windows:
            await self.list_windows()
        if wid not in self._windows:
            raise UnknownWindow(f"no Hyprland window with id {wid!r}")
        await self._run_hyprctl_batch([self._cmd_close(wid)])

    async def register_hotkey(self, accel: str, callback_id: str) -> None:
        raise BackendUnsupported(
            "Hyprland owns hotkeys via its config; bind keys to 'exec perch ...' "
            "in your Hyprland config instead."
        )

    async def unregister_hotkey(self, callback_id: str) -> None:
        # Match register_hotkey's "unsupported" story but allow the core to
        # call us during shutdown without raising.
        return

    # ── Internal helpers ───────────────────────────────────────────────────

    async def _run_hyprctl_json(self, query: str) -> Any:
        """Run ``hyprctl -j <query>`` and return the decoded JSON."""
        proc = await asyncio.create_subprocess_exec(
            "hyprctl",
            "-j",
            query,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=hostenv.host_env(),
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            err = stderr.decode(errors="replace")
            raise BackendError(
                f"hyprctl {query!r} failed (rc={proc.returncode}): {err}"
            )
        try:
            return json.loads(stdout.decode())
        except json.JSONDecodeError as exc:
            # Not the reply itself: a clients reply carries window titles.
            raise BackendError(
                f"hyprctl {query!r} returned invalid JSON ({len(stdout)} bytes)"
            ) from exc

    # Each builder answers one command in the language this Hyprland takes.

    def _cmd_move(self, wid: WindowId, x: int, y: int) -> str:
        if self._lua:
            return f'hl.dsp.window.move({{ x = {x}, y = {y}, window = "address:{wid}" }})'
        return f"movewindowpixel exact {x} {y},address:{wid}"

    def _cmd_resize(self, wid: WindowId, w: int, h: int) -> str:
        if self._lua:
            return f'hl.dsp.window.resize({{ x = {w}, y = {h}, window = "address:{wid}" }})'
        return f"resizewindowpixel exact {w} {h},address:{wid}"

    def _cmd_workspace(self, wid: WindowId, workspace: int | str) -> str:
        if self._lua:
            target = workspace if isinstance(workspace, int) else f'"{workspace}"'
            return (
                f"hl.dsp.window.move({{ workspace = {target}, follow = false, "
                f'window = "address:{wid}" }})'
            )
        return f"movetoworkspacesilent {workspace},address:{wid}"

    def _cmd_close(self, wid: WindowId) -> str:
        if self._lua:
            return f'hl.dsp.window.close({{ window = "address:{wid}" }})'
        return f"closewindow address:{wid}"

    async def _cmds_fullscreen(self, wid: WindowId, level: int) -> list[str]:
        """Set the fullscreen state of ``wid``, leaving focus where it was.

        Before 0.57 ``fullscreenstate`` acts only on the focused window, so
        the window is focused for it and focus handed back afterwards.
        """
        if self._lua:
            return [
                f"hl.dsp.window.fullscreen_state({{ internal = {level}, client = {level}, "
                f'action = "set", window = "address:{wid}" }})'
            ]
        active = await self._run_hyprctl_json("activewindow")
        previous = active.get("address") if isinstance(active, dict) else None
        cmds = [f"focuswindow address:{wid}", f"fullscreenstate {level} {level} set"]
        if isinstance(previous, str) and previous and previous != wid:
            cmds.append(f"focuswindow address:{previous}")
        return cmds

    async def _run_hyprctl_batch(self, cmds: list[str]) -> None:
        """Run ``cmds`` as one ``hyprctl --batch``; raise unless each says ok.

        Hyprland answers "ok" per command, blank-line separated, and an
        error inline in its place; the exit status is 0 either way.
        """
        payload = " ; ".join(f"dispatch {c}" for c in cmds)
        proc = await asyncio.create_subprocess_exec(
            "hyprctl",
            "--batch",
            payload,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=hostenv.host_env(),
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise BackendError(
                f"hyprctl --batch {payload!r} failed (rc={proc.returncode}): "
                f"{stderr.decode(errors='replace')}"
            )
        replies = [r.strip() for r in stdout.decode(errors="replace").split("\n") if r.strip()]
        failed = [r for r in replies if r.lower() != "ok"]
        if failed or len(replies) != len(cmds):
            raise BackendError(f"hyprctl --batch {payload!r} returned {replies!r}")

    async def _probe_version(self) -> tuple[int, int, int] | None:
        """Return the Hyprland version tuple, or ``None`` if it can't be parsed."""
        raw = await self._run_hyprctl_json("version")
        if not isinstance(raw, dict):
            return None
        tag = str(raw.get("tag") or raw.get("version") or "")
        return _parse_version(tag)

    async def _event_loop(self) -> None:
        """Read ``.socket2.sock`` line by line until the connection drops.

        Each line is ``EVENT_NAME>>DATA\\n``. Unknown event names are
        logged at DEBUG and skipped — Phase 2 research established that the
        event list grows across minor releases and brittle parsing is a
        reliability hazard.
        """
        assert self._event_reader is not None
        reader = self._event_reader
        try:
            while self._connected:
                line = await reader.readline()
                if not line:
                    # Clean EOF: the compositor restarted or revoked the
                    # socket. Returning quietly left _connected true and the
                    # tray showing a healthy backend that would never deliver
                    # another event. KWin and X11 both announce this.
                    self._connected = False
                    self.backend_disconnected.emit(
                        "hyprland event socket closed"
                    )
                    break
                try:
                    self._dispatch_event_line(line.decode(errors="replace").rstrip("\n"))
                except Exception as exc:  # defensive: never crash the reader loop
                    # Redact the raw event line: Hyprland's ``socket2``
                    # includes the active window title verbatim, which
                    # would otherwise land in the log.
                    event_name = (
                        line.decode(errors="replace").split(">>", 1)[0].rstrip("\n")
                        if b">>" in line
                        else "<malformed>"
                    )
                    log.debug("event dispatch failed for %r: %s", event_name, exc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover — live-only path
            log.warning("hyprland event loop ended unexpectedly: %s", exc)

    def _dispatch_event_line(self, line: str) -> None:
        """Translate one ``EVENT>>DATA`` line into Qt signal emissions.

        We deliberately dispatch a **small** set of well-known events; new
        ones added by upstream Hyprland are logged and ignored. See
        ``docs/06-backend-stubs.md`` §Hyprland.
        """
        if ">>" not in line:
            return
        name, _, data = line.partition(">>")
        if name in _WINDOW_EVENTS:
            # Re-query rather than parsing every event's field layout. The
            # event format has shifted between Hyprland minor releases; a
            # single ``hyprctl -j clients`` round-trip is stable and cheap.
            self._request_window_refresh()
        elif name in _OUTPUT_EVENTS:
            self._spawn_bg(self._on_output_event(name, data))
        else:
            # Workspace events need nothing: desktop queries read fresh.
            # Log the event name only; ``data`` may contain the window
            # title (``windowtitle`` and ``activewindowv2`` emit it).
            del data
            log.debug("unhandled Hyprland event %r", name)

    def _spawn_bg(self, coro: Coroutine[Any, Any, None]) -> None:
        spawn(coro, self._bg_tasks, log=log, what="Hyprland event handler")

    def _request_window_refresh(self) -> None:
        """Refresh clients once now, and once more if events arrive meanwhile."""
        if self._refresh_task is not None and not self._refresh_task.done():
            self._refresh_again = True
            return
        self._refresh_task = spawn(
            self._refresh_windows(), self._bg_tasks, log=log, what="Hyprland window refresh"
        )

    async def _refresh_windows(self) -> None:
        self._refresh_again = True
        while self._refresh_again and self._connected:
            self._refresh_again = False
            await self._on_window_event()

    async def _on_window_event(self) -> None:
        prev = self._announced
        fresh = await self.list_windows()
        fresh_map = {w.id: w for w in fresh}
        self._announced = fresh_map
        for w in fresh:
            if w.id not in prev:
                self.window_opened.emit(w)
                self.geometry_changed.emit(w.id, w.geometry, w.monitor, w.desktop)
            elif prev[w.id] != w:
                # Placement (geometry, monitor, workspace) goes out as
                # geometry_changed, the only event Perch records it from
                # (docs/03); every other field as window_changed, first.
                old = prev[w.id]
                unplaced = replace(
                    w, geometry=old.geometry, monitor=old.monitor, desktop=old.desktop
                )
                if unplaced != old:
                    self.window_changed.emit(w)
                if unplaced != w:
                    self.geometry_changed.emit(w.id, w.geometry, w.monitor, w.desktop)
        for wid in prev.keys() - fresh_map.keys():
            self.window_closed.emit(wid)

    async def _on_output_event(self, _name: str, _data: str) -> None:
        prev = dict(self._outputs)
        fresh = await self.list_outputs()
        fresh_map = {o.name: o for o in fresh}
        for o in fresh:
            if o.name not in prev:
                self.output_added.emit(o)
            elif prev[o.name] != o:
                self.output_changed.emit(o)
        for name in prev.keys() - fresh_map.keys():
            self.output_removed.emit(name)

    def _require_connected(self) -> None:
        if not self._connected:
            raise BackendDisconnected(
                "HyprlandBackend is not connected; call start() first"
            )

    def _require_connected_or_priming(self) -> None:
        """Permit queries during ``start()``'s own prime-the-cache phase.

        The body was missing entirely, so the five query methods that call it
        checked nothing: a backend that was never started, or already stopped,
        still shelled out to ``hyprctl`` and repopulated the caches ``stop()``
        had just cleared. Sway and Mutter both enforce their equivalent.
        """
        if not (self._connected or self._priming):
            raise BackendDisconnected(
                "HyprlandBackend is not connected; call start() first"
            )


# ── JSON-decoding helpers (unit-testable on their own) ────────────────────


def _decode_client(entry: dict[str, Any], monitor_names: dict[int, str]) -> WindowInfo:
    """Build a :class:`WindowInfo` from one element of ``hyprctl -j clients``.

    Hyprland reports a client's monitor as the monitor's numeric id;
    ``monitor_names`` (id to name, from ``hyprctl -j monitors``) maps it.
    """
    wid = str(entry["address"])  # KeyError surfaces as a malformed-entry skip
    at = entry.get("at") or [0, 0]
    size = entry.get("size") or [0, 0]
    geom = Geometry(x=int(at[0]), y=int(at[1]), w=int(size[0]), h=int(size[1]))

    app_id = str(entry.get("initialClass") or entry.get("class") or "").lower()
    wm_class = str(entry.get("class") or "")
    raw_monitor = entry.get("monitor")
    if isinstance(raw_monitor, int) and not isinstance(raw_monitor, bool):
        monitor = monitor_names.get(raw_monitor, "")
    else:
        monitor = raw_monitor if isinstance(raw_monitor, str) else ""

    # Workspace: ``workspace.id`` is 1-based. A special workspace has a
    # negative id on older Hyprland and none at all on 0.57.
    ws = entry.get("workspace") or {}
    ws_id = ws.get("id") if isinstance(ws, dict) else None
    ws_name = str(ws.get("name", "")) if isinstance(ws, dict) else ""
    desktop: DesktopIndex = 0
    state = WindowState.NORMAL
    if ws_name.lower().startswith("special") or (isinstance(ws_id, int) and ws_id < 0):
        state = WindowState.MINIMIZED
    elif isinstance(ws_id, int) and ws_id > 0:
        desktop = ws_id - 1

    # 1 is maximised (bars stay), 2 fullscreen, 3 both.
    fullscreen = entry.get("fullscreen")
    if fullscreen == 1:
        state = WindowState.MAXIMIZED
    elif fullscreen in (2, 3, True):
        state = WindowState.FULLSCREEN

    pid: int | None = entry.get("pid") if isinstance(entry.get("pid"), int) else None
    if pid is not None and pid <= 0:
        pid = None

    return WindowInfo(
        id=wid,
        app_id=app_id,
        wm_class=wm_class,
        title=str(entry.get("title") or ""),
        pid=pid,
        type=WindowType.NORMAL,
        state=state,
        geometry=geom,
        monitor=monitor,
        desktop=desktop,
    )


def _decode_monitor(entry: dict[str, Any], *, primary: bool = False) -> OutputInfo:
    """Build an :class:`OutputInfo` from one element of ``hyprctl -j monitors``."""
    geom = Geometry(
        x=int(entry.get("x", 0)),
        y=int(entry.get("y", 0)),
        w=int(entry.get("width", 0)),
        h=int(entry.get("height", 0)),
    )
    # Hyprland exposes ``reserved`` as [left, top, right, bottom] pixel
    # struts; work_area is geometry minus those reserved margins.
    reserved = entry.get("reserved") or [0, 0, 0, 0]
    try:
        left, top, right, bottom = (int(v) for v in reserved[:4])
    except (TypeError, ValueError):
        left = top = right = bottom = 0
    work = Geometry(
        x=geom.x + left,
        y=geom.y + top,
        w=max(0, geom.w - left - right),
        h=max(0, geom.h - top - bottom),
    )
    # Hyprland reports refresh in Hz as a float; multiply by 1000 to match
    # WindowBackend's mHz convention.
    refresh_hz = float(entry.get("refreshRate") or 0.0)
    return OutputInfo(
        name=str(entry.get("name") or ""),
        geometry=geom,
        work_area=work,
        scale=float(entry.get("scale") or 1.0),
        refresh_mhz=int(refresh_hz * 1000),
        is_primary=primary,
        is_connected=True,
    )


__all__ = ["MIN_HYPRLAND_VERSION", "HyprlandBackend"]
