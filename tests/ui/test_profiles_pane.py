"""Tests for ProfilesPage — profile CRUD + overrides editor wiring."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox

from perch.backend.mock import MockBackend
from perch.backend.types import Geometry, OutputInfo
from perch.config.loader import load_or_create
from perch.config.writer import load_document
from perch.core.actions import ApplyAction, PresetGeometry
from perch.core.layouts import LayoutEntry
from perch.core.matching import MatchPattern
from perch.core.profiles import Profile, ProfileOverride
from perch.ui.dialog import (
    SECTION_LAYOUTS,
    SECTION_PROFILES,
    SECTION_RULES,
    ConfigDialog,
)
from perch.ui.pages.profiles import OverrideEditorDialog, ProfilesPage

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _open_dialog(
    tmp_path: Path,
    xdg_env: Path,
    toml: str,
    *,
    backend: MockBackend | None = None,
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
        backend=backend,
        save_callback=fake_save,
        load_document_callback=load_document,
    )


def _output(name: str, x: int, w: int, h: int) -> OutputInfo:
    return OutputInfo(
        name=name,
        geometry=Geometry(x, 0, w, h),
        work_area=Geometry(x, 0, w, h),
        scale=1.0,
        refresh_mhz=60000,
        is_primary=x == 0,
        is_connected=True,
    )


async def _settles(predicate: Callable[[], bool]) -> bool:
    # The loop here is asyncio's, not Qt's: the page's debounce timer fires
    # only when Qt's events are processed.
    app = QApplication.instance()
    assert app is not None
    for _ in range(200):
        app.processEvents()
        if predicate():
            return True
        await asyncio.sleep(0.01)
    app.processEvents()
    return predicate()


SIMPLE = """
[general]
theme = "auto"

[layouts.coding]
description = "Coding layout"
  [[layouts.coding.windows]]
  match = { app_id = "code" }
  geometry = "maximize"

[layouts.media]
description = "Media layout"

[[profiles]]
name = "Laptop only"
topology = "eDP-1:1920x1200@0,0"
default_layout = "coding"
"""


def test_profiles_page_lists_existing(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_PROFILES)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)
    assert page.profiles_list.count() == 1
    assert page.profiles_list.item(0).text() == "Laptop only"


def test_profiles_page_loads_selected_profile_fields(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_PROFILES)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)
    assert page.name_edit.text() == "Laptop only"
    assert page.topology_edit.text() == "eDP-1:1920x1200@0,0"
    assert page.default_layout_combo.currentData() == "coding"


def test_editing_name_marks_dirty_and_updates_sidebar(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_PROFILES)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)
    page.name_edit.setText("Mobile")
    # The signal the page connects, not the slot, so the wiring is tested.
    page.name_edit.editingFinished.emit()
    assert page.is_dirty()
    assert page.profiles_list.item(0).text() == "Mobile"


def test_topology_is_shown_not_typed(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    """PERC-0111: docs/09 §Creating a profile — the user never types it."""
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)

    assert page.topology_edit.isReadOnly()
    assert page.topology_edit.text() == "eDP-1:1920x1200@0,0"


def test_without_a_backend_no_profile_can_be_named(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)

    assert not page.name_profile_button.isEnabled()
    assert "Not available" in page.current_topology_label.text()


async def test_name_this_profile_saves_the_monitors_connected_now(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PERC-0111: Perch fills in the topology from the live monitors."""
    backend = MockBackend()
    backend._add_output(_output("DP-1", 0, 3840, 2160))
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE, backend=backend)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)

    assert await _settles(page.name_profile_button.isEnabled)
    assert page.current_topology_label.text() == "DP-1:3840x2160@0,0"
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Docked", True))
    page.name_profile_button.click()

    assert page.profiles_list.currentItem().text() == "Docked"
    assert page.topology_edit.text() == "DP-1:3840x2160@0,0"
    # These monitors now have a profile, so it cannot be named twice.
    assert not page.name_profile_button.isEnabled()
    assert "Docked" in page.current_topology_label.text()
    page.commit()
    saved = dialog._state.document["profiles"][-1]
    assert (saved["name"], saved["topology"]) == ("Docked", "DP-1:3840x2160@0,0")


async def test_monitors_that_already_have_a_profile_say_which(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    backend = MockBackend()
    backend._add_output(_output("eDP-1", 0, 1920, 1200))
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE, backend=backend)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)

    assert await _settles(lambda: "Laptop only" in page.current_topology_label.text())
    assert not page.name_profile_button.isEnabled()


async def test_plugging_in_a_monitor_updates_the_topology_shown(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    backend = MockBackend()
    backend._add_output(_output("eDP-1", 0, 1920, 1200))
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE, backend=backend)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)
    assert await _settles(lambda: "Laptop only" in page.current_topology_label.text())

    backend._add_output(_output("HDMI-1", 1920, 2560, 1440))
    want = "HDMI-1:2560x1440@1920,0;eDP-1:1920x1200@0,0"
    assert await _settles(lambda: page.current_topology_label.text() == want)
    assert page.name_profile_button.isEnabled()


@pytest.mark.parametrize("section", [SECTION_RULES, SECTION_LAYOUTS, SECTION_PROFILES])
async def test_every_editor_knows_which_monitors_are_connected(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    section: str,
) -> None:
    backend = MockBackend()
    backend._add_output(_output("DP-1", 0, 3840, 2160))
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE, backend=backend)
    qtbot.addWidget(dialog)
    dp1 = frozenset({"DP-1"})
    assert await _settles(lambda: dialog._state.connected_outputs == dp1)

    seen: list[object] = []

    def run(editor: Any) -> int:
        if isinstance(editor, OverrideEditorDialog):
            editor._on_add()
        else:
            seen.append(editor.apply_editor._connected_outputs)
        return int(QDialog.DialogCode.Rejected)

    monkeypatch.setattr(QDialog, "exec", run)
    page: Any = dialog._pages[section]
    if section == SECTION_RULES:
        page._run_editor(None)
    elif section == SECTION_LAYOUTS:
        page._on_add_entry()
    else:
        page._on_add_override()
    assert seen == [dp1]


@pytest.mark.parametrize("section", [SECTION_RULES, SECTION_LAYOUTS, SECTION_PROFILES])
async def test_an_open_editor_follows_monitors_being_unplugged(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    section: str,
) -> None:
    """PERC-0252: the warning only appeared after reopening the editor."""
    backend = MockBackend()
    backend._add_output(_output("DP-1", 0, 3840, 2160))
    backend._add_output(_output("HDMI-1", 3840, 1920, 1080))
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE, backend=backend)
    qtbot.addWidget(dialog)
    both = frozenset({"DP-1", "HDMI-1"})
    assert await _settles(lambda: dialog._state.connected_outputs == both)

    opened: list[Any] = []

    def run(editor: Any) -> int:
        opened.append(editor)
        return int(QDialog.DialogCode.Rejected)

    # Leave the editors open: exec() returns at once and nothing frees them.
    monkeypatch.setattr(QDialog, "exec", run)
    monkeypatch.setattr(QDialog, "deleteLater", lambda _self: None)
    page: Any = dialog._pages[section]
    if section == SECTION_RULES:
        page._run_editor(None)
    elif section == SECTION_LAYOUTS:
        page._on_add_entry()
    else:
        page._on_add_override()
        opened[0]._on_add()
    apply = opened[-1].apply_editor
    apply.monitor_edit.setText("HDMI-1")
    assert not apply.monitor_warning.isVisible()

    backend._remove_output("HDMI-1")
    assert await _settles(lambda: apply.monitor_warning.isVisible())
    assert "connected" in apply.monitor_edit.accessibleDescription()
    if section == SECTION_PROFILES:
        # An entry added now, from the override editor still open, knows too.
        opened[0]._on_add()
        later = opened[-1].apply_editor
        later.monitor_edit.setText("HDMI-1")
        assert later.monitor_warning.isVisible()

    backend._add_output(_output("HDMI-1", 3840, 1920, 1080))
    assert await _settles(lambda: not apply.monitor_warning.isVisible())


def test_add_override_persists_on_commit(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_PROFILES)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)

    overrides = page._override_rows()
    assert overrides is not None
    overrides.append(
        ProfileOverride(
            layout="coding",
            windows=(
                LayoutEntry(
                    match=MatchPattern(app_id="konsole"),
                    apply=ApplyAction(
                        geometry=PresetGeometry("bottom-half"),
                    ),
                ),
            ),
        )
    )
    page._write_overrides(overrides)
    page.commit()

    out = tomlkit.dumps(dialog._state.document)
    assert "[[profiles.override]]" in out
    assert "konsole" in out
    assert "bottom-half" in out


def test_delete_profile_removes_from_toml(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_PROFILES)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)

    # Press the page's own Delete, answering its confirmation Yes.
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    page.profiles_list.setCurrentRow(0)
    page.delete_profile_button.click()
    assert page.is_dirty()
    page.commit()

    out = tomlkit.dumps(dialog._state.document)
    assert "Laptop only" not in out


def test_rejected_profile_save_shows_the_reason_and_the_page(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0058: ProfilesPage.commit raises a readable ConfigEditError, and
    the save-failure modal replaced it with "see the log". The user must see
    the reason and land on the page that holds the offender."""
    from PySide6.QtWidgets import QMessageBox

    from perch.ui.dialog import SECTION_GENERAL

    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda _p, _t, text, *a, **k: shown.append(text)
    )
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)
    page._profiles.append(Profile(name="", topology="x", default_layout=None))
    page._origin.append(None)
    page._dirty = True
    dialog.select_section(SECTION_GENERAL)

    assert dialog._commit_and_save() is False
    assert shown and "missing a name" in shown[0]
    assert dialog._stack.currentWidget() is page


def test_override_editor_entries_table_has_an_accessible_name(
    qtbot: QtBot,
) -> None:
    """PERC-0058: the override editor's entries table was unnamed to Orca."""
    from perch.ui.pages.profiles import OverrideEditorDialog

    editor = OverrideEditorDialog(
        None, available_layouts=("coding",), user_snaps=()
    )
    qtbot.addWidget(editor)
    assert editor.entries_view.accessibleName()


# ── Layout edits reach the Profiles page (PERC-0116) ────────────────────


def _layouts_page(dialog: ConfigDialog) -> Any:
    from perch.ui.dialog import SECTION_LAYOUTS
    from perch.ui.pages.layouts import LayoutsPage

    page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(page, LayoutsPage)
    return page


def _select_layout(page: Any, name: str) -> None:
    from PySide6.QtCore import Qt

    item = page.layouts_list.findItems(name, Qt.MatchFlag.MatchExactly)[0]
    page.layouts_list.setCurrentItem(item)


def _combo_names(page: ProfilesPage) -> list[str]:
    combo = page.default_layout_combo
    return [combo.itemData(i) for i in range(1, combo.count())]


def test_profiles_page_follows_a_layout_rename(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Renaming a layout, then editing a profile that defaults to it, wrote
    # the old name back: a config the loader rejects on the next start.
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    layouts = _layouts_page(dialog)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("dev", True))
    _select_layout(layouts, "coding")
    layouts._on_rename_layout()

    profiles = dialog._pages[SECTION_PROFILES]
    assert isinstance(profiles, ProfilesPage)
    assert _combo_names(profiles) == ["dev", "media"]
    profiles.profiles_list.setCurrentRow(0)
    assert profiles.default_layout_combo.currentData() == "dev"
    profiles.name_edit.setText("Laptop")
    profiles.name_edit.editingFinished.emit()

    assert dialog._commit_and_save() is True
    saved = load_or_create(dialog._config_path)
    assert saved.profiles[0].default_layout == "dev"
    assert saved.profiles[0].name == "Laptop"


def test_profiles_page_offers_a_layout_added_this_session(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("gaming", True))
    _layouts_page(dialog)._on_add_layout()

    profiles = dialog._pages[SECTION_PROFILES]
    assert isinstance(profiles, ProfilesPage)
    assert "gaming" in _combo_names(profiles)


def test_deleting_a_profiles_default_layout_is_refused_with_the_reason(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _open_dialog(tmp_path, xdg_env, SIMPLE)
    qtbot.addWidget(dialog)
    before = dialog._config_path.read_text(encoding="utf-8")
    layouts = _layouts_page(dialog)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda _p, _t, text, *a, **k: shown.append(text)
    )
    _select_layout(layouts, "coding")
    layouts._on_delete_layout()

    assert dialog._commit_and_save() is False
    assert shown and "coding" in shown[0] and "Laptop only" in shown[0]
    assert dialog._config_path.read_text(encoding="utf-8") == before


TWO_PROFILES = SIMPLE + """
[[profiles]]
name = "Docked"
topology = "HDMI-1:2560x1440@0,0"
"""


def test_swapping_two_profile_names_saves(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0118: a swap used to trip the mid-save uniqueness check."""
    dialog = _open_dialog(tmp_path, xdg_env, TWO_PROFILES)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_PROFILES)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)

    def no_box(*_a: Any, **_k: Any) -> None:
        raise AssertionError("unexpected message box")

    monkeypatch.setattr(QMessageBox, "warning", no_box)
    # The page refuses a name another row holds, so a swap goes through a
    # spare name, as a user would do it.
    for row, name in ((0, "spare"), (1, "Laptop only"), (0, "Docked")):
        page.profiles_list.setCurrentRow(row)
        page.name_edit.setText(name)
        page.name_edit.editingFinished.emit()

    page.commit()
    profiles = dialog._state.document["profiles"]
    assert [p["name"] for p in profiles] == ["Docked", "Laptop only"]
    assert [p["topology"] for p in profiles] == [
        "eDP-1:1920x1200@0,0",
        "HDMI-1:2560x1440@0,0",
    ]


def test_a_profile_delete_that_fails_stops_the_save(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0125: the failure was only logged and the save reported success."""
    import perch.config.edit as edit_module
    from perch.config.edit import ConfigEditError

    dialog = _open_dialog(tmp_path, xdg_env, TWO_PROFILES)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_PROFILES)
    page = dialog._pages[SECTION_PROFILES]
    assert isinstance(page, ProfilesPage)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    page.profiles_list.setCurrentRow(1)
    page._on_delete_profile()

    def refuse(_doc: Any, _index: int) -> None:
        raise ConfigEditError("delete_profile: index 1 out of range")

    monkeypatch.setattr(edit_module, "delete_profile", refuse)
    with pytest.raises(ConfigEditError):
        page.commit()


def test_override_editor_with_no_layouts_cannot_be_accepted(qtbot: QtBot) -> None:
    """PERC-0125: OK saved an override with layout=None."""
    from PySide6.QtWidgets import QDialogButtonBox

    from perch.ui.pages.profiles import OverrideEditorDialog

    editor = OverrideEditorDialog(None, available_layouts=(), user_snaps=())
    qtbot.addWidget(editor)
    box = editor.findChild(QDialogButtonBox)
    assert box is not None
    assert not box.button(QDialogButtonBox.StandardButton.Ok).isEnabled()
