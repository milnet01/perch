"""Tests for the tray-state icon / tooltip resolution (M7.a).

Covers the ``TrayIconState`` derivation, tooltip strings pinned by
:file:`docs/08-ui.md` §Icon states, and the :class:`TrayIcon` icon swap
that happens on every ``state_changed`` emission.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from PySide6.QtGui import QColor, QIcon, QPixmap

from perch.ui import icons as icons_module
from perch.ui.icons import TrayIcons, load_tray_icons
from perch.ui.tray import (
    TrayController,
    TrayIcon,
    TrayIconState,
    TrayState,
)

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _state(**overrides: object) -> TrayState:
    base: dict[str, object] = {
        "active_profile": None,
        "active_layout": None,
        "available_layouts": (),
    }
    base.update(overrides)
    return TrayState(**base)  # type: ignore[arg-type]


# ── TrayState.icon_state ────────────────────────────────────────────────


def test_icon_state_defaults_to_normal() -> None:
    assert _state().icon_state is TrayIconState.NORMAL


def test_icon_state_backend_degraded_is_warning() -> None:
    assert _state(backend_degraded=True).icon_state is TrayIconState.WARNING


def test_icon_state_awaiting_extension_is_warning() -> None:
    assert _state(awaiting_extension=True).icon_state is TrayIconState.WARNING


def test_icon_state_compositor_missing_is_error() -> None:
    assert _state(compositor_missing=True).icon_state is TrayIconState.ERROR


def test_icon_state_error_wins_over_warning() -> None:
    combined = _state(compositor_missing=True, backend_degraded=True)
    assert combined.icon_state is TrayIconState.ERROR


# ── TrayState.tooltip ───────────────────────────────────────────────────


def test_tooltip_defaults_to_header() -> None:
    state = _state(active_profile="docked", active_layout="coding")
    assert state.tooltip == "Perch — docked / coding"


def test_tooltip_backend_degraded_matches_docs() -> None:
    assert _state(backend_degraded=True).tooltip == "Perch — backend disconnected"


def test_tooltip_awaiting_extension_matches_docs() -> None:
    assert _state(awaiting_extension=True).tooltip == (
        "Perch — install the GNOME Shell extension to enable window management"
    )


def test_tooltip_compositor_missing_matches_docs() -> None:
    assert (
        _state(compositor_missing=True).tooltip
        == "Perch — no compatible compositor detected"
    )


# ── load_tray_icons() ───────────────────────────────────────────────────


@pytest.fixture
def _no_host_icons(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Empty XDG data folders, so no icon installed on this host is found.

    Returns the folder ``XDG_DATA_DIRS`` names, for a test to fill.
    """
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data-home"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "data-dirs"))
    return tmp_path / "data-dirs"


def test_load_tray_icons_returns_non_null_bundle(
    qtbot: QtBot, _no_host_icons: Path
) -> None:
    """The bundled SVGs exist in the dev checkout, so every icon loads.

    ``qtbot`` only exists to force a live ``QApplication`` — ``QIcon`` can
    be constructed without a running app but emits a harmless warning
    on some Qt builds.
    """
    del qtbot
    icons = load_tray_icons()
    assert not icons.normal.isNull()
    assert not icons.warning.isNull()
    assert not icons.error.isNull()
    # The theme lookup usually misses, so check the checkout path itself.
    for name in (
        "perch-tray-symbolic",
        "perch-tray-warning-symbolic",
        "perch-tray-error-symbolic",
    ):
        assert not icons_module._load_fallback(name).isNull(), name


def test_fallback_resolves_from_the_xdg_data_dirs(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    _no_host_icons: Path,
) -> None:
    """An installed layout has no repo root above the package.

    Under Flatpak the package lives at
    ``/app/lib/pythonX.Y/site-packages/perch/ui``, so walking up to a
    ``data/`` sibling of the source tree lands on a path that does not
    exist and the tray icon comes out null. ``XDG_DATA_DIRS`` is what
    names the real location there, not ``sys.prefix``, which inside a
    Flatpak points at the runtime's ``/usr`` while Perch's data sits
    under ``/app``.
    """
    del qtbot
    installed = tmp_path / "app" / "share" / "icons" / "hicolor" / "symbolic" / "status"
    installed.mkdir(parents=True)
    (installed / "perch-tray-symbolic.svg").write_bytes(
        (icons_module._dev_icon_dir() / "perch-tray-symbolic.svg").read_bytes()
    )
    monkeypatch.setenv("XDG_DATA_DIRS", f"{tmp_path / 'app' / 'share'}:{_no_host_icons}")
    monkeypatch.setattr(sys, "prefix", "/usr")
    # Simulate the installed layout: the dev-checkout path is not there.
    monkeypatch.setattr(
        icons_module, "_dev_icon_dir", lambda: tmp_path / "no-such-checkout"
    )

    assert not icons_module._load_fallback("perch-tray-symbolic").isNull()


def test_fallback_resolves_from_the_interpreter_prefix(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    _no_host_icons: Path,
) -> None:
    """The AppImage and a venv keep the icons under ``sys.prefix`` only, so
    the 2.0.2 AppImage's tray icon was blank (PERC-0242)."""
    del qtbot
    installed = tmp_path / "opt" / "share" / "icons" / "hicolor" / "symbolic" / "status"
    installed.mkdir(parents=True)
    (installed / "perch-tray-symbolic.svg").write_bytes(
        (icons_module._dev_icon_dir() / "perch-tray-symbolic.svg").read_bytes()
    )
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "opt"))
    monkeypatch.setattr(
        icons_module, "_dev_icon_dir", lambda: tmp_path / "no-such-checkout"
    )

    assert not icons_module._load_fallback("perch-tray-symbolic").isNull()


# ── TrayIcon icon swap on state change ──────────────────────────────────


def _distinct_icons() -> TrayIcons:
    """A bundle of three icons that tell apart by ``cacheKey()``.

    Null icons all look alike, so a wrong swap would go unseen.
    """

    def _solid(colour: str) -> QIcon:
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(colour))
        return QIcon(pixmap)

    return TrayIcons(normal=_solid("green"), warning=_solid("orange"), error=_solid("red"))


def test_tray_icon_starts_in_normal_state(qtbot: QtBot) -> None:
    del qtbot
    icons = _distinct_icons()
    controller = TrayController(_state())
    tray = TrayIcon(controller, icons=icons)
    try:
        assert tray.toolTip() == controller.state.tooltip
        assert tray.icon().cacheKey() == icons.normal.cacheKey()
    finally:
        tray.hide()


def test_tray_icon_swaps_to_warning_on_backend_degraded(qtbot: QtBot) -> None:
    del qtbot
    icons = _distinct_icons()
    controller = TrayController(_state())
    tray = TrayIcon(controller, icons=icons)
    try:
        controller.set_state(_state(backend_degraded=True))
        assert tray.toolTip() == "Perch — backend disconnected"
        assert tray.icon().cacheKey() == icons.warning.cacheKey()
    finally:
        tray.hide()


def test_tray_icon_swaps_to_error_on_compositor_missing(qtbot: QtBot) -> None:
    del qtbot
    icons = _distinct_icons()
    controller = TrayController(_state())
    tray = TrayIcon(controller, icons=icons)
    try:
        controller.set_state(_state(compositor_missing=True))
        assert tray.toolTip() == "Perch — no compatible compositor detected"
        assert tray.icon().cacheKey() == icons.error.cacheKey()
    finally:
        tray.hide()


def test_tray_icon_handles_missing_icons_bundle(qtbot: QtBot) -> None:
    """Constructing without ``icons`` is a supported test shortcut."""
    del qtbot
    controller = TrayController(_state())
    tray = TrayIcon(controller, icons=None)
    try:
        controller.set_state(_state(backend_degraded=True))
        # No crash; Qt draws a default placeholder icon.
        assert tray.toolTip() == "Perch — backend disconnected"
    finally:
        tray.hide()


def test_load_tray_icons_logs_when_no_icon_is_found(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """PERC-0058: a total miss returned a null QIcon silently, making the
    tray — Perch's only surface — invisible with no log line."""
    del qtbot
    monkeypatch.setattr(icons_module, "_bundled_icon_dirs", lambda: (tmp_path,))
    with caplog.at_level(logging.WARNING, logger="perch.ui.icons"):
        load_tray_icons()
    assert "perch-tray-symbolic" in caplog.text
