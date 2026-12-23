"""Autostart-at-login plumbing.

Two transports, one ``sync(enabled)`` façade:

* **XDG path** (non-Flatpak). Writes or removes
  ``$XDG_CONFIG_HOME/autostart/io.github.milnet01.Perch.desktop``. This is
  the freedesktop autostart spec — every session manager picks it up.
  Under an AppImage the entry runs ``$APPIMAGE`` rather than ``perch``.
* **Portal path** (Flatpak). Calls
  ``org.freedesktop.portal.Background.RequestBackground`` with
  ``autostart=True``. Portal shows the user a permission prompt on first
  use; subsequent ``sync`` calls flip the flag without re-prompting.

Which transport we pick is determined by :func:`is_flatpak` — the
Flatpak sandbox mounts a well-known marker at ``/.flatpak-info``. That
probe is the canonical detection pattern used by GNOME, KDE, and every
portal-aware application.

``sync(enabled)`` is idempotent. Calling it with ``True`` on a system
where autostart is already enabled is a no-op; likewise ``False`` with
no autostart entry present.

The Qt config-dialog ``saved`` signal calls :func:`sync_from_config` so
toggling the ``Start Perch at login`` checkbox takes effect
immediately. :mod:`perch.app` calls it once at startup to reconcile any
drift (e.g. the user manually edited their autostart folder).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

from . import portal
from .config import Config
from .paths import is_flatpak, xdg_base
from .tasks import spawn

log = logging.getLogger(__name__)


#: Stable basename for the autostart desktop file. It is the installed
#: desktop file's id, so session managers can correlate Perch's autostart
#: entry with the application.
AUTOSTART_BASENAME = "io.github.milnet01.Perch.desktop"


def autostart_dir() -> Path:
    """``$XDG_CONFIG_HOME/autostart``, following the same XDG fallback rules
    as :func:`perch.paths.config_dir`.
    """
    return xdg_base("XDG_CONFIG_HOME", ".config") / "autostart"


def autostart_file() -> Path:
    """Absolute path to Perch's autostart entry (may or may not exist)."""
    return autostart_dir() / AUTOSTART_BASENAME


# ── XDG transport ────────────────────────────────────────────────────────────


# The fields match data/io.github.milnet01.Perch.desktop (a test holds them
# together). The AppImage's own desktop file says Icon=perch only because
# appimagetool needs Icon to name the icon file inside the AppImage.
_XDG_DESKTOP_TEMPLATE = """\
[Desktop Entry]
Type=Application
Name=Perch
GenericName=Window Geometry Manager
Comment=Remember where your windows belong
Icon=io.github.milnet01.Perch
Exec={exec}
Terminal=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
"""


def _exec_value() -> str:
    """The autostart entry's ``Exec`` value.

    An AppImage puts no ``perch`` on ``$PATH``; its runtime sets ``$APPIMAGE``
    to the file's absolute path, so that path is what the session manager must
    run. It is quoted per the Desktop Entry spec: inside the quotes a double
    quote, a backtick, ``$`` and ``\\`` take a backslash, the file's own string escaping
    then doubles every backslash, a newline, tab or carriage return becomes
    ``\\n``, ``\\t`` or ``\\r`` so the value stays on one line, and a literal
    ``%`` is written ``%%``. Every startup re-syncs, so a newer AppImage
    rewrites the path itself.
    """
    appimage = os.environ.get("APPIMAGE")
    if not appimage:
        return "perch"
    arg = "".join("\\" + c if c in '"`$\\' else c for c in appimage)
    escaped = (
        arg.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
        .replace("%", "%%")
    )
    return '"' + escaped + '"'


def xdg_enable() -> None:
    """Write the autostart entry (idempotent)."""
    path = autostart_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Atomic write via temp-and-rename — a half-written autostart file
    # would confuse the session manager on next login.
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        _XDG_DESKTOP_TEMPLATE.format(exec=_exec_value()), encoding="utf-8"
    )
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    log.info("autostart enabled (XDG): %s", path)


def xdg_disable() -> None:
    """Remove the autostart entry (idempotent — missing file is fine)."""
    path = autostart_file()
    try:
        path.unlink()
    except FileNotFoundError:
        return
    log.info("autostart disabled (XDG): %s removed", path)


# ── Portal transport ─────────────────────────────────────────────────────────


#: Type of the ``sdbus.DbusInterfaceCommonAsync`` subclass we pass around.
#: Kept as ``Any`` because the import is lazy — on a test box without an
#: sdbus build we still want :func:`sync` to import without exploding.
PortalFactory = Callable[[], Any]

#: Portal root object path — every portal interface lives on the same object.
PORTAL_OBJECT = "/org/freedesktop/portal/desktop"

#: Success code of an ``org.freedesktop.portal.Request`` response.
PORTAL_RESPONSE_SUCCESS = 0

#: How long to wait for the Request's ``Response`` signal. The portal shows
#: a permission dialog on the first call per install and the response only
#: arrives once the user has answered, so this is deliberately generous —
#: the call runs as a background task and blocks nothing.
PORTAL_RESPONSE_TIMEOUT_S = 300.0


async def portal_set_autostart(
    enabled: bool,
    *,
    factory: PortalFactory | None = None,
    subscriber: portal.Subscriber | None = None,
    sender: portal.SenderName | None = None,
    timeout_s: float = PORTAL_RESPONSE_TIMEOUT_S,
) -> bool:
    """Ask the Background portal to enable/disable autostart for this app.

    Returns True when the portal reports autostart as granted, and False
    for every other outcome — a refusal, a timeout, or no portal at all.

    ``RequestBackground`` does not return the result. It returns the object
    path of an ``org.freedesktop.portal.Request``, and the outcome arrives
    later as that request's ``Response`` signal, carrying
    ``(uint32 response, a{sv} results)``, and it can arrive before the call
    returns. :func:`perch.portal.call_with_response` subscribes first; the
    KWin hotkey provider uses the same helper.

    ``factory``, ``subscriber`` and ``sender`` are injection seams for
    tests. Production callers leave them as ``None``.

    Note: on the first call per Flatpak install, the portal shows a
    permission prompt. Subsequent calls flip the flag silently. If the
    user denies the prompt, the response carries ``autostart=False`` and
    the portal won't autostart us; we log at WARNING and treat that as
    "user said no" rather than as an error.
    """
    proxy = (factory or _build_portal_proxy)()
    from PySide6.QtCore import QCoreApplication

    # Shown to the user in the portal's permission dialog.
    reason = QCoreApplication.translate(
        "perch.autostart", "Perch keeps window geometry in sync across sessions."
    )
    options: dict[str, Any] = {
        "autostart": ("b", enabled),
        "reason": ("s", reason),
    }
    if enabled:
        # Exec line the portal hands to the session manager. ``perch`` is
        # on $PATH inside the sandbox courtesy of the wheel's entry point.
        options["commandline"] = ("as", ["perch"])
    def invoke(token: str) -> Any:
        return proxy.request_background(
            "", {**options, "handle_token": ("s", token)}
        )

    try:
        response = await portal.call_with_response(
            invoke, timeout_s=timeout_s, subscriber=subscriber, sender=sender
        )
    except Exception as exc:
        log.warning("portal RequestBackground failed: %s", exc)
        return False
    if response is None:
        log.warning(
            "portal RequestBackground: no Response within %.0fs", timeout_s
        )
        return False
    status, results = response
    if status != PORTAL_RESPONSE_SUCCESS:
        log.warning("portal RequestBackground refused (response=%s)", status)
        return False
    granted = bool(_unwrap_variant(results.get("autostart", False)))
    log.info(
        "portal RequestBackground: autostart requested=%s granted=%s",
        enabled,
        granted,
    )
    return granted


def _unwrap_variant(value: Any) -> Any:
    """Unwrap an sdbus variant tuple ``(signature, value)`` to its value."""
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        return value[1]
    return value


@cache
def _background_portal() -> Any:
    """The portal's interface. Once per run: sdbus refuses to define an
    interface twice."""
    from sdbus import (
        DbusInterfaceCommonAsync,
        dbus_method_async,
    )

    class BackgroundPortalProxy(
        DbusInterfaceCommonAsync,
        interface_name="org.freedesktop.portal.Background",
    ):
        """Minimal proxy for the Background portal's ``RequestBackground``.

        We only wire the one method; the portal exposes more (NotifyBackground,
        SetStatus) but Perch doesn't need them for autostart toggling.
        """

        @dbus_method_async(
            input_signature="sa{sv}",
            result_signature="o",
            method_name="RequestBackground",
        )
        async def request_background(  # type: ignore[empty-body]
            self, parent_window: str, options: dict[str, Any]
        ) -> str: ...

    return BackgroundPortalProxy


def _build_portal_proxy() -> Any:
    """Construct the real sdbus proxy. Split out so tests don't import sdbus."""
    return _background_portal().new_proxy(portal.PORTAL_SERVICE, PORTAL_OBJECT)


# ── Façade ──────────────────────────────────────────────────────────────────


def sync(
    enabled: bool,
    *,
    flatpak: bool | None = None,
    portal_factory: PortalFactory | None = None,
    portal_subscriber: portal.Subscriber | None = None,
    portal_sender: portal.SenderName | None = None,
) -> None:
    """Reconcile the system's autostart state with ``enabled``.

    Synchronous for the XDG path (the normal case). For the portal path,
    schedules the async portal call on the running loop if one exists;
    otherwise runs it to completion via :func:`asyncio.run`.

    Never raises for a filesystem failure: an autostart folder that cannot
    be written is logged at WARNING, as a refused portal request is, so it
    cannot stop Perch starting or a settings save taking effect.

    ``flatpak`` and the ``portal_*`` arguments are injection seams for tests.
    """
    in_flatpak = is_flatpak() if flatpak is None else flatpak
    if in_flatpak:
        _run_portal_call(
            portal_set_autostart(
                enabled,
                factory=portal_factory,
                subscriber=portal_subscriber,
                sender=portal_sender,
            )
        )
        return
    try:
        if enabled:
            xdg_enable()
        else:
            xdg_disable()
    except OSError as exc:
        log.warning("autostart: could not update %s: %s", autostart_file(), exc)


def _run_portal_call(coro: Any) -> None:
    """Schedule a portal coroutine, picking sync-or-async based on the loop.

    Perch calls this from inside its running loop (startup and the config
    dialog's save), so the call runs as a background task and nothing
    waits on the portal's permission prompt. With no loop running, which
    only a caller outside the app has, it runs to completion via
    :func:`asyncio.run`.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(coro)
        return
    spawn(coro, _portal_tasks, log=log, what="autostart portal call")


_portal_tasks: set[asyncio.Task[bool]] = set()


def sync_from_config(config: Config) -> None:
    """Read the ``[general] start_at_login`` value and reconcile.

    Called from :mod:`perch.app` at startup and from the config dialog's
    ``saved`` signal. Kept as a separate function so tests can drive it
    without constructing the full app state.
    """
    sync(config.general.start_at_login)


__all__ = [
    "AUTOSTART_BASENAME",
    "autostart_dir",
    "autostart_file",
    "is_flatpak",
    "portal_set_autostart",
    "sync",
    "sync_from_config",
    "xdg_disable",
    "xdg_enable",
]
