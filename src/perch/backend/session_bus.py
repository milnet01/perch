"""Perch on the session bus: its well-known name, and who is calling.

The KWin and GNOME backends each claim ``io.github.milnet01.Perch`` on the
connection they talk to the compositor through: the compositor side then
answers that name's owner and nobody else (docs/security-standards.md
§D-Bus / X11 / KWin trust boundary).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from sdbus import get_current_message

#: Releases what :func:`claim_session_name` claimed.
ReleaseName = Callable[[], Awaitable[None]]


def open_session_bus() -> None:
    """Make the session bus the one sdbus uses by default.

    sdbus's own choice (``sd_bus_open``) fails inside a Flatpak, so this
    must run before the first call that names no bus.
    """
    from sdbus import sd_bus_open_user, set_default_bus

    set_default_bus(sd_bus_open_user())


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


async def name_owner(name: str) -> str | None:
    """The unique bus name owning ``name``, or ``None`` when nobody does."""
    from sdbus.dbus_exceptions import DbusNameHasNoOwnerError
    from sdbus_async.dbus_daemon import FreedesktopDbus

    try:
        return await FreedesktopDbus().get_name_owner(name)
    except DbusNameHasNoOwnerError:
        return None


async def watch_name_owner(
    name: str, on_change: Callable[[str | None], None]
) -> Callable[[], None]:
    """Call ``on_change(owner or None)`` each time ``name`` changes hands;
    returns what stops it. The watch is in place when this returns, so a
    :func:`name_owner` asked afterwards misses nothing."""
    from sdbus import get_default_bus

    def changed(message: Any) -> None:
        changed_name, _old, new = message.get_contents()
        if changed_name == name:
            on_change(new or None)

    slot = await get_default_bus().match_signal_async(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "NameOwnerChanged",
        changed,
    )
    return slot.close


def current_sender() -> str | None:
    """The unique bus name of the caller, or ``None`` outside a dispatch."""
    try:
        message = get_current_message()
    except LookupError:
        return None
    return getattr(message, "sender", None)


def json_object(payload: str) -> dict[str, Any] | None:
    """Parse a JSON object, returning ``None`` (not raising) on malformed input."""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data
