"""Tests for LayoutsPage and its entry editor."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from perch.config.loader import load_or_create
from perch.config.writer import load_document
from perch.core.actions import ApplyAction, PresetGeometry
from perch.core.matching import MatchPattern
from perch.ui.dialog import SECTION_LAYOUTS, ConfigDialog
from perch.ui.pages.layouts import LayoutsPage
from perch.ui.summaries import summarise_apply, summarise_match

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _seed_config(tmp_path: Path, toml: str) -> Path:
    target = tmp_path / "config.toml"
    target.write_text(toml, encoding="utf-8")
    return target


def _open_dialog(
    tmp_path: Path, xdg_env: Path, toml: str
) -> ConfigDialog:
    (xdg_env / "config" / "perch").mkdir(parents=True, exist_ok=True)
    path = xdg_env / "config" / "perch" / "config.toml"
    path.write_text(toml, encoding="utf-8")
    config = load_or_create(path)

    def fake_save(p: Path, document: Any) -> None:
        p.write_text(tomlkit.dumps(document), encoding="utf-8")

    return ConfigDialog(
        config,
        path,
        save_callback=fake_save,
        load_document_callback=load_document,
    )


def _saved(xdg_env: Path, dialog: ConfigDialog) -> str:
    """Press OK and return what reached config.toml on disk."""
    dialog._on_ok()
    return (xdg_env / "config" / "perch" / "config.toml").read_text(encoding="utf-8")


def _select(page: LayoutsPage, name: str) -> None:
    items = page.layouts_list.findItems(name, Qt.MatchFlag.MatchExactly)
    assert len(items) == 1
    page.layouts_list.setCurrentItem(items[0])


SIMPLE = """
[general]
theme = "auto"

[snaps.custom]
geometry = { x = "0%", y = "0%", w = "40%", h = "100%" }

[layouts.coding]
description = "Coding layout"
  [[layouts.coding.windows]]
  match = { app_id = "code" }
  geometry = "maximize"

[layouts.media]
description = "Media layout"
"""


def test_layouts_page_initial_selection_shows_first(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    assert page._current_layout == "coding"
    assert page.description_edit.text() == "Coding layout"


def test_layouts_page_lists_every_layout_in_order(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    names = [
        page.layouts_list.item(i).text()
        for i in range(page.layouts_list.count())
    ]
    assert names == ["coding", "media"]


def test_add_entry_then_commit_persists_to_toml(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)

    # Programmatically drive "Add entry" so we don't pop a modal dialog.
    from perch.core.layouts import LayoutEntry

    entries = page._current_entries()
    assert entries is not None
    entries.append(
        LayoutEntry(
            match=MatchPattern(app_id="firefox"),
            apply=ApplyAction(geometry=PresetGeometry("left-half")),
        )
    )
    page._write_entries(entries)
    assert page.is_dirty()

    saved_text = _saved(xdg_env, dialog)
    assert "firefox" in saved_text
    assert "left-half" in saved_text


def test_delete_layout_removes_from_toml(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)

    # Press the page's own Delete, answering its confirmation Yes.
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    _select(page, "media")
    page._on_delete_layout()
    assert page.layouts_list.findItems("media", Qt.MatchFlag.MatchExactly) == []

    saved = _saved(xdg_env, dialog)
    assert "[layouts.media]" not in saved
    assert "[layouts.coding]" in saved


def test_rename_layout_preserves_entries(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)

    # Press the page's own Rename, answering its prompt with "dev".
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("dev", True))
    _select(page, "coding")
    page._on_rename_layout()
    assert page.layouts_list.findItems("dev", Qt.MatchFlag.MatchExactly) != []

    saved = _saved(xdg_env, dialog)
    assert "[layouts.dev]" in saved
    assert "[layouts.coding]" not in saved
    assert "\"code\"" in saved or "'code'" in saved  # entry survived


def test_summarise_helpers_produce_non_empty_strings() -> None:
    match = MatchPattern(app_id="firefox", pid=42)
    action = ApplyAction(
        geometry=PresetGeometry("maximize"),
        monitor="DP-1",
        desktop=1,
    )
    assert "app_id=firefox" in summarise_match(match)
    assert "preset:maximize" in summarise_apply(action)
    assert "monitor=DP-1" in summarise_apply(action)
    assert "desktop=1" in summarise_apply(action)


def test_swapping_two_layout_names_saves(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PERC-0118: coding<->media in one session used to fail "already exists"."""
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    errors: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda _p, _t, text, *a, **k: errors.append(text)
    )

    for old, new in (("coding", "spare"), ("media", "coding"), ("spare", "media")):
        monkeypatch.setattr(
            QInputDialog, "getText", lambda *a, _n=new, **k: (_n, True)
        )
        _select(page, old)
        page._on_rename_layout()

    saved = _saved(xdg_env, dialog)
    assert errors == []
    document = tomlkit.parse(saved)
    assert document["layouts"]["media"]["description"] == "Coding layout"
    assert document["layouts"]["coding"]["description"] == "Media layout"
    assert len(document["layouts"]["media"]["windows"]) == 1



def test_the_entries_table_refits_after_an_edit(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    """Review U2: the columns were fitted before the model was set, so a
    later change never re-fitted them."""
    from perch.core.layouts import LayoutEntry

    dialog = _open_dialog(
        tmp_path,
        xdg_env,
        '[layouts.a]\n[[layouts.a.windows]]\nmatch = { app_id = "x" }\n'
        'geometry = "maximize"\n',
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    _select(page, "a")
    long = LayoutEntry(
        match=MatchPattern(app_id="org.example.AVeryLongApplicationIdentifierIndeed"),
        apply=ApplyAction(geometry=PresetGeometry("maximize")),
    )
    page._write_entries([long, long])
    view = page.entries_view
    assert view.columnWidth(0) >= view.sizeHintForColumn(0)


def test_saving_one_layout_leaves_the_others_untouched(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    """PERC-0140: any layout edit rewrote every layout's entries, which cost
    40 ms with 30 layouts and dropped every comment inside them."""
    dialog = _open_dialog(
        tmp_path,
        xdg_env,
        '[layouts.a]\ndescription = "A"\n'
        '[[layouts.a.windows]]\nmatch = { app_id = "x" }  # keep me\n'
        'geometry = "maximize"\n'
        '[layouts.b]\ndescription = "B"\n'
        '[[layouts.b.windows]]\nmatch = { app_id = "y" }  # edited layout\n'
        'geometry = "maximize"\n',
    )
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_LAYOUTS)
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    _select(page, "b")
    page.description_edit.setText("B, renamed")
    page._on_description_edited("B, renamed")
    saved = _saved(xdg_env, dialog)
    assert "# keep me" in saved
    assert 'description = "B, renamed"' in saved


# ── PERC-0109: a layout captured from the tray ─────────────────────────────


def _captured() -> tuple[Any, ...]:
    from perch.core.actions import PercentGeometry
    from perch.core.layouts import LayoutEntry

    return (
        LayoutEntry(
            match=MatchPattern(app_id="kate"),
            apply=ApplyAction(
                geometry=PercentGeometry(0.0, 0.0, 0.5, 1.0), monitor="DP-1"
            ),
        ),
    )


def test_a_captured_layout_is_named_shown_and_saved(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: ("Desk", True))
    dialog.capture_layout(_captured())

    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    assert dialog._stack.currentWidget() is page
    assert page._current_layout == "Desk"
    assert page._current_entries() == list(_captured())

    saved = load_or_create_from_text(_saved(xdg_env, dialog), tmp_path)
    assert saved.layouts["Desk"].windows == _captured()


def test_cancelling_the_name_adds_no_layout(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: ("Desk", False))
    dialog.capture_layout(_captured())
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    assert list(page._layouts) == ["coding", "media"]
    assert not page.is_dirty()


def test_a_captured_layout_cannot_take_an_existing_name(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: ("coding", True))
    warned: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **_k: warned.append(a[1]))
    dialog.capture_layout(_captured())
    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    assert warned == ["Duplicate name"]
    assert page._layouts["coding"].windows != _captured()


def load_or_create_from_text(text: str, tmp_path: Path) -> Any:
    path = tmp_path / "reloaded.toml"
    path.write_text(text, encoding="utf-8")
    return load_or_create(path)
