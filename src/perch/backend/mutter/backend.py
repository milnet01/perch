"""``MutterBackend`` — :class:`WindowBackend` over the bundled GNOME Shell extension.

Authoritative design: ``docs/06-backend-stubs.md`` §Mutter / GNOME Shell.

The extension (see ``extension/``) exports ``io.github.milnet01.Perch.Mutter1``
on the session bus. This class is the Python client for that interface. It
is deliberately a *thin* shim — all of the Meta.Window / global.display
work happens inside ``extension/extension.js``; the Python side just calls
methods and translates the JSON-shaped returns into our frozen dataclasses.

While the extension is not installed and switched on, ``start()`` raises
:class:`ExtensionMissing` with the :class:`~.install.ExtensionStatus`. GNOME
switches it off while the screen is locked; the backend follows its bus name
and connects again when it returns.

The extension answers only the owner of ``io.github.milnet01.Perch``, so
``start()`` claims that name on the connection it calls through.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Callable
from typing import Any

from sdbus.dbus_exceptions import (
    DbusNameHasNoOwnerError,
    DbusNoReplyError,
    DbusServiceUnknownError,
)

from perch.backend.accel import HotkeyParseError, parse_accel
from perch.backend.base import (
    BackendDisconnected,
    BackendError,
    BackendUnavailable,
    BackendUnsupported,
    ExtensionMissing,
    UnknownOutput,
    UnknownWindow,
    WindowBackend,
)
from perch.backend.event_feed import EventFeed
from perch.backend.session_bus import (
    ReleaseName,
    claim_session_name,
    name_owner,
    watch_name_owner,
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

from . import CLIENT_NAME, OBJECT_PATH, PROTOCOL_VERSION, SERVICE_NAME
from .install import ExtensionStatus, extension_status
from .proxy import MutterProxy as _MutterProxy
from .service import PerchMutterEvents1

log = logging.getLogger("perch.backend.mutter")

#: How long ``start()`` waits for an extension that is switched on and not
#: up yet.
START_WAIT_S = 15.0

#: How long to wait before asking again, when the extension is back but did
#: not answer.
RETRY_S = 5.0

#: Errors meaning the extension is gone: GNOME Shell restarted or the
#: extension was disabled.
_GONE = (DbusServiceUnknownError, DbusNameHasNoOwnerError, DbusNoReplyError)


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
        "GNOME ≥ 48 via bundled Shell extension. A window appears at its "
        "default place, then moves: pre-paint placement is not supported. "
        "Perch installs the extension on a click; GNOME loads it at the "
        "next login."
    ),
)


def _session_is_gnome() -> bool:
    """Cheap env-only probe — does this look like a GNOME Wayland session?"""
    current = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    session = os.environ.get("XDG_SESSION_TYPE", "")
    return "GNOME" in current and session in ("wayland", "")


class MutterBackend(WindowBackend):
    """GNOME Shell backend: the client side of the bundled extension."""

    def __init__(self) -> None:
        super().__init__()
        self._connected: bool = False
        self._proxy: Any = None
        self._release_name: ReleaseName | None = None
        self._service: PerchMutterEvents1 | None = None
        self._outputs: dict[OutputName, OutputInfo] = {}
        # What was last reported, and the signals each difference makes.
        self._feed = EventFeed(self, self.list_outputs, log)
        # Events that arrive while the window list is being read, or None
        # outside that: they are applied after it.
        self._pending: list[Callable[[], None]] | None = None
        # True from a successful start() to stop().
        self._started = False
        self._stop_watch: Callable[[], None] | None = None
        self._owner_changed = asyncio.Event()
        self._attach_task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        # The extension left because the screen was locked: nobody is told,
        # as it comes back at the unlock.
        self._locked = False
        # backend_disconnected went out and no backend_connected since.
        self._told_disconnected = False
        # callback id → GNOME accelerator. The extension lets every key go
        # when it leaves, so each attach binds these again.
        self._hotkeys: dict[str, str] = {}
        # Held while a key is sent, so an attach cannot send an older one after it.
        self._hotkey_lock = asyncio.Lock()

    @classmethod
    def is_available(cls) -> bool:
        return _session_is_gnome()

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def start(self) -> None:
        if not _session_is_gnome():
            raise BackendUnavailable(
                "MutterBackend requires a GNOME Wayland session "
                "(XDG_CURRENT_DESKTOP containing GNOME)"
            )
        try:
            release = await _claim_name(CLIENT_NAME)
        except Exception as exc:
            raise BackendUnavailable(
                f"cannot claim {CLIENT_NAME} on the session bus "
                f"(is another Perch running?): {exc}"
            ) from exc

        self._release_name = release
        self._proxy = _MutterProxy.new_proxy(SERVICE_NAME, OBJECT_PATH)
        self._service = PerchMutterEvents1(self)
        self._service.export()
        try:
            self._stop_watch = await _watch_owner(SERVICE_NAME, self._owner_seen)
            self._service.extension_owner = await _name_owner(SERVICE_NAME)
            await self._attach_at_start()
        except BaseException as exc:
            await self.stop()
            if isinstance(exc, Exception) and not isinstance(exc, BackendUnavailable):
                raise BackendUnavailable(f"GNOME backend failed to start: {exc}") from exc
            raise
        self._started = True
        self.backend_connected.emit()

    async def _attach_at_start(self) -> None:
        """Attach, waiting for an extension that is switched on but not up
        yet: Perch may be started before GNOME has loaded it."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + START_WAIT_S
        while True:
            self._owner_changed.clear()
            assert self._service is not None
            if self._service.extension_owner is not None:
                try:
                    await self._attach()
                    return
                except BackendDisconnected as exc:
                    log.info("the extension went away while connecting: %s", exc)
            else:
                status = await _extension_status()
                if status is not ExtensionStatus.READY:
                    raise ExtensionMissing(
                        f"Perch's GNOME Shell extension is not running ({status.name})", status
                    )
            try:
                await asyncio.wait_for(self._owner_changed.wait(), deadline - loop.time())
            except TimeoutError:
                status = await _extension_status()
                raise ExtensionMissing(
                    f"Perch's GNOME Shell extension did not answer within "
                    f"{START_WAIT_S:.0f} s ({status.name})",
                    status,
                ) from None

    async def _attach(self) -> None:
        """Connect to the extension: check it, start its events, read the
        outputs and windows.

        The first time, the listed windows are remembered without a signal;
        ``Reducer.start`` evaluates them itself. After a loss, each
        difference from what was known is emitted, outputs first.
        """
        version = await self._request("ping")
        if version != PROTOCOL_VERSION:
            raise ExtensionMissing(
                f"the running GNOME extension speaks protocol {version!r}, "
                f"not {PROTOCOL_VERSION!r}",
                ExtensionStatus.NEEDS_LOGIN,
            )
        self._pending = []
        try:
            reply = self._parse_json(await self._request("subscribe"), context="subscribe")
            _raise_for_error(reply)
            outputs = self._decode_outputs(await self._request("list_outputs"))
            windows = self._decode_windows(await self._request("list_windows"))
            self._outputs = {o.name: o for o in outputs}
            self._connected = True
            if self._started:
                self._feed.announce_outputs(outputs)
                self._feed.windows_relisted(windows)
            else:
                self._feed.outputs_listed(outputs)
                self._feed.windows_listed(windows)
        finally:
            pending, self._pending = self._pending, None
        for apply in pending:
            apply()
        for callback_id in list(self._hotkeys):
            async with self._hotkey_lock:
                # Read here: a settings save can change the keys meanwhile.
                key = self._hotkeys.get(callback_id)
                if key is None:
                    continue
                try:
                    await self._bind(callback_id, key)
                except BackendDisconnected:
                    raise
                except BackendError as exc:
                    log.warning("shortcut %s is no longer bound: %s", callback_id, exc)
                    self.backend_error.emit(f"Shortcut {key} no longer works: {exc}")

    # ── Losing and regaining the extension ─────────────────────────────────

    def _owner_seen(self, owner: str | None) -> None:
        # In a later turn of the loop: ``Leaving`` and the last window events
        # were sent first, and their handlers are tasks still waiting to run.
        asyncio.get_running_loop().call_soon(self._on_owner_changed, owner)

    def _on_owner_changed(self, owner: str | None) -> None:
        if self._service is None or owner == self._service.extension_owner:
            return
        self._service.extension_owner = owner
        self._owner_changed.set()
        if not self._started:
            return
        self._on_extension_lost()
        if owner is not None:
            self._locked = False
            self._attach_task = spawn(
                self._reattach(), self._tasks, log=log, what="reconnecting to GNOME"
            )

    def _on_extension_lost(self) -> None:
        if self._attach_task is not None:
            self._attach_task.cancel()
            self._attach_task = None
        self._connected = False
        if not self._locked:
            self._tell_disconnected("GNOME extension went away")

    def _tell_disconnected(self, reason: str) -> None:
        if not self._told_disconnected:
            self._told_disconnected = True
            self.backend_disconnected.emit(reason)

    async def _reattach(self) -> None:
        while True:
            try:
                await self._attach()
                break
            except BackendDisconnected as exc:
                log.info("the GNOME extension did not answer: %s", exc)
                # If it is gone again, the name watch cancels this task
                # meanwhile. Otherwise it is only slow, and no name change
                # will follow.
                await asyncio.sleep(RETRY_S)
                self._tell_disconnected(str(exc))
            except BackendError as exc:
                log.warning("could not reconnect to the GNOME extension: %s", exc)
                self._tell_disconnected(str(exc))
                return
        if self._told_disconnected:
            self._told_disconnected = False
            self.backend_connected.emit()

    async def stop(self) -> None:
        # Quiet when there was no connection to lose: a failed start, or a
        # loss already reported.
        announce = self._started and not self._told_disconnected
        self._started = self._connected = False
        self._told_disconnected = self._locked = False
        if self._stop_watch is not None:
            self._stop_watch()
            self._stop_watch = None
        self._attach_task = None
        for task in list(self._tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self._feed.stop()
        self._proxy = None
        self._service = None
        self._outputs.clear()
        self._hotkeys.clear()
        if self._release_name is not None:
            release, self._release_name = self._release_name, None
            await _release_quietly(release)
        if announce:
            self.backend_disconnected.emit("stopped")

    @property
    def capabilities(self) -> Capabilities:
        return _CAPABILITIES

    # ── Queries ────────────────────────────────────────────────────────────

    async def list_windows(self) -> list[WindowInfo]:
        payload = await self._call("list_windows")
        return self._decode_windows(payload)

    async def get_window(self, wid: WindowId) -> WindowInfo:
        parsed = self._parse_json(await self._call("get_window", wid), context="get_window")
        if isinstance(parsed, dict) and "ok" in parsed:
            _raise_for_error(parsed, wid=wid)
        info = _decode_window(parsed)
        if info is None:
            raise UnknownWindow(f"no GNOME window with id {wid!r}")
        return info

    async def get_active_window(self) -> WindowInfo | None:
        parsed = self._parse_json(await self._call("active_window"), context="active_window")
        return _decode_window(parsed)

    async def list_outputs(self) -> list[OutputInfo]:
        payload = await self._call("list_outputs")
        outs = self._decode_outputs(payload)
        self._outputs = {o.name: o for o in outs}
        return outs

    async def current_desktop(self) -> DesktopIndex:
        raw = await self._call("current_workspace")
        if isinstance(raw, int):
            return raw
        return 0

    async def desktop_count(self) -> int:
        raw = await self._call("workspace_count")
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
            await self.list_outputs()
            if monitor not in self._outputs:
                raise UnknownOutput(f"no GNOME output named {monitor!r}")

        # Bundle the three writes into a single extension call so the
        # extension can handle the unmaximize-then-move dance atomically
        # (see docs/06 §move_resize_frame caveats).
        request = {
            "id": wid,
            "x": geom.x,
            "y": geom.y,
            "w": geom.w,
            "h": geom.h,
            "monitor": monitor,
            "desktop": desktop,
        }
        result = await self._call("set_geometry", json.dumps(request))
        parsed = self._parse_json(result, context="set_geometry")
        _raise_for_error(parsed, wid=wid, monitor=monitor)

    async def set_state(self, wid: WindowId, state: WindowState) -> None:
        # Every state forwards to the extension; the extension decides what
        # is supported on the current Mutter version and returns
        # ``{"ok": false, "error": "unsupported", ...}`` if not. We
        # translate that to :class:`BackendUnsupported` via _raise_for_error.
        result = await self._call("set_state", wid, state.value)
        parsed = self._parse_json(result, context="set_state")
        _raise_for_error(parsed, wid=wid)

    async def close_window(self, wid: WindowId) -> None:
        result = await self._call("close_window", wid)
        parsed = self._parse_json(result, context="close_window")
        _raise_for_error(parsed, wid=wid)

    async def register_hotkey(self, accel: str, callback_id: str) -> None:
        try:
            key = parse_accel(accel).mutter_accelerator()
        except HotkeyParseError as exc:
            raise BackendUnsupported(f"cannot register hotkey {accel!r}: {exc}") from exc
        # While the extension is away the key is only noted; the attach on
        # its return binds it.
        async with self._hotkey_lock:
            if self._connected or not self._started:
                self._require_connected()
                try:
                    await self._bind(callback_id, key)
                except BackendDisconnected as exc:
                    log.info("shortcut %s waits for the extension: %s", callback_id, exc)
            self._hotkeys[callback_id] = key

    async def unregister_hotkey(self, callback_id: str) -> None:
        async with self._hotkey_lock:
            self._hotkeys.pop(callback_id, None)
            if self._connected or not self._started:
                await self._call("unregister_hotkey", callback_id)

    async def _bind(self, callback_id: str, key: str) -> None:
        reply = await self._request("register_hotkey", callback_id, key)
        _raise_for_error(self._parse_json(reply, context="register_hotkey"))

    # ── EventSink: service → Qt signals ────────────────────────────────────

    def on_window_added(self, payload: dict[str, Any]) -> None:
        self._on_window(payload, "WindowAdded")

    def on_window_changed(self, payload: dict[str, Any]) -> None:
        self._on_window(payload, "WindowChanged")

    def on_window_removed(self, wid: str) -> None:
        self._after_listing(lambda: self._feed.window_closed(wid))

    def on_outputs_changed(self) -> None:
        self._after_listing(self._feed.outputs_changed)

    def on_leaving(self, locked: bool) -> None:
        self._locked = locked

    def on_hotkey_fired(self, callback_id: str) -> None:
        self.hotkey_fired.emit(callback_id)

    def _on_window(self, payload: dict[str, Any], what: str) -> None:
        info = _decode_window(payload)
        if info is None:
            log.warning("%s: malformed window (%s)", what, summarize_keys(payload))
            return

        def apply() -> None:
            # A window announced while the list was read is in the list too.
            if what == "WindowAdded" and info.id not in self._feed.windows:
                self._feed.window_opened(info)
            else:
                self._feed.window_reported(info)

        self._after_listing(apply)

    def _after_listing(self, apply: Callable[[], None]) -> None:
        if self._pending is None:
            apply()
        else:
            self._pending.append(apply)

    # ── Decoding helpers ───────────────────────────────────────────────────

    def _decode_windows(self, payload: Any) -> list[WindowInfo]:
        raw = self._parse_json(payload, context="list_windows")
        if not isinstance(raw, list):
            return []
        infos: list[WindowInfo] = []
        for entry in raw:
            info = _decode_window(entry)
            if info is not None:
                infos.append(info)
        return infos

    def _decode_outputs(self, payload: Any) -> list[OutputInfo]:
        raw = self._parse_json(payload, context="list_outputs")
        if not isinstance(raw, list):
            return []
        outs: list[OutputInfo] = []
        for entry in raw:
            out = _decode_output(entry)
            if out is not None:
                outs.append(out)
        return outs

    @staticmethod
    def _parse_json(payload: Any, *, context: str) -> Any:
        """Parse a JSON string returned from the extension. Identity-cast dicts/lists."""
        if isinstance(payload, str):
            try:
                return json.loads(payload)
            except json.JSONDecodeError as exc:
                # Not the text itself: it can hold window titles.
                raise BackendError(
                    f"GNOME extension returned invalid JSON for {context} "
                    f"({len(payload)} characters)"
                ) from exc
        return payload

    async def _call(self, method: str, *args: Any) -> Any:
        """Call the extension; translate its absence to BackendDisconnected.

        The name watch, not this call, decides that the connection is lost.

        A D-Bus error that is not the extension going away (a refusal, an
        exception inside it) is a :class:`BackendError`.
        """
        self._require_connected()
        return await self._request(method, *args)

    async def _request(self, method: str, *args: Any) -> Any:
        try:
            return await getattr(self._proxy, method)(*args)
        except _GONE as exc:
            raise BackendDisconnected(f"GNOME extension went away: {exc}") from exc
        except BackendError:
            raise
        except Exception as exc:
            raise BackendError(f"GNOME extension {method} failed: {exc}") from exc

    def _require_connected(self) -> None:
        if not self._connected or self._proxy is None:
            raise BackendDisconnected(
                "MutterBackend is not connected; call start() first"
            )


#: Seams the fake transport replaces: claiming CLIENT_NAME, the unique bus
#: name the extension's service runs on and its changes, and the extension's
#: state when it does not run.
_claim_name = claim_session_name
_name_owner = name_owner
_watch_owner = watch_name_owner
_extension_status = extension_status


async def _release_quietly(release: ReleaseName) -> None:
    try:
        await release()
    except Exception as exc:  # tear-down: the bus may already be gone
        log.debug("releasing %s: %s", CLIENT_NAME, exc)


# ── JSON decoders (shape: extension/extension.js emits these exactly) ──────


def _decode_window(entry: Any) -> WindowInfo | None:
    if not isinstance(entry, dict):
        return None
    try:
        geom = Geometry(
            x=int(entry["x"]),
            y=int(entry["y"]),
            w=int(entry["w"]),
            h=int(entry["h"]),
        )
    except (KeyError, TypeError, ValueError):
        return None
    state_raw = str(entry.get("state") or "normal").lower()
    try:
        state = WindowState(state_raw)
    except ValueError:
        state = WindowState.NORMAL
    type_raw = str(entry.get("type") or "unknown").lower()
    try:
        wtype = WindowType(type_raw)
    except ValueError:
        wtype = WindowType.UNKNOWN
    pid = entry.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        pid = None
    desktop = entry.get("desktop")
    parent = entry.get("parent")
    return WindowInfo(
        id=str(entry.get("id") or ""),
        app_id=str(entry.get("app_id") or "").lower(),
        wm_class=str(entry.get("wm_class") or ""),
        title=str(entry.get("title") or ""),
        pid=pid,
        type=wtype,
        state=state,
        geometry=geom,
        monitor=str(entry.get("monitor") or ""),
        desktop=desktop if isinstance(desktop, int) and desktop >= -1 else 0,
        parent=parent if isinstance(parent, str) and parent else None,
        resizable=entry.get("resizable") is not False,
    )


def _decode_output(entry: Any) -> OutputInfo | None:
    if not isinstance(entry, dict):
        return None
    try:
        geom = Geometry(
            x=int(entry["x"]),
            y=int(entry["y"]),
            w=int(entry["w"]),
            h=int(entry["h"]),
        )
    except (KeyError, TypeError, ValueError):
        return None
    work_raw = entry.get("work_area") or {}
    if isinstance(work_raw, dict):
        try:
            work = Geometry(
                x=int(work_raw.get("x", geom.x)),
                y=int(work_raw.get("y", geom.y)),
                w=int(work_raw.get("w", geom.w)),
                h=int(work_raw.get("h", geom.h)),
            )
        except (TypeError, ValueError):
            work = geom
    else:
        work = geom
    return OutputInfo(
        name=str(entry.get("name") or ""),
        geometry=geom,
        work_area=work,
        scale=float(entry.get("scale") or 1.0),
        refresh_mhz=int(entry.get("refresh_mhz") or 0),
        is_primary=bool(entry.get("is_primary", False)),
        is_connected=bool(entry.get("is_connected", True)),
    )


def _raise_for_error(
    parsed: Any,
    *,
    wid: WindowId | None = None,
    monitor: OutputName | None = None,
) -> None:
    """Translate the extension's error envelope to our taxonomy.

    The extension returns ``{"ok": true}`` on success and
    ``{"ok": false, "error": "<kind>", "message": "..."}`` on failure,
    where ``kind`` is one of ``unknown_window``, ``unknown_output``,
    ``unknown_desktop``, ``unsupported``. Anything but ``{"ok": true}`` is
    a failure, an envelope with no kind included.
    """
    if isinstance(parsed, dict) and parsed.get("ok") is True:
        return
    if not isinstance(parsed, dict):
        raise BackendError(f"GNOME extension sent no reply envelope: {type(parsed).__name__}")
    kind = str(parsed.get("error") or "")
    message = str(parsed.get("message") or "")
    if kind == "unknown_window":
        raise UnknownWindow(message or f"no GNOME window with id {wid!r}")
    if kind == "unknown_output":
        raise UnknownOutput(message or f"no GNOME output named {monitor!r}")
    if kind == "unsupported":
        raise BackendUnsupported(message or "operation unsupported by extension")
    raise BackendError(f"GNOME extension error {kind or 'unspecified'!r}: {message}")


__all__ = ["MutterBackend"]
