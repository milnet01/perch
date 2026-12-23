#!/usr/bin/env python3
"""Render Perch screenshots under Qt's offscreen platform.

Produces ``docs/screenshots/tray-menu.png`` and
``docs/screenshots/rules-editor.png`` by constructing the widgets,
forcing a layout, and grabbing via ``QWidget.grab()``. Runs headless
(``QT_QPA_PLATFORM=offscreen``) so it works under CI.

Invoke from the repo root::

    python3 scripts/render-screenshots.py

The checked-in screenshots are referenced from
``data/io.github.milnet01.Perch.metainfo.xml`` and
``docs/08-ui.md``; regenerate them when the widgets change.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from perch.core.actions import AbsoluteGeometry, ApplyAction, PresetGeometry  # noqa: E402
from perch.core.matching import MatchPattern  # noqa: E402
from perch.core.rules import Context, Rule  # noqa: E402
from perch.core.snaps import SnapPreset  # noqa: E402
from perch.ui.tray import TrayController, TrayState, build_tray_menu  # noqa: E402

OUT = REPO / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)


def _save(pixmap: QPixmap, path: Path) -> None:
    if pixmap.isNull():
        raise RuntimeError(f"empty pixmap for {path}")
    if not pixmap.save(str(path), "PNG"):
        raise RuntimeError(f"save failed: {path}")
    print(f"wrote {path.relative_to(REPO)} ({pixmap.width()}x{pixmap.height()})")


def render_tray_menu() -> None:
    """Screenshot of the tray menu, its Snap submenu open beside it."""
    snap = SnapPreset(
        name="workbench",
        geometry=AbsoluteGeometry(100, 100, 1600, 1000),
        monitor=None,
    )
    state = TrayState(
        active_profile="docked",
        active_layout="coding",
        available_layouts=("coding", "writing", "media"),
        user_snaps=(snap,),
        paused=False,
    )
    controller = TrayController(state)
    menu = build_tray_menu(state, controller, parent=None)
    # A larger font keeps the picture readable in an app store; QT_SCALE_FACTOR
    # clips under the offscreen platform.
    font = menu.font()
    font.setPointSize(13)
    snap_action = next(
        a for a in menu.actions() if a.text() == "Snap focused window"
    )
    snap_menu = next(
        m for m in menu.findChildren(QMenu) if m.menuAction() is snap_action
    )
    for shown in (menu, snap_menu):
        shown.setFont(font)
        shown.ensurePolished()
        shown.resize(shown.sizeHint())
    menu.setActiveAction(snap_action)
    QApplication.processEvents()
    main_pix, snap_pix = menu.grab(), snap_menu.grab()
    # Offscreen, an open submenu is a separate window that grab() leaves out, so
    # paint the two side by side, the submenu level with its entry.
    offset = QPoint(main_pix.width(), menu.actionGeometry(snap_action).top())
    composite = QPixmap(
        offset.x() + snap_pix.width(),
        max(main_pix.height(), offset.y() + snap_pix.height()),
    )
    composite.fill(Qt.GlobalColor.transparent)
    painter = QPainter(composite)
    painter.drawPixmap(0, 0, main_pix)
    painter.drawPixmap(offset, snap_pix)
    painter.end()
    _save(composite, OUT / "tray-menu.png")


def render_rules_editor() -> None:
    """Screenshot of the Rules table with a representative set of rules."""
    # The dialog builds its pages from the document it loads, so the demo rules
    # go into a real one, held in memory.
    import tomlkit

    from perch.config.edit import add_rule
    from perch.config.schema import Config, GeneralSettings
    from perch.ui.dialog import SECTION_RULES, ConfigDialog

    rules = [
        Rule(
            name="Firefox on external",
            match=MatchPattern(app_id="firefox"),
            apply=ApplyAction(
                geometry=PresetGeometry("maximize"),
                monitor="HDMI-1",
            ),
        ),
        Rule(
            name="Konsole left-half",
            match=MatchPattern(app_id="konsole"),
            apply=ApplyAction(geometry=PresetGeometry("left-half")),
        ),
        Rule(
            name="Editor on profile:coding",
            match=MatchPattern(app_id="code"),
            apply=ApplyAction(
                geometry=AbsoluteGeometry(0, 0, 1200, 1080),
            ),
            context=Context(profile="docked", layout="coding"),
        ),
    ]
    document = tomlkit.document()
    for rule in rules:
        add_rule(document, rule)

    dialog = ConfigDialog(
        Config(general=GeneralSettings()),
        REPO / "docs" / "screenshots" / "_stub_config.toml",
        load_document_callback=lambda _path: document,
        # What a running Perch supplies; without it dry run is greyed out.
        rules_trace=SimpleNamespace(dry_run=False, trace=(), trace_listeners=[]),
        save_callback=lambda _path, _doc: None,
    )
    dialog.select_section(SECTION_RULES)
    dialog.resize(960, 540)
    dialog.show()
    QApplication.processEvents()
    pix = dialog.grab()
    _save(pix, OUT / "rules-editor.png")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    render_tray_menu()
    render_rules_editor()
    # Force flush and allow Qt to shutdown cleanly.
    app.processEvents()
    return 0


if __name__ == "__main__":
    sys.exit(main())
