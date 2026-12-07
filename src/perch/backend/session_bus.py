"""Claiming Perch's well-known name on the session bus.

The KWin and GNOME backends each claim ``io.github.milnet01.Perch`` on the
connection they talk to the compositor through: the compositor side then
answers that name's owner and nobody else (docs/security-standards.md
§D-Bus / X11 / KWin trust boundary).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

#: Releases what :func:`claim_session_name` claimed.
ReleaseName = Callable[[], Awaitable[None]]


async def claim_session_name(service_name: str) -> ReleaseName:
    """Open the session bus, claim ``service_name`` and return its release.

    Each start() opens a fresh connection and stop() releases the name, so
    a name already held means another process: a second Perch. Swallowing
    that let this copy believe it owned the service while every command
    timed out, so it is raised.
    """
    from sdbus import (
        request_default_bus_name_async,
        sd_bus_open_user,
        set_default_bus,
    )

    bus = sd_bus_open_user()
    set_default_bus(bus)
    await request_default_bus_name_async(service_name)

    async def release() -> None:
        msg = bus.new_method_call_message(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ReleaseName",
        )
        msg.append_data("s", service_name)
        await bus.call_async(msg)

    return release
