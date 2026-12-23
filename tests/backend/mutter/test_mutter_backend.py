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
from sdbus.dbus_exceptions import DbusNoReplyError, DbusServiceUnknownError

from perch.backend import BackendDisconnected, BackendError, ExtensionMissing
from perch.backend.mutter import BUNDLED_EXTENSION_DIR, PROTOCOL_VERSION
from perch.backend.mutter import backend as backend_mod
from perch.backend.mutter import service as service_mod
from perch.backend.mutter.backend import MutterBackend, _decode_window
from perch.backend.mutter.install import ExtensionStatus
from perch.backend.mutter.proxy import MutterProxy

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
        getattr(MutterProxy, attr).method_name
        for attr in vars(MutterProxy)
        if hasattr(getattr(MutterProxy, attr), "method_name")
    }
    assert members == _exported_methods()


def test_window_on_every_workspace_decodes() -> None:
    for sent, expected in ((None, 0), (-1, -1), (3, 3)):
        info = _decode_window({**fake.WINDOW, "desktop": sent})
        assert info is not None and info.desktop == expected


def test_losing_the_extension_disconnects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The bus name decides; a call that fails does not."""

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            b = MutterBackend()
            reasons: list[str] = []
            b.backend_disconnected.connect(reasons.append)
            await b.start()

            async def gone(self: object) -> str:
                raise DbusServiceUnknownError("gone")

            monkeypatch.setattr(fake.FakeMutterProxy, "list_windows", gone)
            with pytest.raises(BackendDisconnected):
                await b.list_windows()
            await b.list_outputs()
            assert reasons == []

            bus.set_owner(None)
            await asyncio.sleep(0.01)
            assert len(reasons) == 1
            with pytest.raises(BackendDisconnected):
                await b.list_outputs()
            await b.stop()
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
            monkeypatch.setattr(backend_mod, "START_WAIT_S", 0.05)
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


# ── Losing and regaining the extension (PERC-0092 §4.4) ────────────────────


def _record_all(b: MutterBackend) -> list[tuple[Any, ...]]:
    seen = _record(b)
    b.backend_connected.connect(lambda: seen.append(("connected",)))
    b.backend_disconnected.connect(lambda reason: seen.append(("disconnected", reason)))
    return seen


def _listing(*windows: dict[str, Any]) -> Any:
    async def list_windows(self: object) -> str:
        return json.dumps(windows)

    return list_windows


def test_a_lock_is_quiet_and_the_unlock_reports_only_differences(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """INV-6, without GNOME."""
    kept, moved, closed, opened = ({**fake.WINDOW, "id": i} for i in ("k", "m", "c", "o"))

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            monkeypatch.setattr(
                fake.FakeMutterProxy, "list_windows", _listing(kept, moved, closed)
            )
            b = MutterBackend()
            await b.start()
            seen = _record_all(b)
            assert b._service is not None

            # The call and the name change can arrive in one read of the bus.
            leaving = asyncio.ensure_future(b._service.leaving(True))
            bus.set_owner(None)
            await leaving
            await asyncio.sleep(0.01)
            with pytest.raises(BackendDisconnected):
                await b.list_windows()

            async def outputs(self: object) -> str:
                return json.dumps([fake.OUTPUT, {**fake.OUTPUT, "name": "DP-9"}])

            monkeypatch.setattr(fake.FakeMutterProxy, "list_outputs", outputs)
            monkeypatch.setattr(
                fake.FakeMutterProxy,
                "list_windows",
                _listing(kept, {**moved, "x": 7, "monitor": "DP-9"}, opened),
            )
            bus.set_owner(":1.8")
            await asyncio.sleep(0.01)
            assert seen[0] == ("output_added", "DP-9")
            assert sorted(seen[1:]) == [
                ("closed", "c"),
                ("geometry", "m", 7, "DP-9", 0),
                ("geometry", "o", 100, fake.WINDOW["monitor"], 0),
                ("opened", "o"),
            ]

            # Events are taken from the new owner.
            seen.clear()
            monkeypatch.setattr(service_mod, "current_sender", lambda: ":1.8")
            await b._service.window_removed("k")
            assert seen == [("closed", "k")]
            await b.stop()

    asyncio.run(run())


def test_a_loss_without_a_lock_is_announced_once_and_ended_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            b = MutterBackend()
            await b.start()
            seen = _record_all(b)
            bus.set_owner(None)
            await asyncio.sleep(0.01)
            bus.set_owner(":1.8")
            await asyncio.sleep(0.01)
            assert [s[0] for s in seen] == ["disconnected", "connected"]
            assert len(await b.list_windows()) == 1
            await b.stop()

    asyncio.run(run())


def test_stopping_while_locked_says_stopped_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            b = MutterBackend()
            await b.start()
            seen = _record_all(b)
            assert b._service is not None
            await b._service.leaving(True)
            bus.set_owner(None)
            await asyncio.sleep(0.01)
            await b.stop()
            assert seen == [("disconnected", "stopped")]

    asyncio.run(run())


def test_a_slow_answer_after_an_unlock_is_tried_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No reply, though the bus name keeps its owner: no name change follows."""

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            monkeypatch.setattr(backend_mod, "RETRY_S", 0.02)
            b = MutterBackend()
            await b.start()
            seen = _record_all(b)
            assert b._service is not None
            await b._service.leaving(True)
            bus.set_owner(None)
            await asyncio.sleep(0.01)

            async def silent(self: object) -> str:
                raise DbusNoReplyError("timed out")

            with monkeypatch.context() as slow:
                slow.setattr(fake.FakeMutterProxy, "ping", silent)
                bus.set_owner(":1.8")
                await asyncio.sleep(0.01)
                assert seen == []
                await asyncio.sleep(0.05)
                assert [e[0] for e in seen] == ["disconnected"]
            await asyncio.sleep(0.05)
            assert [e[0] for e in seen] == ["disconnected", "connected"]
            assert len(await b.list_windows()) == 1
            await b.stop()

    asyncio.run(run())


def test_a_monitor_change_during_a_failed_query_is_not_forgotten(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            await b.start()
            seen = _record_all(b)
            asked: list[None] = []

            async def outputs(self: object) -> str:
                asked.append(None)
                if len(asked) == 1:
                    b.on_outputs_changed()  # a second monitor change meanwhile
                    raise RuntimeError("mid-change")
                return json.dumps([fake.OUTPUT, {**fake.OUTPUT, "name": "DP-9"}])

            monkeypatch.setattr(fake.FakeMutterProxy, "list_outputs", outputs)
            b.on_outputs_changed()
            await asyncio.sleep(0.01)
            assert seen == [("output_added", "DP-9")]
            await b.stop()

    asyncio.run(run())


def test_a_broken_reply_is_not_quoted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            await b.start()

            async def broken(self: object) -> str:
                return '[{"title": "my secret'

            monkeypatch.setattr(fake.FakeMutterProxy, "list_windows", broken)
            with pytest.raises(BackendError) as caught:
                await b.list_windows()
            assert "secret" not in str(caught.value)
            await b.stop()

    asyncio.run(run())


def test_start_waits_for_an_extension_that_is_still_loading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """INV-12."""

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            bus.owner = None
            b = MutterBackend()
            starting = asyncio.ensure_future(b.start())
            await asyncio.sleep(0.05)
            assert not starting.done()
            bus.set_owner(fake.OWNER)
            await asyncio.wait_for(starting, 2)
            assert len(await b.list_windows()) == 1
            await b.stop()

    asyncio.run(run())


def test_start_does_not_wait_for_an_extension_that_is_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            bus.owner = None
            bus.status = ExtensionStatus.DISABLED
            with pytest.raises(ExtensionMissing) as missing:
                await asyncio.wait_for(MutterBackend().start(), 2)
            assert missing.value.status is ExtensionStatus.DISABLED

    asyncio.run(run())


def test_another_protocol_needs_a_login(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """INV-14."""

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            async def old(self: object) -> str:
                return "1"

            monkeypatch.setattr(fake.FakeMutterProxy, "ping", old)
            with pytest.raises(ExtensionMissing) as missing:
                await MutterBackend().start()
            assert missing.value.status is ExtensionStatus.NEEDS_LOGIN

    asyncio.run(run())


# ── Shortcuts (PERC-0092 §4.5) ─────────────────────────────────────────────


def _binding(calls: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch) -> None:
    real = fake.FakeMutterProxy.register_hotkey

    async def register(self: fake.FakeMutterProxy, callback_id: str, accel: str) -> str:
        calls.append(("bind", callback_id, accel))
        return await real(self, callback_id, accel)

    async def unregister(self: object, callback_id: str) -> None:
        calls.append(("free", callback_id))

    monkeypatch.setattr(fake.FakeMutterProxy, "register_hotkey", register)
    monkeypatch.setattr(fake.FakeMutterProxy, "unregister_hotkey", unregister)


def test_a_taken_key_and_an_unknown_one_come_back_with_a_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            await b.start()
            failures = await b.set_hotkeys(
                {"a": ("Meta+Left", ""), "b": ("Meta+Ctrl+Alt+Left", ""), "c": ("Ctrl+é", "")}
            )
            assert set(failures) == {"a", "c"}
            assert "already uses" in failures["a"] and "keysym" in failures["c"]
            await b.stop()

    asyncio.run(run())


def test_shortcuts_are_bound_again_when_the_extension_returns(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            calls: list[tuple[str, ...]] = []
            _binding(calls, monkeypatch)
            b = MutterBackend()
            await b.start()
            await b.set_hotkeys({"kept": ("Meta+F1", ""), "dropped": ("Meta+F2", "")})
            await b.unregister_hotkey("dropped")
            calls.clear()
            bus.set_owner(None)
            await asyncio.sleep(0.01)
            # Saved while the extension is away: noted, not failed.
            await b.register_hotkey("Meta+F3", "late")
            assert calls == []
            bus.set_owner(":1.8")
            await asyncio.sleep(0.01)
            assert calls == [("bind", "kept", "<Super>F1"), ("bind", "late", "<Super>F3")]
            await b.stop()

            # A stopped backend wants none, and refuses more.
            calls.clear()
            with pytest.raises(BackendDisconnected):
                await b.register_hotkey("Meta+F4", "x")
            bus.owner = fake.OWNER
            await b.start()
            assert calls == []
            await b.stop()

    asyncio.run(run())


def test_a_shortcut_that_fails_at_the_return_is_said_and_costs_only_itself(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            b = MutterBackend()
            await b.start()
            await b.set_hotkeys({"bad": ("Meta+F1", ""), "good": ("Meta+F2", "")})
            seen = _record_all(b)
            errors: list[str] = []
            b.backend_error.connect(errors.append)
            bound: list[str] = []

            async def register(self: object, callback_id: str, accel: str) -> str:
                if callback_id == "bad":
                    raise RuntimeError("inside the extension")
                bound.append(callback_id)
                return json.dumps({"ok": True})

            monkeypatch.setattr(fake.FakeMutterProxy, "register_hotkey", register)
            bus.set_owner(None)
            await asyncio.sleep(0.01)
            bus.set_owner(":1.8")
            await asyncio.sleep(0.01)
            assert bound == ["good"]
            assert [e[0] for e in seen] == ["disconnected", "connected"]
            assert len(errors) == 1 and "<Super>F1" in errors[0]
            await b.stop()

    asyncio.run(run())


def test_a_shortcut_change_as_the_extension_leaves_is_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path) as bus:
            b = MutterBackend()
            await b.start()
            await b.set_hotkeys({"old": ("Meta+F1", "")})

            async def gone(self: object, *_args: str) -> str:
                raise DbusServiceUnknownError("gone")

            with monkeypatch.context() as leaving:
                leaving.setattr(fake.FakeMutterProxy, "register_hotkey", gone)
                leaving.setattr(fake.FakeMutterProxy, "unregister_hotkey", gone)
                assert await b.set_hotkeys({"new": ("Meta+F2", ""), "too": ("Meta+F3", "")}) == {}
            calls: list[tuple[str, ...]] = []
            _binding(calls, monkeypatch)
            bus.set_owner(None)
            await asyncio.sleep(0.01)
            bus.set_owner(":1.8")
            await asyncio.sleep(0.01)
            assert calls == [("bind", "new", "<Super>F2"), ("bind", "too", "<Super>F3")]
            await b.stop()

    asyncio.run(run())


def test_only_the_extension_may_press_a_shortcut(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = MutterBackend()
            fired: list[str] = []
            b.hotkey_fired.connect(fired.append)
            await b.start()
            assert b._service is not None
            monkeypatch.setattr(service_mod, "current_sender", lambda: ":1.99")
            await b._service.hotkey_fired("a")
            assert fired == []
            monkeypatch.setattr(service_mod, "current_sender", lambda: fake.OWNER)
            await b._service.hotkey_fired("a")
            assert fired == ["a"]
            await b.stop()

    asyncio.run(run())
