"""EntryEditorDialog tests: it must refuse what the config loader refuses."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from perch.ui.entry_editor import EntryEditorDialog

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _editor(qtbot: QtBot, *, monitor: str = "", desktop: str = "") -> EntryEditorDialog:
    editor = EntryEditorDialog()
    qtbot.addWidget(editor)
    editor.match_editor.app_id_edit.setText("code")
    editor.apply_editor.monitor_edit.setText(monitor)
    editor.apply_editor.desktop_edit.setText(desktop)
    return editor


@pytest.mark.parametrize(
    ("monitor", "desktop"),
    [("-1", ""), ("all", ""), ("", "-2"), ("", "elsewhere")],
)
def test_values_the_loader_refuses_are_refused(
    qtbot: QtBot, monitor: str, desktop: str
) -> None:
    """PERC-0122: these saved a config.toml Perch then would not load."""
    editor = _editor(qtbot, monitor=monitor, desktop=desktop)
    with pytest.raises(ValueError):
        editor.value()


@pytest.mark.parametrize(
    ("monitor", "desktop", "expected"),
    [
        ("1", "", (1, None)),
        ("DP-1", "", ("DP-1", None)),
        ("primary", "current", ("primary", "current")),
        ("", "all", (None, "all")),
        ("", " 2 ", (None, 2)),
    ],
)
def test_values_the_loader_accepts_are_kept(
    qtbot: QtBot, monitor: str, desktop: str, expected: tuple[object, object]
) -> None:
    editor = _editor(qtbot, monitor=monitor, desktop=desktop)
    action = editor.value().apply
    assert (action.monitor, action.desktop) == expected


def test_app_id_and_wm_class_are_stripped(qtbot: QtBot) -> None:
    """PERC-0122: pid was stripped and these two were not."""
    editor = _editor(qtbot, monitor="0")
    editor.match_editor.app_id_edit.setText("  code ")
    editor.match_editor.wm_class_edit.setText(" Code\t")
    pattern = editor.value().match
    assert (pattern.app_id, pattern.wm_class) == ("code", "Code")



def test_ok_on_a_bad_entry_focuses_the_bad_field(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review U14: the rule editor moved focus and the entry editor did not."""
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    editor = _editor(qtbot, monitor="all")
    editor.show()
    qtbot.waitExposed(editor)
    editor._on_accept()
    assert editor.focusWidget() is editor.apply_editor.monitor_edit


@pytest.mark.parametrize(
    ("connected", "monitor", "warned"),
    [
        ({"DP-1"}, "DP-5", True),
        ({"DP-1"}, " DP-1 ", False),
        ({"DP-1"}, "primary", False),
        ({"DP-1"}, "current", False),
        ({"DP-1"}, "7", False),  # an index into a profile, not a name
        ({"DP-1"}, "", False),
        ({"DP-1"}, "all", False),  # refused outright: the error shows instead
        (None, "DP-5", False),  # the monitors could not be read
    ],
)
def test_a_monitor_that_is_not_connected_is_warned_about(
    qtbot: QtBot, connected: set[str] | None, monitor: str, warned: bool
) -> None:
    editor = EntryEditorDialog(
        connected_outputs=None if connected is None else frozenset(connected)
    )
    qtbot.addWidget(editor)
    editor.match_editor.app_id_edit.setText("code")
    apply = editor.apply_editor
    apply.monitor_edit.setText(monitor)
    assert apply.monitor_warning.isVisible() is warned
    assert ("connected" in apply.monitor_edit.accessibleDescription()) is warned
    if warned:
        assert editor.value().apply.monitor == monitor  # a warning, not an error
    apply.monitor_edit.setText("primary")
    assert not apply.monitor_warning.isVisible()
    assert apply.monitor_edit.accessibleDescription() == ""
