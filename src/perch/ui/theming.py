"""Palette + style application for Perch's dark/light theming (M7.f).

Per ``[general].theme`` (``"auto" | "light" | "dark"`` — see
:file:`docs/08-ui.md` §Config dialog):

* ``"auto"`` (default) defers to the platform: no palette override, no
  style override, except where Qt has no theme for a dark desktop
  (:func:`_platform_ignores_dark`). Plasma 6 and GNOME
  report Dark or Light rather than Unknown, so reading the scheme and
  forcing a matching palette would replace Breeze and any high-contrast
  scheme the user chose. Leaving it alone is what lets both through.
* ``"light"`` forces Fusion + a hand-built light palette so the dialog
  looks right on a host whose desktop defaulted to dark (GNOME on Wayland
  when the user has Adwaita-Dark, Plasma with a custom colour scheme).
* ``"dark"`` forces Fusion + a hand-built dark palette for the symmetric
  case.

The palettes are deliberately conservative: they match the colours
Plasma's Breeze-Dark / Breeze-Light ships with, which most users will
already have as muscle memory. Qt's default Fusion palette is too
washed-out for serious use, so each palette sets the window, text, base,
button, tooltip, highlight and link roles, plus the disabled text colours.
The bevel roles (Light, Midlight, Mid, Dark, Shadow) and PlaceholderText
keep Fusion's values.
"""

from __future__ import annotations

import logging
from typing import Literal

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from perch.config.schema import Theme

log = logging.getLogger(__name__)


def _dark_palette() -> QPalette:
    """Breeze-Dark inspired palette."""
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window, QColor(47, 52, 63))
    p.setColor(QPalette.ColorRole.WindowText, QColor(239, 240, 241))
    p.setColor(QPalette.ColorRole.Base, QColor(35, 38, 46))
    p.setColor(QPalette.ColorRole.AlternateBase, QColor(47, 52, 63))
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor(35, 38, 46))
    p.setColor(QPalette.ColorRole.ToolTipText, QColor(239, 240, 241))
    p.setColor(QPalette.ColorRole.Text, QColor(239, 240, 241))
    p.setColor(QPalette.ColorRole.Button, QColor(47, 52, 63))
    p.setColor(QPalette.ColorRole.ButtonText, QColor(239, 240, 241))
    p.setColor(QPalette.ColorRole.BrightText, QColor(255, 85, 85))
    p.setColor(QPalette.ColorRole.Highlight, QColor(61, 142, 201))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    p.setColor(QPalette.ColorRole.Link, QColor(41, 128, 185))
    p.setColor(QPalette.ColorRole.LinkVisited, QColor(127, 140, 141))
    # Disabled group — the Text and ButtonText roles are what the user
    # actually sees in disabled fields; the rest inherit.
    disabled = QPalette.ColorGroup.Disabled
    p.setColor(disabled, QPalette.ColorRole.Text, QColor(127, 140, 141))
    p.setColor(disabled, QPalette.ColorRole.ButtonText, QColor(127, 140, 141))
    p.setColor(disabled, QPalette.ColorRole.WindowText, QColor(127, 140, 141))
    return p


def _light_palette() -> QPalette:
    """Breeze-Light inspired palette."""
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window, QColor(239, 240, 241))
    p.setColor(QPalette.ColorRole.WindowText, QColor(35, 38, 41))
    p.setColor(QPalette.ColorRole.Base, QColor(252, 252, 252))
    p.setColor(QPalette.ColorRole.AlternateBase, QColor(247, 247, 247))
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor(35, 38, 41))
    p.setColor(QPalette.ColorRole.ToolTipText, QColor(239, 240, 241))
    p.setColor(QPalette.ColorRole.Text, QColor(35, 38, 41))
    p.setColor(QPalette.ColorRole.Button, QColor(239, 240, 241))
    p.setColor(QPalette.ColorRole.ButtonText, QColor(35, 38, 41))
    p.setColor(QPalette.ColorRole.BrightText, QColor(218, 68, 83))
    p.setColor(QPalette.ColorRole.Highlight, QColor(61, 142, 201))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    p.setColor(QPalette.ColorRole.Link, QColor(41, 128, 185))
    p.setColor(QPalette.ColorRole.LinkVisited, QColor(127, 140, 141))
    disabled = QPalette.ColorGroup.Disabled
    p.setColor(disabled, QPalette.ColorRole.Text, QColor(160, 160, 160))
    p.setColor(disabled, QPalette.ColorRole.ButtonText, QColor(160, 160, 160))
    p.setColor(disabled, QPalette.ColorRole.WindowText, QColor(160, 160, 160))
    return p


def resolve_effective_theme(theme: Theme) -> Literal["light", "dark", "system"]:
    """Map ``[general].theme`` to the concrete variant we should apply.

    ``"auto"`` always resolves to ``"system"`` — leave the platform's
    style and palette in charge (see the module docstring for why the
    reported colour scheme is not consulted).
    """
    if theme == "light":
        return "light"
    if theme == "dark":
        return "dark"
    return "system"


#: The style the platform chose, recorded before Perch first forces Fusion,
#: so a live switch back to ``"auto"`` can hand it back.
_platform_style: str | None = None
#: What Perch forced ("light", "dark", or "auto-dark" for the dark palette
#: under "auto"), or False while the platform's own is in use. Re-applying
#: the same one re-styles every open widget for nothing, so it is skipped.
_overridden: str | bool = False
#: The setting last applied, for when the desktop switches.
_theme: Theme = "auto"
#: Whether the desktop's switches are being followed.
_following = False


def _desktop_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() is Qt.ColorScheme.Dark


def _platform_ignores_dark(app: QApplication) -> bool:
    """Whether Qt knows the desktop is dark but draws it light.

    So on GNOME, for which Qt has no theme of its own and falls back to
    plain Fusion. A platform style, or a palette already dark, is the
    desktop's own and is left alone.
    """
    return (
        _desktop_is_dark()
        and app.style().name().lower() == "fusion"
        and app.palette().color(QPalette.ColorRole.Window).lightness() > 127
    )


def _on_desktop_switched() -> None:
    app = QApplication.instance()
    if _theme == "auto" and isinstance(app, QApplication):
        apply_theme(app, "auto")


def _follow_desktop() -> None:
    global _following
    if not _following:
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            lambda _scheme: _on_desktop_switched()
        )
        _following = True


def apply_theme(app: QApplication, theme: Theme) -> None:
    """Apply ``theme`` to ``app``'s palette and style.

    * ``"auto"`` → leave the platform alone; if an earlier call forced a
      theme, restore the platform style and palette. On a dark desktop Qt
      draws light, the dark palette. Follows the desktop's later switches.
    * ``"light"`` / ``"dark"`` → Fusion + matching palette.

    Fusion is chosen because it looks identical everywhere, so a user's
    explicit ``theme = "dark"`` produces the same dialog on KDE, GNOME
    and Xfce — the whole point of the override.
    """
    global _platform_style, _overridden, _theme
    _theme = theme
    _follow_desktop()
    if _platform_style is None:
        _platform_style = app.style().name()

    effective = resolve_effective_theme(theme)
    if effective == "system":
        if _overridden == "auto-dark" and _desktop_is_dark():
            return
        if _overridden:
            platform = QStyleFactory.create(_platform_style)
            if platform is not None:
                app.setStyle(platform)
            # An empty palette resolves back to the platform's own.
            app.setPalette(QPalette())
            _overridden = False
            log.debug("apply_theme: restored platform style %s", _platform_style)
        if _platform_ignores_dark(app):
            app.setPalette(_dark_palette())
            _overridden = "auto-dark"
            log.debug("apply_theme: dark palette for a dark desktop")
        return

    if effective == _overridden:
        return

    style = QStyleFactory.create("Fusion")
    if style is not None:
        app.setStyle(style)

    palette = _dark_palette() if effective == "dark" else _light_palette()
    app.setPalette(palette)
    _overridden = effective
    log.debug("apply_theme: applied %s palette via Fusion style", effective)
