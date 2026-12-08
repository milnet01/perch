"""Settings and its pop-up editors are freed when they close (PERC-0139).

A window kept alive after it closed stays connected to the backend's
signals and keeps doing work for a table nobody sees. Each test closes the
window, lets Qt run the deletions it deferred, and checks the C++ object
is gone.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QDialog

from perch.ui.dialog import SECTION_LAYOUTS, SECTION_RULES
from perch.ui.entry_editor import EntryEditorDialog
from perch.ui.pages.layouts import LayoutsPage
from perch.ui.pages.rules import RulesPage
from perch.ui.rule_editor import RuleEditorDialog
from tests.ui.test_layouts_pane import SIMPLE, _open_dialog, _select

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _run_deferred_deletes() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _capture_exec(
    monkeypatch: pytest.MonkeyPatch, cls: type[QDialog]
) -> list[QDialog]:
    """Make ``cls.exec`` return Rejected at once and record each instance."""
    seen: list[QDialog] = []

    def fake_exec(self: QDialog) -> int:
        seen.append(self)
        return int(QDialog.DialogCode.Rejected.value)

    monkeypatch.setattr(cls, "exec", fake_exec)
    return seen


def test_closing_settings_frees_it(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    # No qtbot.addWidget: the test itself checks the window is gone.
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    dialog.show()
    dialog.reject()
    _run_deferred_deletes()
    assert not shiboken6.isValid(dialog)


def test_the_rule_editor_is_freed_after_it_closes(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_RULES)
    page = dialog._pages[SECTION_RULES]
    assert isinstance(page, RulesPage)
    seen = _capture_exec(monkeypatch, RuleEditorDialog)
    page._on_add_clicked()
    _run_deferred_deletes()
    assert len(seen) == 1
    assert not shiboken6.isValid(seen[0])


def test_the_entry_editor_is_freed_after_it_closes(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    seen = _capture_exec(monkeypatch, EntryEditorDialog)
    page._on_add_entry()
    _run_deferred_deletes()
    assert len(seen) == 1
    assert not shiboken6.isValid(seen[0])


def test_switching_layouts_keeps_one_entries_model(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    """A new model per click left the old selection model behind each time."""
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    _select(page, "coding")
    model: Any = page.entries_view.model()
    selection = page.entries_view.selectionModel()
    _select(page, "media")
    _select(page, "coding")
    assert page.entries_view.model() is model
    assert page.entries_view.selectionModel() is selection
    assert model.rowCount() == 1
