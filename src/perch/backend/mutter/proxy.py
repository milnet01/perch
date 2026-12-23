"""D-Bus proxies: Perch's GNOME extension, and GNOME's own extension manager."""

from __future__ import annotations

from typing import Any

from sdbus import DbusInterfaceCommonAsync, dbus_method_async, dbus_property_async

from . import INTERFACE_NAME

# The extension side returns JSON strings for the "shaped" replies
# (list_windows, list_outputs, get_window, set_* error envelopes) so we
# can evolve the schema without renumbering D-Bus signatures every
# release. Ping / desktop counts are plain integers.


class MutterProxy(
    DbusInterfaceCommonAsync,
    interface_name=INTERFACE_NAME,
):
    """sdbus proxy for ``io.github.milnet01.Perch.Mutter1``.

    Each method names its D-Bus member: sdbus otherwise turns
    ``list_windows`` into ``ListWindows``, which the extension does not
    export (PERC-0212).

    The ``# type: ignore[empty-body]`` markers are the standard pattern for
    sdbus proxy classes — the decorator supplies the runtime body but
    mypy still sees ``...``.
    """

    @dbus_method_async(result_signature="s", method_name="ping")
    async def ping(self) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(result_signature="s", method_name="subscribe")
    async def subscribe(self) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(result_signature="s", method_name="active_window")
    async def active_window(self) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(result_signature="s", method_name="list_windows")
    async def list_windows(self) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(input_signature="s", result_signature="s", method_name="get_window")
    async def get_window(self, wid: str) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(result_signature="s", method_name="list_outputs")
    async def list_outputs(self) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(result_signature="i", method_name="current_workspace")
    async def current_workspace(self) -> int: ...  # type: ignore[empty-body]

    @dbus_method_async(result_signature="i", method_name="workspace_count")
    async def workspace_count(self) -> int: ...  # type: ignore[empty-body]

    @dbus_method_async(input_signature="s", result_signature="s", method_name="set_geometry")
    async def set_geometry(self, request_json: str) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(input_signature="ss", result_signature="s", method_name="set_state")
    async def set_state(self, wid: str, state: str) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(input_signature="s", result_signature="s", method_name="close_window")
    async def close_window(self, wid: str) -> str: ...  # type: ignore[empty-body]

    @dbus_method_async(input_signature="ss", result_signature="s", method_name="register_hotkey")
    async def register_hotkey(  # type: ignore[empty-body]
        self, callback_id: str, accel: str
    ) -> str: ...

    @dbus_method_async(input_signature="s", method_name="unregister_hotkey")
    async def unregister_hotkey(self, callback_id: str) -> None: ...


#: GNOME's service for listing and enabling extensions.
SHELL_EXTENSIONS_NAME = "org.gnome.Shell.Extensions"
SHELL_EXTENSIONS_PATH = "/org/gnome/Shell/Extensions"


class ShellExtensionsProxy(
    DbusInterfaceCommonAsync,
    interface_name="org.gnome.Shell.Extensions",
):
    """The members of ``org.gnome.Shell.Extensions`` Perch uses."""

    @dbus_method_async(
        input_signature="s", result_signature="a{sv}", method_name="GetExtensionInfo"
    )
    async def get_extension_info(  # type: ignore[empty-body]
        self, uuid: str
    ) -> dict[str, tuple[str, Any]]: ...

    @dbus_method_async(input_signature="s", result_signature="b", method_name="EnableExtension")
    async def enable_extension(self, uuid: str) -> bool: ...  # type: ignore[empty-body]

    @dbus_property_async(property_signature="b", property_name="UserExtensionsEnabled")
    def user_extensions_enabled(self) -> bool: ...  # type: ignore[empty-body]
