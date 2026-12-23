"""Live tests of MutterBackend and its extension under a headless GNOME Shell.

The shell runs on a session bus of its own (tests/backend/live_wayland.py)
with the bundled extension installed and enabled, as a user's would be.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from sdbus import sd_bus_open_user, set_default_bus

from perch.backend import (
    BackendDisconnected,
    BackendError,
    ExtensionMissing,
    UnknownWindow,
)
from perch.backend.mutter import MutterBackend, install
from perch.backend.mutter.install import ExtensionStatus
from perch.backend.types import Geometry, WindowInfo, WindowState
from perch.config.schema import validate
from perch.core.reducer import Reducer
from perch.core.state_store import StateStore

from .. import live_wayland

pytestmark = pytest.mark.gnome

APP_ID = "org.freedesktop.weston.wayland-terminal"

#: As the backend reports it; the client below spells it with capitals.
PROBE_ID = "org.example.perchprobe"

#: A Qt window whose kind the first argument names; unlike the terminal it
#: takes any size it is given.
_PROBE = """
import sys
from PySide6.QtWidgets import QApplication, QDialog, QWidget
kind = sys.argv[1]
app = QApplication([])
app.setDesktopFileName("org.example.PerchProbe")
main = QWidget()
main.setWindowTitle("perch-secret-title")
main.resize(400, 300)
if kind == "fixed-width":
    main.setFixedWidth(400)
if kind == "fullscreen":
    main.showFullScreen()
else:
    main.show()
if kind == "dialog":
    dialog = QDialog(main)
    dialog.setWindowTitle("perch-dialog")
    dialog.resize(200, 150)
    dialog.show()
app.exec()
"""


def _probe(session: live_wayland.Session, kind: str = "plain") -> subprocess.Popen[bytes]:
    session.env["QT_QPA_PLATFORM"] = "wayland"
    return session.spawn(sys.executable, "-c", _PROBE, kind)


class _Events:
    """Every window and output signal of a backend, in order."""

    def __init__(self, backend: MutterBackend) -> None:
        self.log: list[tuple[str, str]] = []
        self.opened: list[WindowInfo] = []
        self.geometry: dict[str, tuple[Geometry, str, int]] = {}
        backend.window_opened.connect(self._on_opened)
        backend.window_closed.connect(lambda wid: self.log.append(("closed", wid)))
        backend.window_changed.connect(lambda info: self.log.append(("changed", info.id)))
        backend.geometry_changed.connect(self._on_geometry)
        backend.output_added.connect(lambda o: self.log.append(("output_added", o.name)))
        backend.output_removed.connect(lambda n: self.log.append(("output_removed", n)))

    def _on_opened(self, info: WindowInfo) -> None:
        self.log.append(("opened", info.id))
        self.opened.append(info)

    def _on_geometry(self, wid: str, geometry: Geometry, monitor: str, desktop: int) -> None:
        self.log.append(("geometry", wid))
        self.geometry[wid] = (geometry, monitor, desktop)

    def of(self, wid: str) -> list[str]:
        return [what for what, who in self.log if who == wid]


def _is_at(events: _Events, wid: str, geometry: Geometry) -> bool:
    return events.geometry[wid][0] == geometry


async def _wait(check: Callable[[], object], what: str, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not check():
        if loop.time() > deadline:
            raise TimeoutError(f"timed out waiting for {what}")
        await asyncio.sleep(0.02)


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """MutterBackend is a QObject; signals need a QApplication."""


@pytest.fixture
def gnome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[live_wayland.Session]:
    with live_wayland.gnome_shell(tmp_path, extension=True) as session:
        session.apply(monkeypatch)
        # sdbus keeps one connection per process: the last test's is dead.
        set_default_bus(sd_bus_open_user())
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
            gnome.run("gsettings", "set", "org.gnome.mutter", "dynamic-workspaces", "false")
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


def _press(session: live_wayland.Session, *keys: str) -> None:
    """Press and release a chord on a keyboard of the Shell's own."""
    names = ", ".join(f"Clutter.KEY_{key}" for key in keys)
    session.shell_js(
        "Main.overview.hide();"
        "const seat = global.stage.context.get_backend().get_default_seat();"
        "globalThis.perchKeys ??="
        " seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);"
        f"const keys = [{names}];"
        "const now = () => global.get_current_time() * 1000;"
        "for (const k of keys)"
        " globalThis.perchKeys.notify_keyval(now(), k, Clutter.KeyState.PRESSED);"
        "for (const k of keys.reverse())"
        " globalThis.perchKeys.notify_keyval(now(), k, Clutter.KeyState.RELEASED);"
    )


_CHORD = ("Super_L", "Control_L", "Alt_L", "Left")


def test_a_taken_shortcut_is_named_and_the_others_work(gnome: live_wayland.Session) -> None:
    """INV-7."""

    async def run() -> None:
        b = MutterBackend()
        fired: list[str] = []
        b.hotkey_fired.connect(fired.append)
        await b.start()
        try:
            failures = await b.set_hotkeys(
                {"taken": ("Meta+Left", ""), "free": ("Meta+Ctrl+Alt+Left", "")}
            )
            assert set(failures) == {"taken"} and failures["taken"]
            gnome.shell_js("Main.overview.hide();")
            await asyncio.sleep(1.0)  # the overview closes with an animation
            _press(gnome, *_CHORD)
            await _wait(lambda: fired, "the shortcut")
            assert fired == ["free"]
            # The key is let go, so another use of it can take it.
            assert await b.set_hotkeys({"other": ("Meta+Ctrl+Alt+Left", "")}) == {}
            _press(gnome, *_CHORD)
            await _wait(lambda: len(fired) == 2, "the shortcut's new use")
            assert fired == ["free", "other"]
            await b.set_hotkeys({})
            _press(gnome, *_CHORD)
            await asyncio.sleep(0.5)
            assert len(fired) == 2
        finally:
            await b.stop()

    asyncio.run(run())


def test_a_lock_and_unlock_is_not_a_loss(gnome: live_wayland.Session) -> None:
    """INV-6: GNOME disables extensions while the screen is locked."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        links: list[str] = []
        b.backend_disconnected.connect(lambda _reason: links.append("disconnected"))
        await b.start()
        b.backend_connected.connect(lambda: links.append("connected"))
        try:
            _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            wid = events.opened[0].id
            fired: list[str] = []
            b.hotkey_fired.connect(fired.append)
            assert await b.set_hotkeys({"snap": ("Meta+Ctrl+Alt+Left", "")}) == {}
            gnome.shell_js("Main.overview.hide();")
            await asyncio.sleep(1.5)
            events.log.clear()
            gnome.shell_js("Main.sessionMode.pushMode('unlock-dialog');")
            await _wait(lambda: not b._connected, "the extension to leave")
            with pytest.raises(BackendDisconnected):
                await b.list_windows()
            gnome.shell_js("Main.sessionMode.popMode('unlock-dialog');")
            await _wait(lambda: b._connected, "the extension to come back")
            await asyncio.sleep(0.5)
            assert events.log == [] and links == []
            moved = Geometry(600, 400, 500, 420)
            gnome.shell_js(
                "global.display.list_all_windows()[0]"
                f".move_resize_frame(true, {moved.x}, {moved.y}, {moved.w}, {moved.h});"
            )
            await _wait(lambda: wid in events.geometry and _is_at(events, wid, moved), "the move")
            assert "opened" not in events.of(wid)
            _press(gnome, *_CHORD)
            await _wait(lambda: fired, "the shortcut after the unlock")
        finally:
            await b.stop()
        assert links == ["disconnected"]

    asyncio.run(run())


# ── Window and monitor events (PERC-0092) ──────────────────────────────────


def test_only_perch_gets_window_data(gnome: live_wayland.Session, tmp_path: Path) -> None:
    """INV-1: no stranger may subscribe or ask for the active window, and
    none hears a window open."""

    async def run() -> None:
        heard = tmp_path / "heard.txt"
        with heard.open("wb") as out:
            monitor = subprocess.Popen(
                ["gdbus", "monitor", "--session", "--dest", "io.github.milnet01.Perch.Mutter"],
                env=gnome.env, stdout=out,
            )
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            for method in ("subscribe", "active_window"):
                stranger = _gdbus(gnome, method)
                assert stranger.returncode != 0 and "AccessDenied" in stranger.stderr
            await _wait(lambda: "is owned by" in heard.read_text(), "the listener")
            _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            assert events.opened[0].title == "perch-secret-title"
            await asyncio.sleep(0.5)
            assert "MutterEvents1" not in heard.read_text()
            assert "perch-secret-title" not in heard.read_text()
        finally:
            monitor.terminate()
            monitor.wait()
            await b.stop()

    asyncio.run(run())


def test_a_strangers_event_is_ignored(gnome: live_wayland.Session) -> None:
    """INV-2."""
    fake = {
        "id": "666", "app_id": "evil", "wm_class": "evil", "title": "", "pid": None,
        "type": "normal", "state": "normal", "x": 0, "y": 0, "w": 10, "h": 10,
        "monitor": "Meta-0", "desktop": 0, "parent": None, "resizable": True,
    }

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            # In a thread: Perch has to answer the call while it waits.
            await asyncio.to_thread(
                gnome.run,
                "gdbus", "call", "--session", "--dest", "io.github.milnet01.Perch",
                "--object-path", "/MutterEvents",
                "--method", "io.github.milnet01.Perch.MutterEvents1.WindowAdded",
                json.dumps(fake),
            )
            await asyncio.sleep(0.2)
            assert events.log == []
        finally:
            await b.stop()

    asyncio.run(run())


@pytest.mark.parametrize("workspace", [0, 1])
def test_an_opened_window_is_announced_once(
    gnome: live_wayland.Session, workspace: int
) -> None:
    """INV-3, on the current workspace and on another one."""

    async def run() -> None:
        if workspace:
            gnome.shell_js(
                "global.display.connect('window-created',"
                " (_d, w) => w.change_workspace_by_index(1, true));"
            )
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            await asyncio.sleep(1.5)  # past every timer in the extension
            info = events.opened[0]
            assert [i.id for i in events.opened] == [info.id]
            assert events.of(info.id)[:2] == ["opened", "geometry"]
            assert info.app_id == PROBE_ID
            assert info.geometry.w > 0 and info.geometry.h > 0
            assert (await b.get_window(info.id)).desktop == workspace
        finally:
            await b.stop()

    asyncio.run(run())


def _noting(sent: list[str], name: str, call: Callable[[Any], None]) -> Callable[[Any], None]:
    def noted(payload: Any) -> None:
        sent.append(name)
        call(payload)

    return noted


def test_nothing_follows_a_close(
    gnome: live_wayland.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INV-4: a window closed with a change still waiting to be sent."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            wid = events.opened[0].id
            await asyncio.sleep(0.5)
            # What the extension sends, before Perch drops late reports itself.
            sent: list[str] = []
            for name in ("on_window_changed", "on_window_removed"):
                monkeypatch.setattr(b, name, _noting(sent, name, getattr(b, name)))
            # Killed in the same breath as the move, so its report is pending.
            gnome.shell_js(
                "const w = global.display.list_all_windows()[0];"
                "w.move_frame(true, 300, 200); w.kill();"
            )
            await _wait(lambda: "closed" in events.of(wid), "the close")
            await asyncio.sleep(0.5)
            assert sent[-1] == "on_window_removed"
            assert events.of(wid)[-1] == "closed"
            assert events.of(wid).count("closed") == 1
            assert wid not in {w.id for w in await b.list_windows()}
        finally:
            await b.stop()

    asyncio.run(run())


def test_a_reopened_window_goes_back(gnome: live_wayland.Session, tmp_path: Path) -> None:
    """INV-5."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        reducer = Reducer(b, validate({"schema_version": 1}), StateStore(tmp_path / "state.json"))
        reducer.bind_signals()
        await reducer.start()
        try:
            client = _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            await asyncio.sleep(0.5)
            wid = events.opened[0].id
            # Resized, then only moved, inside the Shell as the user's mouse does.
            for moved in (Geometry(600, 400, 500, 420), Geometry(700, 450, 500, 420)):
                gnome.shell_js(
                    "global.display.list_all_windows()[0]"
                    f".move_resize_frame(true, {moved.x}, {moved.y}, {moved.w}, {moved.h});"
                )
                await _wait(partial(_is_at, events, wid, moved), "the move")
            client.kill()
            await _wait(lambda: "closed" in events.of(wid), "the close")
            _probe(gnome)
            await _wait(lambda: len(events.opened) == 2, "the window to open again")
            assert events.opened[1].geometry != moved
            again = events.opened[1].id
            await _wait(lambda: events.geometry[again][0] == moved, "the window to go back")
        finally:
            await reducer.stop()
            await b.stop()

    asyncio.run(run())


def test_a_workspace_that_is_gone_means_the_last_one(gnome: live_wayland.Session) -> None:
    """INV-10."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            wid = events.opened[0].id
            last = await b.desktop_count() - 1
            assert last > 0
            target = Geometry(300, 200, 500, 400)
            await b.set_geometry(wid, target, desktop=40)
            await _wait(
                lambda: events.geometry[wid] == (target, "Meta-0", last), "the placement"
            )
        finally:
            await b.stop()

    asyncio.run(run())


def _shell_window(wid: str) -> str:
    return (
        "const w = global.display.list_all_windows()"
        f".find(w => String(w.get_id()) === '{wid}');"
    )


def test_a_half_tiled_window_can_be_placed(gnome: live_wayland.Session) -> None:
    """GNOME calls it maximised in one direction only."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            _probe(gnome)
            await _wait(lambda: events.opened, "the window")
            wid = events.opened[0].id
            gnome.shell_js("Main.overview.hide();")
            await asyncio.sleep(1)
            gnome.shell_js(_shell_window(wid) + "w.activate(global.get_current_time());")
            _press(gnome, "Super_L", "Left")
            await _wait(lambda: events.geometry[wid][0].w == 960, "the tile")
            target = Geometry(300, 200, 500, 400)
            await b.set_geometry(wid, target)
            await _wait(lambda: _is_at(events, wid, target), "the placement")
        finally:
            await b.stop()

    asyncio.run(run())


def test_every_workspace_is_minus_one(gnome: live_wayland.Session) -> None:
    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            _probe(gnome)
            await _wait(lambda: events.opened, "the window")
            wid = events.opened[0].id
            target = Geometry(300, 200, 500, 400)
            await b.set_geometry(wid, target, desktop=-1)
            await _wait(lambda: events.geometry[wid] == (target, "Meta-0", -1), "every workspace")
            await b.set_geometry(wid, target, desktop=0)
            await _wait(lambda: events.geometry[wid] == (target, "Meta-0", 0), "one workspace")
        finally:
            await b.stop()

    asyncio.run(run())


def _opened(events: _Events, app_id: str, times: int = 1) -> bool:
    return [w.app_id for w in events.opened].count(app_id) == times


def test_an_x11_program_is_announced_and_placed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run(session: live_wayland.Session) -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            for program in ("xterm", "xclock"):
                session.spawn(program)
                await _wait(partial(_opened, events, program), program, timeout=20)
            clock = events.opened[-1].id
            target = Geometry(300, 200, 500, 400)
            await b.set_geometry(clock, target)
            await _wait(lambda: _is_at(events, clock, target), "the placement")
        finally:
            await b.stop()

    for tool in ("Xwayland", "xterm", "xclock"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not installed")
    with live_wayland.gnome_shell(tmp_path, extension=True, x11=True) as session:
        session.apply(monkeypatch)
        set_default_bus(sd_bus_open_user())
        asyncio.run(run(session))


def test_windows_are_listed_in_the_order_they_opened(gnome: live_wayland.Session) -> None:
    """docs/03: which window owns an app's remembered place depends on it."""

    async def run() -> None:
        first, second = MutterBackend(), MutterBackend()
        events = _Events(first)
        await first.start()
        try:
            for n in range(1, 4):
                _probe(gnome)
                await _wait(partial(_opened, events, PROBE_ID, n), f"window {n}")
        finally:
            await first.stop()
        await second.start()
        try:
            assert [w.id for w in await second.list_windows()] == [w.id for w in events.opened]
        finally:
            await second.stop()

    asyncio.run(run())


def test_a_removed_workspace_renumbers_its_windows(gnome: live_wayland.Session) -> None:
    """GNOME sends no workspace-changed when an earlier workspace goes."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            gnome.run("gsettings", "set", "org.gnome.mutter", "dynamic-workspaces", "false")
            _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            wid = events.opened[0].id
            await b.set_geometry(wid, Geometry(300, 200, 500, 400), desktop=2)
            await _wait(lambda: events.geometry[wid][2] == 2, "the window to change workspace")
            await asyncio.sleep(1.0)  # the resize's own report is still on its way
            gnome.shell_js(
                "const m = global.workspace_manager;"
                "m.remove_workspace(m.get_workspace_by_index(1), global.get_current_time());"
            )
            # Soon: something else reports the window a second or so later.
            await _wait(lambda: events.geometry[wid][2] == 1, "the new number", timeout=0.5)
        finally:
            await b.stop()

    asyncio.run(run())


def test_a_monitor_plugged_in_takes_its_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INV-11."""

    async def run(session: live_wayland.Session) -> None:
        one = ["gdctl", "set", "--logical-monitor", "--primary", "--monitor", "Meta-0"]
        two = [*one, "--logical-monitor", "--monitor", "Meta-1", "--right-of", "Meta-0"]
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        rule = {
            "name": "probe on the second monitor",
            "match": {"app_id": PROBE_ID},
            "apply": {
                "geometry": {"x": 100, "y": 120, "w": 500, "h": 400, "monitor": "Meta-1"}
            },
        }
        reducer = Reducer(
            b, validate({"schema_version": 1, "rules": [rule]}), StateStore(tmp_path / "s.json")
        )
        reducer.bind_signals()
        await reducer.start()
        try:
            assert {o.name for o in await b.list_outputs()} == {"Meta-0", "Meta-1"}
            session.run(*one)
            await _wait(lambda: ("output_removed", "Meta-1") in events.log, "the unplug")
            _probe(session)
            await _wait(lambda: events.opened, "the window to open")
            wid = events.opened[0].id
            await asyncio.sleep(0.5)
            assert events.geometry[wid][1] == "Meta-0"
            named: list[str] = []
            b.output_added.connect(lambda o: named.append(f"added {o.name}"))
            b.geometry_changed.connect(lambda _w, _g, m, _d: named.append(f"window {m}"))
            session.run(*two)
            await _wait(
                lambda: events.geometry[wid][:2] == (Geometry(2020, 120, 500, 400), "Meta-1"),
                "the window to move there",
            )
            assert named.index("added Meta-1") < named.index("window Meta-1")
        finally:
            await reducer.stop()
            await b.stop()

    with live_wayland.gnome_shell(tmp_path, extension=True, monitors=2) as session:
        session.apply(monkeypatch)
        asyncio.run(run(session))


def test_a_dialog_names_its_parent_and_a_fixed_side_is_not_resizable(
    gnome: live_wayland.Session,
) -> None:
    """INV-13; the size hints need GNOME 50."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            client = _probe(gnome, "dialog")
            await _wait(lambda: len(events.opened) == 2, "the window and its dialog")
            by_title = {i.title: i for i in events.opened}
            main, dialog = by_title["perch-secret-title"], by_title["perch-dialog"]
            assert main.parent is None
            assert dialog.parent == main.id
            assert main.resizable
            client.kill()
            for kind, resizable in (("fullscreen", True), ("fixed-width", False)):
                events.opened.clear()
                _probe(gnome, kind)
                await _wait(lambda: events.opened, f"the {kind} window")
                info = await b.get_window(events.opened[-1].id)
                assert info.resizable is resizable, kind
        finally:
            await b.stop()

    asyncio.run(run())


def test_the_active_window_is_the_focused_one(gnome: live_wayland.Session) -> None:
    """The tray's Snap menu and the shortcuts act on it."""

    async def run() -> None:
        b = MutterBackend()
        events = _Events(b)
        await b.start()
        try:
            assert await b.get_active_window() is None
            _probe(gnome)
            await _wait(lambda: events.opened, "the window to open")
            # GNOME starts in its overview, where no window has the focus.
            gnome.shell_js(
                "Main.overview.hide();"
                "global.display.list_all_windows()[0].activate(global.get_current_time());"
            )
            active = None
            for _ in range(50):
                active = await b.get_active_window()
                if active is not None:
                    break
                await asyncio.sleep(0.1)
            assert active is not None and active.id == events.opened[0].id
        finally:
            await b.stop()

    asyncio.run(run())


# ── Installing and switching on (PERC-0092 §4.7) ───────────────────────────


def test_an_install_is_finished_by_the_next_start(gnome: live_wayland.Session) -> None:
    """GNOME has read the files at login and has them switched off, as after
    a click on Install and a new login."""

    async def run() -> None:
        gnome.run("gnome-extensions", "disable", live_wayland.EXTENSION_UUID)
        assert await install.extension_status() is ExtensionStatus.DISABLED
        # The user's own choice stands.
        assert await install.prepare_extension() is ExtensionStatus.DISABLED
        install.install_extension()
        assert await install.prepare_extension() is ExtensionStatus.READY
        assert not install.pending_marker().exists()
        b = MutterBackend()
        await b.start()
        await b.stop()
        assert await install.extension_status() is ExtensionStatus.READY

    asyncio.run(run())


def test_all_extensions_switched_off_is_said(gnome: live_wayland.Session) -> None:
    async def run() -> None:
        gnome.run("gsettings", "set", "org.gnome.shell", "disable-user-extensions", "true")
        for _ in range(50):
            if await install.extension_status() is ExtensionStatus.EXTENSIONS_OFF:
                break
            await asyncio.sleep(0.1)
        assert await install.extension_status() is ExtensionStatus.EXTENSIONS_OFF
        with pytest.raises(ExtensionMissing) as missing:
            await MutterBackend().start()
        assert missing.value.status is ExtensionStatus.EXTENSIONS_OFF

    asyncio.run(run())
