"""RuleEditorDialog: builds a Rule, and refuses what the loader refuses (PERC-0043)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from PySide6.QtWidgets import QMessageBox

from perch.core.actions import ApplyAction, PresetGeometry
from perch.core.matching import MatchPattern
from perch.core.rules import Context, Rule
from perch.ui.rule_editor import RuleEditorDialog

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _editor(qtbot: QtBot, rule: Rule | None = None) -> RuleEditorDialog:
    editor = RuleEditorDialog(
        rule, profiles=("Laptop only", "Docked"), layouts=("coding",)
    )
    qtbot.addWidget(editor)
    return editor


def _fill(editor: RuleEditorDialog) -> None:
    editor.match_editor.app_id_edit.setText("code")
    editor.apply_editor.snap_radio.setChecked(True)
    editor.apply_editor.snap_combo.setCurrentIndex(
        editor.apply_editor.snap_combo.findData("left-half")
    )


def test_value_builds_the_rule_from_every_field(qtbot: QtBot) -> None:
    editor = _editor(qtbot)
    editor.name_edit.setText("  Editor left ")
    _fill(editor)
    editor.apply_editor.monitor_edit.setText("primary")
    editor.profile_combo.setCurrentIndex(editor.profile_combo.findData("Docked"))
    editor.layout_combo.setCurrentIndex(editor.layout_combo.findData("coding"))
    editor.context_desktop_edit.setText("2")
    assert editor.value() == Rule(
        name="Editor left",
        match=MatchPattern(app_id="code"),
        apply=ApplyAction(snap="left-half", monitor="primary"),
        context=Context(profile="Docked", layout="coding", desktop=2),
    )


def test_a_blank_name_and_any_context_are_left_out(qtbot: QtBot) -> None:
    editor = _editor(qtbot)
    _fill(editor)
    rule = editor.value()
    assert rule.name is None
    assert rule.context.is_any()


def test_context_offers_any_and_the_known_names(qtbot: QtBot) -> None:
    editor = _editor(qtbot)
    combo = editor.profile_combo
    assert [combo.itemData(i) for i in range(combo.count())] == [
        None,
        "Laptop only",
        "Docked",
    ]
    layouts = editor.layout_combo
    assert [layouts.itemData(i) for i in range(layouts.count())] == [None, "coding"]


def test_an_existing_rule_loads_into_the_fields(qtbot: QtBot) -> None:
    rule = Rule(
        name="FF",
        match=MatchPattern(app_id="firefox"),
        apply=ApplyAction(geometry=PresetGeometry("maximize"), monitor="HDMI-1"),
        context=Context(profile="Gone", desktop=1),
    )
    editor = _editor(qtbot, rule)
    assert editor.name_edit.text() == "FF"
    assert editor.match_editor.app_id_edit.text() == "firefox"
    assert editor.apply_editor.monitor_edit.text() == "HDMI-1"
    # A profile the dialog does not know is kept, not dropped.
    assert editor.profile_combo.currentData() == "Gone"
    assert editor.context_desktop_edit.text() == "1"
    assert editor.value() == rule


@pytest.mark.parametrize(
    "spoil",
    [
        lambda e: e.match_editor.app_id_edit.setText(""),
        lambda e: e.apply_editor.none_radio.setChecked(True),
        lambda e: e.apply_editor.monitor_edit.setText("all"),
        lambda e: e.apply_editor.desktop_edit.setText("-2"),
        lambda e: e.context_desktop_edit.setText("-1"),
        lambda e: e.context_desktop_edit.setText("two"),
        lambda e: (
            e.apply_editor.maximized_combo.setCurrentIndex(
                e.apply_editor.maximized_combo.findData(True)
            )
        ),
    ],
)
def test_values_the_loader_refuses_are_refused(qtbot: QtBot, spoil: object) -> None:
    editor = _editor(qtbot)
    _fill(editor)
    spoil(editor)  # type: ignore[operator]
    with pytest.raises(ValueError):
        editor.value()


@pytest.mark.parametrize("field", ["monitor", "desktop", "context_desktop"])
def test_a_bad_field_is_outlined_and_described(qtbot: QtBot, field: str) -> None:
    editor = _editor(qtbot)
    edit = {
        "monitor": editor.apply_editor.monitor_edit,
        "desktop": editor.apply_editor.desktop_edit,
        "context_desktop": editor.context_desktop_edit,
    }[field]
    edit.setText("-5")
    assert "border" in edit.styleSheet()
    assert edit.toolTip()
    assert edit.accessibleDescription() == edit.toolTip()
    edit.setText("1")
    assert edit.styleSheet() == ""
    assert edit.toolTip() == ""


def test_ok_on_a_bad_rule_warns_focuses_it_and_stays_open(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    warned: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _p, _t, text, *a, **k: warned.append(text)
    )
    editor = _editor(qtbot)
    editor.show()
    qtbot.waitExposed(editor)
    _fill(editor)
    editor.context_desktop_edit.setText("x")
    editor._on_accept()
    assert warned
    assert editor.result() != RuleEditorDialog.DialogCode.Accepted
    assert editor.focusWidget() is editor.context_desktop_edit



def test_a_new_rule_does_not_move_or_resize_unless_asked(qtbot: QtBot) -> None:
    """Review U1: the editor started on Geometry, so a rule meant only to
    change monitor saved a tiny absolute geometry as well."""
    editor = _editor(qtbot)
    editor.match_editor.app_id_edit.setText("code")
    editor.apply_editor.monitor_edit.setText("primary")
    action = editor.value().apply
    assert action.geometry is None and action.snap is None
    assert action.monitor == "primary"


def test_focus_goes_to_the_field_the_message_is_about(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review U3: the message named maximized, focus went to the desktop box."""
    warned: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _p, _t, text, *a, **k: warned.append(text)
    )
    editor = _editor(qtbot)
    editor.show()
    qtbot.waitExposed(editor)
    _fill(editor)
    combo = editor.apply_editor.maximized_combo
    combo.setCurrentIndex(combo.findData(True))
    editor.context_desktop_edit.setText("x")
    editor._on_accept()
    assert "maximized" in warned[0]
    assert editor.focusWidget() is combo


def test_the_two_desktop_fields_are_told_apart(qtbot: QtBot) -> None:
    """Review U11: two fields were both labelled "Desktop:"."""
    editor = _editor(qtbot)
    move = editor.apply_editor.desktop_edit.accessibleName()
    only = editor.context_desktop_edit.accessibleName()
    assert move and only and move != only
