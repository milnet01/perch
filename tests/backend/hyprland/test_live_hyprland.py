"""Live tests of HyprlandBackend on a real Hyprland (nested in a headless
GNOME Shell, tests/backend/live_wayland.py). The installed Hyprland decides
which command language runs: Lua from 0.57, the older one before it."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from perch.backend.hyprland import HyprlandBackend
from perch.backend.types import Geometry, WindowInfo, WindowState

from .. import live_wayland

pytestmark = pytest.mark.hyprland


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """HyprlandBackend is a QObject; signals need a QApplication."""


@pytest.fixture
def hypr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[live_wayland.Session]:
    with live_wayland.hyprland(tmp_path, "lua") as session:
        session.apply(monkeypatch)
        yield session


def _clients(session: live_wayland.Session) -> list[dict[str, object]]:
    return json.loads(session.run("hyprctl", "-j", "clients"))  # type: ignore[no-any-return]


async def _two_windows(session: live_wayland.Session) -> tuple[str, str]:
    """Open two terminals; answer (the unfocused one, the focused one)."""
    for _ in range(2):
        before = len(_clients(session))
        session.spawn("weston-terminal")
        for _ in range(100):
            if len(_clients(session)) > before:
                break
            await asyncio.sleep(0.05)
    focused = json.loads(session.run("hyprctl", "-j", "activewindow"))["address"]
    other = next(c["address"] for c in _clients(session) if c["address"] != focused)
    return str(other), str(focused)


async def _until(
    b: HyprlandBackend, wid: str, check: Callable[[WindowInfo], bool]
) -> WindowInfo:
    info = None
    for _ in range(50):
        info = next(w for w in await b.list_windows() if w.id == wid)
        if check(info):
            return info
        await asyncio.sleep(0.1)
    assert info is not None
    return info


def test_commands_move_the_named_window_not_the_focused_one(
    hypr: live_wayland.Session,
) -> None:
    """PERC-0045: every geometry command went to the focused window."""

    async def run() -> None:
        b = HyprlandBackend()
        await b.start()
        try:
            target, focused = await _two_windows(hypr)
            hypr.run("hyprctl", "dispatch",
                     f'hl.dsp.window.float({{ action = "set", window = "address:{target}" }})')
            # Floating the target re-tiles the other window; settle first.
            await asyncio.sleep(0.5)
            focused_before = await b.get_window(focused)
            await b.set_geometry(target, Geometry(40, 30, 300, 200))
            got = await _until(b, target, lambda i: (i.geometry.x, i.geometry.y) == (40, 30))
            assert (got.geometry.x, got.geometry.y) == (40, 30)
            # The terminal rounds its size to whole character cells.
            assert abs(got.geometry.w - 300) < 20 and abs(got.geometry.h - 200) < 20
            assert (await b.get_window(focused)).geometry == focused_before.geometry

            for state in (WindowState.MAXIMIZED, WindowState.FULLSCREEN, WindowState.NORMAL):
                await b.set_state(target, state)
                reached = await _until(b, target, lambda i, s=state: i.state is s)  # type: ignore[misc]
                assert reached.state is state
                assert (await b.get_window(focused)).state is WindowState.NORMAL

            await b.set_state(target, WindowState.MINIMIZED)
            got = await _until(b, target, lambda i: i.state is WindowState.MINIMIZED)
            assert got.state is WindowState.MINIMIZED
        finally:
            await b.stop()

    asyncio.run(run())


def test_windows_name_their_monitor_and_open_as_events(hypr: live_wayland.Session) -> None:
    """PERC-0215: the monitor came back empty, Hyprland sending its id."""

    async def run() -> None:
        b = HyprlandBackend()
        opened: list[WindowInfo] = []
        b.window_opened.connect(opened.append)
        await b.start()
        try:
            outputs = [o.name for o in await b.list_outputs()]
            assert outputs and outputs[0].startswith("WAYLAND-")
            hypr.spawn("weston-terminal")
            for _ in range(100):
                if opened:
                    break
                await asyncio.sleep(0.05)
            assert len(opened) == 1
            assert opened[0].monitor == outputs[0]
        finally:
            await b.stop()

    asyncio.run(run())
