"""MutterBackend tests that need no GNOME Shell: the proxy's member names,
the reply envelope and losing the extension (PERC-0212, PERC-0214)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any

import pytest
from sdbus.dbus_exceptions import DbusServiceUnknownError

from perch.backend import BackendDisconnected, ExtensionMissing
from perch.backend.mutter import BUNDLED_EXTENSION_DIR, PROTOCOL_VERSION
from perch.backend.mutter import service as service_mod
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


# ── Events to signals (PERC-0092 §4.3) ─────────────────────────────────────


def _record(b: MutterBackend) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []
    b.window_opened.connect(lambda i: seen.append(("opened", i.id)))
    b.window_closed.connect(lambda wid: seen.append(("closed", wid)))
    b.window_changed.connect(lambda i: seen.append(("changed", i.title)))
    b.geometry_changed.connect(lambda wid, g, m, d: seen.append(("geometry", wid, g.x, m, d)))
    b.output_added.connect(lambda o: seen.append(("output_added", o.name)))
    return seen


def test_both_sides_speak_the_same_protocol() -> None:
    source = (BUNDLED_EXTENSION_DIR / "extension.js").read_text()
    assert f"const PROTOCOL_VERSION = '{PROTOCOL_VERSION}';" in source


def test_window_events_become_signals(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            seen = _record(b)
            await b.start()
            assert seen == []  # the listed window is Reducer.start's to place
            assert b._service is not None
            new = {**fake.WINDOW, "id": "2", "title": "a"}
            await b._service.window_added(json.dumps(new))
            await b._service.window_changed(json.dumps({**new, "title": "b"}))
            await b._service.window_changed(json.dumps({**new, "title": "b", "x": 7}))
            await b._service.window_changed(json.dumps({**new, "title": "b", "x": 7}))
            await b._service.window_removed("2")
            await b._service.window_changed(json.dumps(new))
            monitor = fake.WINDOW["monitor"]
            assert seen == [
                ("opened", "2"),
                ("geometry", "2", 100, monitor, 0),
                ("changed", "b"),
                ("geometry", "2", 7, monitor, 0),
                ("closed", "2"),
            ]
            await b.stop()

    asyncio.run(run())


def test_a_window_on_a_new_output_waits_for_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            seen = _record(b)
            await b.start()

            async def two(self: object) -> str:
                return json.dumps([fake.OUTPUT, {**fake.OUTPUT, "name": "DP-9"}])

            monkeypatch.setattr(fake.FakeMutterProxy, "list_outputs", two)
            assert b._service is not None
            moved = {**fake.WINDOW, "monitor": "DP-9"}
            await b._service.window_changed(json.dumps(moved))
            await asyncio.sleep(0.05)
            assert seen == [
                ("output_added", "DP-9"),
                ("geometry", fake.WINDOW["id"], 100, "DP-9", 0),
            ]
            await b.stop()

    asyncio.run(run())


def test_events_during_the_first_listing_are_applied_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            seen = _record(b)

            async def listing(self: object) -> str:
                assert b._service is not None
                # Announced and listed: one window, not opened twice.
                await b._service.window_added(json.dumps(fake.WINDOW))
                await b._service.window_added(json.dumps({**fake.WINDOW, "id": "2"}))
                assert seen == []
                return json.dumps([fake.WINDOW])

            monkeypatch.setattr(fake.FakeMutterProxy, "list_windows", listing)
            await b.start()
            assert [s for s in seen if s[0] == "opened"] == [("opened", "2")]
            await b.stop()

    asyncio.run(run())


def test_only_the_extension_may_send_events(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """INV-2, without a bus."""

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            seen = _record(b)
            await b.start()
            assert b._service is not None
            new = json.dumps({**fake.WINDOW, "id": "2"})
            monkeypatch.setattr(service_mod, "current_sender", lambda: ":1.99")
            await b._service.window_added(new)
            await b._service.window_removed(str(fake.WINDOW["id"]))
            assert seen == []
            monkeypatch.setattr(service_mod, "current_sender", lambda: fake.OWNER)
            await b._service.window_added(new)
            assert seen[0] == ("opened", "2")
            await b.stop()

    asyncio.run(run())


def test_a_malformed_event_is_dropped_without_logging_its_title(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            seen = _record(b)
            await b.start()
            assert b._service is not None
            await b._service.window_added('{"title": "my secret"')
            await b._service.window_added(json.dumps({"id": "2", "title": "my secret"}))
            assert seen == []
            await b.stop()

    with caplog.at_level(logging.DEBUG):
        asyncio.run(run())
    assert "malformed" in caplog.text and "my secret" not in caplog.text


def test_active_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            await b.start()
            active = await b.get_active_window()
            assert active is not None and active.id == fake.WINDOW["id"]

            async def none(self: object) -> str:
                return "null"

            monkeypatch.setattr(fake.FakeMutterProxy, "active_window", none)
            assert await b.get_active_window() is None
            await b.stop()

    asyncio.run(run())
