"""Live tests of SwayBackend against a headless Sway
(tests/backend/live_wayland.py), through the real i3ipc client."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from perch.backend import BackendDisconnected
from perch.backend.sway import SwayBackend
from perch.backend.types import Geometry

from .. import live_wayland

pytestmark = pytest.mark.sway

pytest.importorskip("i3ipc", reason="the sway extra (i3ipc) is not installed")


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """SwayBackend is a QObject; signals need a QApplication."""


@pytest.fixture
def sway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[live_wayland.Session]:
    with live_wayland.sway(tmp_path) as session:
        session.apply(monkeypatch)
        yield session


def _views(session: live_wayland.Session) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []

    def walk(node: dict[str, object]) -> None:
        if node.get("pid"):
            found.append(node)
        for child in [*node.get("nodes", []), *node.get("floating_nodes", [])]:  # type: ignore[misc]
            walk(child)

    walk(json.loads(session.run("swaymsg", "-t", "get_tree", "-r")))
    return found


async def _open(session: live_wayland.Session, count: int) -> list[str]:
    session.spawn("weston-terminal")
    for _ in range(100):
        views = _views(session)
        if len(views) >= count:
            return [str(v["id"]) for v in views]
        await asyncio.sleep(0.05)
    raise TimeoutError("weston-terminal never mapped")


def test_floating_windows_are_listed_and_move(sway: live_wayland.Session) -> None:
    """PERC-0217: leaves() dropped every floating window, the only kind
    Perch can place on Sway."""

    async def run() -> None:
        b = SwayBackend()
        await b.start()
        try:
            (wid,) = await _open(sway, 1)
            await b.list_windows()  # Perch sees it tiled first
            # A title bar, so the outer edge and Sway's rect differ.
            sway.run("swaymsg", f"[con_id={wid}] floating enable, border normal 2")
            await b.set_geometry(wid, Geometry(100, 80, 400, 300))
            got = await b.get_window(wid)
            assert (got.geometry.x, got.geometry.y) == (100, 80)
            assert wid in {w.id for w in await b.list_windows()}
            # Restoring what was read leaves the window where it is.
            await b.set_geometry(wid, got.geometry)
            assert (await b.get_window(wid)).geometry == got.geometry
        finally:
            await b.stop()

    asyncio.run(run())


def test_a_tiled_window_still_changes_workspace(sway: live_wayland.Session) -> None:
    """PERC-0217: ``move position`` failed on a tiled window after the
    workspace move had already happened, so the call raised half-done."""

    async def run() -> None:
        b = SwayBackend()
        await b.start()
        try:
            (wid,) = await _open(sway, 1)
            await b.set_geometry(wid, Geometry(100, 80, 400, 300), desktop=2)
            assert (await b.get_window(wid)).desktop == 2
            assert await b.desktop_count() == 3
            assert await b.current_desktop() == 0
        finally:
            await b.stop()

    asyncio.run(run())


def test_outputs_report_their_refresh(sway: live_wayland.Session) -> None:
    """PERC-0236: current_mode is an OutputMode object, so .get() raised."""

    async def run() -> None:
        b = SwayBackend()
        await b.start()
        try:
            (out,) = await b.list_outputs()
            assert out.name == "HEADLESS-1"
            assert out.refresh_mhz > 1000  # Sway reports mHz: 60 Hz is 60000
        finally:
            await b.stop()

    asyncio.run(run())


def test_stop_closes_the_connection_and_losing_sway_disconnects(
    sway: live_wayland.Session,
) -> None:
    """PERC-0236: stop() left both sockets open; PERC-0217: Sway exiting
    went unnoticed."""

    async def run() -> None:
        b = SwayBackend()
        await b.start()
        conn = b._conn
        await b.stop()
        assert conn is not None
        assert conn._cmd_socket.fileno() == -1 and conn._sub_socket.fileno() == -1

        b = SwayBackend()
        reasons: list[str] = []
        b.backend_disconnected.connect(reasons.append)
        await b.start()
        try:
            # swaymsg exits non-zero: Sway is gone before it replies.
            subprocess.run(["swaymsg", "exit"], env=sway.env, check=False, timeout=10)
            await asyncio.sleep(0.5)
            with pytest.raises(BackendDisconnected):
                await b.list_outputs()
            assert len(reasons) == 1
        finally:
            await b.stop()

    asyncio.run(run())
