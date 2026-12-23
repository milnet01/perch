"""Live Sway, Hyprland and GNOME Shell sessions for the backend tests.

Each runs headless, on a home, runtime folder and (for GNOME) session bus of
its own, so nothing reaches the desktop the tests run on. Hyprland has no
headless mode, so it runs nested inside a headless GNOME Shell: Sway and
Weston are too old a Wayland host for it. Every session skips its test when
the compositor is not installed.

Windows come from ``weston-terminal``, a plain Wayland client.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

#: Runs JavaScript inside the private GNOME Shell, for :meth:`Session.shell_js`.
TEST_EXTENSION_UUID = "perch-test@milnet01.github.io"
TEST_EXTENSION_SRC = Path(__file__).resolve().parent / "gnome_test_extension"

EXTENSION_UUID = "perch@milnet01.github.io"
EXTENSION_SRC = (
    Path(__file__).resolve().parents[2] / "src" / "perch" / "backend" / "mutter" / "extension"
)


def wait_for(predicate: Callable[[], object], timeout: float = 10.0, what: str = "") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise TimeoutError(f"timed out waiting for {what or predicate}")


def _require(*tools: str) -> None:
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        pytest.skip(f"{', '.join(missing)} not installed; live test skipped")


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


@dataclass
class Session:
    """A running compositor: the environment a client of it needs."""

    env: dict[str, str]
    log: Path
    _clients: list[subprocess.Popen[bytes]] = field(default_factory=list)

    def spawn(self, *argv: str) -> subprocess.Popen[bytes]:
        proc = subprocess.Popen(
            list(argv), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        self._clients.append(proc)
        return proc

    def run(self, *argv: str) -> str:
        return subprocess.run(
            list(argv), env=self.env, capture_output=True, text=True, check=True, timeout=10
        ).stdout

    def shell_js(self, code: str) -> Any:
        """Run ``code`` as a function body inside GNOME Shell; its return
        value comes back through JSON. Needs ``gnome_shell(extension=True)``."""
        out = self.run(
            "gdbus", "call", "--session", "--dest", "io.github.milnet01.PerchTest",
            "--object-path", "/PerchTest",
            "--method", "io.github.milnet01.PerchTest1.Run", code,
        )
        return json.loads(ast.literal_eval(out)[0])

    def apply(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Point this process at the session, as the backend reads it."""
        for key, value in self.env.items():
            monkeypatch.setenv(key, value)

    def close_clients(self) -> None:
        for proc in self._clients:
            _stop(proc)
        self._clients.clear()


@contextmanager
def _base(tmp_path: Path) -> Iterator[tuple[dict[str, str], Path]]:
    """A home under tmp_path and a short runtime folder (a socket path must
    fit in 108 bytes; Hyprland's alone is over 80)."""
    home = tmp_path / "home"
    home.mkdir()
    parent = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    runtime = Path(tempfile.mkdtemp(prefix="pt", dir=parent))
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
    }
    try:
        yield env, runtime
    finally:
        shutil.rmtree(runtime, ignore_errors=True)


@contextmanager
def sway(tmp_path: Path) -> Iterator[Session]:
    """A headless Sway with one 1920x1080 output."""
    _require("sway", "weston-terminal")
    with _base(tmp_path) as (env, runtime):
        config = runtime / "sway.conf"
        config.write_text("output HEADLESS-1 mode 1920x1080@60Hz\nxwayland disable\n")
        log = tmp_path / "sway.log"
        proc = subprocess.Popen(
            ["sway", "-c", str(config)],
            env={
                **env,
                "WLR_BACKENDS": "headless",
                "WLR_LIBINPUT_NO_DEVICES": "1",
                "WLR_RENDERER": "pixman",
            },
            stdout=log.open("wb"),
            stderr=subprocess.STDOUT,
        )
        session = Session(env={**env, "WAYLAND_DISPLAY": "wayland-1"}, log=log)
        try:
            wait_for(lambda: list(runtime.glob("sway-ipc.*.sock")), what="sway IPC socket")
            session.env["SWAYSOCK"] = str(next(runtime.glob("sway-ipc.*.sock")))
            yield session
        finally:
            session.close_clients()
            _stop(proc)


def _install_extension(env: dict[str, str]) -> None:
    extensions = Path(env["XDG_DATA_HOME"]) / "gnome-shell" / "extensions"
    shutil.copytree(EXTENSION_SRC, extensions / EXTENSION_UUID)
    shutil.copytree(TEST_EXTENSION_SRC, extensions / TEST_EXTENSION_UUID)
    for key, value in (
        ("enabled-extensions", f"['{EXTENSION_UUID}', '{TEST_EXTENSION_UUID}']"),
        ("disable-user-extensions", "false"),
    ):
        subprocess.run(
            ["gsettings", "set", "org.gnome.shell", key, value],
            env=env, check=True, timeout=10,
        )


@contextmanager
def gnome_shell(
    tmp_path: Path, *, extension: bool, monitors: int = 1, x11: bool = False
) -> Iterator[Session]:
    """A headless GNOME Shell with 1920x1080 virtual monitors side by side,
    on a session bus of its own; with Perch's extension enabled, and X11
    programs allowed, if asked."""
    _require("gnome-shell", "dbus-daemon", "gsettings", "weston-terminal")
    with _base(tmp_path) as (env, runtime):
        bus = subprocess.Popen(
            [
                "dbus-daemon", "--session", "--nofork", "--print-address=1",
                f"--address=unix:dir={env['XDG_RUNTIME_DIR']}",
            ],
            env=env, stdout=subprocess.PIPE,
        )
        assert bus.stdout is not None
        env["DBUS_SESSION_BUS_ADDRESS"] = bus.stdout.readline().decode().strip()
        log = tmp_path / "gnome-shell.log"
        shell: subprocess.Popen[bytes] | None = None
        session = Session(env={**env, "WAYLAND_DISPLAY": "wayland-g"}, log=log)
        try:
            if extension:
                _install_extension(env)
            shell = subprocess.Popen(
                [
                    "gnome-shell", "--headless", "--wayland", *([] if x11 else ["--no-x11"]),
                    *["--virtual-monitor", "1920x1080"] * monitors,
                    "--wayland-display", "wayland-g",
                ],
                env={**env, "XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "GNOME"},
                stdout=log.open("wb"),
                stderr=subprocess.STDOUT,
            )
            wait_for(
                lambda: "GNOME Shell started" in log.read_text(errors="replace"),
                timeout=30.0, what="GNOME Shell to start",
            )
            session.env["XDG_SESSION_TYPE"] = "wayland"
            session.env["XDG_CURRENT_DESKTOP"] = "GNOME"
            if x11:
                display = re.search(r"X11 display (:\d+)", log.read_text(errors="replace"))
                assert display is not None
                session.env["DISPLAY"] = display[1]
                session.env["XAUTHORITY"] = str(next(runtime.glob(".mutter-Xwaylandauth.*")))
            yield session
        finally:
            session.close_clients()
            if shell is not None:
                _stop(shell)
            _stop(bus)


#: The two config languages Hyprland reads; since 0.57 its dispatch
#: commands follow whichever the user's config is written in.
HYPRLAND_CONFIGS = {
    "hyprlang": (
        "hyprland.conf",
        "misc {\n  disable_hyprland_logo = true\n  disable_splash_rendering = true\n}\n",
    ),
    "lua": (
        "hyprland.lua",
        'hl.config({ misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })\n',
    ),
}


@contextmanager
def hyprland(tmp_path: Path, config: str = "hyprlang") -> Iterator[Session]:
    """Hyprland nested in a headless GNOME Shell, its config in the user's
    config folder in the language named."""
    _require("Hyprland", "hyprctl")
    with gnome_shell(tmp_path, extension=False) as host:
        runtime = Path(host.env["XDG_RUNTIME_DIR"])
        name, text = HYPRLAND_CONFIGS[config]
        config_dir = Path(host.env["XDG_CONFIG_HOME"]) / "hypr"
        config_dir.mkdir(parents=True)
        (config_dir / name).write_text(text)
        log = tmp_path / "hyprland.log"
        proc = subprocess.Popen(
            ["Hyprland"],
            env={**host.env, "HYPRLAND_NO_CRASHREPORTER": "1"},
            stdout=log.open("wb"),
            stderr=subprocess.STDOUT,
        )
        session = Session(env=dict(host.env), log=log)
        try:
            wait_for(
                lambda: list(runtime.glob("hypr/*/.socket2.sock"))
                and list(runtime.glob("hypr/*/.socket.sock")),
                timeout=20.0, what="Hyprland's sockets",
            )
            sig = next(runtime.glob("hypr/*/.socket2.sock")).parent.name
            session.env["HYPRLAND_INSTANCE_SIGNATURE"] = sig
            session.env["WAYLAND_DISPLAY"] = _hyprland_display(runtime, host.env["WAYLAND_DISPLAY"])
            for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE"):
                session.env.pop(key, None)
            yield session
        finally:
            session.close_clients()
            _stop(proc)


def _hyprland_display(runtime: Path, host_display: str) -> str:
    wait_for(
        lambda: [p for p in runtime.glob("wayland-*") if not p.name.endswith(".lock")
                 and p.name != host_display],
        what="Hyprland's Wayland socket",
    )
    return next(
        p.name for p in runtime.glob("wayland-*")
        if not p.name.endswith(".lock") and p.name != host_display
    )
