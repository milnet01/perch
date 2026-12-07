"""MutterBackend tests that need no GNOME Shell: the proxy's member names,
the reply envelope and losing the extension (PERC-0212, PERC-0214)."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from sdbus.dbus_exceptions import DbusServiceUnknownError

from perch.backend import BackendDisconnected, ExtensionMissing
from perch.backend.mutter import BUNDLED_EXTENSION_DIR
from perch.backend.mutter.backend import (
    MutterBackend,
    _decode_window,
    _MutterProxy,
)

from ..fakes import mutter as fake


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """MutterBackend is a QObject; signals need a QApplication."""


def _exported_methods() -> set[str]:
    source = (BUNDLED_EXTENSION_DIR / "extension.js").read_text()
    return set(re.findall(r'<method name="(\w+)">', source))


def test_proxy_members_are_the_extensions_method_names() -> None:
    """sdbus turns list_windows into ListWindows unless method_name pins it."""
    members = {
        getattr(_MutterProxy, attr).method_name
        for attr in vars(_MutterProxy)
        if hasattr(getattr(_MutterProxy, attr), "method_name")
    }
    assert members == _exported_methods()


def test_window_on_every_workspace_decodes() -> None:
    entry = {**fake.WINDOW, "desktop": None}
    info = _decode_window(entry)
    assert info is not None and info.desktop == 0


def test_losing_the_extension_disconnects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            reasons: list[str] = []
            b.backend_disconnected.connect(reasons.append)
            await b.start()

            async def gone(self: object) -> str:
                raise DbusServiceUnknownError("gone")

            monkeypatch.setattr(fake.FakeMutterProxy, "list_windows", gone)
            with pytest.raises(BackendDisconnected):
                await b.list_windows()
            assert len(reasons) == 1
            with pytest.raises(BackendDisconnected):
                await b.list_outputs()
            assert len(reasons) == 1

    asyncio.run(run())


def test_unreachable_extension_is_extension_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            async def absent(self: object) -> str:
                raise DbusServiceUnknownError("no extension")

            monkeypatch.setattr(fake.FakeMutterProxy, "ping", absent)
            with pytest.raises(ExtensionMissing):
                await MutterBackend().start()

    asyncio.run(run())


def test_unknown_window_from_get_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            await b.start()
            from perch.backend import UnknownWindow

            with pytest.raises(UnknownWindow):
                await b.get_window("999")
            assert json.loads(await fake.FakeMutterProxy().get_window("999"))["ok"] is False

    asyncio.run(run())
