"""Settings → Rules: add, edit, the commit replay, dry run and the trace (PERC-0043)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit

from perch.backend.mock import MockBackend
from perch.backend.types import Geometry, WindowInfo, WindowState, WindowType
from perch.config.loader import load_or_create
from perch.config.schema import validate
from perch.config.writer import load_document
from perch.core.actions import ApplyAction
from perch.core.matching import MatchPattern
from perch.core.reducer import Reducer
from perch.core.rules import Context, Rule
from perch.core.state_store import StateStore
from perch.ui.dialog import SECTION_RULES, ConfigDialog
from perch.ui.pages.rules import RulesPage

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

THREE_RULES = """# top
schema_version = 1

[[rules]]
# about one
name = "one"
match = { app_id = "one" }
apply = { maximized = true }

[[rules]]
# about two
name = "two"
match = { app_id = "two" }
apply = { maximized = true }

[[rules]]
# about three
name = "three"  # third
match = { app_id = "three" }
apply = { maximized = true }
"""


def _rule(name: str, app_id: str | None = None) -> Rule:
    return Rule(
        name=name,
        match=MatchPattern(app_id=app_id or name),
        apply=ApplyAction(snap="left-half"),
    )


def _dialog(
    qtbot: QtBot, path: Path, text: str | None = None, **kwargs: Any
) -> tuple[ConfigDialog, RulesPage]:
    if text is not None:
        path.write_text(text, encoding="utf-8")

    def save(p: Path, document: Any) -> None:
        p.write_text(tomlkit.dumps(document), encoding="utf-8")

    dialog = ConfigDialog(
        load_or_create(path),
        path,
        save_callback=save,
        load_document_callback=load_document,
        **kwargs,
    )
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_RULES]
    assert isinstance(page, RulesPage)
    return dialog, page


def _editor_returns(
    monkeypatch: pytest.MonkeyPatch, *results: Rule | None
) -> list[Rule | None]:
    """Stub the rule editor: each call returns the next result; record input."""
    seen: list[Rule | None] = []
    queue = list(results)

    def run(_self: RulesPage, rule: Rule | None) -> Rule | None:
        seen.append(rule)
        return queue.pop(0)

    monkeypatch.setattr(RulesPage, "_run_editor", run)
    return seen


def _loaded_names(path: Path) -> list[str | None]:
    return [r.name for r in load_or_create(path).rules]


def test_add_rule_appends_and_saves_keeping_comments(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    dialog, page = _dialog(
        qtbot, path, (FIXTURES / "commented_config.toml").read_text(encoding="utf-8")
    )
    seen = _editor_returns(monkeypatch, _rule("Code left", "code"))
    page.add_button.click()
    assert seen == [None]
    assert page.model.rowCount() == 2
    assert page.is_dirty()

    dialog._on_ok()

    text = path.read_text(encoding="utf-8")
    assert "# comment above match" in text
    assert "# A representative rule." in text
    assert _loaded_names(path) == ["Firefox on external", "Code left"]


def test_a_cancelled_editor_changes_nothing(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES)
    _editor_returns(monkeypatch, None)
    page.add_button.click()
    assert page.model.rowCount() == 3
    assert not page.is_dirty()


def test_edit_by_double_click_rewrites_only_that_rule(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    dialog, page = _dialog(qtbot, path, THREE_RULES)
    seen = _editor_returns(monkeypatch, _rule("TWO", "kate"))
    page.view.doubleClicked.emit(page.model.index(1, 0))
    assert seen[0] is not None and seen[0].name == "two"

    dialog._on_ok()

    text = path.read_text(encoding="utf-8")
    for comment in ("# top", "# about one", "# about two", "# about three", "# third"):
        assert comment in text
    rules = load_or_create(path).rules
    assert [r.name for r in rules] == ["one", "TWO", "three"]
    assert rules[1].match == MatchPattern(app_id="kate")


def test_the_edit_button_edits_the_selected_rule(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES)
    assert not page.edit_button.isEnabled()
    page.view.selectRow(2)
    assert page.edit_button.isEnabled()
    seen = _editor_returns(monkeypatch, None)
    page.edit_button.click()
    assert seen[0] is not None and seen[0].name == "three"


def test_deletes_edits_adds_and_moves_replay_together(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    dialog, page = _dialog(qtbot, path, THREE_RULES)
    page.view.selectRow(0)
    page.delete_button.click()  # [two, three]
    _editor_returns(monkeypatch, _rule("two-edited", "two"), _rule("new"))
    page.view.doubleClicked.emit(page.model.index(0, 0))  # [two-edited, three]
    page.add_button.click()  # [two-edited, three, new]
    page.view.selectRow(2)
    page.up_button.click()
    page.up_button.click()  # [new, two-edited, three]

    dialog._on_ok()

    assert _loaded_names(path) == ["new", "two-edited", "three"]
    text = path.read_text(encoding="utf-8")
    assert "# about three" in text and "# third" in text
    assert "# about one" not in text


def test_a_second_apply_builds_on_the_first(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mark_committed() must re-base the rows, or the added rule is added
    again, or the edit lands on the wrong rule."""
    path = tmp_path / "config.toml"
    dialog, page = _dialog(qtbot, path, THREE_RULES)
    _editor_returns(monkeypatch, _rule("new"), _rule("new-edited"))
    page.add_button.click()
    dialog._on_apply()
    assert not page.is_dirty()
    page.view.doubleClicked.emit(page.model.index(3, 0))
    dialog._on_apply()
    assert _loaded_names(path) == ["one", "two", "three", "new-edited"]


def test_columns_fit_their_text_after_an_add(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Rules table cut Name, Match and Apply off while Context stretched."""
    dialog, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.select_section(SECTION_RULES)
    long = Rule(
        name="A rule with a long name that should not be cut off at all",
        match=MatchPattern(app_id="org.example.SomeVeryLongApplicationIdentifier"),
        apply=ApplyAction(snap="bottom-right", monitor="primary", desktop=3),
        context=Context(profile="Docked"),
    )
    _editor_returns(monkeypatch, long)
    page.add_button.click()
    qtbot.wait(10)
    for column in range(page.model.columnCount() - 1):
        assert page.view.columnWidth(column) >= page.view.sizeHintForColumn(column)


# ── Dry run and the Rules trace ─────────────────────────────────────────


def _window(wid: str, app_id: str) -> WindowInfo:
    return WindowInfo(
        id=wid,
        app_id=app_id,
        wm_class=app_id,
        title=f"{app_id} & co",
        pid=1,
        type=WindowType.NORMAL,
        state=WindowState.NORMAL,
        geometry=Geometry(0, 0, 100, 100),
        monitor="DP-1",
        desktop=0,
    )


def _reducer(tmp_path: Path) -> Reducer:
    config = validate(
        {
            "rules": [
                {
                    "name": "one",
                    "match": {"app_id": "one"},
                    "apply": {"maximized": True},
                }
            ]
        }
    )
    store = StateStore(tmp_path / "state.json")
    store.load()
    return Reducer(MockBackend(), config, store)


def _cell(page: RulesPage, row: int, column: int) -> str:
    item = page.trace_table.item(row, column)
    assert item is not None
    return item.text()


def _dry_run(reducer: Reducer) -> bool:
    """Read through a call, so mypy does not narrow the flag between asserts."""
    return reducer.dry_run


async def test_the_trace_shows_past_and_new_evaluations(
    qtbot: QtBot, tmp_path: Path
) -> None:
    reducer = _reducer(tmp_path)
    await reducer.handle_window_opened(_window("w1", "other"))
    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES, rules_trace=reducer)
    assert page.trace_table.rowCount() == 1

    page.dry_run_check.setChecked(True)
    assert reducer.dry_run
    await reducer.handle_window_opened(_window("w2", "one"))

    assert page.trace_table.rowCount() == 2
    # Newest first: time, window, chosen by, decision.
    row = [_cell(page, 0, c) for c in range(4)]
    assert "app:one" in row[1] and "one & co" in row[1]
    assert "one" in row[2]
    assert "would" in row[3].lower()
    # Turning dry run on opens the panel, so the user sees its effect.
    assert page.trace_table.isVisibleTo(page)


async def test_the_trace_panel_keeps_fifty_rows(qtbot: QtBot, tmp_path: Path) -> None:
    reducer = _reducer(tmp_path)
    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES, rules_trace=reducer)
    for i in range(55):
        await reducer.handle_window_opened(_window(f"w{i}", f"app{i}"))
    assert page.trace_table.rowCount() == 50
    assert "app54" in _cell(page, 0, 1)


def test_the_trace_panel_collapses(qtbot: QtBot, tmp_path: Path) -> None:
    reducer = _reducer(tmp_path)
    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES, rules_trace=reducer)
    assert not page.trace_table.isVisibleTo(page)
    page.trace_toggle.click()
    assert page.trace_table.isVisibleTo(page)
    page.trace_toggle.click()
    assert not page.trace_table.isVisibleTo(page)


@pytest.mark.parametrize("close", ["reject", "accept", "close"])
def test_closing_the_dialog_turns_dry_run_off(
    qtbot: QtBot, tmp_path: Path, close: str
) -> None:
    reducer = _reducer(tmp_path)
    dialog, page = _dialog(
        qtbot, tmp_path / "config.toml", THREE_RULES, rules_trace=reducer
    )
    dialog.show()
    qtbot.waitExposed(dialog)
    page.dry_run_check.setChecked(True)
    assert _dry_run(reducer)
    getattr(dialog, close)()
    assert not _dry_run(reducer)
    assert reducer.trace_listeners == []


def test_without_perch_running_dry_run_is_off_with_a_note(
    qtbot: QtBot, tmp_path: Path
) -> None:
    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES)
    assert not page.dry_run_check.isEnabled()
    assert not page.trace_toggle.isEnabled()
    assert page.trace_note.text()
    assert not page.trace_note.isHidden()



async def test_an_unnamed_rule_is_not_mistaken_for_a_table_row(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """Review U4: "Rule 1" read as row 1 of the table, which can differ."""
    config = validate(
        {"rules": [{"match": {"app_id": "one"}, "apply": {"maximized": True}}]}
    )
    store = StateStore(tmp_path / "state.json")
    store.load()
    reducer = Reducer(MockBackend(), config, store)
    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES, rules_trace=reducer)
    await reducer.handle_window_opened(_window("w1", "one"))
    assert "saved file" in _cell(page, 0, 2)


def test_a_second_apply_after_a_delete(qtbot: QtBot, tmp_path: Path) -> None:
    """Review U7."""
    path = tmp_path / "config.toml"
    dialog, page = _dialog(qtbot, path, THREE_RULES)
    page.view.selectRow(0)
    page.delete_button.click()
    dialog._on_apply()
    page.view.selectRow(0)
    page.delete_button.click()
    dialog._on_apply()
    assert _loaded_names(path) == ["three"]


def test_the_trace_toggle_and_table_are_told_apart(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """Review U12: both were named "Rules trace"; the toggle's state was silent."""
    _d, page = _dialog(
        qtbot, tmp_path / "config.toml", THREE_RULES, rules_trace=_reducer(tmp_path)
    )
    assert page.trace_toggle.accessibleName() != page.trace_table.accessibleName()
    closed = page.trace_toggle.text()
    page.trace_toggle.click()
    assert page.trace_toggle.text() != closed
    assert page.trace_toggle.accessibleName() == page.trace_toggle.text()


def test_enter_on_a_row_opens_the_editor(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review U16: keyboard users had only the Edit button."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    _d, page = _dialog(qtbot, tmp_path / "config.toml", THREE_RULES)
    seen = _editor_returns(monkeypatch, None)
    page.view.selectRow(1)
    page.view.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    )
    assert seen and seen[0] is not None and seen[0].name == "two"



def test_columns_refit_when_the_model_is_set_after_fitting(qtbot: QtBot) -> None:
    """Review U2: three tables are fitted before they get a model, and a
    model can be swapped; the refit must follow whichever model the view has."""
    from PySide6.QtGui import QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QTableView

    from perch.ui.pages.shared import fit_columns_to_text

    view = QTableView()
    qtbot.addWidget(view)
    fit_columns_to_text(view)
    model = QStandardItemModel(0, 2)
    view.setModel(model)
    view.show()
    qtbot.waitExposed(view)
    narrow = view.columnWidth(0)
    model.appendRow([QStandardItem("x" * 80), QStandardItem("y")])
    assert view.columnWidth(0) > narrow
