"""Tray status-icon loader.

Per :file:`docs/08-ui.md` §Tray icon the tray has three visual states:

* normal   — ``perch-tray-symbolic``
* warning  — ``perch-tray-warning-symbolic`` (backend disconnected, extension missing)
* error    — ``perch-tray-error-symbolic`` (no compatible compositor)

The icon theme lookup via :meth:`QIcon.fromTheme` is tried first, so the
panel can recolour the symbolic glyph to match the user's theme. It is
not relied on: measured on a live Plasma session with ``breeze-dark``,
:meth:`QIcon.hasThemeIcon` returns ``False`` for all three names even
where the SVGs are installed under ``share/icons/hicolor/symbolic/status/``.
The bundled SVGs are therefore the load-bearing path, and they are looked
for across the XDG data directories, the interpreter's prefix and a dev
checkout — Qt's SVG renderer handles every HiDPI scale factor without raster variants.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QIcon

from perch.paths import xdg_base

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TrayIcons:
    """Bundle of the three tray-state icons."""

    normal: QIcon
    warning: QIcon
    error: QIcon


#: Where the status SVGs sit under any XDG data root.
_ICON_SUBPATH = "icons/hicolor/symbolic/status"


def _dev_icon_dir() -> Path:
    """Dev-checkout path: ``src/perch/ui`` up to the repo root."""
    return (
        Path(__file__).resolve().parents[3]
        / "data/icons/hicolor/symbolic/status"
    )


def _xdg_icon_dirs() -> tuple[Path, ...]:
    """Installed paths, taken from the XDG data-directory search path.

    Right for the Flatpak and the distro packages. Inside a Flatpak
    ``sys.prefix`` is ``/usr`` while Perch's data is under ``/app``, which
    only ``XDG_DATA_DIRS`` lists.
    """
    raw = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    # Relative entries are invalid per the XDG spec and are skipped.
    roots = [Path(entry) for entry in raw.split(":") if entry.startswith("/")]
    roots.insert(0, xdg_base("XDG_DATA_HOME", ".local/share"))
    return tuple(root / _ICON_SUBPATH for root in roots)


def _prefix_icon_dir() -> Path:
    """Where pip puts the wheel's shared data: under the interpreter's prefix.

    The AppImage and a virtual environment keep the SVGs here, and neither
    is on the XDG search path.
    """
    return Path(sys.prefix) / "share" / _ICON_SUBPATH


def _bundled_icon_dirs() -> tuple[Path, ...]:
    """Fallback search order: installed locations first, dev checkout last."""
    return (*_xdg_icon_dirs(), _prefix_icon_dir(), _dev_icon_dir())


def _load_fallback(basename: str) -> QIcon:
    for directory in _bundled_icon_dirs():
        path = directory / f"{basename}.svg"
        if path.is_file():
            return QIcon(str(path))
    return QIcon()


def load_tray_icons() -> TrayIcons:
    """Load the three tray-state icons with ``fromTheme`` → bundled fallback.

    The theme lookup is best-effort and usually misses, so the bundled
    SVG is what normally renders. It is searched for under the XDG data
    directories (Flatpak, RPM), then the interpreter's prefix (AppImage,
    virtual environment), then the dev checkout.
    """
    return TrayIcons(
        normal=_load("perch-tray-symbolic"),
        warning=_load("perch-tray-warning-symbolic"),
        error=_load("perch-tray-error-symbolic"),
    )


def _load(name: str) -> QIcon:
    icon = QIcon.fromTheme(name, _load_fallback(name))
    if icon.isNull():
        # The tray is Perch's only surface; a null icon makes it invisible,
        # so the miss has to be findable in the log.
        log.warning(
            "tray icon %s not found in the icon theme or under %s",
            name,
            ", ".join(str(d) for d in _bundled_icon_dirs()),
        )
    return icon
