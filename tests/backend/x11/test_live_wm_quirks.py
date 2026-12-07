"""Live tests of the X11 window-manager workarounds (docs/04 §Edge cases,
§WM quirks), each against the WM it is for.

i3 runs under ``i3_display``. Electron and Steam are stood in for by a
window this test creates, under Openbox: neither app is needed to show
what Perch does with the window it would make.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

import pytest
from PySide6.QtCore import QCoreApplication
from Xlib import X
from Xlib import display as _display

from perch.backend.types import Geometry, WindowInfo
from perch.backend.x11 import X11Backend

from .test_live_openbox import _poll_window, _pump_until

if TYPE_CHECKING:
    from Xlib.xobject.drawable import Window

pytestmark = pytest.mark.x11


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """X11Backend is a QObject; signals need a QApplication."""


def _client_window(
    d: _display.Display, wm_class: tuple[str, str] | None, name: str
) -> Window:
    """Map a 300x200 window from the test's own connection."""
    win = d.screen().root.create_window(
        50, 50, 300, 200, 0, d.screen().root_depth, event_mask=X.StructureNotifyMask
    )
    if wm_class is not None:
        win.set_wm_class(*wm_class)
    win.set_wm_name(name)
    win.map()
    d.flush()
    return win


def test_i3_moves_floating_windows_and_leaves_tiled_ones(i3_display: str) -> None:
    async def run() -> None:
        b = X11Backend(display_name=i3_display)
        opened: dict[str, WindowInfo] = {}
        b.window_opened.connect(lambda info: opened.setdefault(info.wm_class, info))
        await b.start()
        client = _display.Display(i3_display)
        try:
            _client_window(client, ("tiled", "Tiled"), "tiled")
            _client_window(client, ("floatme", "FloatMe"), "floating")
            await _pump_until(lambda: len(opened) == 2, duration_s=10.0)
            tiled, floating = opened["Tiled"], opened["FloatMe"]

            # The WM is recognised, so the tiled window gets no move.
            assert getattr(b, "_wm_name", "") == "i3"

            target = Geometry(400, 300, 500, 400)
            await b.set_geometry(floating.id, target)
            await b.set_geometry(tiled.id, target)
            got = await _poll_window(b, floating.id, lambda i: i.geometry == target)
            assert got.geometry == target

            await _pump_until(None, duration_s=0.5)
            assert (await b.get_window(tiled.id)).geometry == tiled.geometry
        finally:
            client.close()
            await b.stop()

    asyncio.run(run())


def test_a_window_setting_wm_class_late_opens_with_it(openbox_display: str) -> None:
    """Electron's way: map first, set WM_CLASS a moment later."""

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        opened: list[WindowInfo] = []
        b.window_opened.connect(opened.append)
        await b.start()
        client = _display.Display(openbox_display)
        try:
            win = _client_window(client, None, "late")
            t0 = time.monotonic()
            while time.monotonic() - t0 < 0.6:
                QCoreApplication.processEvents()
                await asyncio.sleep(0.05)
            win.set_wm_class("lateapp", "LateApp")
            client.flush()
            await _pump_until(lambda: bool(opened), duration_s=5.0)

            assert [(i.app_id, i.wm_class) for i in opened] == [("lateapp", "LateApp")]
        finally:
            client.close()
            await b.stop()

    asyncio.run(run())


def test_steam_moves_are_recorded_once_the_wm_claims_it(
    openbox_display: str,
) -> None:
    """Openbox claims a window before listing it, so Steam's filter must
    not hold back a move the user makes afterwards."""

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        opened: list[WindowInfo] = []
        moves: list[Geometry] = []
        b.window_opened.connect(opened.append)
        b.geometry_changed.connect(lambda _w, g, _m, _d: moves.append(g))
        await b.start()
        client = _display.Display(openbox_display)
        try:
            win = _client_window(client, ("steam", "Steam"), "Steam")
            await _pump_until(lambda: bool(opened), duration_s=10.0)
            moves.clear()

            win.configure(x=600, y=400)
            client.flush()
            await _pump_until(lambda: bool(moves), duration_s=5.0)

            assert moves, "a move after the claim is reported"
        finally:
            client.close()
            await b.stop()

    asyncio.run(run())
