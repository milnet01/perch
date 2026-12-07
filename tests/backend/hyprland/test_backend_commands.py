"""HyprlandBackend against the fake Hyprland: the commands it sends, the
events it turns into signals, desktops and errors (PERC-0045, PERC-0215,
PERC-0216, PERC-0226)."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from perch.backend import BackendError, BackendUnavailable
from perch.backend.hyprland import HyprlandBackend
from perch.backend.types import Geometry, WindowState

from ..fakes import hyprland as fake

WID = "0x5a1c3e2f9b10"


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """HyprlandBackend is a QObject; signals need a QApplication."""


@pytest.fixture
def replies(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """The fake's replies, editable per test."""
    mine = copy.deepcopy(fake.REPLIES)
    monkeypatch.setattr(fake, "REPLIES", mine)
    return mine


@asynccontextmanager
async def _started(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[HyprlandBackend]:
    async with fake.serve(monkeypatch, tmp_path):
        b = HyprlandBackend()
        await b.start()
        fake.REQUESTS.clear()
        try:
            yield b
        finally:
            await b.stop()


def _dispatches() -> list[str]:
    return [r.removeprefix("dispatch ") for r in fake.REQUESTS if r.startswith("dispatch ")]


def test_a_window_reports_its_monitor_by_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            assert (await b.get_window(WID)).monitor == "DP-1"

    asyncio.run(run())


def test_set_geometry_names_the_window_in_one_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    """moveactive / resizeactive / movewindow mon: act on the focused window
    whatever selector follows them (PERC-0045)."""

    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            await b.set_geometry(WID, Geometry(50, 60, 800, 600), monitor="DP-1", desktop=2)
            assert _dispatches() == [
                f"movetoworkspacesilent 3,address:{WID}",
                f"resizewindowpixel exact 800 600,address:{WID}",
                f"movewindowpixel exact 50 60,address:{WID}",
            ]
            # One hyprctl process for all three, and no refetch of clients.
            assert "j/clients" not in fake.REQUESTS

    asyncio.run(run())


def test_a_monitor_move_joins_that_monitors_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            await b.set_geometry(WID, Geometry(0, 0, 800, 600), monitor="DP-1")
            assert _dispatches()[0] == f"movetoworkspacesilent 1,address:{WID}"

    asyncio.run(run())


def test_states_target_the_window_and_hand_focus_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    """``fullscreen`` toggled the focused window; MAXIMIZED raised although
    Hyprland has it (PERC-0045)."""
    replies["activewindow"] = {"address": "0xfocused"}

    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            for state, level in (
                (WindowState.MAXIMIZED, 1),
                (WindowState.FULLSCREEN, 2),
                (WindowState.NORMAL, 0),
            ):
                fake.REQUESTS.clear()
                await b.set_state(WID, state)
                assert _dispatches() == [
                    f"focuswindow address:{WID}",
                    f"fullscreenstate {level} {level} set",
                    "focuswindow address:0xfocused",
                ]

    asyncio.run(run())


def test_lua_hyprland_gets_lua_commands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    """Hyprland 0.57 takes only Lua after ``dispatch``."""
    replies["version"] = {"version": "0.57.2", "tag": "v0.57.2"}

    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            assert b._cmd_move(WID, 5, 6) == (
                f'hl.dsp.window.move({{ x = 5, y = 6, window = "address:{WID}" }})'
            )
            assert b._cmd_workspace(WID, "special") == (
                'hl.dsp.window.move({ workspace = "special", follow = false, '
                f'window = "address:{WID}" }})'
            )

    asyncio.run(run())


def test_an_error_in_a_batch_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            monkeypatch.setattr(fake, "_DISPATCHERS", frozenset({"closewindow"}))
            with pytest.raises(BackendError):
                await b.set_geometry(WID, Geometry(0, 0, 100, 100))

    asyncio.run(run())


def test_desktops_count_to_the_highest_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    """Workspaces 1 and 3 are three desktops, as desktop = id - 1 everywhere
    else (PERC-0216)."""
    replies["workspaces"] = [{"id": 1, "name": "1"}, {"id": 3, "name": "3"}]
    replies["activeworkspace"] = {"id": 3, "name": "3"}

    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            assert await b.desktop_count() == 3
            assert await b.current_desktop() == 2

    asyncio.run(run())


def test_an_unreadable_version_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    replies["version"] = {"version": "git", "tag": "unknown"}

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            with pytest.raises(BackendUnavailable, match="version"):
                await HyprlandBackend().start()

    asyncio.run(run())


def test_primary_is_the_lowest_monitor_id_not_the_focused_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    first = replies["monitors"][0]  # type: ignore[index]
    second = {**first, "id": 1, "name": "HDMI-A-1", "x": 2560, "focused": True}
    first["focused"] = False
    replies["monitors"] = [second, first]

    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            primary = {o.name: o.is_primary for o in await b.list_outputs()}
            assert primary == {"DP-1": True, "HDMI-A-1": False}

    asyncio.run(run())


def test_invalid_json_errors_carry_no_window_titles(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            with pytest.raises(BackendError) as err:
                await b._run_hyprctl_json("nosuchquery")
            assert "unknown request" not in str(err.value)

    asyncio.run(run())


async def _send(b: HyprlandBackend, lines: list[str]) -> None:
    for line in lines:
        b._dispatch_event_line(line)
    for _ in range(100):
        await asyncio.sleep(0.01)
        if not b._bg_tasks:
            return


def test_focus_events_start_no_process_and_bursts_coalesce(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    """Every event started a ``hyprctl -j clients``, focus changes
    included (PERC-0226)."""

    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            await _send(b, ["activewindow>>firefox,Mozilla Firefox",
                            "activewindowv2>>5a1c3e2f9b10", "workspace>>2"])
            assert fake.REQUESTS == []
            await _send(b, [f"windowtitle>>{WID[2:]}"] * 10)
            assert 1 <= fake.REQUESTS.count("j/clients") <= 2

    asyncio.run(run())


def test_a_query_between_events_does_not_hide_a_new_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    """The event diff shared _windows with the queries, so a list_windows in
    between swallowed window_opened (PERC-0216)."""

    async def run() -> None:
        async with _started(monkeypatch, tmp_path) as b:
            opened: list[str] = []
            b.window_opened.connect(lambda info: opened.append(info.id))
            new = {**replies["clients"][0], "address": "0xnew"}  # type: ignore[index]
            replies["clients"] = [*replies["clients"], new]  # type: ignore[misc]
            await b.list_windows()
            await _send(b, ["openwindow>>new,1,app,App"])
            assert opened == ["0xnew"]

    asyncio.run(run())


def test_stop_after_the_event_socket_closed_releases_everything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, replies: dict[str, object]
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = HyprlandBackend()
            reasons: list[str] = []
            b.backend_disconnected.connect(reasons.append)
            await b.start()
            assert b._event_task is not None
            b._event_task.cancel()
            b._connected = False  # as the event loop leaves it at EOF
            writer = b._event_writer
            await b.stop()
            assert b._event_writer is None and writer is not None and writer.is_closing()
            assert reasons == []

    asyncio.run(run())
