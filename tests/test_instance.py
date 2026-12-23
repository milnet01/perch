"""Single-instance guard (PERC-0049, docs/01-architecture.md §Why one process)."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from perch import instance

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def test_a_second_holder_is_refused_until_the_first_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    first = instance.acquire_instance_lock()
    assert first is not None
    assert instance.acquire_instance_lock() is None
    first.unlock()
    again = instance.acquire_instance_lock()
    assert again is not None
    again.unlock()


def test_a_lock_left_by_a_dead_copy_with_our_pid_is_recovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PERC-0096: a killed copy's lock names a PID and program name that
    are alive again in the next start, because every Flatpak sandbox gives
    Perch PID 2. Nobody holds the lock, so the new copy must get it."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    path = instance.lock_path()
    # Make the file a dead copy would leave: written by this very process
    # (same PID, same name), then nobody holding it any more.
    first = instance.acquire_instance_lock()
    assert first is not None
    left_behind = path.read_bytes()
    first.unlock()
    path.write_bytes(left_behind)
    assert path.exists()

    again = instance.acquire_instance_lock()
    assert again is not None, "a lock nobody holds blocked the start"
    assert instance.acquire_instance_lock() is None
    again.unlock()


def test_lock_lives_in_the_runtime_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert instance.lock_path() == tmp_path / "perch.lock"


def test_a_relative_runtime_dir_falls_back_to_state(
    xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", "relative")
    assert instance.lock_path() == xdg_env / "state" / "perch" / "perch.lock"


def test_cli_refuses_to_start_a_second_copy(
    qapp: object,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    xdg_env: Path,
) -> None:
    del qapp, xdg_env
    from perch import __main__ as entry

    monkeypatch.setattr(instance, "acquire_instance_lock", lambda: None)

    def _must_not_run(**_kwargs: object) -> None:
        raise AssertionError("a second copy went on to start the app")

    # Without the guard cli() runs the whole app; fail fast instead of hanging.
    monkeypatch.setattr("perch.app.main", _must_not_run)
    assert entry.cli([]) == 1
    assert "already running" in capsys.readouterr().err


# ── PERC-0043: `perch --settings` reaches the running copy ──────────────────


@pytest.fixture
def short_runtime_dir(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A runtime dir with a short path.

    A Unix socket path tops out near 108 bytes, and tmp_path under a long
    TMPDIR or --basetemp is longer than that, so listen() would fail for
    a reason that has nothing to do with Perch.
    """
    runtime = Path(tempfile.mkdtemp(prefix="perch-", dir="/tmp"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    try:
        yield runtime
    finally:
        shutil.rmtree(runtime, ignore_errors=True)


def test_a_settings_request_reaches_the_running_copy(
    qtbot: QtBot, short_runtime_dir: Path
) -> None:
    del short_runtime_dir
    channel = instance.InstanceChannel()
    assert channel.listen(), channel.error_string()
    got: list[bool] = []
    channel.settings_requested.connect(lambda: got.append(True))
    assert instance.request_settings()
    # waitUntil, not waitSignal: the request is sent before any wait
    # starts, and pytest-qt's waitSignal aborted the process in that shape.
    qtbot.waitUntil(lambda: bool(got), timeout=2000)


def test_no_running_copy_means_no_delivery(
    qapp: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert instance.request_settings(timeout_ms=200) is False


@pytest.mark.parametrize("argv", [["--settings"], []])
def test_a_second_start_opens_the_running_copys_settings(
    argv: list[str],
    qapp: object,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    xdg_env: Path,
) -> None:
    """docs/08 offers starting Perch again as the way in when the tray is
    invisible: from the app menu it only said "already running", and the
    command it named does not exist in the Flatpak (PERC-0256)."""
    del qapp, xdg_env
    from perch import __main__ as entry

    requests: list[bool] = []

    def _request() -> bool:
        requests.append(True)
        return True

    def _must_not_run(**_kwargs: object) -> None:
        raise AssertionError("a second copy went on to start the app")

    monkeypatch.setattr(instance, "acquire_instance_lock", lambda: None)
    monkeypatch.setattr(instance, "request_settings", _request)
    # Without the guard a regression past the lock check runs the whole
    # app and the suite hangs instead of failing.
    monkeypatch.setattr("perch.app.main", _must_not_run)
    assert entry.cli(argv) == 0
    assert requests == [True]
    assert "already running" not in capsys.readouterr().err


def test_a_request_split_across_reads_is_not_dropped(
    qtbot: QtBot, short_runtime_dir: Path
) -> None:
    """The first readyRead held only part of the request, which was compared,
    found unequal and thrown away."""
    from PySide6.QtNetwork import QLocalSocket

    del short_runtime_dir
    channel = instance.InstanceChannel()
    assert channel.listen(), channel.error_string()
    got: list[bool] = []
    channel.settings_requested.connect(lambda: got.append(True))
    sock = QLocalSocket()
    sock.connectToServer(str(instance.socket_path()))
    assert sock.waitForConnected(2000)
    half = len(instance.SETTINGS_REQUEST) // 2
    sock.write(instance.SETTINGS_REQUEST[:half])
    assert sock.waitForBytesWritten(2000)
    qtbot.wait(200)
    sock.write(instance.SETTINGS_REQUEST[half:])
    sock.waitForBytesWritten(2000)  # False when the copy has hung up
    qtbot.waitUntil(lambda: bool(got), timeout=2000)
    sock.disconnectFromServer()


def test_a_second_copy_does_not_roll_over_the_running_copys_log(
    qapp: object, monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    """The second copy opened the log file before finding the lock held, so
    its one error line could rotate the live perch.log away."""
    del qapp, xdg_env
    from perch import __main__ as entry
    from perch import paths
    from perch.logging_setup import LOG_MAX_BYTES

    log_file = paths.log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_file.write_text("x" * LOG_MAX_BYTES)
    monkeypatch.setattr(instance, "acquire_instance_lock", lambda: None)

    def _must_not_run(**_kwargs: object) -> None:
        raise AssertionError("a second copy went on to start the app")

    monkeypatch.setattr("perch.app.main", _must_not_run)
    assert entry.cli([]) == 1
    assert not log_file.with_name(log_file.name + ".1").exists()
    assert log_file.stat().st_size == LOG_MAX_BYTES


def test_the_desktop_can_tell_whose_windows_these_are(
    qapp: object, monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    """Without a desktop file name GNOME matched Perch's windows to no app
    and showed a generic icon (PERC-0255)."""
    from PySide6.QtGui import QGuiApplication

    from perch import __main__ as entry
    from perch.autostart import AUTOSTART_BASENAME

    del qapp, xdg_env
    before = QGuiApplication.desktopFileName()
    monkeypatch.setattr(instance, "acquire_instance_lock", lambda: None)
    monkeypatch.setattr(instance, "request_settings", lambda: True)
    QGuiApplication.setDesktopFileName("")
    try:
        assert entry.cli([]) == 0
        assert f"{QGuiApplication.desktopFileName()}.desktop" == AUTOSTART_BASENAME
    finally:
        QGuiApplication.setDesktopFileName(before)
