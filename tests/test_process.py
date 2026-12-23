"""Perch as a real process: what the in-process tests cannot show.

Each test starts Perch on a home of its own, with the mock backend, no
display and no session bus, and stops it as a logout does (SIGTERM).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

_CONFIG = """\
schema_version = 1

[general]
onboarding_completed = true
log_level = "info"
"""

_RUN = "import sys; from perch.__main__ import cli; sys.exit(cli(sys.argv[1:]))"

#: Says on stdout when the settings window is shown.
_ANNOUNCE_SETTINGS = """
from perch.ui.dialog import ConfigDialog
show = ConfigDialog.show
def announce(self):
    show(self)
    print("settings shown", flush=True)
ConfigDialog.show = announce
"""

#: A backend whose stop() never returns, and a short wait before the watchdog.
#: It says when it has started: stopped any earlier, Perch would not call stop().
_HANG_AT_SHUTDOWN = """
import time
from perch import __main__ as entry
from perch.backend.mock import MockBackend
entry.SHUTDOWN_GRACE_S = 0.5
start = MockBackend.start
async def announce(self):
    await start(self)
    print("backend started", flush=True)
async def stop(self):
    time.sleep(120)
MockBackend.start = announce
MockBackend.stop = stop
"""


class _Perch:
    def __init__(self, home: Path, env: dict[str, str]) -> None:
        self.log = home / "state" / "perch" / "perch.log"
        self.output = home / "output.txt"
        self._env = env
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self, *args: str, patch: str = "") -> None:
        with self.output.open("wb") as output:
            self.proc = subprocess.Popen(
                [sys.executable, "-c", patch + _RUN, *args],
                env=self._env,
                stdout=output,
                stderr=subprocess.STDOUT,
            )

    def wait_until(self, check: Callable[[], bool], what: str) -> None:
        assert self.proc is not None
        deadline = time.monotonic() + 20
        while not check():
            assert self.proc.poll() is None, f"Perch exited before {what}:\n{self.said()}"
            assert time.monotonic() < deadline, f"no {what} in 20 s:\n{self.said()}"
            time.sleep(0.05)

    def said(self) -> str:
        return self.output.read_text(errors="replace")

    def logged(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    def wait_until_running(self) -> None:
        # The first line written once the signal handlers are in place.
        self.wait_until(lambda: "backend: selected" in self.logged(), "backend")

    def terminate(self) -> int:
        assert self.proc is not None
        self.proc.send_signal(signal.SIGTERM)
        return self.proc.wait(timeout=20)


@pytest.fixture
def perch(xdg_env: Path) -> Iterator[_Perch]:
    config = xdg_env / "config" / "perch" / "config.toml"
    config.parent.mkdir()
    config.write_text(_CONFIG)
    # Short: Perch's socket goes here, and a socket path has a length limit.
    runtime = Path(tempfile.mkdtemp(prefix="perch-"))
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "PERCH_DEBUG")
    }
    env |= {
        "HOME": str(xdg_env),
        "XDG_DATA_HOME": str(xdg_env / "data"),
        "XDG_RUNTIME_DIR": str(runtime),
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/no-bus",
        "QT_QPA_PLATFORM": "offscreen",
        "PERCH_BACKEND": "mock",
    }
    running = _Perch(xdg_env, env)
    try:
        yield running
    finally:
        if running.proc is not None and running.proc.poll() is None:
            running.proc.kill()
            running.proc.wait()
        shutil.rmtree(runtime, ignore_errors=True)


@pytest.mark.parametrize("flags", [(), ("--debug",)], ids=["plain", "debug"])
def test_debug_flag_writes_debug_lines_to_the_log(
    perch: _Perch, flags: tuple[str, ...]
) -> None:
    """The config says ``info`` here: the flag must win over it."""
    perch.start(*flags)
    perch.wait_until_running()
    assert perch.terminate() == 0
    assert ("DEBUG" in perch.logged()) is bool(flags)


def test_settings_flag_opens_settings_when_perch_is_not_running(
    perch: _Perch,
) -> None:
    perch.start("--settings", patch=_ANNOUNCE_SETTINGS)
    perch.wait_until(lambda: "settings shown" in perch.said(), "settings window")
    assert perch.terminate() == 0


def test_a_shutdown_that_hangs_is_ended_by_the_watchdog(perch: _Perch) -> None:
    perch.start(patch=_HANG_AT_SHUTDOWN)
    perch.wait_until(lambda: "backend started" in perch.said(), "backend start")
    assert perch.terminate() == 0
    assert "forcing exit" in perch.logged()
