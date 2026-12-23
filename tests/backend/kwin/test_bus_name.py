"""The KWin backend's bus-name claim on a private bus (PERC-0049)."""

from __future__ import annotations

import asyncio
import os
import select
import subprocess
import sys
import time
from collections.abc import Iterator

import pytest

from .conftest import _have_dbus_daemon, _start_dbus_daemon, restored_default_bus

_NAME = "io.github.milnet01.Perch.BusNameTest"


@pytest.fixture
def private_bus(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    if not _have_dbus_daemon():
        pytest.skip("dbus-daemon not installed")
    proc, address = _start_dbus_daemon()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
    try:
        with restored_default_bus():
            yield address
    finally:
        proc.terminate()
        proc.wait(timeout=5.0)


def test_the_default_bus_is_put_back(private_bus: str) -> None:
    from sdbus import sd_bus_open_user, set_default_bus
    from sdbus.default_bus import bus_tls

    del private_bus
    before = bus_tls.bus
    with restored_default_bus():
        set_default_bus(sd_bus_open_user())
        assert bus_tls.bus is not before
    assert bus_tls.bus is before


def test_the_private_bus_can_start_no_service(private_bus: str) -> None:
    """PERC-0237: each live KWin run left xdg-desktop-portal and ksecretd
    running, started by the private bus and never stopped."""
    from sdbus import sd_bus_open_user, set_default_bus
    from sdbus_async.dbus_daemon import FreedesktopDbus

    del private_bus

    async def startable() -> list[str]:
        set_default_bus(sd_bus_open_user())
        return await FreedesktopDbus().list_activatable_names()

    assert asyncio.run(startable()) == ["org.freedesktop.DBus"]


def test_a_name_held_by_another_process_is_not_treated_as_ours(
    private_bus: str,
) -> None:
    """The suppressed SdBusRequestNameExistsError let a second Perch
    believe it owned the service while every command timed out."""
    from sdbus.sd_bus_internals import SdBusRequestNameExistsError

    from perch.backend.kwin.backend import _default_bus_setup

    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sdbus, time;"
            "sdbus.set_default_bus(sdbus.sd_bus_open_user());"
            f"sdbus.request_default_bus_name({_NAME!r});"
            "print('held', flush=True); time.sleep(30)",
        ],
        env={**os.environ, "DBUS_SESSION_BUS_ADDRESS": private_bus},
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        ready, _, _ = select.select([holder.stdout], [], [], 10.0)
        assert ready, "the other process never claimed the name"
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(SdBusRequestNameExistsError):
            asyncio.run(_default_bus_setup(_NAME))
    finally:
        holder.kill()
        holder.wait()


def test_a_released_name_can_be_claimed_again(
    private_bus: str,
) -> None:
    """PERC-0194: stop() releases the name, so a restart in one process
    claims it afresh and another process can take it after stop."""
    from perch.backend.kwin.backend import _default_bus_setup

    del private_bus

    async def twice() -> None:
        release = await _default_bus_setup(_NAME)
        await release()
        release = await _default_bus_setup(_NAME)
        await release()

    started = time.monotonic()
    asyncio.run(twice())
    assert time.monotonic() - started < 10


def test_a_second_claim_without_release_is_refused(private_bus: str) -> None:
    """PERC-0194: the same-process case used to count as success while the
    name stayed on the old connection."""
    from sdbus.sd_bus_internals import SdBusRequestNameExistsError

    from perch.backend.kwin.backend import _default_bus_setup

    del private_bus

    async def twice() -> None:
        await _default_bus_setup(_NAME)
        await _default_bus_setup(_NAME)

    with pytest.raises(SdBusRequestNameExistsError):
        asyncio.run(twice())
