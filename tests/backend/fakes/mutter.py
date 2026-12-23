"""Fake Mutter: stands in for the D-Bus proxy to Perch's GNOME Shell extension.

``MutterBackend`` reaches the extension through ``_MutterProxy``, an sdbus
proxy. This fake replaces that proxy and stops the backend opening a session
bus. A real export would need a private ``dbus-daemon`` and would swap
sdbus's process-wide default bus under every other test, while the code it
adds to the test is sdbus's, not Perch's. The replies are the JSON strings
``extension/extension.js`` builds, so the backend's decoding and error
handling all run.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from perch.backend.mutter import OBJECT_PATH, PROTOCOL_VERSION, SERVICE_NAME
from perch.backend.mutter import backend as mutter_backend
from perch.backend.mutter.install import ExtensionStatus
from perch.backend.mutter.service import PerchMutterEvents1

#: The unique bus name the fake extension runs on.
OWNER = ":1.7"

#: A key GNOME itself uses, as the extension is sent it.
TAKEN_KEY = "<Super>Left"

_OK = json.dumps({"ok": True})

#: One window, as ``_describeWindow`` reports it.
WINDOW = {
    "id": "2851109574",
    "app_id": "firefox",
    "wm_class": "firefox",
    "title": "Mozilla Firefox",
    "pid": 4242,
    "type": "normal",
    "state": "normal",
    "x": 100, "y": 80, "w": 1200, "h": 800,
    "monitor": "DELL U2720Q",
    "desktop": 0,
    "parent": None,
    "resizable": True,
}

#: One monitor, as ``_describeMonitor`` reports it.
OUTPUT = {
    "name": "DELL U2720Q",
    "x": 0, "y": 0, "w": 2560, "h": 1440,
    "work_area": {"x": 0, "y": 32, "w": 2560, "h": 1408},
    "scale": 1.0,
    "refresh_mhz": 0,
    "is_primary": True,
    "is_connected": True,
}


def _unknown(wid: str) -> str:
    message = f"no window with id {wid}"
    return json.dumps({"ok": False, "error": "unknown_window", "message": message})


class FakeMutterProxy:
    """The extension's D-Bus methods, with ``_MutterProxy``'s names and signatures."""

    @classmethod
    def new_proxy(cls, service_name: str, object_path: str) -> FakeMutterProxy:
        assert (service_name, object_path) == (SERVICE_NAME, OBJECT_PATH)
        return cls()

    async def ping(self) -> str:
        return PROTOCOL_VERSION

    async def subscribe(self) -> str:
        return _OK

    async def active_window(self) -> str:
        return json.dumps(WINDOW)

    async def list_windows(self) -> str:
        return json.dumps([WINDOW])

    async def get_window(self, wid: str) -> str:
        return json.dumps(WINDOW) if wid == WINDOW["id"] else _unknown(wid)

    async def list_outputs(self) -> str:
        return json.dumps([OUTPUT])

    async def current_workspace(self) -> int:
        return 0

    async def workspace_count(self) -> int:
        return 1

    async def set_geometry(self, request_json: str) -> str:
        wid = str(json.loads(request_json)["id"])
        return _OK if wid == WINDOW["id"] else _unknown(wid)

    async def set_state(self, wid: str, state: str) -> str:
        return _OK if wid == WINDOW["id"] else _unknown(wid)

    async def close_window(self, wid: str) -> str:
        return _OK if wid == WINDOW["id"] else _unknown(wid)

    async def register_hotkey(self, callback_id: str, accel: str) -> str:
        if accel == TAKEN_KEY:
            message = "GNOME or another program already uses this key"
            return json.dumps({"ok": False, "error": "unsupported", "message": message})
        return _OK

    async def unregister_hotkey(self, callback_id: str) -> None:
        return None


def proxy_methods(cls: type) -> set[str]:
    """Public names defined on ``cls`` itself: its D-Bus methods, for the proxy."""
    return {name for name in vars(cls) if not name.startswith("_")}


class FakeBus:
    """Who owns the extension's bus name, and what GNOME says of the extension."""

    def __init__(self) -> None:
        self.owner: str | None = OWNER
        self.status = ExtensionStatus.READY
        self._watchers: list[Callable[[str | None], None]] = []

    async def name_owner(self, _name: str) -> str | None:
        return self.owner

    async def watch(
        self, _name: str, on_change: Callable[[str | None], None]
    ) -> Callable[[], None]:
        self._watchers.append(on_change)
        return lambda: self._watchers.remove(on_change)

    async def extension_status(self) -> ExtensionStatus:
        return self.status

    def set_owner(self, owner: str | None) -> None:
        self.owner = owner
        for watcher in list(self._watchers):
            watcher(owner)


@asynccontextmanager
async def serve(monkeypatch: pytest.MonkeyPatch, workdir: Path) -> AsyncIterator[FakeBus]:
    import sdbus

    bus = FakeBus()

    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    async def _release() -> None:
        return None

    async def _claim(_name: str) -> Callable[[], Awaitable[None]]:
        return _release

    monkeypatch.setattr(sdbus, "sd_bus_open_user", lambda: object())
    monkeypatch.setattr(sdbus, "set_default_bus", lambda _bus: None)
    monkeypatch.setattr(mutter_backend, "_claim_name", _claim)
    monkeypatch.setattr(mutter_backend, "_MutterProxy", FakeMutterProxy)
    monkeypatch.setattr(mutter_backend, "_name_owner", bus.name_owner)
    monkeypatch.setattr(mutter_backend, "_watch_owner", bus.watch)
    monkeypatch.setattr(mutter_backend, "_extension_status", bus.extension_status)
    monkeypatch.setattr(PerchMutterEvents1, "export", lambda _self: None)
    yield bus
