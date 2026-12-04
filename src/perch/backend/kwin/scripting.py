"""Client proxies for ``org.kde.KWin`` — the compositor-side D-Bus surface.

KWin exports lowerCamelCase method names (``loadScript``, ``unloadScript``,
``isScriptLoaded``, …); ``sdbus-python`` derives a D-Bus method name from a
Python function name by ``snake_case_to_camel_case`` which uppercases the
first letter. Every method below pins ``method_name=`` explicitly so the
call lands on the real KWin method and not ``LoadScript`` etc.
"""

from __future__ import annotations

import logging
from pathlib import Path

from sdbus import (
    DbusInterfaceCommonAsync,
    dbus_method_async,
)

log = logging.getLogger("perch.backend.kwin.scripting")


KWIN_SERVICE = "org.kde.KWin"
KWIN_SCRIPTING_OBJ = "/Scripting"
KWIN_OBJECT = "/KWin"


class KWinScripting(
    DbusInterfaceCommonAsync,
    interface_name="org.kde.kwin.Scripting",
):
    """Proxy for ``/Scripting`` on ``org.kde.KWin``."""

    @dbus_method_async(
        input_signature="ss", result_signature="i", method_name="loadScript"
    )
    async def load_script(  # type: ignore[empty-body]
        self, file_path: str, plugin_id: str
    ) -> int: ...

    @dbus_method_async(
        input_signature="s", result_signature="b", method_name="unloadScript"
    )
    async def unload_script(self, plugin_id: str) -> bool:  # type: ignore[empty-body]
        ...

    @dbus_method_async(
        input_signature="s", result_signature="b", method_name="isScriptLoaded"
    )
    async def is_script_loaded(self, plugin_id: str) -> bool:  # type: ignore[empty-body]
        ...

    @dbus_method_async(input_signature="", result_signature="", method_name="start")
    async def start(self) -> None: ...


class KWinScript(
    DbusInterfaceCommonAsync,
    interface_name="org.kde.kwin.Script",
):
    """Per-script proxy for ``/Scripting/Script${id}``.

    ``load_script`` returns the integer id that names the per-script object
    path; the caller is expected to bind a :class:`KWinScript` proxy at
    ``/Scripting/Script{id}`` and call ``run()`` to actually execute the
    script's body.
    """

    @dbus_method_async(input_signature="", result_signature="", method_name="run")
    async def run(self) -> None: ...

    @dbus_method_async(input_signature="", result_signature="", method_name="stop")
    async def stop(self) -> None: ...


# ── Small orchestration helpers ────────────────────────────────────────────


async def load_and_run_script(
    scripting: KWinScripting, main_js_path: Path, load_name: str
) -> tuple[int, KWinScript]:
    """Load the already-installed ``main_js_path`` under ``load_name`` and run it.

    Copying the script into place is ``install.ensure_installed``'s job.
    ``load_name`` is :data:`~perch.backend.kwin.SCRIPT_LOAD_NAME`, never the
    package id (PERC-0097). Returns the ``(script_id, per-script proxy)``
    tuple so the caller can later stop / unload by id.
    """
    script_id = await scripting.load_script(str(main_js_path), load_name)
    if script_id < 0:
        raise RuntimeError(
            f"KWin refused loadScript for {load_name!r}; returned {script_id}"
        )
    proxy = KWinScript.new_proxy(KWIN_SERVICE, f"/Scripting/Script{script_id}")
    await proxy.run()
    log.info("loaded KWin script %s as id=%d", load_name, script_id)
    return script_id, proxy


async def unload_script_if_loaded(
    scripting: KWinScripting, load_name: str
) -> bool:
    """Best-effort unload of the script loaded under ``load_name``.

    True when nothing is loaded under that name afterwards, including when
    nothing was. False when KWin could not be asked or refused the unload.
    Used on shutdown, and before each load to clear a crashed Perch's
    script.
    """
    try:
        loaded = await scripting.is_script_loaded(load_name)
    except Exception as exc:
        # sdbus-python raises a family of D-Bus exception types that don't
        # share a common useful base, so any bus-side failure counts here.
        log.debug("is_script_loaded(%s) raised %s", load_name, exc)
        return False
    if not loaded:
        return True
    try:
        return await scripting.unload_script(load_name)
    except Exception as exc:
        log.warning("unload_script(%s) raised %s", load_name, exc)
        return False


__all__ = [
    "KWIN_OBJECT",
    "KWIN_SCRIPTING_OBJ",
    "KWIN_SERVICE",
    "KWinScript",
    "KWinScripting",
    "load_and_run_script",
    "unload_script_if_loaded",
]
