"""SwayBackend against the fake i3ipc: floating windows, what set_geometry
sends, desktops and outputs (PERC-0217, PERC-0226, PERC-0236)."""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path
from typing import Any

import pytest

from perch.backend import BackendDisconnected
from perch.backend.sway import SwayBackend
from perch.backend.types import Geometry

from ..fakes import sway as fake

FLOATING = {
    "id": 9, "type": "floating_con", "name": "Calculator", "app_id": "calc", "pid": 77,
    "rect": {"x": 300, "y": 200, "width": 400, "height": 300},
    "nodes": [], "floating_nodes": [],
}


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """SwayBackend is a QObject; signals need a QApplication."""


@pytest.fixture
def tree(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    mine = copy.deepcopy(fake.TREE)
    mine["nodes"][1]["nodes"][0]["floating_nodes"] = [FLOATING]
    monkeypatch.setattr(fake, "TREE", mine)
    return mine


async def _started(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SwayBackend:
    b = SwayBackend()
    await b.start()
    return b


def test_floating_windows_are_listed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tree: dict[str, Any]
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = await _started(monkeypatch, tmp_path)
            assert {w.id for w in await b.list_windows()} == {"7", "9"}

    asyncio.run(run())


def test_set_geometry_commands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tree: dict[str, Any]
) -> None:
    """A floating window is resized then placed; a tiled one only changes
    workspace. Commands are ";"-separated, each with its criteria."""

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = await _started(monkeypatch, tmp_path)
            assert b._conn is not None
            commands: list[str] = b._conn.commands
            await b.set_geometry("9", Geometry(10, 20, 300, 200), desktop=1)
            assert commands[-1] == (
                "[con_id=9] move container to workspace number 2; "
                "[con_id=9] resize set 300px 200px; [con_id=9] move position 10px 20px"
            )
            await b.set_geometry("7", Geometry(10, 20, 300, 200), desktop=1)
            assert commands[-1] == "[con_id=7] move container to workspace number 2"

    asyncio.run(run())


def test_geometry_includes_the_title_bar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tree: dict[str, Any]
) -> None:
    """Sway's rect leaves the title bar out, but move position places the
    outer edge: a restore moved the window down by its title bar."""
    FLOAT = tree["nodes"][1]["nodes"][0]["floating_nodes"][0]
    FLOAT["rect"] = {"x": 100, "y": 106, "width": 404, "height": 279}
    FLOAT["deco_rect"] = {"x": 100, "y": 80, "width": 404, "height": 26}

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = await _started(monkeypatch, tmp_path)
            assert (await b.get_window("9")).geometry == Geometry(100, 80, 404, 305)

    asyncio.run(run())


def test_desktops_follow_workspace_numbers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(fake, "WORKSPACES", [
        {"num": 1, "name": "1", "focused": False, "visible": False, "output": "DP-1"},
        {"num": 4, "name": "4", "focused": True, "visible": True, "output": "DP-1"},
    ])

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = await _started(monkeypatch, tmp_path)
            assert await b.desktop_count() == 4
            assert await b.current_desktop() == 3

    asyncio.run(run())


def test_refresh_is_read_from_the_output_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = await _started(monkeypatch, tmp_path)
            (out,) = await b.list_outputs()
            assert out.refresh_mhz == 59951

    asyncio.run(run())


def test_the_first_output_is_primary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Sway has no primary output, so ``monitor = "primary"`` needs a stand-in."""

    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = await _started(monkeypatch, tmp_path)
            (out,) = await b.list_outputs()
            assert out.is_primary is True

    asyncio.run(run())


def test_a_lost_connection_disconnects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def run() -> None:
        async with fake.serve(monkeypatch, tmp_path):
            b = await _started(monkeypatch, tmp_path)
            reasons: list[str] = []
            b.backend_disconnected.connect(reasons.append)

            async def gone(self: object) -> object:
                raise ConnectionResetError("sway exited")

            monkeypatch.setattr(fake.Connection, "get_outputs", gone)
            with pytest.raises(BackendDisconnected):
                await b.list_outputs()
            assert len(reasons) == 1

    asyncio.run(run())
