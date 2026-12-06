"""Integration tests for the ConfigDialog.

Follows the pytest-qt idiom from docs/11-roadmap.md §Phase 2.5 research
log: use ``dialog.show()`` + ``qtbot.waitExposed`` instead of ``exec()``
(the latter would block the test thread), then call ``.accept()`` /
``.reject()`` directly. Save side-effects are observed through an
injected callback so tests never touch a real config.toml.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit

from perch.config.loader import load_or_create
from perch.config.writer import load_document
from perch.ui.dialog import (
    SECTION_EXCLUSIONS,
    SECTION_GENERAL,
    SECTION_HOTKEYS,
    SECTION_LAYOUTS,
    SECTION_RULES,
    ConfigDialog,
    ExclusionsPage,
    GeneralPage,
    HotkeysPage,
    LayoutsPage,
    RulesPage,
)

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
COMMENTED_CONFIG = FIXTURES / "commented_config.toml"


def _seed_config(tmp_path: Path) -> Path:
    """Copy the fixture config to a fresh XDG config dir and return the path."""
    target = tmp_path / "config.toml"
    target.write_text(
        COMMENTED_CONFIG.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return target


def _open_dialog(
    tmp_path: Path,
    xdg_env: Path,
    backend: Any = None,
) -> tuple[ConfigDialog, Path, list[tuple[Path, Any]]]:
    """Build a dialog against the commented fixture; capture save calls."""
    config_path = _seed_config(tmp_path)
    captured_saves: list[tuple[Path, Any]] = []

    def fake_save(path: Path, document: Any) -> None:
        captured_saves.append((path, document))
        path.write_text(tomlkit.dumps(document), encoding="utf-8")

    # Swap in the fixture as the "config.toml" via the XDG tmp path.
    (xdg_env / "config" / "perch").mkdir(parents=True, exist_ok=True)
    (xdg_env / "config" / "perch" / "config.toml").write_text(
        config_path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    fixture_path = xdg_env / "config" / "perch" / "config.toml"
    config = load_or_create(fixture_path)
    dialog = ConfigDialog(
        config,
        fixture_path,
        backend=backend,
        save_callback=fake_save,
        load_document_callback=load_document,
    )
    return dialog, fixture_path, captured_saves


# ── Structure ───────────────────────────────────────────────────────────


def test_sidebar_lists_every_documented_section(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, _path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)
    sidebar = dialog.findChild(type(dialog._sidebar))
    assert sidebar is not None
    texts = [sidebar.item(i).text() for i in range(sidebar.count())]
    # docs/08 §Sections, in order (labels are translated, but under en_US
    # the source strings pass through unchanged).
    assert texts == [
        "General",
        "Windows",
        "Rules",
        "Layouts",
        "Profiles",
        "Hotkeys",
        "Exclusions",
        "Import / Export",
    ]


def test_select_section_switches_active_page(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, _path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    dialog.select_section(SECTION_RULES)
    assert isinstance(dialog._pages[SECTION_RULES], RulesPage)
    assert dialog._stack.currentWidget() is dialog._pages[SECTION_RULES]

    dialog.select_section(SECTION_EXCLUSIONS)
    assert isinstance(dialog._pages[SECTION_EXCLUSIONS], ExclusionsPage)
    assert dialog._stack.currentWidget() is dialog._pages[SECTION_EXCLUSIONS]


# ── General edit flow ───────────────────────────────────────────────────


def test_general_page_persists_toggles_on_ok(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, path, saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    general = dialog._pages[SECTION_GENERAL]
    assert isinstance(general, GeneralPage)
    general.start_at_login.setChecked(False)
    general.notify_on_restore.setChecked(True)
    general.theme.setCurrentIndex(general.theme.findData("light"))

    dialog._on_ok()

    assert len(saves) == 1
    saved_text = path.read_text(encoding="utf-8")
    assert "start_at_login    = false" in saved_text or "start_at_login = false" in saved_text
    assert "notify_on_restore = true" in saved_text or "notify_on_restore= true" in saved_text
    assert 'theme             = "light"' in saved_text or 'theme = "light"' in saved_text
    # Top-of-file comment survives the full round-trip through tomlkit.
    assert "Top-of-file comment — must survive round-trip." in saved_text


def test_general_save_preserves_onboarding_completed(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    """The General page has no checkbox for the flag, so it must pass it
    through. Miss this and every save re-triggers the first-run wizard.
    """
    dialog, path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    general = dialog._pages[SECTION_GENERAL]
    assert isinstance(general, GeneralPage)
    general._state.config = replace(
        general._state.config,
        general=replace(general._state.config.general, onboarding_completed=True),
    )
    general.notify_on_restore.setChecked(True)

    dialog._on_ok()

    saved = tomlkit.parse(path.read_text(encoding="utf-8"))
    assert saved["general"]["onboarding_completed"] is True


def test_cancel_does_not_save(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, _path, saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    general = dialog._pages[SECTION_GENERAL]
    assert isinstance(general, GeneralPage)
    general.start_at_login.setChecked(False)

    dialog.reject()
    assert saves == []


def test_ok_with_no_dirty_pages_is_a_noop_save(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, _path, saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)
    dialog._on_ok()
    # Nothing dirty → no save callback invoked.
    assert saves == []


# ── Rules edit flow ─────────────────────────────────────────────────────


def test_rules_page_delete_drops_entry_and_persists(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, path, saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    rules_page = dialog._pages[SECTION_RULES]
    assert isinstance(rules_page, RulesPage)
    # Fixture has exactly one rule named "Firefox on external".
    assert rules_page.model.rowCount() == 1

    rules_page.model.remove_rule(0)
    assert rules_page.is_dirty()

    dialog._on_ok()

    assert len(saves) == 1
    saved_text = path.read_text(encoding="utf-8")
    assert "Firefox on external" not in saved_text
    # Top + leading comments and sections that don't touch [[rules]] survive.
    # tomlkit absorbs the blank-line-and-comment immediately following a
    # deleted AoT entry as that entry's trailing trivia, so the comment
    # that sat *between* [[rules]] and the next top-level section ("# A
    # representative layout.") can be lost. The guarantee we care about
    # is that every unrelated *content* section survives.
    assert "Top-of-file comment — must survive round-trip." in saved_text
    assert "# A representative rule." in saved_text
    assert "[layouts.coding]" in saved_text
    assert "# A representative profile." in saved_text
    assert "[[profiles]]" in saved_text


# ── Exclusions edit flow ────────────────────────────────────────────────


# ── Hotkeys page ────────────────────────────────────────────────────────


def test_hotkeys_page_shows_existing_snap_bindings(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, _path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)
    dialog.select_section(SECTION_HOTKEYS)
    page = dialog._pages[SECTION_HOTKEYS]
    assert isinstance(page, HotkeysPage)
    # The fixture defines a single snap "center-60" with hotkey Meta+C.
    assert "center-60" in page._edits
    assert page._edits["center-60"].accel() == "Meta+C"


def test_hotkeys_page_persists_accel_on_ok(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, path, saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_HOTKEYS]
    assert isinstance(page, HotkeysPage)

    # Edit the displayed hotkey → page becomes dirty → OK persists.
    page._edits["center-60"].set_accel("Ctrl+Alt+C")
    assert page.is_dirty()

    dialog._on_ok()
    assert len(saves) == 1
    saved_text = path.read_text(encoding="utf-8")
    assert "Ctrl+Alt+C" in saved_text


def test_hotkeys_page_lists_the_built_in_snaps(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    """PERC-0115: only user-defined snaps had rows, so the built-in left
    half, maximize and the rest could not get a hotkey."""
    dialog, _path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_HOTKEYS]
    assert isinstance(page, HotkeysPage)
    assert {"left-half", "right-half", "maximize"} <= set(page._edits)


def test_load_suggested_bindings_fills_empty_rows_and_saves_them(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_HOTKEYS]
    assert isinstance(page, HotkeysPage)
    page.suggest_button.click()
    assert page._edits["left-half"].accel() == "Meta+Ctrl+Alt+Left"
    # A binding the user already has is kept.
    assert page._edits["center-60"].accel() == "Meta+C"
    dialog._on_ok()
    saved = load_or_create(path)
    assert saved.builtin_hotkeys["left-half"] == "Meta+Ctrl+Alt+Left"
    assert saved.snaps["center-60"].hotkey == "Meta+C"


def test_hotkeys_page_greys_out_where_the_desktop_cannot_bind(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    from perch.backend.mock import MockBackend

    backend = MockBackend()
    backend.set_capabilities(replace(backend.capabilities, can_register_hotkeys=False))
    dialog, _path, _saves = _open_dialog(tmp_path, xdg_env, backend=backend)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_HOTKEYS]
    assert isinstance(page, HotkeysPage)
    assert not any(edit.isEnabled() for edit in page._edits.values())
    assert not page.suggest_button.isEnabled()
    assert page.unsupported_label is not None
    assert "compositor" in page.unsupported_label.text().lower()


def test_exclusions_page_delete_drops_entry_and_persists(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path,
) -> None:
    dialog, path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    page = dialog._pages[SECTION_EXCLUSIONS]
    assert isinstance(page, ExclusionsPage)
    # Fixture has two exclusion patterns.
    assert page.list.count() == 2

    page.list.setCurrentRow(0)
    page._on_delete_clicked()
    assert page.is_dirty()

    dialog._on_ok()

    saved = path.read_text(encoding="utf-8")
    assert "plasmashell" not in saved
    assert 'wm_class = "Plasma*"' in saved
    assert "# Exclusions section — mid-document comment." in saved


# ── Save-failure recovery ───────────────────────────────────────────────


def test_save_failure_keeps_dialog_open_and_document_clean(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_save(path: Path, document: Any) -> None:
        raise OSError("disk full")

    config_path = _seed_config(tmp_path)
    (xdg_env / "config" / "perch").mkdir(parents=True, exist_ok=True)
    fixture_path = xdg_env / "config" / "perch" / "config.toml"
    fixture_path.write_text(
        config_path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    config = load_or_create(fixture_path)
    dialog = ConfigDialog(
        config,
        fixture_path,
        save_callback=failing_save,
        load_document_callback=load_document,
    )
    qtbot.addWidget(dialog)
    # Record the QMessageBox that would otherwise block.
    from PySide6.QtWidgets import QMessageBox
    shown: list[object] = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **kw: shown.append(a))

    general = dialog._pages[SECTION_GENERAL]
    assert isinstance(general, GeneralPage)
    general.start_at_login.setChecked(False)
    document = dialog._state.document

    # _on_ok calls _commit_and_save which must return False on failure;
    # the dialog must remain visible (accept() not called).
    dialog._on_ok()
    # Dialog still "open" (not accepted); result() == Rejected default.
    assert dialog.result() == 0
    # The user was told, and the document was rolled back unchanged.
    assert len(shown) == 1
    assert dialog._state.document is document
    assert document["general"]["start_at_login"] is True


# ── External-edit guard ─────────────────────────────────────────────────


def test_apply_refuses_when_config_changed_on_disk(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """docs/02 offers hand-editing config.toml as a supported workflow.

    Apply replaces the file whole from the document parsed at open time,
    so an edit made in between is discarded. The user is asked first, and
    declining leaves the file as the hand edit left it.
    """
    dialog, fixture_path, captured = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    from PySide6.QtWidgets import QMessageBox

    asked: list[object] = []

    def fake_warning(*args: object, **kwargs: object) -> object:
        asked.append(args)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "warning", fake_warning)

    hand_edited = fixture_path.read_text(encoding="utf-8") + "\n# hand edit\n"
    fixture_path.write_text(hand_edited, encoding="utf-8")

    general = dialog._pages[SECTION_GENERAL]
    assert isinstance(general, GeneralPage)
    general.start_at_login.setChecked(False)

    assert dialog._commit_and_save() is False
    assert len(asked) == 1
    assert captured == []
    assert fixture_path.read_text(encoding="utf-8") == hand_edited


def test_apply_does_not_ask_when_the_file_is_untouched(
    qtbot: QtBot,
    tmp_path: Path,
    xdg_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard must be silent on the ordinary path, and stay silent on a
    second Apply — the dialog's own write moves the file too."""
    dialog, _fixture_path, captured = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)

    from PySide6.QtWidgets import QMessageBox

    asked: list[object] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **kw: asked.append(a)
    )

    general = dialog._pages[SECTION_GENERAL]
    assert isinstance(general, GeneralPage)
    general.start_at_login.setChecked(False)
    assert dialog._commit_and_save() is True

    general.start_at_login.setChecked(True)
    assert dialog._commit_and_save() is True

    assert asked == []
    assert len(captured) == 2


def test_sidebar_is_wide_enough_for_its_labels(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    """PERC-0058: a fixed 160 px sidebar clipped longer translated labels."""
    config_path = _seed_config(tmp_path)
    (xdg_env / "config" / "perch").mkdir(parents=True, exist_ok=True)
    fixture_path = xdg_env / "config" / "perch" / "config.toml"
    fixture_path.write_text(
        config_path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    dialog = ConfigDialog(
        load_or_create(fixture_path),
        fixture_path,
        save_callback=lambda _p, _d: None,
        load_document_callback=load_document,
    )
    qtbot.addWidget(dialog)
    sidebar = dialog._sidebar
    sidebar.item(0).setText("A section label far longer than any English one")
    dialog._fit_sidebar()
    assert sidebar.width() >= sidebar.sizeHintForColumn(0)


def _assert_columns_fit_text(view: Any) -> None:
    """Every column but the stretching last one is as wide as its text."""
    model = view.model()
    assert model is not None and model.rowCount() > 0
    for column in range(model.columnCount() - 1):
        assert view.columnWidth(column) >= view.sizeHintForColumn(column), (
            f"column {column} cuts its text off"
        )


def test_rules_and_layout_tables_fit_their_text(
    qtbot: QtBot, tmp_path: Path, xdg_env: Path
) -> None:
    """PERC-0087: columns stayed at Qt's default width and cut text off."""
    dialog, _path, _saves = _open_dialog(tmp_path, xdg_env)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)

    rules_page = dialog._pages[SECTION_RULES]
    assert isinstance(rules_page, RulesPage)
    _assert_columns_fit_text(rules_page.view)

    dialog.select_section(SECTION_LAYOUTS)
    layouts_page = dialog._pages[SECTION_LAYOUTS]
    assert isinstance(layouts_page, LayoutsPage)
    _assert_columns_fit_text(layouts_page.entries_view)
