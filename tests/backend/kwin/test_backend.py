"""Tests for :class:`KWinBackend` routing + enumeration + lifecycle.

No live D-Bus: ``start()``'s bus handshake and scripting proxy are injected
via ``bus_setup`` / ``scripting_factory`` / ``script_installer`` kwargs.
For the event-routing tests the backend is instantiated directly and the
:class:`EventSink` methods are driven by hand so Qt signal emission can be
verified without a bus.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from PySide6.QtCore import QCoreApplication

from perch.backend.base import (
    BackendDisconnected,
    BackendUnavailable,
    BackendUnsupported,
    UnknownOutput,
    UnknownWindow,
)
from perch.backend.kwin import PLUGIN_ID, SCRIPT_LOAD_NAME
from perch.backend.kwin.backend import KWinBackend
from perch.backend.kwin.service import PerchKWin1
from perch.backend.types import Geometry, OutputInfo, WindowState, WindowType


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """QApplication so Qt signals connect."""


@pytest.fixture(autouse=True)
def _no_live_kwin_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests must not watch the real session bus for org.kde.KWin."""

    async def _quiet() -> Any:
        await asyncio.Event().wait()
        yield ("", "")

    monkeypatch.setattr(
        "perch.backend.kwin.backend._default_kwin_owner_changes", _quiet
    )

    async def _owner() -> str:
        return ":1.kwin"

    monkeypatch.setattr(
        "perch.backend.kwin.backend._default_kwin_owner", _owner, raising=False
    )


@pytest.fixture(autouse=True)
def _mock_hotkey_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep choose_provider() off the real kglobalaccel and portal.

    A test passing ``hotkey_provider=`` explicitly still wins.
    """
    monkeypatch.setenv("PERCH_HOTKEY_PROVIDER", "mock")


@pytest.fixture
def wayland_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``_probe_session_env`` see a plausible Plasma Wayland session."""
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")


# ── env probe ─────────────────────────────────────────────────────────────


async def test_start_refuses_x11_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    b = KWinBackend()
    with pytest.raises(BackendUnavailable, match="requires a Wayland session"):
        await b.start()


async def test_start_refuses_non_kde_wayland(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    b = KWinBackend()
    with pytest.raises(BackendUnavailable, match="requires a KDE/Plasma desktop"):
        await b.start()


# ── start / stop with injected helpers ────────────────────────────────────


@pytest.fixture
def _bus_setup() -> AsyncMock:
    return AsyncMock(return_value=None)


@pytest.fixture
def _scripting() -> MagicMock:
    s = MagicMock()
    s.is_script_loaded = AsyncMock(return_value=False)
    s.unload_script = AsyncMock(return_value=True)
    s.load_script = AsyncMock(return_value=0)
    return s


@pytest.fixture
def _installer(tmp_path: Path) -> Any:
    fake_main = tmp_path / "main.js"
    fake_main.write_text("// fake\n")

    def _install() -> Path:
        return fake_main

    return _install


@pytest.fixture
def _ready_service(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[list[PerchKWin1]]:
    """Intercept service construction; auto-fire ScriptReady.

    ``KWinBackend.start()`` normally waits up to 5 s for the JS script to
    call ScriptReady; in unit tests we short-circuit by setting the event
    ourselves the instant the service is built.
    """
    created: list[PerchKWin1] = []
    original = PerchKWin1

    def _factory(sink: object) -> PerchKWin1:
        svc = original(cast(Any, sink))
        svc.export = AsyncMock(return_value=None)  # type: ignore[method-assign]
        svc.script_ready.set()
        created.append(svc)
        return svc

    monkeypatch.setattr("perch.backend.kwin.backend.PerchKWin1", _factory)
    yield created


@pytest.fixture
def _unready_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """Like ``_ready_service``, but ScriptReady never fires.

    ``export`` is still stubbed, so the test waits on ScriptReady rather
    than exporting onto the real session bus.
    """
    original = PerchKWin1

    def _factory(sink: object) -> PerchKWin1:
        svc = original(cast(Any, sink))
        svc.export = AsyncMock(return_value=None)  # type: ignore[method-assign]
        return svc

    monkeypatch.setattr("perch.backend.kwin.backend.PerchKWin1", _factory)


@pytest.fixture
def _mock_run_script(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    m = AsyncMock(return_value=None)
    monkeypatch.setattr("perch.backend.kwin.backend.load_and_run_script", m)
    return m


@pytest.fixture
def _mock_unload_script(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    m = AsyncMock(return_value=True)
    monkeypatch.setattr("perch.backend.kwin.backend.unload_script_if_loaded", m)
    return m


async def test_start_emits_backend_connected_and_loads_script(
    wayland_env: None,
    _bus_setup: AsyncMock,
    _scripting: MagicMock,
    _installer: Any,
    _ready_service: list[PerchKWin1],
    _mock_run_script: AsyncMock,
    _mock_unload_script: AsyncMock,
) -> None:
    connected: list[bool] = []
    b = KWinBackend(
        bus_setup=_bus_setup,
        scripting_factory=AsyncMock(return_value=_scripting),
        script_installer=_installer,
    )
    b.backend_connected.connect(lambda: connected.append(True))
    order: list[str] = []
    run_result = _mock_run_script.return_value

    def _unload(_scripting: object, name: str) -> bool:
        order.append(f"unload {name}")
        return True

    def _run(_scripting: object, _path: object, name: str) -> object:
        order.append(f"run {name}")
        return run_result

    _mock_unload_script.side_effect = _unload
    _mock_run_script.side_effect = _run
    await b.start()
    assert connected == [True]
    _bus_setup.assert_awaited_once()
    # Defensive unload of a prior-session ghost before our load, under
    # both the live name and the package id a pre-PERC-0097 Perch used.
    # The live script never takes the package id: a KWin settings reload
    # unloads that name.
    assert SCRIPT_LOAD_NAME != PLUGIN_ID
    assert order == [
        f"unload {SCRIPT_LOAD_NAME}",
        f"unload {PLUGIN_ID}",
        f"run {SCRIPT_LOAD_NAME}",
    ]


async def test_start_raises_backend_unavailable_if_script_never_ready(
    wayland_env: None,
    _bus_setup: AsyncMock,
    _scripting: MagicMock,
    _installer: Any,
    _unready_service: None,
    monkeypatch: pytest.MonkeyPatch,
    _mock_run_script: AsyncMock,
    _mock_unload_script: AsyncMock,
) -> None:
    # Don't auto-fire script_ready in this test — leave it un-set, and
    # shrink the timeout to keep the test fast.
    monkeypatch.setattr("perch.backend.kwin.backend.SCRIPT_READY_TIMEOUT_S", 0.05)
    b = KWinBackend(
        bus_setup=_bus_setup,
        scripting_factory=AsyncMock(return_value=_scripting),
        script_installer=_installer,
    )
    with pytest.raises(BackendUnavailable, match="ScriptReady"):
        await b.start()


async def test_start_raises_backend_unavailable_if_bus_setup_fails(
    wayland_env: None,
    _scripting: MagicMock,
    _installer: Any,
) -> None:
    bad_bus = AsyncMock(side_effect=RuntimeError("nobody here"))
    b = KWinBackend(
        bus_setup=bad_bus,
        scripting_factory=AsyncMock(return_value=_scripting),
        script_installer=_installer,
    )
    with pytest.raises(BackendUnavailable, match="could not acquire"):
        await b.start()


async def test_stop_invalidates_polls_before_unloading(
    wayland_env: None,
    _bus_setup: AsyncMock,
    _scripting: MagicMock,
    _installer: Any,
    _ready_service: list[PerchKWin1],
    _mock_run_script: AsyncMock,
    _mock_unload_script: AsyncMock,
) -> None:
    b = KWinBackend(
        bus_setup=_bus_setup,
        scripting_factory=AsyncMock(return_value=_scripting),
        script_installer=_installer,
    )
    await b.start()
    assert len(_ready_service) == 1
    svc = _ready_service[0]
    order: list[str] = []
    real_invalidate = svc.invalidate_polls

    def _invalidate() -> None:
        order.append("invalidate")
        real_invalidate()

    def _unload(*_a: object, **_k: object) -> bool:
        order.append("unload")
        return True

    svc.invalidate_polls = _invalidate  # type: ignore[method-assign]
    _mock_unload_script.side_effect = _unload
    # A PollCommand in flight at stop time must wake up with the
    # invalidation reply rather than hanging.
    poll_task = asyncio.create_task(svc.PollCommand())
    await asyncio.sleep(0)
    await b.stop()
    reply = await asyncio.wait_for(poll_task, timeout=1.0)
    assert json.loads(reply) == {"nop": True, "reason": "invalidated"}
    assert order == ["invalidate", "unload"]


async def test_stop_on_never_started_backend_is_noop() -> None:
    b = KWinBackend()
    await b.stop()  # must not raise


# ── Enumeration via mock service ──────────────────────────────────────────


@pytest.fixture
def started_backend(
    wayland_env: None,
    _bus_setup: AsyncMock,
    _scripting: MagicMock,
    _installer: Any,
    _ready_service: list[PerchKWin1],
    _mock_run_script: AsyncMock,
    _mock_unload_script: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    async def _build(**overrides: Any) -> KWinBackend:
        b = KWinBackend(
            bus_setup=_bus_setup,
            scripting_factory=AsyncMock(return_value=_scripting),
            script_installer=_installer,
            **overrides,
        )
        await b.start()
        return b

    return _build


async def test_list_windows_round_trips_and_decodes(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={
            "ok": True,
            "windows": [
                {
                    "id": "w-1",
                    "app_id": "firefox",
                    "title": "tab",
                    "type": "normal",
                    "state": "normal",
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 1080,
                    "output": "HDMI-A-1",
                    "desktop": 0,
                },
                {
                    "id": "w-2",
                    "app_id": "kitty",
                    "title": "prompt",
                    "type": "normal",
                    "state": "normal",
                    "x": 100,
                    "y": 200,
                    "w": 800,
                    "h": 600,
                    "output": "HDMI-A-1",
                    "desktop": 0,
                },
            ],
        }
    )
    wins = await b.list_windows()
    assert [w.app_id for w in wins] == ["firefox", "kitty"]
    # Cached for get_window fast path.
    assert b._feed.windows["w-1"].id == "w-1"


async def test_list_windows_drops_malformed_entries(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={
            "ok": True,
            "windows": [
                {"id": "w-1", "app_id": "ok"},
                "not-a-dict",
                {"no-id": "broken"},  # KeyError on decode_window_info
            ],
        }
    )
    wins = await b.list_windows()
    assert [w.id for w in wins] == ["w-1"]


async def test_get_window_raises_unknown_window_on_missing_id(
    started_backend: Any,
) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={"ok": False, "error": "unknown_window", "id": "nope"}
    )
    with pytest.raises(UnknownWindow):
        await b.get_window("nope")


async def test_list_outputs_marks_first_as_primary(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={
            "ok": True,
            "outputs": [
                {
                    "name": "HDMI-A-1",
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 1080,
                    "scale": 1.0,
                    "refresh_mhz": 60000,
                },
                {
                    "name": "DP-1",
                    "x": 1920,
                    "y": 0,
                    "w": 2560,
                    "h": 1440,
                    "scale": 1.25,
                    "refresh_mhz": 144000,
                },
            ],
        }
    )
    outs = await b.list_outputs()
    assert len(outs) == 2
    assert outs[0].name == "HDMI-A-1" and outs[0].is_primary is True
    assert outs[1].name == "DP-1" and outs[1].is_primary is False
    assert outs[0].work_area == outs[0].geometry  # no strut info from KWin
    assert outs[0].is_connected is True


async def test_list_outputs_leaves_out_kwins_placeholder(started_backend: Any) -> None:
    """KWin adds a stand-in output named Placeholder-N while every monitor
    is off (docs/05 §Outputs); it is not a monitor."""
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={
            "ok": True,
            "outputs": [
                {
                    "name": "Placeholder-1",
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 1080,
                    "scale": 1.0,
                    "refresh_mhz": 60000,
                },
            ],
        }
    )
    assert await b.list_outputs() == []


async def test_current_desktop_and_count(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock()
    b._service.execute.side_effect = [
        {"ok": True, "desktop": 2},
        {"ok": True, "count": 4},
    ]
    assert await b.current_desktop() == 2
    assert await b.desktop_count() == 4


async def test_hotkey_register_round_trips_via_mock_provider(
    started_backend: Any,
) -> None:
    from perch.backend.kwin.hotkeys import MockHotkeyProvider

    provider = MockHotkeyProvider()
    b = await started_backend(hotkey_provider=provider)
    await b.register_hotkey("Ctrl+Alt+F12", "cb-1")
    assert "cb-1" in provider.bindings

    fired: list[str] = []
    b.hotkey_fired.connect(lambda cid: fired.append(cid))
    provider.fire("cb-1")
    assert fired == ["cb-1"]

    await b.unregister_hotkey("cb-1")
    assert "cb-1" not in provider.bindings


async def test_hotkey_busy_raises_and_emits_backend_error(
    started_backend: Any,
) -> None:
    from perch.backend.kwin.hotkeys import HotkeyBusyError, MockHotkeyProvider

    provider = MockHotkeyProvider(busy={"Ctrl+Alt+F12"})
    b = await started_backend(hotkey_provider=provider)

    errs: list[str] = []
    b.backend_error.connect(lambda msg: errs.append(msg))
    # docs/03 §Errors: backends raise the taxonomy types only.
    with pytest.raises(BackendUnsupported) as info:
        await b.register_hotkey("Ctrl+Alt+F12", "cb-1")
    assert isinstance(info.value.__cause__, HotkeyBusyError)
    assert errs, "HotkeyBusyError should have emitted a backend_error signal"
    assert "already grabbed" in errs[0]


async def test_hotkey_parse_error_raises_and_emits_backend_error(
    started_backend: Any,
) -> None:
    from perch.backend.kwin.hotkeys import HotkeyParseError, MockHotkeyProvider

    b = await started_backend(hotkey_provider=MockHotkeyProvider())
    errs: list[str] = []
    b.backend_error.connect(lambda msg: errs.append(msg))
    with pytest.raises(BackendUnsupported) as info:
        await b.register_hotkey("NotAModifier+Q", "cb-1")
    assert isinstance(info.value.__cause__, HotkeyParseError)
    assert errs


# ── Commands (M5.e) ────────────────────────────────────────────────────────


async def test_set_geometry_sends_single_op_when_monitor_and_desktop_none(
    started_backend: Any,
) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.set_geometry("w-1", Geometry(10, 20, 300, 400))
    sent = b._service.execute.await_args.args[0]
    assert sent["op"] == "setFrameGeometry"
    assert sent["id"] == "w-1"
    assert sent["x"] == 10 and sent["w"] == 300
    # M9.f.15: preplace is no longer sent from set_geometry — the JS
    # half can't honour it (no signal-connect in the sandbox) and
    # leaving it on stuck windows at ``keepAbove = true`` forever.
    assert "preplace" not in sent
    assert "output" not in sent


async def test_set_geometry_batches_when_desktop_specified(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.set_geometry("w-1", Geometry(0, 0, 100, 100), desktop=2)
    sent = b._service.execute.await_args.args[0]
    assert "batch" in sent
    assert sent["batch"][0]["op"] == "setDesktop"
    assert sent["batch"][0]["desktop"] == 2
    assert sent["batch"][1]["op"] == "setFrameGeometry"


async def test_set_geometry_raises_unknown_output_for_unknown_monitor(
    started_backend: Any,
) -> None:
    b = await started_backend()
    assert b._service is not None
    # list_outputs() returns nothing, so the cache stays empty and the
    # explicit monitor doesn't match.
    b._service.execute = AsyncMock(return_value={"ok": True, "outputs": []})
    with pytest.raises(UnknownOutput):
        await b.set_geometry("w-1", Geometry(0, 0, 100, 100), monitor="NONE")


async def test_set_geometry_includes_monitor_when_cached(started_backend: Any) -> None:
    b = await started_backend()
    # Seed the output cache.
    b._outputs["HDMI-A-1"] = OutputInfo(
        name="HDMI-A-1",
        geometry=Geometry(0, 0, 1920, 1080),
        work_area=Geometry(0, 0, 1920, 1080),
        scale=1.0,
        refresh_mhz=60000,
        is_primary=True,
        is_connected=True,
    )
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.set_geometry("w-1", Geometry(0, 0, 100, 100), monitor="HDMI-A-1")
    sent = b._service.execute.await_args.args[0]
    assert sent["output"] == "HDMI-A-1"


async def test_set_geometry_unknown_window_translates(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={"ok": False, "error": "unknown_window", "id": "w-1"}
    )
    with pytest.raises(UnknownWindow):
        await b.set_geometry("w-1", Geometry(0, 0, 100, 100))


async def test_set_state_fullscreen_uses_batch(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.set_state("w-1", WindowState.FULLSCREEN)
    sent = b._service.execute.await_args.args[0]
    assert "batch" in sent
    ops = [sub["op"] for sub in sent["batch"]]
    assert ops == ["setMinimized", "setFullScreen"]
    assert sent["batch"][1]["value"] is True


async def test_set_state_maximized_clears_fullscreen_and_minimized(
    started_backend: Any,
) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.set_state("w-1", WindowState.MAXIMIZED)
    sent = b._service.execute.await_args.args[0]
    ops = [sub["op"] for sub in sent["batch"]]
    assert ops == ["setMinimized", "setFullScreen", "setMaximizeMode"]
    last = sent["batch"][-1]
    assert last["vertical"] is True and last["horizontal"] is True


async def test_set_state_minimized_is_single_op(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.set_state("w-1", WindowState.MINIMIZED)
    sent = b._service.execute.await_args.args[0]
    assert sent["op"] == "setMinimized"
    assert sent["value"] is True


async def test_set_state_normal_clears_everything(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.set_state("w-1", WindowState.NORMAL)
    sent = b._service.execute.await_args.args[0]
    ops = [sub["op"] for sub in sent["batch"]]
    assert ops == ["setFullScreen", "setMinimized", "setMaximizeMode"]
    last = sent["batch"][-1]
    assert last["vertical"] is False and last["horizontal"] is False


async def test_set_state_unknown_window_translates(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={"ok": False, "error": "unknown_window", "id": "w-1"}
    )
    with pytest.raises(UnknownWindow):
        await b.set_state("w-1", WindowState.FULLSCREEN)


async def test_close_window_dispatches_close_op(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(return_value={"ok": True})
    await b.close_window("w-1")
    sent = b._service.execute.await_args.args[0]
    assert sent == {"op": "closeWindow", "id": "w-1"}


async def test_close_window_unknown_translates(started_backend: Any) -> None:
    b = await started_backend()
    assert b._service is not None
    b._service.execute = AsyncMock(
        return_value={"ok": False, "error": "unknown_window", "id": "w-1"}
    )
    with pytest.raises(UnknownWindow):
        await b.close_window("w-1")


async def test_queries_require_connection() -> None:
    b = KWinBackend()
    with pytest.raises(BackendDisconnected):
        await b.list_windows()
    with pytest.raises(BackendDisconnected):
        await b.get_window("x")
    with pytest.raises(BackendDisconnected):
        await b.list_outputs()
    with pytest.raises(BackendDisconnected):
        await b.current_desktop()
    with pytest.raises(BackendDisconnected):
        await b.desktop_count()


# ── Event routing ─────────────────────────────────────────────────────────


def _drive_events() -> KWinBackend:
    """Backend without start(); we exercise only the EventSink surface."""
    return KWinBackend()


def test_on_window_added_emits_window_opened_and_geometry() -> None:
    b = _drive_events()
    opened: list[str] = []
    geom: list[str] = []
    b.window_opened.connect(lambda info: opened.append(info.id))
    b.geometry_changed.connect(lambda wid, _g, _m, _d: geom.append(wid))
    b.on_window_added(
        {
            "id": "w-1",
            "app_id": "firefox",
            "title": "",
            "type": "normal",
            "state": "normal",
            "x": 10,
            "y": 20,
            "w": 300,
            "h": 400,
            "output": "HDMI-A-1",
            "desktop": 0,
        }
    )
    assert opened == ["w-1"]
    assert geom == ["w-1"]
    QCoreApplication.processEvents()


def test_on_window_removed_emits_window_closed() -> None:
    b = _drive_events()
    closed: list[str] = []
    b.window_closed.connect(lambda wid: closed.append(wid))
    b.on_window_removed({"id": "w-gone"})
    assert closed == ["w-gone"]


def test_on_window_removed_ignores_missing_id() -> None:
    b = _drive_events()
    closed: list[str] = []
    b.window_closed.connect(lambda wid: closed.append(wid))
    b.on_window_removed({"not-id": "…"})
    assert closed == []


def test_on_window_geometry_changed_skips_no_op_updates() -> None:
    b = _drive_events()
    geom: list[str] = []
    b.geometry_changed.connect(lambda wid, _g, _m, _d: geom.append(wid))
    p = {
        "id": "w-1",
        "x": 0,
        "y": 0,
        "w": 100,
        "h": 100,
        "output": "HDMI-A-1",
        "desktop": 0,
        "type": "normal",
        "state": "normal",
    }
    b.on_window_geometry_changed(p)
    b.on_window_geometry_changed(p)  # identical geometry — no second signal
    assert geom == ["w-1"]


def test_on_window_properties_changed_emits_window_changed() -> None:
    b = _drive_events()
    changed: list[WindowType] = []
    b.window_changed.connect(lambda info: changed.append(info.type))
    b.on_window_properties_changed(
        {
            "id": "w-1",
            "type": "dialog",
            "state": "normal",
            "x": 0,
            "y": 0,
            "w": 100,
            "h": 100,
            "output": "",
            "desktop": 0,
        }
    )
    assert changed == [WindowType.DIALOG]


_EDITOR = {
    "id": "w-1", "app_id": "editor", "title": "old", "type": "normal",
    "state": "normal", "x": 0, "y": 0, "w": 100, "h": 100,
    "output": "HDMI-A-1", "desktop": 0,
}


def _log_changes(b: KWinBackend) -> list[object]:
    seen: list[object] = []
    b.window_changed.connect(lambda info: seen.append((info.title, info.state)))
    b.geometry_changed.connect(lambda _wid, g, _m, d: seen.append((g.x, d)))
    return seen


def test_a_property_change_sent_with_a_move_is_still_reported() -> None:
    """The script sends both events from one snapshot, the move first. The
    property change goes out first, so the move is recorded for the new title."""
    b = _drive_events()
    b.on_window_added(_EDITOR)
    seen = _log_changes(b)
    after = {**_EDITOR, "x": 50, "title": "new", "state": "maximized"}
    b.on_window_geometry_changed(after)
    b.on_window_properties_changed(after)
    assert seen == [("new", WindowState.MAXIMIZED), (50, 0)]


def test_a_move_to_another_desktop_alone_is_a_placement() -> None:
    """The script sends it as a property change; only geometry_changed is recorded."""
    b = _drive_events()
    b.on_window_added(_EDITOR)
    seen = _log_changes(b)
    b.on_window_properties_changed({**_EDITOR, "desktop": 2})
    assert seen == [(0, 2)]


async def test_a_query_does_not_hide_a_change_still_on_its_way() -> None:
    b = _drive_events()
    b.on_window_added(_EDITOR)
    seen = _log_changes(b)
    after = {**_EDITOR, "title": "new"}

    async def answer(op: dict[str, Any], **_: Any) -> dict[str, Any]:
        return {"window": after, "windows": [after]}

    b._call = answer  # type: ignore[assignment]
    await b.list_windows()
    await b.get_window("w-1")
    await b.get_active_window()
    b.on_window_properties_changed(after)
    assert seen == [("new", WindowState.NORMAL)]


async def test_on_outputs_changed_reconciles_added_changed_removed(
    wayland_env: None,
    _bus_setup: AsyncMock,
    _scripting: MagicMock,
    _installer: Any,
    _ready_service: list[PerchKWin1],
    _mock_run_script: AsyncMock,
    _mock_unload_script: AsyncMock,
) -> None:
    added: list[OutputInfo] = []
    changed: list[OutputInfo] = []
    removed: list[str] = []
    b = KWinBackend(
        bus_setup=_bus_setup,
        scripting_factory=AsyncMock(return_value=_scripting),
        script_installer=_installer,
    )
    b.output_added.connect(lambda info: added.append(info))
    b.output_changed.connect(lambda info: changed.append(info))
    b.output_removed.connect(lambda name: removed.append(name))
    await b.start()

    assert b._service is not None
    # Seed: 2 outputs on first query.
    b._service.execute = AsyncMock()  # type: ignore[method-assign]
    b._service.execute.side_effect = [
        {
            "ok": True,
            "outputs": [
                {
                    "name": "A",
                    "x": 0,
                    "y": 0,
                    "w": 100,
                    "h": 100,
                    "scale": 1.0,
                    "refresh_mhz": 60000,
                },
                {
                    "name": "B",
                    "x": 100,
                    "y": 0,
                    "w": 100,
                    "h": 100,
                    "scale": 1.0,
                    "refresh_mhz": 60000,
                },
            ],
        },
        # After OutputsChanged: A moved, B gone, C new.
        {
            "ok": True,
            "outputs": [
                {
                    "name": "A",
                    "x": 0,
                    "y": 0,
                    "w": 200,
                    "h": 200,
                    "scale": 1.0,
                    "refresh_mhz": 60000,
                },
                {
                    "name": "C",
                    "x": 200,
                    "y": 0,
                    "w": 100,
                    "h": 100,
                    "scale": 1.0,
                    "refresh_mhz": 60000,
                },
            ],
        },
    ]
    await b.list_outputs()  # seed the cache

    b.on_outputs_changed()
    # Background task; drain it.
    pending = [t for t in b._feed.tasks]
    for t in pending:
        await t

    assert [o.name for o in added] == ["C"]
    assert [o.name for o in changed] == ["A"]
    assert removed == ["B"]


def test_on_script_ready_only_logs() -> None:
    """ScriptReady sets the service event; backend side only logs."""
    b = _drive_events()
    b.on_script_ready({"version": "1.0.0"})  # must not raise


def test_malformed_window_payloads_do_not_raise() -> None:
    b = _drive_events()
    # Missing 'id' key → decode_window_info raises KeyError → we swallow.
    b.on_window_added({"no-id": "…"})
    b.on_window_geometry_changed({"no-id": "…"})
    b.on_window_properties_changed({"no-id": "…"})


# ── Capabilities ──────────────────────────────────────────────────────────


def test_capabilities_match_doc() -> None:
    b = KWinBackend()
    caps = b.capabilities
    assert caps.can_set_position is True
    # can_preplace_windows is False since M9.f.15: the keepAbove dance
    # left windows stuck on top, and nothing else places before the
    # first paint (docs/05 §Placing a window as it opens).
    assert caps.can_preplace_windows is False
    assert caps.can_register_hotkeys is True
    assert "Plasma" in caps.notes
    assert "KGlobalAccel" in caps.notes


# ── Caller pinning on the session bus (PERC-0050) ─────────────────────────
def test_service_drops_calls_from_a_foreign_sender(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service is on the session bus, so any same-UID peer can call it.

    The script runs inside KWin, so only KWin's connection is accepted.
    """
    from perch.backend.kwin import service as service_mod

    class _Sink:
        def __init__(self) -> None:
            self.added: list[dict[str, Any]] = []

        def on_window_added(self, data: dict[str, Any]) -> None:
            self.added.append(data)

        def __getattr__(self, _name: str) -> Any:
            return lambda *a, **kw: None

    sink = _Sink()
    service = service_mod.PerchKWin1(cast(Any, sink))
    service.kwin_owner = ":1.42"

    monkeypatch.setattr(service_mod, "_current_sender", lambda: ":1.99")
    asyncio.run(service.WindowAdded('{"id": "w1"}'))
    assert sink.added == []
    assert service.counters.foreign_calls == 1

    monkeypatch.setattr(service_mod, "_current_sender", lambda: ":1.42")
    asyncio.run(service.WindowAdded('{"id": "w1"}'))
    assert len(sink.added) == 1


def test_service_accepts_direct_calls_with_no_message_in_flight() -> None:
    """The tests drive these methods in-process; there is no sender to
    compare, and refusing would only break the caller already inside."""
    from perch.backend.kwin import service as service_mod

    class _Sink:
        def __init__(self) -> None:
            self.added: list[dict[str, Any]] = []

        def on_window_added(self, data: dict[str, Any]) -> None:
            self.added.append(data)

        def __getattr__(self, _name: str) -> Any:
            return lambda *a, **kw: None

    sink = _Sink()
    service = service_mod.PerchKWin1(cast(Any, sink))
    service.kwin_owner = ":1.42"

    asyncio.run(service.WindowAdded('{"id": "w1"}'))
    assert len(sink.added) == 1


# ── PERC-0060: KWin restart, teardown, error taxonomy ──────────────────────


class _OwnerChanges:
    """Scripted org.kde.KWin NameOwnerChanged stream."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()

    async def __call__(self) -> Any:
        while True:
            yield await self.queue.get()


async def test_a_kwin_restart_reloads_the_script_and_reconnects(
    started_backend: Any,
    _ready_service: list[PerchKWin1],
    _mock_run_script: AsyncMock,
) -> None:
    """docs/05 promised recovery when KWin restarts; nothing listened, so
    every command then timed out while the tray still said connected."""
    changes = _OwnerChanges()
    b = await started_backend(kwin_owner_changes=changes)
    svc = _ready_service[0]
    events: list[str] = []
    b.backend_disconnected.connect(lambda r: events.append("disconnected"))
    b.backend_connected.connect(lambda: events.append("connected"))

    def _reload(*_a: Any, **_k: Any) -> Any:
        svc.script_ready.set()  # the fresh script says hello
        return (1, MagicMock())

    _mock_run_script.side_effect = _reload
    changes.queue.put_nowait((":1.10", ""))  # KWin went away
    for _ in range(5):
        await asyncio.sleep(0)
    assert events == ["disconnected"]
    with pytest.raises(BackendDisconnected):
        await b.list_windows()

    changes.queue.put_nowait(("", ":1.99"))  # KWin is back
    for _ in range(20):
        await asyncio.sleep(0)
    assert events == ["disconnected", "connected"]
    assert _mock_run_script.await_count == 2
    await b.stop()


async def test_stop_cancels_background_tasks(started_backend: Any) -> None:
    b = await started_backend(kwin_owner_changes=_OwnerChanges())
    blocker = asyncio.Event()

    async def _slow() -> None:
        await blocker.wait()

    task = asyncio.create_task(_slow())
    b._feed.tasks.add(task)
    await b.stop()
    assert task.cancelled()


async def test_start_failures_surface_as_backend_unavailable(
    wayland_env: None,
    _bus_setup: AsyncMock,
    _scripting: MagicMock,
    _ready_service: list[PerchKWin1],
    _mock_unload_script: AsyncMock,
) -> None:
    """docs/03 §Errors: backends must not raise outside the taxonomy.
    ScriptVersionMismatch (a RuntimeError) escaped start() as itself."""
    from perch.backend.kwin.install import ScriptVersionMismatch

    def _bad_install() -> Path:
        raise ScriptVersionMismatch(expected="2", found="1", target=Path("/x"))

    b = KWinBackend(
        bus_setup=_bus_setup,
        scripting_factory=AsyncMock(return_value=_scripting),
        script_installer=_bad_install,
    )
    with pytest.raises(BackendUnavailable) as info:
        await b.start()
    assert isinstance(info.value.__cause__, ScriptVersionMismatch)


# ── Batch 5 (2026-12-04): KWin trust, errors, outputs, poll loss ────────────


def _out(name: str, w: int = 100) -> dict[str, Any]:
    return {"name": name, "x": 0, "y": 0, "w": w, "h": 100, "scale": 1.0, "refresh_mhz": 60000}


def _win(wid: str, output: str = "A", **extra: Any) -> dict[str, Any]:
    return {
        "id": wid, "type": "normal", "state": "normal", "x": 0, "y": 0,
        "w": 100, "h": 100, "output": output, "desktop": 0, **extra,
    }


async def _drain(b: KWinBackend) -> None:
    for _ in range(50):
        if not b._feed.tasks:
            return
        await asyncio.gather(*list(b._feed.tasks), return_exceptions=True)


async def test_plasma_5_is_refused(
    monkeypatch: pytest.MonkeyPatch, wayland_env: None, _bus_setup: AsyncMock
) -> None:
    """PERC-0051: docs/05 promises Plasma 5 is refused; KDE_SESSION_VERSION
    was never read."""
    monkeypatch.setenv("KDE_SESSION_VERSION", "5")
    b = KWinBackend(bus_setup=_bus_setup)
    with pytest.raises(BackendUnavailable, match="Plasma 6"):
        await b.start()
    _bus_setup.assert_not_awaited()


async def test_the_service_trusts_kwins_current_connection(
    started_backend: Any, _ready_service: list[PerchKWin1]
) -> None:
    """PERC-0186: the service accepts only org.kde.KWin's owner, and follows
    it across a KWin restart."""
    changes = _OwnerChanges()
    b = await started_backend(
        kwin_owner=AsyncMock(return_value=":1.7"), kwin_owner_changes=changes
    )
    svc = _ready_service[0]
    assert svc.kwin_owner == ":1.7"
    changes.queue.put_nowait((":1.7", ""))
    for _ in range(5):
        await asyncio.sleep(0)
    # cast: mypy keeps the narrowing from the assert above across the awaits.
    assert cast(Any, svc).kwin_owner is None
    await b.stop()


async def test_backend_errors_carry_no_window_titles(started_backend: Any) -> None:
    """PERC-0186: result!r put window titles into BackendError text."""
    from perch.backend.base import BackendError

    b = await started_backend()
    b._service.execute = AsyncMock(
        return_value={"ok": False, "error": "boom", "window": {"title": "Bank - Secret"}}
    )
    with pytest.raises(BackendError) as info:
        await b.close_window("w")
    assert "Secret" not in str(info.value)
    b._service.execute = AsyncMock(return_value={"ok": True, "window": ["Bank - Secret"]})
    with pytest.raises(BackendError) as info:
        await b.get_active_window()
    assert "Secret" not in str(info.value)


async def test_every_kwin_failure_is_a_backend_error(started_backend: Any) -> None:
    """PERC-0190: the core catches only BackendError; a refused query,
    a timeout and a malformed window all escaped as other types."""
    from perch.backend.base import BackendError

    b = await started_backend()
    b._service.execute = AsyncMock(return_value={"ok": False, "error": "exception: x"})
    with pytest.raises(BackendError):
        await b.list_windows()
    b._service.execute = AsyncMock(side_effect=TimeoutError())
    with pytest.raises(BackendError):
        await b.current_desktop()
    b._service.execute = AsyncMock(return_value={"ok": True, "window": {"no-id": 1}})
    with pytest.raises(BackendError):
        await b.get_window("w")
    b._service.execute = AsyncMock(
        return_value={"ok": True, "outputs": [{**_out("A"), "scale": "x"}, _out("B")]}
    )
    assert [o.name for o in await b.list_outputs()] == ["B"]


async def test_a_command_in_flight_when_kwin_dies_ends_disconnected(
    started_backend: Any,
) -> None:
    """PERC-0190: the caller got CancelledError, and the layout stopped
    part-way with nothing logged."""
    changes = _OwnerChanges()
    b = await started_backend(kwin_owner_changes=changes)
    task = asyncio.create_task(b.list_windows())
    await asyncio.sleep(0)
    changes.queue.put_nowait((":1.10", ""))
    with pytest.raises(BackendDisconnected):
        await asyncio.wait_for(task, 1.0)
    await b.stop()


async def test_two_quick_output_changes_announce_a_new_output_once(
    started_backend: Any,
) -> None:
    """PERC-0191: each reconcile diffed against a snapshot of the shared
    cache, so two quick OutputsChanged emitted output_added twice."""
    b = await started_backend()
    added: list[str] = []
    b.output_added.connect(lambda info: added.append(info.name))

    async def _execute(_cmd: Any, timeout: float = 0) -> Any:
        await asyncio.sleep(0.01)
        return {"ok": True, "outputs": answer}

    answer = [_out("A")]
    b._service.execute = _execute
    await b.list_outputs()
    answer = [_out("A"), _out("C")]
    b.on_outputs_changed()
    b.on_outputs_changed()
    await _drain(b)
    assert added == ["C"]


async def test_a_refresh_before_the_reconcile_does_not_hide_a_new_output(
    started_backend: Any,
) -> None:
    """PERC-0191: any list_outputs call (set_geometry makes one) rewrote
    the cache the reconcile diffed against."""
    b = await started_backend()
    added: list[str] = []
    b.output_added.connect(lambda info: added.append(info.name))
    answers = iter([[_out("A")], [_out("A"), _out("C")], [_out("A"), _out("C")]])
    b._service.execute = AsyncMock(
        side_effect=lambda *_a, **_k: {"ok": True, "outputs": next(answers)}
    )
    await b.list_outputs()
    await b.list_outputs()  # someone else refreshes first
    b.on_outputs_changed()
    await _drain(b)
    assert added == ["C"]


async def test_a_window_on_a_new_output_waits_for_that_output(
    started_backend: Any,
) -> None:
    """PERC-0191 / docs/03 §Event ordering: output events come before window
    events that name the output."""
    b = await started_backend()
    order: list[str] = []
    b.output_added.connect(lambda info: order.append(f"output {info.name}"))
    b.geometry_changed.connect(lambda wid, _g, m, _d: order.append(f"window {m}"))
    answers = iter([[_out("A")], [_out("A"), _out("C")]])
    b._service.execute = AsyncMock(
        side_effect=lambda *_a, **_k: {"ok": True, "outputs": next(answers)}
    )
    await b.list_outputs()
    b.on_window_geometry_changed(_win("w-1", output="C"))
    await _drain(b)
    assert order == ["output C", "window C"]


async def test_a_script_that_stops_polling_is_reloaded(
    started_backend: Any,
    _ready_service: list[PerchKWin1],
    _mock_run_script: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0192: only a KWin owner change was watched, so a script whose
    poll chain broke left Perch saying connected while nothing worked."""
    import perch.backend.kwin.backend as backend_mod

    monkeypatch.setattr(backend_mod, "POLL_WATCHDOG_S", 0.05, raising=False)
    b = await started_backend(kwin_owner_changes=_OwnerChanges())
    svc = _ready_service[0]
    events: list[str] = []
    b.backend_disconnected.connect(lambda _r: events.append("disconnected"))
    b.backend_connected.connect(lambda: events.append("connected"))

    def _reload(*_a: Any, **_k: Any) -> Any:
        svc.script_ready.set()
        return (1, MagicMock())

    _mock_run_script.side_effect = _reload
    for _ in range(40):
        await asyncio.sleep(0.01)
        if events == ["disconnected", "connected"]:
            break
    assert events[:2] == ["disconnected", "connected"]
    await b.stop()


def test_no_window_events_after_a_window_closes() -> None:
    """PERC-0193 / docs/03: window_closed is terminal; a late geometry or
    property report re-created the window."""
    b = _drive_events()
    seen: list[str] = []
    b.geometry_changed.connect(lambda wid, *_a: seen.append(f"geom {wid}"))
    b.window_changed.connect(lambda info: seen.append(f"props {info.id}"))
    b.on_window_added(_win("w-1"))
    seen.clear()
    b.on_window_removed({"id": "w-1"})
    b.on_window_geometry_changed(_win("w-1", x=5))
    b.on_window_properties_changed(_win("w-1", title="t"))
    assert seen == []
    assert "w-1" not in b._feed.windows


async def test_stop_releases_the_bus_name(
    wayland_env: None,
    _scripting: MagicMock,
    _installer: Any,
    _ready_service: list[PerchKWin1],
    _mock_run_script: AsyncMock,
    _mock_unload_script: AsyncMock,
) -> None:
    """PERC-0194 / docs/05 §Lifecycle 2c: stop() never released the name."""
    release = AsyncMock()
    b = KWinBackend(
        bus_setup=AsyncMock(return_value=release),
        scripting_factory=AsyncMock(return_value=_scripting),
        script_installer=_installer,
    )
    await b.start()
    await b.stop()
    release.assert_awaited_once()


async def test_the_window_cache_forgets_closed_and_lost_windows(
    started_backend: Any,
) -> None:
    """PERC-0194: list_windows only added, and KWin loss kept every entry."""
    changes = _OwnerChanges()
    b = await started_backend(kwin_owner_changes=changes)
    b.on_window_added(_win("old"))
    b._service.execute = AsyncMock(return_value={"ok": True, "windows": [_win("w1")]})
    await b.list_windows()
    assert set(b._feed.windows) == {"w1"}
    changes.queue.put_nowait((":1.10", ""))
    for _ in range(5):
        await asyncio.sleep(0)
    assert b._feed.windows == {}
    await b.stop()


def test_an_unchanged_property_report_is_not_repeated() -> None:
    """PERC-0230: every property signal re-emitted window_changed."""
    b = _drive_events()
    changed: list[str] = []
    b.window_changed.connect(lambda info: changed.append(info.id))
    b.on_window_properties_changed(_win("w-1", title="a"))
    b.on_window_properties_changed(_win("w-1", title="a"))
    assert changed == ["w-1"]
