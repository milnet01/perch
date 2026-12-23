"""Live test: a monitor plugged in moves the windows that belong on it.

A module of its own because its virtual KWin has two monitors; see
``test_live_kwin.py`` for how the scenarios run.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from perch.backend.types import Geometry

from . import test_live_kwin as live

pytestmark = pytest.mark.kwin

#: Read by the ``virtual_kwin_session`` fixture.
KWIN_OUTPUT_COUNT = 2

_wayland_env = live._wayland_env


def _kscreen(*settings: str) -> None:
    """Change the virtual KWin's monitors, as the user's screen settings do."""
    subprocess.run(
        ["kscreen-doctor", *settings],
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "wayland",
            "WAYLAND_DISPLAY": os.environ[live._SOCKET_ENV],
        },
        check=True,
        capture_output=True,
        timeout=20,
    )


async def _scenario_plugged_in(state_file: str) -> None:
    from perch.config.schema import validate
    from perch.core.reducer import Reducer
    from perch.core.state_store import StateStore

    b = live._backend()
    opened = live._probe_opened(b)
    await b.start()
    second = next(o.name for o in await b.list_outputs() if o.geometry.x > 0)
    rule = {
        "name": "probe on the second monitor",
        "match": {"app_id": "org.example.PerchProbe"},
        "apply": {
            "geometry": {"x": 100, "y": 120, "w": 400, "h": 300, "monitor": second}
        },
    }
    reducer = Reducer(
        backend=b,
        config=validate({"schema_version": 1, "rules": [rule]}),
        state_store=StateStore(Path(state_file)),
    )
    reducer.bind_signals()
    await reducer.start()

    async def is_open() -> bool:
        return bool(opened)

    async def unplugged() -> bool:
        return len(await b.list_outputs()) == 1

    async def placed() -> bool:
        info = await b.get_window(opened[0])
        return (info.monitor, info.geometry) == (second, Geometry(2020, 120, 400, 300))

    client = None
    try:
        # The window opens with the monitor away, so KWin has no earlier place
        # on it to put the window back to: only Perch can move it there.
        _kscreen(f"output.{second}.disable")
        await live._until(unplugged, "the second monitor to go")
        client = live._open_probe_client()
        await live._until(is_open, "the probe window to open", 10.0)
        assert not await placed()
        _kscreen(f"output.{second}.enable", f"output.{second}.position.1920,0")
        await live._until(placed, "the window to move to the monitor plugged in")
    finally:
        if client is not None:
            client.kill()
            client.wait()
        await reducer.stop()
        await b.stop()


@pytest.mark.skipif(
    shutil.which("kscreen-doctor") is None, reason="kscreen-doctor not installed"
)
def test_plugging_in_a_monitor_moves_its_windows_there(tmp_path: Path) -> None:
    """PERC-0007."""
    live._in_fresh_process(_scenario_plugged_in, str(tmp_path / "state.json"))
