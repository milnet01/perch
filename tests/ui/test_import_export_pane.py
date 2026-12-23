"""Tests for ImportExportPage — validation + dry-run diff + confirm."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit

from perch.config.loader import load_or_create
from perch.config.writer import load_document
from perch.ui.dialog import SECTION_IMPORT_EXPORT, ConfigDialog
from perch.ui.pages.import_export import ImportExportPage

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


ORIGINAL = """
schema_version = 1

[general]
theme = "auto"
"""

REPLACEMENT = """
schema_version = 1

[general]
theme = "dark"
"""

BAD = """
# missing required schema_version — should fail validation.
[general]
theme = "something_unknown"
"""

_INSTRUCTION = "Pick a file with Import… to see what would change."


@pytest.fixture
def dialog(
    tmp_path: Path, xdg_env: Path
) -> tuple[ConfigDialog, Path]:
    (xdg_env / "config" / "perch").mkdir(parents=True, exist_ok=True)
    path = xdg_env / "config" / "perch" / "config.toml"
    path.write_text(ORIGINAL, encoding="utf-8")
    config = load_or_create(path)

    def fake_save(p: Path, document: Any) -> None:
        p.write_text(tomlkit.dumps(document), encoding="utf-8")

    dlg = ConfigDialog(
        config,
        path,
        save_callback=fake_save,
        load_document_callback=load_document,
    )
    return dlg, path


def _page(dialog: ConfigDialog) -> ImportExportPage:
    dialog.select_section(SECTION_IMPORT_EXPORT)
    page = dialog._pages[SECTION_IMPORT_EXPORT]
    assert isinstance(page, ImportExportPage)
    return page


def test_page_renders_initial_instruction(
    qtbot: QtBot, dialog: tuple[ConfigDialog, Path]
) -> None:
    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)
    assert page.diff_label.text() == _INSTRUCTION
    assert page.diff_view.toPlainText() == ""
    assert page.diff_view.placeholderText()
    assert page.confirm_import_button.isEnabled() is False
    assert page.cancel_import_button.isEnabled() is False


def test_import_rejects_invalid_toml(
    qtbot: QtBot,
    tmp_path: Path,
    dialog: tuple[ConfigDialog, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)

    bad_source = tmp_path / "bad.toml"
    bad_source.write_text(BAD, encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: (str(bad_source), "")
    )
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda _p, title, *a, **k: shown.append(title)
    )

    page._on_import()

    # Refused with the error shown, and nothing staged.
    assert shown == ["Invalid TOML"]
    assert page._pending_import_path is None
    assert page.confirm_import_button.isEnabled() is False


def test_import_shows_diff_for_valid_change(
    qtbot: QtBot,
    tmp_path: Path,
    dialog: tuple[ConfigDialog, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)

    replacement = tmp_path / "new.toml"
    replacement.write_text(REPLACEMENT, encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: (str(replacement), "")
    )

    page._on_import()

    diff = page.diff_view.toPlainText()
    assert diff.startswith("---")
    assert f"+++ {replacement}" in diff
    assert page._pending_import_path == replacement
    assert page._pending_import_text == REPLACEMENT
    assert page.confirm_import_button.isEnabled() is True
    assert page.cancel_import_button.isEnabled() is True


def test_confirm_import_replaces_config_atomically(
    qtbot: QtBot,
    tmp_path: Path,
    dialog: tuple[ConfigDialog, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dlg, path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)

    # _on_confirm_import shows a QMessageBox.information on success;
    # stub it so the test doesn't block on a modal dialog.
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *args, **kwargs: QMessageBox.StandardButton.Ok,
    )

    # Seed as if an import has been staged.
    page._pending_import_path = tmp_path / "new.toml"
    page._pending_import_text = REPLACEMENT
    old_file = path.stat().st_ino

    page._on_confirm_import()
    assert path.read_text(encoding="utf-8") == REPLACEMENT
    # Replaced by a new file, never rewritten in place: the old file is
    # the backup, whole.
    backup = path.with_name(path.name + ".bak")
    assert backup.stat().st_ino == old_file
    assert backup.read_text(encoding="utf-8") == ORIGINAL


def test_an_import_that_cannot_be_written_leaves_the_config_alone(
    qtbot: QtBot,
    tmp_path: Path,
    dialog: tuple[ConfigDialog, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    dlg, path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda _p, title, *a, **k: shown.append(title)
    )

    def disk_full(fd: int, _data: bytes) -> None:
        os.write(fd, b"half")
        raise OSError("no space left on device")

    monkeypatch.setattr("perch.config.writer._write_all", disk_full)
    page._pending_import_path = tmp_path / "new.toml"
    page._pending_import_text = REPLACEMENT

    page._on_confirm_import()

    assert shown == ["Import failed"]
    assert path.read_text(encoding="utf-8") == ORIGINAL
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_cancel_import_resets_pending_state(
    qtbot: QtBot,
    tmp_path: Path,
    dialog: tuple[ConfigDialog, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QFileDialog

    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)
    replacement = tmp_path / "new.toml"
    replacement.write_text(REPLACEMENT, encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: (str(replacement), "")
    )
    page.import_button.click()
    assert page.cancel_import_button.isEnabled()

    page.cancel_import_button.click()

    assert page._pending_import_path is None
    assert page._pending_import_text is None
    assert not page.confirm_import_button.isEnabled()
    assert not page.cancel_import_button.isEnabled()
    assert page.diff_view.toPlainText() == ""
    assert page.diff_label.text() == _INSTRUCTION


def test_export_writes_current_config_file(
    qtbot: QtBot,
    tmp_path: Path,
    dialog: tuple[ConfigDialog, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dlg, path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)

    # A marker only the on-disk file carries. docs/02-state-format.md
    # § Export / import says export copies config.toml verbatim, so an
    # export that re-serialised the in-memory document would drop this
    # comment and fail the assertion below.
    marked = path.read_text(encoding="utf-8") + "\n# exported-verbatim marker\n"
    path.write_text(marked, encoding="utf-8")

    target = tmp_path / "exported.toml"

    # _on_export takes its destination from QFileDialog.getSaveFileName and
    # reports success with a modal QMessageBox — stub both so the real
    # export flow runs headless.
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(target), ""),
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *args, **kwargs: QMessageBox.StandardButton.Ok,
    )

    page._on_export()

    assert target.read_text(encoding="utf-8") == marked


def test_page_is_never_dirty(
    qtbot: QtBot, dialog: tuple[ConfigDialog, Path]
) -> None:
    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)
    assert page.is_dirty() is False
    page.commit()  # no-op
    assert page.is_dirty() is False


def test_import_of_a_non_utf8_file_is_refused_not_raised(
    qtbot: QtBot,
    dialog: tuple[ConfigDialog, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0058: only OSError was caught, so a binary file picked through
    the page's own "All files (*)" filter escaped the slot."""
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)
    binary = tmp_path / "binary.toml"
    binary.write_bytes(b"\xff\xfe\x00junk")
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: (str(binary), "")
    )
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda _p, title, *a, **k: shown.append(title)
    )
    page._on_import()
    assert shown == ["Import failed"]
    assert page.confirm_import_button.isEnabled() is False


def test_diff_view_is_named_and_monospaced(
    qtbot: QtBot, dialog: tuple[ConfigDialog, Path]
) -> None:
    """PERC-0058: the diff view had no accessible name and asked for a
    family literally called "monospace"."""
    from PySide6.QtGui import QFontDatabase

    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)
    assert page.diff_view.accessibleName()
    fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    assert page.diff_view.font().family() == fixed.family()


def test_confirmed_import_tells_the_app_to_apply_it(
    qtbot: QtBot,
    tmp_path: Path,
    dialog: tuple[ConfigDialog, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0120: no saved signal, so the import waited for a restart."""
    from PySide6.QtWidgets import QMessageBox

    dlg, _path = dialog
    qtbot.addWidget(dlg)
    page = _page(dlg)
    monkeypatch.setattr(
        QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok
    )
    page._pending_import_path = tmp_path / "new.toml"
    page._pending_import_text = REPLACEMENT
    with qtbot.waitSignal(dlg.saved, timeout=1000):
        page._on_confirm_import()
