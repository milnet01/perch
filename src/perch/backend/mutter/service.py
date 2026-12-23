"""Perch's side of the GNOME extension's events: ``MutterEvents1``.

The extension calls these methods when a window or monitor changes. They are
method calls rather than signals because window titles must not be broadcast
on the session bus. Spec: ``docs/06-backend-stubs.md`` §Mutter / GNOME Shell.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from sdbus import DbusInterfaceCommonAsync, dbus_method_async

from perch.backend.session_bus import current_sender, json_object

from . import EVENTS_INTERFACE_NAME, EVENTS_OBJECT_PATH, SERVICE_NAME

log = logging.getLogger("perch.backend.mutter.service")


class EventSink(Protocol):
    """Where the events go; :class:`MutterBackend` implements it."""

    def on_window_added(self, payload: dict[str, Any]) -> None: ...
    def on_window_changed(self, payload: dict[str, Any]) -> None: ...
    def on_window_removed(self, wid: str) -> None: ...
    def on_outputs_changed(self) -> None: ...
    def on_leaving(self, locked: bool) -> None: ...
    def on_hotkey_fired(self, callback_id: str) -> None: ...


class PerchMutterEvents1(
    DbusInterfaceCommonAsync,
    interface_name=EVENTS_INTERFACE_NAME,
):
    """Exports ``io.github.milnet01.Perch.MutterEvents1`` on ``/MutterEvents``."""

    def __init__(self, sink: EventSink) -> None:
        super().__init__()
        self._sink = sink
        #: Unique bus name of the extension's current owner, GNOME Shell's
        #: connection; kept current by the backend. ``None`` while the
        #: extension is away: then every bus caller is refused.
        self.extension_owner: str | None = None

    def export(self) -> None:
        self.export_to_dbus(EVENTS_OBJECT_PATH)

    def _from_extension(self) -> bool:
        """False when this call came from anyone but the extension.

        A call with no D-Bus message in flight, as the tests make, is
        allowed: there is no sender to compare.
        """
        sender = current_sender()
        if sender is None or sender == self.extension_owner:
            return True
        log.warning(
            "dropping call from %r: %s is %r", sender, SERVICE_NAME, self.extension_owner
        )
        return False

    def _deliver(
        self, payload: str, what: str, handler: Callable[[dict[str, Any]], None]
    ) -> None:
        if not self._from_extension():
            return
        data = json_object(payload)
        if data is None:
            # Not the payload itself: it can carry a window title.
            log.warning("%s: malformed payload (%d characters)", what, len(payload))
            return
        handler(data)

    @dbus_method_async(input_signature="s", method_name="WindowAdded")
    async def window_added(self, window: str) -> None:
        self._deliver(window, "WindowAdded", self._sink.on_window_added)

    @dbus_method_async(input_signature="s", method_name="WindowChanged")
    async def window_changed(self, window: str) -> None:
        self._deliver(window, "WindowChanged", self._sink.on_window_changed)

    @dbus_method_async(input_signature="s", method_name="WindowRemoved")
    async def window_removed(self, wid: str) -> None:
        if self._from_extension():
            self._sink.on_window_removed(wid)

    @dbus_method_async(method_name="OutputsChanged")
    async def outputs_changed(self) -> None:
        if self._from_extension():
            self._sink.on_outputs_changed()

    @dbus_method_async(input_signature="b", method_name="Leaving")
    async def leaving(self, locked: bool) -> None:
        if self._from_extension():
            self._sink.on_leaving(locked)

    @dbus_method_async(input_signature="s", method_name="HotkeyFired")
    async def hotkey_fired(self, callback_id: str) -> None:
        if self._from_extension():
            self._sink.on_hotkey_fired(callback_id)


__all__ = ["EventSink", "PerchMutterEvents1"]
