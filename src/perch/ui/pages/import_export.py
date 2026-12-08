"""The Import / Export page of Settings (docs/08-ui.md §Sections, Import / Export).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import tomlkit
import tomlkit.exceptions
from PySide6.QtCore import (
    Signal,
)
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from perch.config.loader import ConfigError, validate_text
from perch.config.schema import SchemaError

from ..plain_text import as_plain
from .shared import DialogState


class ImportExportPage(QWidget):
    """File-picker based config transfer with a dry-run diff panel.

    * **Export** — offers `QFileDialog.getSaveFileName` and copies the
      ``config.toml`` on disk, not the dialog's unsaved edits.
    * **Import** — lets the user pick a TOML file, checks the text it read
      with :func:`perch.config.loader.validate_text` to reject
      malformed input before a single byte touches disk, shows a
      unified diff of the current vs candidate file, and only on
      confirmation overwrites ``config.toml`` atomically.

    ``imported`` fires once an import has been written, so the dialog can
    tell the app to apply it at once, as it does for any save.

    The page never sets ``is_dirty()`` — it performs its side effects
    directly rather than deferring to the Apply / OK gate. A shown
    diff is *advisory*; nothing lands until the user clicks "Confirm
    import".
    """

    imported = Signal()

    def __init__(
        self,
        state: DialogState,
        config_path: Path,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._config_path = config_path

        hint = QLabel(
            self.tr(
                "Export writes the current config.toml to a file of your "
                "choice. Import loads a file, validates it, and shows a "
                "diff before replacing your current config."
            )
        )
        hint.setWordWrap(True)

        self.export_button = QPushButton(self.tr("Export…"))
        self.import_button = QPushButton(self.tr("Import…"))
        self.export_button.clicked.connect(self._on_export)
        self.import_button.clicked.connect(self._on_import)

        button_row = QHBoxLayout()
        button_row.addWidget(self.export_button)
        button_row.addWidget(self.import_button)
        button_row.addStretch(1)

        self.diff_label = QLabel(
            self.tr(
                "Pick a file with Import… to see what would change."
            )
        )
        self.diff_label.setWordWrap(True)

        self.diff_view = QTextEdit(self)
        self.diff_view.setReadOnly(True)
        self.diff_view.setPlaceholderText(
            self.tr("Dry-run diff appears here after you pick a file.")
        )
        self.diff_view.setAccessibleName(self.tr("Import differences"))
        self.diff_view.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )

        self.confirm_import_button = QPushButton(self.tr("Confirm import"))
        self.cancel_import_button = QPushButton(self.tr("Cancel"))
        self.confirm_import_button.setEnabled(False)
        self.cancel_import_button.setEnabled(False)
        self.confirm_import_button.clicked.connect(self._on_confirm_import)
        self.cancel_import_button.clicked.connect(self._on_cancel_import)

        confirm_row = QHBoxLayout()
        confirm_row.addWidget(self.confirm_import_button)
        confirm_row.addWidget(self.cancel_import_button)
        confirm_row.addStretch(1)

        root = QVBoxLayout(self)
        root.addWidget(hint)
        root.addLayout(button_row)
        root.addWidget(self.diff_label)
        root.addWidget(self.diff_view, 1)
        root.addLayout(confirm_row)

        self._pending_import_path: Path | None = None
        self._pending_import_text: str | None = None

    # ── Export ──────────────────────────────────────────────────────────
    def _on_export(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        target, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Export config"),
            str(self._config_path.with_suffix(".exported.toml")),
            self.tr("TOML files (*.toml);;All files (*)"),
        )
        if not target:
            return
        try:
            text = self._config_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            QMessageBox.critical(
                self, self.tr("Export failed"), as_plain(str(exc))
            )
            return
        try:
            Path(target).write_text(text, encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(
                self, self.tr("Export failed"), as_plain(str(exc))
            )
            return
        QMessageBox.information(
            self,
            self.tr("Export complete"),
            as_plain(self.tr("Wrote {target}.").format(target=target)),
        )

    # ── Import ──────────────────────────────────────────────────────────
    def _on_import(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        source, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Import config"),
            str(self._config_path.parent),
            self.tr("TOML files (*.toml);;All files (*)"),
        )
        if not source:
            return
        source_path = Path(source)
        try:
            candidate_text = source_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            # A binary file is reachable through the "All files (*)" filter.
            QMessageBox.critical(
                self, self.tr("Import failed"), as_plain(str(exc))
            )
            return

        # Validate the bytes just read, not the path — re-reading the file
        # would let one that changed in between be written unvalidated.
        try:
            validate_text(candidate_text, str(source_path))
        except (SchemaError, ConfigError) as exc:
            QMessageBox.critical(
                self,
                self.tr("Invalid TOML"),
                as_plain(self.tr("Schema error: {err}").format(err=str(exc))),
            )
            return
        except _TOML_ERRORS as exc:
            QMessageBox.critical(
                self,
                self.tr("Invalid TOML"),
                as_plain(self.tr("Parse error: {err}").format(err=str(exc))),
            )
            return

        # Render unified diff vs the current file.
        import difflib

        try:
            current_text = self._config_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            current_text = ""
        diff_lines = list(
            difflib.unified_diff(
                current_text.splitlines(keepends=True),
                candidate_text.splitlines(keepends=True),
                fromfile=str(self._config_path),
                tofile=str(source_path),
            )
        )
        if not diff_lines:
            self.diff_view.setPlainText(
                self.tr("(no differences — current file and import are identical)")
            )
            self.confirm_import_button.setEnabled(False)
            self.cancel_import_button.setEnabled(False)
            self._pending_import_path = None
            self._pending_import_text = None
            return

        self.diff_view.setPlainText("".join(diff_lines))
        self.diff_label.setText(
            self.tr(
                "Pending import: {source}. Click Confirm import to replace "
                "the current config, or Cancel to discard."
            ).format(source=source_path)
        )
        self.confirm_import_button.setEnabled(True)
        self.cancel_import_button.setEnabled(True)
        self._pending_import_path = source_path
        self._pending_import_text = candidate_text

    def _on_confirm_import(self) -> None:
        if self._pending_import_path is None or self._pending_import_text is None:
            return
        # The config-aware write: it validates again and will not rotate a
        # broken current file over the good backup.
        from perch.config.writer import write_config_text

        try:
            write_config_text(self._config_path, self._pending_import_text)
        # ValueError covers SchemaError and TOMLDecodeError.
        except (OSError, ValueError, ConfigError) as exc:
            QMessageBox.critical(
                self, self.tr("Import failed"), as_plain(str(exc))
            )
            return
        self.imported.emit()
        QMessageBox.information(
            self,
            self.tr("Import complete"),
            as_plain(self.tr(
                "Imported from {source}. This dialog will close; reopen it "
                "to edit the new config."
            ).format(source=self._pending_import_path)),
        )
        self._reset_pending()
        # Close rather than leaving the dialog holding the PRE-import
        # document it parsed at open time. Left open, the next Apply from any
        # other pane serialises that stale document over the file just
        # imported, silently undoing the import.
        window = self.window()
        if window is not None and window is not self:
            window.close()

    def _on_cancel_import(self) -> None:
        self._reset_pending()

    def _reset_pending(self) -> None:
        self._pending_import_path = None
        self._pending_import_text = None
        self.confirm_import_button.setEnabled(False)
        self.cancel_import_button.setEnabled(False)
        self.diff_view.clear()
        self.diff_label.setText(
            self.tr("Pick a file with Import… to see what would change.")
        )

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        # Import and Export both commit immediately via explicit buttons.
        return False

    def commit(self) -> None:
        return None

    def mark_committed(self) -> None:
        return None


#: What reading a TOML file can raise, for import validation.
_TOML_ERRORS: tuple[type[BaseException], ...] = (
    tomllib.TOMLDecodeError,
    tomlkit.exceptions.TOMLKitError,
)
