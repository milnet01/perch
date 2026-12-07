"""Live tests of MutterBackend and its extension under a headless GNOME Shell.

The shell runs on a session bus of its own (tests/backend/live_wayland.py)
with the bundled extension installed and enabled, as a user's would be.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from perch.backend import BackendDisconnected, BackendError, UnknownWindow
from perch.backend.mutter import MutterBackend
from perch.backend.types import Geometry, WindowInfo, WindowState

from .. import live_wayland

pytestmark = pytest.mark.gnome

APP_ID = "org.freedesktop.weston.wayland-terminal"


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """MutterBackend is a QObject; signals need a QApplication."""


@pytest.fixture
def gnome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[live_wayland.Session]:
    with live_wayland.gnome_shell(tmp_path, extension=True) as session:
        session.apply(monkeypatch)
        yield session


async def _window(backend: MutterBackend, timeout: float = 10.0) -> WindowInfo:
    """The terminal the test opened, once GNOME lists it."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        for info in await backend.list_windows():
            if info.app_id == APP_ID:
                return info
        await asyncio.sleep(0.1)
    raise TimeoutError("the terminal never appeared in list_windows")


async def _until(
    backend: MutterBackend, wid: str, check: Callable[[WindowInfo], bool], timeout: float = 5.0
) -> WindowInfo:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    info = await backend.get_window(wid)
    while loop.time() < deadline:
        info = await backend.get_window(wid)
        if check(info):
            return info
        await asyncio.sleep(0.1)
    return info


def _gdbus(
    session: live_wayland.Session, method: str, *args: str
) -> subprocess.CompletedProcess[str]:
    """Call the extension as some other program on the same bus would."""
    return subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "io.github.milnet01.Perch.Mutter",
            "--object-path", "/Mutter", "--method", f"io.github.milnet01.Perch.Mutter1.{method}",
            *args,
        ],
        env=session.env, capture_output=True, text=True, timeout=10,
    )


def test_backend_lists_windows_and_outputs_by_connector(gnome: live_wayland.Session) -> None:
    """PERC-0212 (method names), PERC-0213 (MonitorManager.get is gone on 49+),
    PERC-0214 (an output is named by its connector, not its display name)."""

    async def run() -> None:
        b = MutterBackend()
        await b.start()
        try:
            gnome.spawn("weston-terminal")
            info = await _window(b)
            outputs = await b.list_outputs()
            assert [o.name for o in outputs] == ["Meta-0"]
            assert outputs[0].geometry == Geometry(0, 0, 1920, 1080)
            assert outputs[0].is_primary
            assert info.monitor == "Meta-0"
            assert info.state is WindowState.NORMAL
        finally:
            await b.stop()

    asyncio.run(run())


def test_maximise_and_restore_on_this_gnome(gnome: live_wayland.Session) -> None:
    """PERC-0213: get_maximized() and the MaximizeFlags argument are gone on 49+."""

    async def run() -> None:
        b = MutterBackend()
        await b.start()
        try:
            gnome.spawn("weston-terminal")
            info = await _window(b)
            await b.set_state(info.id, WindowState.MAXIMIZED)
            got = await _until(b, info.id, lambda i: i.state is WindowState.MAXIMIZED)
            assert got.state is WindowState.MAXIMIZED
            await b.set_state(info.id, WindowState.NORMAL)
            got = await _until(b, info.id, lambda i: i.state is WindowState.NORMAL)
            assert got.state is WindowState.NORMAL
            # set_geometry unmaximises first, so a maximised window still moves.
            await b.set_state(info.id, WindowState.MAXIMIZED)
            await _until(b, info.id, lambda i: i.state is WindowState.MAXIMIZED)
            await b.set_geometry(info.id, Geometry(200, 150, 640, 480))
            got = await _until(b, info.id, lambda i: (i.geometry.x, i.geometry.y) == (200, 150))
            assert got.state is WindowState.NORMAL
            assert (got.geometry.x, got.geometry.y) == (200, 150)
            # The terminal rounds its size to whole character cells.
            assert abs(got.geometry.w - 640) < 20 and abs(got.geometry.h - 480) < 20
        finally:
            await b.stop()

    asyncio.run(run())


def test_bad_requests_answer_errors_not_ok(gnome: live_wayland.Session) -> None:
    """PERC-0214: an unknown workspace or monitor reported success; a JSON
    ``null`` request threw inside the extension."""

    async def run() -> None:
        b = MutterBackend()
        await b.start()
        try:
            gnome.spawn("weston-terminal")
            info = await _window(b)
            with pytest.raises(BackendError, match="workspace"):
                await b.set_geometry(info.id, Geometry(0, 0, 400, 300), desktop=40)
            b._outputs["Ghost-1"] = (await b.list_outputs())[0]  # past Python's own check
            with pytest.raises(BackendError, match="Ghost-1"):
                await b.set_geometry(info.id, Geometry(0, 0, 400, 300), monitor="Ghost-1")
            with pytest.raises(UnknownWindow):
                await b.set_state("424242", WindowState.NORMAL)
            reply = json.loads(await b._proxy.set_geometry("null"))
            assert reply["ok"] is False
        finally:
            await b.stop()

    asyncio.run(run())


def test_other_programs_on_the_bus_are_refused(gnome: live_wayland.Session) -> None:
    """PERC-0070: once Perch has connected, another caller cannot drive the
    extension; ping (to find it) stays open to anyone."""

    async def run() -> None:
        b = MutterBackend()
        await b.start()
        try:
            gnome.spawn("weston-terminal")
            info = await _window(b)
            stranger = _gdbus(gnome, "close_window", info.id)
            assert stranger.returncode != 0
            assert "AccessDenied" in stranger.stderr
            assert _gdbus(gnome, "ping").returncode == 0
            # Perch's own calls still work.
            assert (await b.get_window(info.id)).id == info.id
        finally:
            await b.stop()

    asyncio.run(run())


def test_losing_the_extension_disconnects_the_backend(gnome: live_wayland.Session) -> None:
    """PERC-0214: after start, an sdbus error went out untranslated and
    backend_disconnected was never emitted."""

    async def run() -> None:
        b = MutterBackend()
        reasons: list[str] = []
        b.backend_disconnected.connect(reasons.append)
        await b.start()
        try:
            gnome.run("gnome-extensions", "disable", live_wayland.EXTENSION_UUID)
            await asyncio.sleep(1.0)
            with pytest.raises(BackendDisconnected):
                await b.list_windows()
            assert len(reasons) == 1
        finally:
            await b.stop()

    asyncio.run(run())
