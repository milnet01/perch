"""Live integration tests: ``KWinBackend`` against ``kwin_wayland --virtual``.

Gated on ``@pytest.mark.kwin`` — CI can opt in with ``pytest -m kwin`` and
opt out with ``pytest -m 'not kwin'``. The underlying fixture skips
automatically when ``dbus-daemon`` / ``kwin_wayland`` are missing, or
when the virtual KWin fails to come up (e.g. in CI without ``libseat``).

These tests exercise the real round-trip between the Python backend and
the KWin scripting API: script load, enumeration queries, and the
invalidation + clean unload on shutdown. They don't cover hotkeys —
KGlobalAccel lives on the user's session bus, not the private one we
spawn here; the manual checklist (``docs/testing/kwin-checklist.md``)
covers that path.

Each test runs its scenario in a fresh Python process, as Perch itself
starts its backend once per process: sdbus's service-export state does not
recycle cleanly between two ``start()``/``stop()`` cycles in one process,
and a second backend there timed out waiting for ``ScriptReady``. The
scenario's ``asyncio.run`` keeps the bus proxies, the backend and the
teardown on one event loop. Outcomes are decided by polling against a
deadline, never by one read after a fixed sleep.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from perch.backend.kwin import PLUGIN_ID, KWinBackend
from perch.backend.kwin.hotkeys import MockHotkeyProvider
from perch.backend.kwin.install import bundled_source
from perch.backend.types import Geometry, WindowInfo, WindowState

from .conftest import wayland_socket

pytestmark = pytest.mark.kwin

_REPO_ROOT = Path(__file__).resolve().parents[3]
#: The virtual KWin's Wayland socket, for the probe client a scenario opens.
#: ``wayland_socket()`` names it by the pytest process's PID, which a
#: scenario's own process does not share.
_SOCKET_ENV = "PERCH_TEST_WAYLAND_SOCKET"
#: How long main.js holds a placed window (its ``HOLD_MS``), in seconds.
_HOLD_S = (
    int(
        re.search(  # type: ignore[union-attr]
            r"const HOLD_MS = (\d+);",
            (bundled_source() / "contents" / "code" / "main.js").read_text(),
        ).group(1)
    )
    / 1000
)


@pytest.fixture(autouse=True)
def _wayland_env(
    virtual_kwin_session: str, kwin_data_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the backend at the private bus, socket and data folder."""
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", virtual_kwin_session)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setenv("XDG_DATA_HOME", str(kwin_data_home))
    monkeypatch.delenv("PERCH_KWIN_SCRIPT_TARGET", raising=False)
    monkeypatch.setenv(_SOCKET_ENV, wayland_socket())


_RUNNER = """
import asyncio, importlib, sys
from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv[:1])
module = importlib.import_module("tests.backend.kwin.test_live_kwin")
asyncio.run(getattr(module, sys.argv[1])(*sys.argv[2:]))
"""


def _in_fresh_process(
    scenario: Callable[..., Awaitable[None]], *args: str
) -> None:
    """Run ``scenario(*args)`` in a new Python process; fail on its failure."""
    proc = subprocess.run(
        [sys.executable, "-c", _RUNNER, scenario.__name__, *args],
        cwd=_REPO_ROOT,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, (
        f"{scenario.__name__} failed:\n{proc.stdout}{proc.stderr}"
    )


async def _until(
    check: Callable[[], Awaitable[bool]], what: str, timeout: float = 5.0
) -> None:
    """Poll ``check`` until it is true; fail once ``timeout`` passes."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not await check():
        if loop.time() >= deadline:
            raise AssertionError(f"waited {timeout} s for {what}")
        await asyncio.sleep(0.05)


async def _stays(
    check: Callable[[], Awaitable[bool]], what: str, duration: float
) -> None:
    """Fail if ``check`` is false at any poll during ``duration``."""
    loop = asyncio.get_running_loop()
    end = loop.time() + duration
    while True:
        assert await check(), what
        if loop.time() >= end:
            return
        await asyncio.sleep(0.05)


def _backend() -> KWinBackend:
    return KWinBackend(hotkey_provider=MockHotkeyProvider())


def _open_probe_client() -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-c", _CLIENT],
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "wayland",
            "WAYLAND_DISPLAY": os.environ[_SOCKET_ENV],
        },
    )


# ── Happy-path start / enumeration ────────────────────────────────────────


async def _scenario_start_enumerates_outputs() -> None:
    b = _backend()
    await b.start()
    try:
        outs = await b.list_outputs()
        assert len(outs) == 1
        # The virtual output is named "Virtual-0" on Plasma 6.6.x; the
        # exact string has shifted on other point releases, so only
        # assert it's non-empty and the geometry matches what we asked for.
        assert outs[0].name
        assert outs[0].geometry.w == 1920
        assert outs[0].geometry.h == 1080

        assert await b.desktop_count() >= 1
        assert await b.current_desktop() == 0
        # The script's calls come from KWin's own connection, the only one
        # the service trusts (PERC-0186): none was refused.
        assert b._service is not None
        assert b._service.counters.foreign_calls == 0
    finally:
        await b.stop()


def test_start_connects_and_enumerates_outputs() -> None:
    """kwin_wayland --virtual publishes exactly one virtual output."""
    _in_fresh_process(_scenario_start_enumerates_outputs)


async def _scenario_installs_into(data_home: str) -> None:
    b = _backend()
    await b.start()
    await b.stop()
    installed = Path(data_home) / "kwin" / "scripts" / PLUGIN_ID
    assert (installed / "contents" / "code" / "main.js").is_file(), (
        f"the script was not installed under {installed}"
    )


def test_the_script_is_installed_in_the_private_data_folder(
    kwin_data_home: Path,
) -> None:
    """The backend installs its script where KWin reads packages from. Here
    that must be the session's own folder, never the developer's
    ``~/.local/share/kwin/scripts``, whose copy their own KWin loads."""
    _in_fresh_process(_scenario_installs_into, str(kwin_data_home))


async def _scenario_no_windows() -> None:
    b = _backend()
    await b.start()
    try:
        assert await b.list_windows() == []
    finally:
        await b.stop()


def test_list_windows_is_empty_on_fresh_virtual_kwin() -> None:
    """A bare --virtual session has no managed windows yet.

    Virtual KWin may have placeholder internal windows; ``normalWindow``
    is false for them and the JS filter drops them, so a fresh session
    lists none at all. A tolerance here would let the filter regress.
    """
    _in_fresh_process(_scenario_no_windows)


async def _scenario_stop_twice() -> None:
    b = _backend()
    await b.start()
    await b.stop()
    await b.stop()  # second stop is a no-op


def test_stop_is_idempotent_on_a_started_backend() -> None:
    """stop() twice must not raise."""
    _in_fresh_process(_scenario_stop_twice)


async def _scenario_connected_signal() -> None:
    from PySide6.QtCore import QCoreApplication

    b = _backend()
    seen: list[bool] = []
    b.backend_connected.connect(lambda: seen.append(True))
    await b.start()
    try:
        QCoreApplication.processEvents()
        assert seen == [True]
    finally:
        await b.stop()


def test_backend_connected_signal_fires_on_start() -> None:
    _in_fresh_process(_scenario_connected_signal)


# ── Events from a real window (PERC-0046) ─────────────────────────────────

_CLIENT = """
import sys, time
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication(sys.argv)
app.setDesktopFileName("org.example.PerchProbe")
w = QWidget()
w.setWindowTitle("perch-live-probe")
w.resize(320, 240)
w.show()
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    app.processEvents()
    time.sleep(0.02)
"""


def _probe_opened(b: KWinBackend) -> list[str]:
    """The ids of probe windows the backend reports opening, as they come."""
    opened: list[str] = []
    b.window_opened.connect(
        lambda info: opened.append(info.id)
        if info.title == "perch-live-probe"
        else None
    )
    return opened


async def _scenario_moved_window() -> None:
    b = _backend()
    opened = _probe_opened(b)
    moved: list[Geometry] = []
    b.geometry_changed.connect(lambda _wid, geom, *_rest: moved.append(geom))
    await b.start()
    client = _open_probe_client()
    try:

        async def is_open() -> bool:
            return bool(opened)

        await _until(is_open, "the KWin script to report the probe window", 10.0)
        moved.clear()
        target = Geometry(100, 120, 400, 300)
        await b.set_geometry(opened[0], target)

        async def reported() -> bool:
            return target in moved

        await _until(reported, "WindowGeometryChanged with the new geometry")
    finally:
        client.kill()
        client.wait()
        await b.stop()


async def _scenario_named_by_app_id() -> None:
    b = _backend()
    opened: list[WindowInfo] = []
    b.window_opened.connect(
        lambda info: opened.append(info) if info.title == "perch-live-probe" else None
    )
    await b.start()
    client = _open_probe_client()
    try:

        async def is_open() -> bool:
            return bool(opened)

        await _until(is_open, "the KWin script to report the probe window", 10.0)
        assert opened[0].app_id == "org.example.PerchProbe"
        # The program file KWin names is the interpreter behind the venv link.
        assert opened[0].old_app_id.startswith("python")
    finally:
        client.kill()
        client.wait()
        await b.stop()


def test_a_wayland_window_is_named_by_its_app_id() -> None:
    """PERC-0246: every Python app was one app, named after the interpreter."""
    _in_fresh_process(_scenario_named_by_app_id)


def test_a_moved_window_reports_its_new_geometry() -> None:
    """main.js debounced geometry through ``QTimer.triggered``, which KWin's
    QJSEngine does not have (the signal is ``timeout``): the connect threw on
    every geometry change, so Perch never heard a window move."""
    _in_fresh_process(_scenario_moved_window)


# ── A closed window comes back where it was (PERC-0204) ───────────────────


async def _scenario_restores_on_reopen(state_file: str) -> None:
    from perch.config.schema import validate
    from perch.core.reducer import Reducer
    from perch.core.state_store import StateStore

    b = _backend()
    opened = _probe_opened(b)
    store = StateStore(Path(state_file))
    reducer = Reducer(
        backend=b, config=validate({"schema_version": 1}), state_store=store
    )
    await b.start()
    reducer.bind_signals()
    await reducer.start()
    # Not where KWin puts a new window, nor the size the probe asks for.
    target = Geometry(100, 120, 400, 300)

    async def is_open() -> bool:
        return bool(opened)

    async def remembered() -> bool:
        record = store.get_last_seen("app:org.example.PerchProbe")
        return record is not None and record.geometry == target

    async def closed() -> bool:
        return not reducer.managed_windows()

    async def restored() -> bool:
        return (await b.get_window(opened[0])).geometry == target

    client = _open_probe_client()
    try:
        await _until(is_open, "the probe window to open", 10.0)
        # Straight to the backend, so the reducer sees a move it did not make.
        await b.set_geometry(opened[0], target)
        await _until(remembered, "the move to be remembered")
        client.kill()
        client.wait()
        await _until(closed, "the closed window to be dropped")

        opened.clear()
        client = _open_probe_client()
        await _until(is_open, "the probe window to open again", 10.0)
        await _until(restored, "the reopened window to go back")
        await _stays(restored, "the reopened window did not stay there", 0.3)
    finally:
        client.kill()
        client.wait()
        await reducer.stop()
        await b.stop()


def test_a_reopened_window_goes_back_where_it_was(tmp_path: Path) -> None:
    _in_fresh_process(_scenario_restores_on_reopen, str(tmp_path / "state.json"))


# ── A KWin settings reload keeps the script (PERC-0097) ───────────────────


async def _scenario_survives_reload() -> None:
    b = _backend()
    await b.start()
    try:
        subprocess.run(
            [
                "dbus-send", "--session", "--print-reply",
                "--dest=org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure",
            ],
            check=True,
            capture_output=True,
        )

        async def answers() -> bool:
            try:
                return bool(await asyncio.wait_for(b.list_outputs(), timeout=2.0))
            except TimeoutError:
                return False

        # The unload, when it happened, came shortly after the reload; keep
        # asking for longer than that took.
        await _stays(answers, "the script stopped answering after a KWin reload", 1.5)
    finally:
        await b.stop()


def test_the_script_survives_a_kwin_settings_reload() -> None:
    """Perch installs its script as a KWin package and KWin leaves that
    package disabled. On every settings reload KWin unloads a disabled
    package's script BY NAME, so a live script loaded under the package's
    own name died with it and Perch heard nothing more until restarted."""
    _in_fresh_process(_scenario_survives_reload)


# ── Another app's script can share the new script's id (PERC-0249) ────────


async def _scenario_starts_beside_a_shared_id(tmp_dir: str) -> None:
    from perch.backend.kwin.scripting import (
        KWIN_SCRIPTING_OBJ,
        KWIN_SERVICE,
        KWinScripting,
    )

    scripting = KWinScripting.new_proxy(KWIN_SERVICE, KWIN_SCRIPTING_OBJ)
    path = Path(tmp_dir) / "other.js"
    path.write_text("const other = 1;")
    await scripting.load_script(str(path), "perch-test-first")
    second = await scripting.load_script(str(path), "perch-test-second")
    assert await scripting.unload_script("perch-test-first")
    # The scenario needs KWin to hand out an id still in use.
    assert await scripting.load_script(str(path), "perch-test-reused") == second
    assert await scripting.unload_script("perch-test-reused")

    b = _backend()
    await b.start()
    try:
        assert len(await b.list_outputs()) == 1
    finally:
        await b.stop()
        await scripting.unload_script("perch-test-second")


def test_perch_starts_when_another_script_has_its_id(tmp_path: Path) -> None:
    """KWin can give a new script the id of one still loaded. Perch ran its
    script by that id: the other app's script ran again, Perch's never did,
    and Perch gave up on KDE."""
    _in_fresh_process(_scenario_starts_beside_a_shared_id, str(tmp_path))


# ── A window placed by Perch is held there briefly (PERC-0095) ────────────

_PUSH_JS = """
for (const w of workspace.windowList()) {
    if (w.caption === "perch-live-probe") {
        w.frameGeometry = {x: 600, y: 500, width: w.frameGeometry.width,
                           height: w.frameGeometry.height};
    }
}
"""

_MAXIMISE_JS = """
for (const w of workspace.windowList()) {
    if (w.caption === "perch-live-probe") w.setMaximize(true, true);
}
"""

_Where = Callable[[], Awaitable[WindowInfo]]
_RunJs = Callable[[str], Awaitable[None]]


async def _place_then_run(
    tmp_dir: str, steps: Callable[[_Where, Geometry, _RunJs], Awaitable[None]]
) -> None:
    """Open the probe window, place it at 100,120 keeping its size, then
    hand ``steps(where, target, run_js)`` the rest. ``run_js`` runs a
    one-shot KWin script, standing in for whatever moves the window."""
    from perch.backend.kwin.scripting import (
        KWIN_SCRIPTING_OBJ,
        KWIN_SERVICE,
        KWinScripting,
        load_and_run_script,
        unload_script_if_loaded,
    )

    b = _backend()
    opened = _probe_opened(b)
    await b.start()
    scripting = KWinScripting.new_proxy(KWIN_SERVICE, KWIN_SCRIPTING_OBJ)

    async def run_js(source: str) -> None:
        path = Path(tmp_dir) / "push.js"
        path.write_text(source)
        await unload_script_if_loaded(scripting, "perch-test-push")
        await load_and_run_script(scripting, path, "perch-test-push")

    async def where() -> WindowInfo:
        return await b.get_window(opened[0])

    client = _open_probe_client()
    try:

        async def is_open() -> bool:
            return bool(opened)

        await _until(is_open, "the KWin script to report the probe window", 10.0)
        # Position only, as on the desktop: a size change waits for the
        # client to confirm it and would overwrite the push afterwards.
        size = (await where()).geometry
        target = Geometry(100, 120, size.w, size.h)
        await b.set_geometry(opened[0], target)
        await steps(where, target, run_js)
    finally:
        await unload_script_if_loaded(scripting, "perch-test-push")
        client.kill()
        client.wait()
        await b.stop()


async def _push_back_steps(where: _Where, target: Geometry, run_js: _RunJs) -> None:
    async def at_target() -> bool:
        return (await where()).geometry == target

    async def pushed() -> bool:
        return (await where()).geometry.x == 600

    await run_js(_PUSH_JS)
    await _stays(at_target, "a push straight after placement stuck", 0.3)
    # Wait out the hold; then nothing may undo a move.
    await asyncio.sleep(_HOLD_S + 0.5)
    await run_js(_PUSH_JS)
    await _until(pushed, "the push after the hold to land")
    await _stays(pushed, "a move after the hold was undone", 0.3)


async def _scenario_pushed_back(tmp_dir: str) -> None:
    await _place_then_run(tmp_dir, _push_back_steps)


def test_a_placed_window_pushed_straight_back_is_put_back(tmp_path: Path) -> None:
    """On Plasma Wayland KWin sometimes moved a just-restored window back to
    its own spot a millisecond after accepting Perch's move. The virtual
    KWin does not do that by itself, so a second script does the pushing:
    straight after placement it must be undone, and once the hold is over
    a move must be left alone."""
    _in_fresh_process(_scenario_pushed_back, str(tmp_path))


async def _maximise_steps(where: _Where, _target: Geometry, run_js: _RunJs) -> None:
    async def maximised() -> bool:
        return (await where()).state == WindowState.MAXIMIZED

    await run_js(_MAXIMISE_JS)
    await _until(maximised, "the window to maximise")
    await _stays(maximised, "the hold pulled a maximised window back", _HOLD_S)


async def _scenario_maximises(tmp_dir: str) -> None:
    await _place_then_run(tmp_dir, _maximise_steps)


def test_a_placed_window_may_maximise_itself(tmp_path: Path) -> None:
    """An app may maximise itself right after opening, restoring its own
    state. The hold must let it, not pull it back to the placed rect."""
    _in_fresh_process(_scenario_maximises, str(tmp_path))
