"""Live test of the GNOME backend from inside the Flatpak's sandbox.

The installed Flatpak supplies the sandbox, its Qt and its libraries; the
permissions come from this checkout's manifest and the code from its src/.
So it tests today's Perch without building a package first.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from .. import live_wayland

pytestmark = pytest.mark.gnome

APP = "io.github.milnet01.Perch"
REPO = Path(__file__).resolve().parents[3]
MANIFEST = REPO / "packaging" / "flathub" / f"{APP}.yml"

#: Install, the next start and one window opening, as Perch does them.
_INSIDE = """
import asyncio
from PySide6.QtCore import QCoreApplication
from perch.backend.mutter import MutterBackend, install
from perch.backend.session_bus import open_session_bus
from perch.paths import is_flatpak

async def run():
    assert is_flatpak()
    open_session_bus()
    install.install_extension()
    print("status", (await install.prepare_extension()).name, flush=True)
    backend = MutterBackend()
    opened = asyncio.Queue()
    backend.window_opened.connect(opened.put_nowait)
    await backend.start()
    print("started", flush=True)
    info = await asyncio.wait_for(opened.get(), 20)
    print("opened", info.title, flush=True)
    await backend.stop()

app = QCoreApplication([])
asyncio.run(run())
"""

_WINDOW = """
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
window = QWidget()
window.setWindowTitle("from-the-host")
window.show()
app.exec()
"""


def _flatpak_dir() -> str:
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return os.environ.get("FLATPAK_USER_DIR") or f"{data}/flatpak"


def test_the_sandbox_lets_perch_and_its_extension_talk(tmp_path: Path) -> None:
    """PERC-0255: the calls to io.github.milnet01.Perch.Mutter, its calls
    back, and the extension's folder, with no more than the manifest grants."""
    if shutil.which("flatpak") is None:
        pytest.skip("flatpak not installed; live test skipped")
    user_dir = _flatpak_dir()
    grants = yaml.safe_load(MANIFEST.read_text())["finish-args"]
    with live_wayland.gnome_shell(tmp_path, extension=True) as session:
        session.env["FLATPAK_USER_DIR"] = user_dir
        session.env["QT_QPA_PLATFORM"] = "wayland"
        known = subprocess.run(["flatpak", "info", APP], env=session.env, capture_output=True)
        if known.returncode != 0:
            pytest.skip(f"{APP} is not installed as a Flatpak; live test skipped")
        session.run("gnome-extensions", "disable", live_wayland.EXTENSION_UUID)
        inside = subprocess.Popen(
            [
                "flatpak", "run", *grants, f"--filesystem={REPO}:ro",
                f"--env=PYTHONPATH={REPO / 'src'}", "--command=python3", APP, "-c", _INSIDE,
            ],
            env=session.env, stdout=subprocess.PIPE, text=True,
        )
        try:
            assert inside.stdout is not None
            said = [inside.stdout.readline().strip() for _ in range(2)]
            assert said == ["status READY", "started"]
            session.spawn(sys.executable, "-c", _WINDOW)
            assert inside.stdout.readline().strip() == "opened from-the-host"
            assert inside.wait(timeout=20) == 0
        finally:
            inside.terminate()
            inside.wait()
            # Flatpak's document portal mounts itself in the runtime folder.
            subprocess.run(
                ["fusermount3", "-uz", f"{session.env['XDG_RUNTIME_DIR']}/doc"],
                capture_output=True,
            )
