"""Perch's GNOME Shell extension on this machine: its state, and installing it.

GNOME Shell loads extensions from the user's data folder and finds new files
only at login. So installing is two steps: copy the files now, switch the
extension on at the next start. Nothing here acts on its own: a new install
and "Turn on" follow a click (``perch.ui.gnome_extension``), and only an
already installed copy is updated. Spec: ``docs/06-backend-stubs.md``
§Installing the extension.
"""

from __future__ import annotations

import asyncio
import json
import logging
from enum import Enum, auto
from pathlib import Path
from typing import Any

from perch.backend.session_bus import name_owner
from perch.paths import ensure_dir, host_data_home, state_dir

from . import (
    BUNDLED_EXTENSION_DIR,
    EXTENSION_UUID,
    OBJECT_PATH,
    PROTOCOL_VERSION,
    SERVICE_NAME,
)
from .proxy import (
    SHELL_EXTENSIONS_NAME,
    SHELL_EXTENSIONS_PATH,
    MutterProxy,
    ShellExtensionsProxy,
)

log = logging.getLogger("perch.backend.mutter.install")

#: How long GNOME may take to answer one question about its extensions.
ANSWER_TIMEOUT_S = 5.0

# GNOME's ExtensionState (js/misc/extensionUtils.js).
_STATE_INACTIVE = 2
_STATE_ERROR = 3
_STATE_OUT_OF_DATE = 4
_STATE_INITIALIZED = 6


class ExtensionStatus(Enum):
    """Where Perch's extension stands."""

    #: Switched on; loading or loaded.
    READY = auto()
    NOT_INSTALLED = auto()
    #: GNOME knows it, and it is switched off.
    DISABLED = auto()
    #: Its files are there but GNOME has not read them, or GNOME still runs
    #: an older copy.
    NEEDS_LOGIN = auto()
    #: The user has switched all extensions off.
    EXTENSIONS_OFF = auto()
    #: GNOME says the extension does not support this GNOME version.
    UNSUPPORTED_GNOME = auto()
    #: GNOME reports an error loading it.
    FAILED = auto()


class ExtensionInstallRefused(OSError):
    """The extension's folder, or a file in it, is a symlink."""


def extension_dir() -> Path:
    """Where GNOME Shell reads the user's copy of the extension."""
    return host_data_home() / "gnome-shell" / "extensions" / EXTENSION_UUID


def pending_marker() -> Path:
    """Present from Install until the extension has been switched on."""
    return state_dir() / "gnome-extension-pending"


def _version(folder: Path) -> int | None:
    """``version`` in a folder's metadata.json; None when it has none.

    The Flatpak's permission creates the folder empty, so a folder alone does
    not mean the extension is installed.
    """
    try:
        data = json.loads((folder / "metadata.json").read_text())
    except (OSError, ValueError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return version if isinstance(version, int) else 0


# ── Status ─────────────────────────────────────────────────────────────────


async def _running_protocol() -> str | None:
    """What the running extension's ``ping`` answers; None when none runs."""
    try:
        if await name_owner(SERVICE_NAME) is None:
            return None
        proxy = MutterProxy.new_proxy(SERVICE_NAME, OBJECT_PATH)
        return await asyncio.wait_for(proxy.ping(), ANSWER_TIMEOUT_S)
    except Exception as exc:
        log.debug("the GNOME extension did not answer ping: %s", exc)
        return None


async def _ask_gnome() -> tuple[bool, dict[str, Any]]:
    """Whether extensions are allowed at all, and what GNOME knows of Perch's."""
    proxy = ShellExtensionsProxy.new_proxy(SHELL_EXTENSIONS_NAME, SHELL_EXTENSIONS_PATH)

    async def ask() -> tuple[bool, dict[str, Any]]:
        info = await proxy.get_extension_info(EXTENSION_UUID)
        return await proxy.user_extensions_enabled, {k: v[1] for k, v in info.items()}

    return await asyncio.wait_for(ask(), ANSWER_TIMEOUT_S)


async def extension_status() -> ExtensionStatus:
    protocol = await _running_protocol()
    if protocol == PROTOCOL_VERSION:
        return ExtensionStatus.READY
    if protocol is not None:
        return ExtensionStatus.NEEDS_LOGIN
    installed = _version(extension_dir())
    try:
        allowed, info = await _ask_gnome()
    except Exception as exc:
        log.info("GNOME did not answer about its extensions: %s", exc)
        allowed, info = True, {}
    if "state" not in info:
        return (
            ExtensionStatus.NOT_INSTALLED if installed is None else ExtensionStatus.NEEDS_LOGIN
        )
    return _known_status(allowed, info, installed)


def _known_status(
    allowed: bool, info: dict[str, Any], installed: int | None
) -> ExtensionStatus:
    """The status of an extension GNOME has read."""
    state = int(info["state"])
    # A copy still being loaded is in the error state with no error text.
    failed = state == _STATE_ERROR and bool(info.get("error"))
    # GNOME keeps the files it read at login; the folder may hold newer ones.
    outdated = installed is not None and int(info.get("version") or 0) < installed
    if failed or state == _STATE_OUT_OF_DATE:
        if outdated:
            return ExtensionStatus.NEEDS_LOGIN
        return ExtensionStatus.FAILED if failed else ExtensionStatus.UNSUPPORTED_GNOME
    if not allowed:
        return ExtensionStatus.EXTENSIONS_OFF
    enabled = info.get("enabled", state not in (_STATE_INACTIVE, _STATE_INITIALIZED))
    if enabled:
        return ExtensionStatus.READY
    # Switching it on now would run the older files.
    return ExtensionStatus.NEEDS_LOGIN if outdated else ExtensionStatus.DISABLED


# ── Changes ────────────────────────────────────────────────────────────────


def _copy_files() -> None:
    """Write the bundled files into the extension's folder.

    In place, because in the Flatpak the folder is a mount and cannot be
    renamed; metadata.json last, so a half-written copy keeps its old version
    and is written again. Raises :class:`OSError`.
    """
    target = extension_dir()
    names = sorted(
        (p.name for p in BUNDLED_EXTENSION_DIR.iterdir() if p.is_file()),
        key=lambda name: name == "metadata.json",
    )
    for path in (target, *(target / name for name in names)):
        if path.is_symlink():
            raise ExtensionInstallRefused(f"{path} is a symbolic link")
    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        (target / name).write_bytes((BUNDLED_EXTENSION_DIR / name).read_bytes())


def install_extension() -> None:
    """Copy the files and note that the user asked for the extension.

    Only from a click. Raises :class:`OSError` when the folder cannot be
    written, and then leaves no note.
    """
    _copy_files()
    marker = pending_marker()
    ensure_dir(marker.parent)
    marker.touch()
    log.info("installed the GNOME extension into %s", extension_dir())


async def enable_extension() -> bool:
    """Switch the extension on. False when GNOME does not know it or does
    not answer."""
    proxy = ShellExtensionsProxy.new_proxy(SHELL_EXTENSIONS_NAME, SHELL_EXTENSIONS_PATH)
    try:
        enabled = await asyncio.wait_for(
            proxy.enable_extension(EXTENSION_UUID), ANSWER_TIMEOUT_S
        )
    except Exception as exc:
        log.warning("GNOME did not switch the extension on: %s", exc)
        return False
    if enabled:
        # The install is finished: from here on, off means the user's choice.
        pending_marker().unlink(missing_ok=True)
    return bool(enabled)


def _update_installed() -> None:
    """Replace an older installed copy with the bundled one."""
    installed, bundled = _version(extension_dir()), _version(BUNDLED_EXTENSION_DIR)
    if installed is None or bundled is None or installed >= bundled:
        return
    try:
        _copy_files()
    except OSError as exc:
        log.warning("could not update the GNOME extension: %s", exc)
    else:
        log.info("updated the GNOME extension from version %d to %d", installed, bundled)


async def prepare_extension() -> ExtensionStatus:
    """Run at each start: update an installed copy, and finish an install the
    user asked for. Never installs, and never switches on an extension the
    user switched off."""
    _update_installed()
    status = await extension_status()
    marker = pending_marker()
    if not marker.exists():
        return status
    if status is ExtensionStatus.DISABLED and await enable_extension():
        status = ExtensionStatus.READY
    if status is ExtensionStatus.READY:
        marker.unlink(missing_ok=True)
    return status


__all__ = [
    "ExtensionInstallRefused",
    "ExtensionStatus",
    "enable_extension",
    "extension_dir",
    "extension_status",
    "install_extension",
    "pending_marker",
    "prepare_extension",
]
