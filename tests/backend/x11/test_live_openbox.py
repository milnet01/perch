"""Live integration tests: :class:`X11Backend` against Xvfb + openbox.

These tests require system ``Xvfb`` and ``openbox``. They skip
automatically when either is missing — see ``conftest.py``.

We exercise the moving parts that unit tests can't cover: the real XRandR
pipeline, the live ``_NET_CLIENT_LIST`` reconciliation driven by
``QSocketNotifier``, the end-to-end ``_NET_MOVERESIZE_WINDOW`` round-trip,
and the ``XGrabKey`` conflict detection that depends on two displays.

Tests marked with ``@pytest.mark.x11`` and CI can gate them with
``pytest -m x11`` or ``pytest -m 'not x11'``.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from PySide6.QtCore import QCoreApplication

from perch.backend.types import Geometry, WindowInfo, WindowState, WindowType
from perch.backend.x11 import X11Backend
from perch.backend.x11.hotkeys import (
    HotkeyBusyError,
    ParsedHotkey,
    grab_hotkey,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

    _QtBotProto = QWidget  # mypy-friendly alias for the qtbot protocol.
    del _QtBotProto

pytestmark = pytest.mark.x11


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """Ensure a QApplication so QSocketNotifier + signals work."""


# Helper: pump Qt + asyncio events for ``duration_s`` or until ``cond()``.
# A condition wait returns as soon as it holds, so its ceiling is generous:
# a 3 s ceiling lost the race to xclock start-up on a loaded box (PERC-0071).
async def _pump_until(cond: object, duration_s: float = 1.5) -> None:
    t0 = time.monotonic()
    while time.monotonic() - t0 < duration_s:
        QCoreApplication.processEvents()
        await asyncio.sleep(0.05)
        if callable(cond) and cond():
            return


async def _poll_window(
    b: X11Backend,
    wid: str,
    pred: Callable[[WindowInfo], bool],
    duration_s: float = 10.0,
) -> WindowInfo:
    """Pump events until ``pred(get_window(wid))`` holds, or the ceiling.

    Returns the last read, so the caller's assertion reports what the WM
    actually did rather than timing out silently.
    """
    t0 = time.monotonic()
    info = await b.get_window(wid)
    while not pred(info) and time.monotonic() - t0 < duration_s:
        QCoreApplication.processEvents()
        await asyncio.sleep(0.05)
        info = await b.get_window(wid)
    return info


def _have(name: str) -> bool:
    return shutil.which(name) is not None


# ── Happy path: start + list_outputs + current_desktop ─────────────────────


def test_start_emits_backend_connected_and_lists_virtual_output(
    openbox_display: str,
) -> None:
    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        connected: list[bool] = []
        b.backend_connected.connect(lambda: connected.append(True))

        await b.start()
        try:
            assert connected == [True]

            outs = await b.list_outputs()
            # Xvfb publishes a single synthetic output named "screen".
            assert len(outs) == 1
            assert outs[0].geometry.w == 1920
            assert outs[0].geometry.h == 1080
            assert outs[0].is_connected is True

            # Openbox defaults to 4 desktops.
            assert await b.desktop_count() == 4
            assert await b.current_desktop() == 0

        finally:
            await b.stop()

    asyncio.run(run())


# ── Live window enumeration + geometry round-trip ──────────────────────────


@pytest.mark.skipif(not _have("xclock"), reason="xclock is required for this test")
def test_window_opened_fires_on_xclock_spawn_and_geometry_round_trip(
    openbox_display: str,
) -> None:
    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        opened: list[str] = []
        closed: list[str] = []
        b.window_opened.connect(lambda info: opened.append(info.app_id))
        b.window_closed.connect(lambda wid: closed.append(wid))
        await b.start()
        try:

            env = {"DISPLAY": openbox_display, "PATH": os.environ.get("PATH", "")}
            xc = subprocess.Popen(
                ["xclock", "-geometry", "100x100+500+300"], env=env
            )
            try:
                await _pump_until(lambda: bool(opened), duration_s=10.0)
                assert opened == ["xclock"]

                wins = await b.list_windows()
                assert any(w.app_id == "xclock" for w in wins)
                wid = next(w.id for w in wins if w.app_id == "xclock")

                # Round-trip set_geometry. Openbox may offset by its 1 px border;
                # we assert within a 5 px tolerance rather than exact equality.
                await b.set_geometry(wid, Geometry(300, 200, 400, 300))
                info = await _poll_window(
                    b,
                    wid,
                    lambda i: abs(i.geometry.x - 300) <= 5
                    and abs(i.geometry.y - 200) <= 5
                    and (i.geometry.w, i.geometry.h) == (400, 300),
                )
                assert abs(info.geometry.x - 300) <= 5
                assert abs(info.geometry.y - 200) <= 5
                assert info.geometry.w == 400
                assert info.geometry.h == 300
            finally:
                try:
                    xc.terminate()
                    xc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    xc.kill()
                    xc.wait()

            # window_closed should fire once xclock exits and Openbox removes
            # the entry from _NET_CLIENT_LIST.
            await _pump_until(lambda: bool(closed), duration_s=10.0)
            assert closed, "window_closed never fired for xclock"

        finally:
            await b.stop()

    asyncio.run(run())


# ── set_state live: fullscreen / normal cycle ──────────────────────────────


@pytest.mark.skipif(not _have("xclock"), reason="xclock is required for this test")
def test_set_state_toggles_fullscreen_and_back(openbox_display: str) -> None:
    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        await b.start()
        try:

            env = {"DISPLAY": openbox_display, "PATH": os.environ.get("PATH", "")}
            xc = subprocess.Popen(["xclock"], env=env)
            try:
                opened_ids: list[str] = []
                b.window_opened.connect(lambda info: opened_ids.append(info.id))
                await _pump_until(lambda: bool(opened_ids), duration_s=10.0)
                wid = opened_ids[0]

                await b.set_state(wid, WindowState.FULLSCREEN)
                info = await _poll_window(
                    b, wid, lambda i: i.state is WindowState.FULLSCREEN
                )
                assert info.state is WindowState.FULLSCREEN

                await b.set_state(wid, WindowState.NORMAL)
                info = await _poll_window(
                    b, wid, lambda i: i.state is WindowState.NORMAL
                )
                assert info.state is WindowState.NORMAL
            finally:
                try:
                    xc.terminate()
                    xc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    xc.kill()
                    xc.wait()

        finally:
            await b.stop()

    asyncio.run(run())


# ── close_window live: WM_DELETE_WINDOW path ───────────────────────────────


@pytest.mark.skipif(not _have("xclock"), reason="xclock is required for this test")
def test_close_window_causes_window_closed_signal(openbox_display: str) -> None:
    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        closed: list[str] = []
        b.window_closed.connect(lambda wid: closed.append(wid))
        await b.start()
        try:

            env = {"DISPLAY": openbox_display, "PATH": os.environ.get("PATH", "")}
            xc = subprocess.Popen(["xclock"], env=env)
            try:
                opened_ids: list[str] = []
                b.window_opened.connect(lambda info: opened_ids.append(info.id))
                await _pump_until(lambda: bool(opened_ids), duration_s=10.0)
                wid = opened_ids[0]

                await b.close_window(wid)
                await _pump_until(lambda: bool(closed), duration_s=10.0)
                assert wid in closed
            finally:
                # If close_window succeeded, xc has exited; .wait is instant.
                try:
                    xc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    xc.kill()
                    xc.wait()

        finally:
            await b.stop()

    asyncio.run(run())


# ── Hotkey grab / conflict / release ───────────────────────────────────────


def test_register_hotkey_claims_the_grab(openbox_display: str) -> None:
    """A second Display attempting the same grab raises HotkeyBusyError."""
    from Xlib import X as _X
    from Xlib import display as _display

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        await b.start()
        try:
            await b.register_hotkey("Ctrl+Alt+F12", "cb-test")

            d2 = _display.Display(openbox_display)
            try:
                parsed = ParsedHotkey(
                    modifiers=_X.ControlMask | _X.Mod1Mask,
                    keysym_name="F12",
                )
                with pytest.raises(HotkeyBusyError):
                    grab_hotkey(d2, parsed, 0)
            finally:
                d2.close()

            await b.unregister_hotkey("cb-test")

            # After unregister, the same grab must succeed from the second display.
            d3 = _display.Display(openbox_display)
            try:
                parsed = ParsedHotkey(
                    modifiers=_X.ControlMask | _X.Mod1Mask,
                    keysym_name="F12",
                )
                keycode = grab_hotkey(d3, parsed, 0)
                assert keycode > 0
            finally:
                d3.close()

        finally:
            await b.stop()

    asyncio.run(run())


# ── Backend error taxonomy (live) ──────────────────────────────────────────


def test_unknown_window_raises_for_live_backend(openbox_display: str) -> None:
    from perch.backend.base import UnknownWindow

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        await b.start()
        try:
            with pytest.raises(UnknownWindow):
                await b.get_window("nonsense")
        finally:
            await b.stop()

    asyncio.run(run())


def test_set_geometry_with_bogus_monitor_raises_unknown_output(
    openbox_display: str,
) -> None:
    from perch.backend.base import UnknownOutput

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        await b.start()
        try:

            env = {"DISPLAY": openbox_display, "PATH": os.environ.get("PATH", "")}
            if not _have("xclock"):
                pytest.skip("xclock required")
            xc = subprocess.Popen(["xclock"], env=env)
            try:
                opened_ids: list[str] = []
                b.window_opened.connect(lambda info: opened_ids.append(info.id))
                await _pump_until(lambda: bool(opened_ids), duration_s=10.0)
                wid = opened_ids[0]

                with pytest.raises(UnknownOutput):
                    await b.set_geometry(
                        wid, Geometry(0, 0, 100, 100), monitor="NONEXISTENT-99"
                    )
            finally:
                try:
                    xc.terminate()
                    xc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    xc.kill()
                    xc.wait()

        finally:
            await b.stop()

    asyncio.run(run())


# ── Batch 8 (PERC-0205, 0206, 0208, 0074) ──────────────────────────────────


def _spawn(display: str, *argv: str) -> subprocess.Popen[bytes]:
    env = {"DISPLAY": display, "PATH": os.environ.get("PATH", "")}
    return subprocess.Popen(list(argv), env=env)


def _reap(proc: subprocess.Popen[bytes]) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


@pytest.mark.skipif(not _have("xterm"), reason="xterm is required for this test")
def test_untyped_xterm_is_a_normal_window(openbox_display: str) -> None:
    """xterm sets no _NET_WM_WINDOW_TYPE; EWMH §5.6 makes it normal."""

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        opened: list[WindowInfo] = []
        b.window_opened.connect(opened.append)
        await b.start()
        try:
            proc = _spawn(openbox_display, "xterm")
            try:
                await _pump_until(lambda: bool(opened), duration_s=10.0)
                assert opened, "xterm never opened"
                assert opened[0].type is WindowType.NORMAL
            finally:
                _reap(proc)
        finally:
            await b.stop()

    asyncio.run(run())


@pytest.mark.skipif(
    not (_have("xclock") and _have("wmctrl")), reason="needs xclock and wmctrl"
)
def test_desktop_move_is_reported_as_geometry(openbox_display: str) -> None:
    """A desktop move must reach geometry_changed, the only event Perch
    records geometry from (docs/03)."""

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        opened: list[str] = []
        desktops: list[int] = []
        b.window_opened.connect(lambda info: opened.append(info.id))
        b.geometry_changed.connect(lambda _w, _g, _m, desk: desktops.append(desk))
        await b.start()
        try:
            proc = _spawn(openbox_display, "xclock")
            try:
                await _pump_until(lambda: bool(opened), duration_s=10.0)
                wid = opened[0]
                env = {"DISPLAY": openbox_display, "PATH": os.environ.get("PATH", "")}
                subprocess.run(
                    ["wmctrl", "-i", "-r", hex(int(wid)), "-t", "2"],
                    env=env,
                    check=True,
                )
                await _pump_until(lambda: 2 in desktops, duration_s=10.0)
                assert 2 in desktops
            finally:
                _reap(proc)
        finally:
            await b.stop()

    asyncio.run(run())


@pytest.mark.skipif(
    not (_have("xterm") and _have("xdotool")), reason="needs xterm and xdotool"
)
def test_get_active_window_reports_the_focused_window(openbox_display: str) -> None:
    """The tray's snap presets act on the focused window (PERC-0208).

    xterm rather than xclock: xclock declines input focus, so Openbox never
    makes it the active window."""

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        opened: list[str] = []
        b.window_opened.connect(lambda info: opened.append(info.id))
        await b.start()
        try:
            proc = _spawn(openbox_display, "xterm")
            try:
                await _pump_until(lambda: bool(opened), duration_s=10.0)
                wid = opened[0]
                env = {"DISPLAY": openbox_display, "PATH": os.environ.get("PATH", "")}
                subprocess.run(
                    ["xdotool", "windowactivate", "--sync", wid], env=env, check=True
                )
                got = None
                t0 = time.monotonic()
                while time.monotonic() - t0 < 10.0:
                    QCoreApplication.processEvents()
                    got = await b.get_active_window()
                    if got is not None and got.id == wid:
                        break
                    await asyncio.sleep(0.05)
                assert got is not None and got.id == wid
            finally:
                _reap(proc)
        finally:
            await b.stop()

    asyncio.run(run())


@pytest.mark.skipif(not _have("xclock"), reason="xclock is required for this test")
def test_placement_keeps_the_title_bar_on_screen(openbox_display: str) -> None:
    """PERC-0074: a snap preset gives the whole window's rectangle. Placing
    it as the client area pushed Openbox's title bar above the screen."""
    from Xlib import X as _X
    from Xlib import display as _display

    async def run() -> None:
        b = X11Backend(display_name=openbox_display)
        opened: list[str] = []
        b.window_opened.connect(lambda info: opened.append(info.id))
        await b.start()
        try:
            proc = _spawn(openbox_display, "xclock")
            try:
                await _pump_until(lambda: bool(opened), duration_s=10.0)
                wid = opened[0]
                target = Geometry(100, 0, 400, 300)
                await b.set_geometry(wid, target)
                info = await _poll_window(b, wid, lambda i: i.geometry == target)
                assert info.geometry == target

                # Measure the frame independently of the backend.
                d = _display.Display(openbox_display)
                try:
                    win = d.create_resource_object("window", int(wid))
                    root = d.screen().root
                    client_y = root.translate_coords(win, 0, 0).y
                    ext = win.get_full_property(
                        d.intern_atom("_NET_FRAME_EXTENTS"), _X.AnyPropertyType
                    )
                    top = int(ext.value[2]) if ext is not None else 0
                finally:
                    d.close()
                assert top > 0, "openbox should decorate xclock"
                assert client_y - top == 0, "the frame's top edge is the target's"
            finally:
                _reap(proc)
        finally:
            await b.stop()

    asyncio.run(run())
