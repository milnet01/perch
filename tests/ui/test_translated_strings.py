"""PERC-0127: user-visible strings in the dialog pages and editors are translated.

A translator that prefixes every source string with ``XX:`` makes an
untranslated string easy to spot: it does not start with the prefix.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit
from PySide6.QtCore import QCoreApplication, QTranslator
from PySide6.QtWidgets import QFormLayout, QLabel, QMessageBox

from perch.backend.mock import MockBackend
from perch.config.loader import load_or_create
from perch.config.writer import load_document
from perch.core.actions import BUILTIN_PRESETS, ApplyAction
from perch.core.matching import MatchPattern
from perch.core.profiles import Profile
from perch.core.rules import Rule
from perch.core.state_store import StateStore
from perch.ui.dialog import (
    SECTION_GENERAL,
    SECTION_PROFILES,
    ConfigDialog,
    ExclusionsPage,
    GeneralPage,
    ProfilesPage,
    WindowsPage,
)
from perch.ui.rules_model import (
    _summarise_context,
    summarise_apply,
    summarise_match,
)
from perch.ui.widgets.match_editor import MatchEditor

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

PREFIX = "XX:"


class _PrefixTranslator(QTranslator):
    def translate(
        self,
        context: str,
        source_text: str,
        disambiguation: str | None = None,
        n: int = -1,
    ) -> str:
        return PREFIX + source_text


@pytest.fixture
def xx(qapp: QCoreApplication) -> Iterator[None]:
    translator = _PrefixTranslator()
    QCoreApplication.installTranslator(translator)
    try:
        yield
    finally:
        QCoreApplication.removeTranslator(translator)


def _open_dialog(xdg_env: Path, theme: str = "dark") -> ConfigDialog:
    (xdg_env / "config" / "perch").mkdir(parents=True, exist_ok=True)
    path = xdg_env / "config" / "perch" / "config.toml"
    path.write_text(f'[general]\ntheme = "{theme}"\n', encoding="utf-8")
    config = load_or_create(path)

    def fake_save(p: Path, document: Any) -> None:
        p.write_text(tomlkit.dumps(document), encoding="utf-8")

    return ConfigDialog(
        config,
        path,
        save_callback=fake_save,
        load_document_callback=load_document,
    )


def test_theme_combo_shows_translated_labels_keeps_raw_values(
    qtbot: QtBot, xdg_env: Path, xx: None
) -> None:
    dialog = _open_dialog(xdg_env, theme="dark")
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_GENERAL]
    assert isinstance(page, GeneralPage)
    combo = page.theme
    labels = [combo.itemText(i) for i in range(combo.count())]
    data = [combo.itemData(i) for i in range(combo.count())]
    assert labels == [PREFIX + "Auto", PREFIX + "Light", PREFIX + "Dark"]
    assert data == ["auto", "light", "dark"]
    # The configured value is the selected one, and saving writes it raw.
    assert combo.currentData() == "dark"
    assert page.current_general().theme == "dark"
    combo.setCurrentIndex(combo.findData("light"))
    assert page.current_general().theme == "light"
    page.commit()
    assert page._state.document["general"]["theme"] == "light"


def test_theme_combo_follows_set_general(
    qtbot: QtBot, xdg_env: Path, xx: None
) -> None:
    dialog = _open_dialog(xdg_env, theme="auto")
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_GENERAL]
    assert isinstance(page, GeneralPage)
    from dataclasses import replace

    page.reload(replace(page._state.config.general, theme="light"))
    assert page.theme.currentData() == "light"


def test_preset_combo_shows_translated_labels_keeps_ids(
    qtbot: QtBot, tmp_path: Path, xx: None
) -> None:
    page = WindowsPage(
        backend=MockBackend(), state_store=StateStore(tmp_path / "state.json")
    )
    qtbot.addWidget(page)
    combo = page.preset_combo
    assert combo is not None
    ids = [combo.itemData(i) for i in range(combo.count())]
    assert ids == list(BUILTIN_PRESETS)
    from perch.ui.tray import BUILTIN_SNAP_MENU_ITEMS

    in_menu = {preset_id for preset_id, _label in BUILTIN_SNAP_MENU_ITEMS}
    for i in range(combo.count()):
        text = combo.itemText(i)
        if ids[i] in in_menu:
            assert text.startswith(PREFIX), text
        else:  # no label known: falls back to the raw id
            assert text == ids[i]


def test_exclusions_empty_summary_is_translated(
    qtbot: QtBot, xx: None
) -> None:
    state: Any = SimpleNamespace(config=SimpleNamespace(exclusions=[MatchPattern()]))
    page = ExclusionsPage(state)
    qtbot.addWidget(page)
    assert page.list.item(0).text() == PREFIX + "<empty>"


def test_profile_commit_errors_are_translated(
    qtbot: QtBot, xdg_env: Path, monkeypatch: pytest.MonkeyPatch, xx: None
) -> None:
    from perch.config.edit import ConfigEditError

    dialog = _open_dialog(xdg_env)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: None)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)
    page._profiles.append(Profile(name="", topology="x", default_layout=None))
    page._origin.append(None)
    page._dirty = True
    with pytest.raises(ConfigEditError) as nameless:
        page.commit()
    assert str(nameless.value).startswith(PREFIX)
    page._profiles[-1] = Profile(name="Desk", topology="", default_layout=None)
    with pytest.raises(ConfigEditError) as topo:
        page.commit()
    assert str(topo.value).startswith(PREFIX)
    assert "'Desk'" in str(topo.value)


def test_match_editor_row_labels_are_translated(qtbot: QtBot, xx: None) -> None:
    editor = MatchEditor()
    qtbot.addWidget(editor)
    form = editor.layout()
    assert isinstance(form, QFormLayout)
    labels = []
    for row in range(form.rowCount()):
        item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
        if item is not None and isinstance(item.widget(), QLabel):
            labels.append(item.widget().text())  # type: ignore[union-attr]
    assert labels == [
        PREFIX + "App ID:",
        PREFIX + "Window class:",
        PREFIX + "Title matches:",
        PREFIX + "Process ID:",
        PREFIX + "Window type:",
    ]


def test_match_editor_validation_messages_are_translated(
    qtbot: QtBot, xx: None
) -> None:
    editor = MatchEditor()
    qtbot.addWidget(editor)
    editor.pid_edit.setText("abc")
    assert editor._pid_error() == PREFIX + "not an integer"
    editor.pid_edit.setText("-3")
    assert editor._pid_error() == PREFIX + "must be non-negative"
    editor.pid_edit.setText("")
    editor.catch_all_checkbox.setChecked(True)
    editor.app_id_edit.setText("x")
    with pytest.raises(ValueError, match="^" + PREFIX):
        editor.value()


def test_rules_model_fallbacks_are_translated(xx: None) -> None:
    assert summarise_match(MatchPattern()) == PREFIX + "<empty>"
    assert summarise_apply(ApplyAction()) == PREFIX + "<no-op>"
    rule = Rule(name="r", match=MatchPattern(), apply=ApplyAction())
    assert _summarise_context(rule) == PREFIX + "any"
