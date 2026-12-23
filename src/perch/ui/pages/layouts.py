"""The Layouts page of Settings and its entries table (docs/08-ui.md §Sections, Layouts).
"""

from __future__ import annotations

import contextlib
from dataclasses import replace
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QCoreApplication,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    Signal,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from perch.config.edit import (
    ConfigEditError,
    add_layout,
    add_layout_entry,
    delete_layout,
    delete_layout_entry,
    rename_layout,
    set_layout_description,
)
from perch.core.layouts import Layout, LayoutEntry

from ..entry_editor import EntryEditorDialog
from ..plain_text import as_plain
from ..summaries import summarise_apply, summarise_match
from .shared import DialogState, edited_value, fit_columns_to_text, spare_names


class LayoutsPage(QWidget):
    """Per-layout entry editor.

    Structure:

    * Left: ``QListWidget`` of layout names + Add / Rename / Delete buttons.
    * Right: description ``QLineEdit`` + ``QTableView`` of entries with
      Add / Edit / Delete / Up / Down row actions.

    The page keeps a working copy of the layouts dict and defers
    mutation of the tomlkit document until :meth:`commit`, which
    applies the add / delete / rename + per-entry mutators in the
    correct order. Cancel discards the working copy.

    ``layouts_changed`` carries the current layout names and, for a rename,
    the ``(old, new)`` pair (else ``None``), so the Profiles page can offer
    and follow them before anything is saved.
    """

    layouts_changed = Signal(object, object)

    def __init__(
        self, state: DialogState, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._state = state
        # A shallow copy is enough: the page replaces a Layout, never edits
        # one in place, so Cancel cannot leak back to the dialog's state.
        self._layouts: dict[str, Layout] = {
            name: layout for name, layout in state.config.layouts.items()
        }
        self._original_names = tuple(self._layouts.keys())
        # What each layout held when last saved, by its name then. Commit
        # rewrites only a layout that differs, so the rest keep their
        # comments.
        self._baseline: dict[str, Layout] = dict(self._layouts)
        # Track renames so the commit path can map between old↔new names.
        self._renames: dict[str, str] = {}  # original name → current name
        for name in self._original_names:
            self._renames[name] = name

        self._user_snap_names: tuple[str, ...] = tuple(
            state.config.snaps.keys()
        )
        self._current_layout: str | None = None
        self._dirty = False

        # ── Left side: layout list ─────────────────────────────────────
        self.layouts_list = QListWidget(self)
        self.layouts_list.setAccessibleName(self.tr("Layouts"))
        self.layouts_list.setAccessibleDescription(
            self.tr("User-defined named layouts.")
        )
        for name in self._layouts:
            self.layouts_list.addItem(name)
        self.layouts_list.currentTextChanged.connect(self._on_layout_selected)

        self.add_layout_button = QPushButton(self.tr("Add layout"))
        self.rename_layout_button = QPushButton(self.tr("Rename"))
        self.delete_layout_button = QPushButton(self.tr("Delete"))
        self.add_layout_button.clicked.connect(self._on_add_layout)
        self.rename_layout_button.clicked.connect(self._on_rename_layout)
        self.delete_layout_button.clicked.connect(self._on_delete_layout)

        layout_buttons = QHBoxLayout()
        layout_buttons.addWidget(self.add_layout_button)
        layout_buttons.addWidget(self.rename_layout_button)
        layout_buttons.addWidget(self.delete_layout_button)
        layout_buttons.addStretch(1)

        left = QVBoxLayout()
        left.addWidget(QLabel(self.tr("Layouts")))
        left.addWidget(self.layouts_list, 1)
        left.addLayout(layout_buttons)

        # ── Right side: details of selected layout ─────────────────────
        self.description_edit = QLineEdit(self)
        self.description_edit.setPlaceholderText(
            self.tr("Short description of this layout (optional)")
        )
        self.description_edit.textEdited.connect(self._on_description_edited)

        self.entries_view = QTableView(self)
        self.entries_view.setAccessibleName(self.tr("Layout entries"))
        self.entries_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.entries_view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        fit_columns_to_text(self.entries_view)
        self.entries_view.verticalHeader().setVisible(False)
        self.entries_view.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.entries_view.doubleClicked.connect(lambda _i: self._on_edit_entry())
        # One model for the page's life: a new one per selected layout left
        # the old model's selection model behind on every click.
        self._entries_model = LayoutEntriesModel([])
        self.entries_view.setModel(self._entries_model)
        self.entries_view.selectionModel().selectionChanged.connect(
            lambda *_: self._update_button_state()
        )

        self.add_entry_button = QPushButton(self.tr("Add entry"))
        self.edit_entry_button = QPushButton(self.tr("Edit"))
        self.delete_entry_button = QPushButton(self.tr("Delete"))
        self.up_entry_button = QPushButton(self.tr("Move up"))
        self.down_entry_button = QPushButton(self.tr("Move down"))
        self.add_entry_button.clicked.connect(self._on_add_entry)
        self.edit_entry_button.clicked.connect(self._on_edit_entry)
        self.delete_entry_button.clicked.connect(self._on_delete_entry)
        self.up_entry_button.clicked.connect(lambda: self._on_move_entry(-1))
        self.down_entry_button.clicked.connect(lambda: self._on_move_entry(+1))

        entry_buttons = QHBoxLayout()
        entry_buttons.addWidget(self.add_entry_button)
        entry_buttons.addWidget(self.edit_entry_button)
        entry_buttons.addWidget(self.delete_entry_button)
        entry_buttons.addWidget(self.up_entry_button)
        entry_buttons.addWidget(self.down_entry_button)
        entry_buttons.addStretch(1)

        right = QVBoxLayout()
        description_label = QLabel(self.tr("&Description:"))
        description_label.setBuddy(self.description_edit)
        right.addWidget(description_label)
        right.addWidget(self.description_edit)
        right.addWidget(QLabel(self.tr("Entries:")))
        right.addWidget(self.entries_view, 1)
        right.addLayout(entry_buttons)

        root = QHBoxLayout(self)
        root.addLayout(left, 1)
        root.addLayout(right, 2)

        # Initial selection
        if self._layouts:
            first_name = next(iter(self._layouts))
            self.layouts_list.setCurrentRow(0)
            self._on_layout_selected(first_name)
        else:
            self._on_layout_selected("")
        self._update_button_state()

    # ── Selection / disabling ────────────────────────────────────────────
    def _update_button_state(self) -> None:
        has_layout = self._current_layout is not None
        self.rename_layout_button.setEnabled(has_layout)
        self.delete_layout_button.setEnabled(has_layout)
        self.description_edit.setEnabled(has_layout)
        self.entries_view.setEnabled(has_layout)
        self.add_entry_button.setEnabled(has_layout)
        selected = bool(
            self.entries_view.selectionModel()
            and self.entries_view.selectionModel().selectedRows()
        )
        self.edit_entry_button.setEnabled(has_layout and selected)
        self.delete_entry_button.setEnabled(has_layout and selected)
        self.up_entry_button.setEnabled(has_layout and selected)
        self.down_entry_button.setEnabled(has_layout and selected)

    def _on_layout_selected(self, name: str) -> None:
        if not name or name not in self._layouts:
            self._current_layout = None
            self._entries_model.set_entries([])
            self.description_edit.clear()
            self._update_button_state()
            return
        self._current_layout = name
        layout = self._layouts[name]
        self.description_edit.blockSignals(True)
        self.description_edit.setText(layout.description)
        self.description_edit.blockSignals(False)
        self._entries_model.set_entries(list(layout.windows))
        self._update_button_state()

    # ── Layout CRUD ─────────────────────────────────────────────────────
    def _on_add_layout(self) -> None:
        self._add_layout(self.tr("Add layout"), ())

    def add_captured_layout(self, entries: tuple[LayoutEntry, ...]) -> None:
        """Ask for a name and add ``entries`` as a new layout, unsaved, so
        the user can trim them before OK (the tray's "Save current as new
        layout…", docs/09-layouts-profiles.md §"Save current as layout")."""
        self._add_layout(self.tr("Save current as new layout"), entries)

    def _add_layout(self, title: str, entries: tuple[LayoutEntry, ...]) -> None:
        name, ok = QInputDialog.getText(self, title, self.tr("Layout name:"))
        if not ok:
            return
        name = name.strip()
        if not name:
            QMessageBox.warning(
                self,
                self.tr("Invalid name"),
                self.tr("Layout name must not be empty."),
            )
            return
        if name in self._layouts:
            QMessageBox.warning(
                self,
                self.tr("Duplicate name"),
                self.tr("A layout with that name already exists."),
            )
            return
        self._layouts[name] = Layout(name=name, description="", windows=entries)
        self.layouts_list.addItem(name)
        self.layouts_list.setCurrentRow(self.layouts_list.count() - 1)
        self._dirty = True
        self.layouts_changed.emit(tuple(self._layouts), None)

    def _on_rename_layout(self) -> None:
        if self._current_layout is None:
            return
        old = self._current_layout
        new, ok = QInputDialog.getText(
            self,
            self.tr("Rename layout"),
            self.tr("New name:"),
            text=old,
        )
        if not ok:
            return
        new = new.strip()
        if not new or new == old:
            return
        if new in self._layouts:
            QMessageBox.warning(
                self,
                self.tr("Duplicate name"),
                self.tr("A layout with that name already exists."),
            )
            return
        # Rebuild ordered dict so iteration order is preserved.
        rebuilt: dict[str, Layout] = {}
        for existing_name, layout in self._layouts.items():
            if existing_name == old:
                rebuilt[new] = replace(layout, name=new)
            else:
                rebuilt[existing_name] = layout
        self._layouts = rebuilt
        # Track the rename lineage back to the original name.
        for original, current in list(self._renames.items()):
            if current == old:
                self._renames[original] = new
                break
        # No lineage entry means the layout was added this session; it must
        # not get one, or commit() would treat it as a survivor.
        # Refresh the list widget.
        row = self.layouts_list.currentRow()
        self.layouts_list.blockSignals(True)
        self.layouts_list.clear()
        for existing_name in self._layouts:
            self.layouts_list.addItem(existing_name)
        self.layouts_list.blockSignals(False)
        self.layouts_list.setCurrentRow(row)
        self._current_layout = new
        self._dirty = True
        self.layouts_changed.emit(tuple(self._layouts), (old, new))

    def _on_delete_layout(self) -> None:
        if self._current_layout is None:
            return
        name = self._current_layout
        reply = QMessageBox.question(
            self,
            self.tr("Delete layout"),
            as_plain(self.tr("Delete layout {name}?").format(name=name)),
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        del self._layouts[name]
        # Drop the rename mapping if the deleted layout was renamed.
        for original, current in list(self._renames.items()):
            if current == name:
                del self._renames[original]
        row = self.layouts_list.currentRow()
        self.layouts_list.takeItem(row)
        self._dirty = True
        if self._layouts:
            self.layouts_list.setCurrentRow(
                min(row, self.layouts_list.count() - 1)
            )
        else:
            self._on_layout_selected("")
        self.layouts_changed.emit(tuple(self._layouts), None)

    def _on_description_edited(self, text: str) -> None:
        if self._current_layout is None:
            return
        layout = self._layouts[self._current_layout]
        self._layouts[self._current_layout] = replace(layout, description=text)
        self._dirty = True

    # ── Entry CRUD ──────────────────────────────────────────────────────
    def _current_entries(self) -> list[LayoutEntry] | None:
        if self._current_layout is None:
            return None
        return list(self._layouts[self._current_layout].windows)

    def _write_entries(self, entries: list[LayoutEntry]) -> None:
        assert self._current_layout is not None
        layout = self._layouts[self._current_layout]
        self._layouts[self._current_layout] = replace(
            layout, windows=tuple(entries)
        )
        self._entries_model.set_entries(entries)
        self._dirty = True
        self._update_button_state()

    def _selected_entry_row(self) -> int | None:
        sel = self.entries_view.selectionModel()
        # sel is never None once the view has a model, but the typestub
        # still annotates it as Optional — fall through explicitly.
        rows = [i.row() for i in sel.selectedRows()]
        return rows[0] if rows else None

    def _on_add_entry(self) -> None:
        entries = self._current_entries()
        if entries is None:
            return
        entry = edited_value(
            EntryEditorDialog(
                None,
                user_snaps=self._user_snap_names,
                connected_outputs=self._state.connected_outputs,
                parent=self,
            )
        )
        if entry is not None:
            entries.append(entry)
            self._write_entries(entries)

    def _on_edit_entry(self) -> None:
        entries = self._current_entries()
        row = self._selected_entry_row()
        if entries is None or row is None:
            return
        entry = edited_value(
            EntryEditorDialog(
                entries[row],
                user_snaps=self._user_snap_names,
                connected_outputs=self._state.connected_outputs,
                parent=self,
            )
        )
        if entry is not None:
            entries[row] = entry
            self._write_entries(entries)

    def _on_delete_entry(self) -> None:
        entries = self._current_entries()
        row = self._selected_entry_row()
        if entries is None or row is None:
            return
        del entries[row]
        self._write_entries(entries)

    def _on_move_entry(self, delta: int) -> None:
        entries = self._current_entries()
        row = self._selected_entry_row()
        if entries is None or row is None:
            return
        new_row = row + delta
        if not 0 <= new_row < len(entries):
            return
        entries[row], entries[new_row] = entries[new_row], entries[row]
        self._write_entries(entries)
        self.entries_view.selectRow(new_row)

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        return self._dirty

    def commit(self) -> None:
        """Replay the working-copy diffs onto the tomlkit document.

        Strategy:
        1. Deletions — any original name not in ``self._layouts`` or
           whose rename-lineage points at a deleted layout — are
           applied first.
        2. Renames — original→current mapping for surviving names.
        3. Additions — names not present in the originals.
        4. For every new layout, and every one whose description or
           entries changed since the last save: write what changed.

        Changed entries are rewritten wholesale rather than diffed per
        entry, which drops the comments inside that layout's
        ``[[layouts.*.windows]]``. A layout the save did not change is
        not rewritten and keeps them; ``[layouts.*]`` table comments
        always survive.
        """
        if not self._dirty:
            return
        doc = self._state.document

        # Original name → current name, for the originals that still exist.
        survivors_by_original: dict[str, str] = {}
        for original, current in self._renames.items():
            if current in self._layouts:
                survivors_by_original[original] = current

        # 1. Deletions.
        for original in self._original_names:
            current_name = self._renames.get(original)
            if current_name is None or current_name not in self._layouts:
                # Treat already-absent (e.g. original was later re-added
                # with the same name) as a no-op.
                with contextlib.suppress(ConfigEditError):
                    delete_layout(doc, original)

        # 2. Renames, before the adds so a rename to the name of a later add
        # does not collide. Two passes through spare names, so a swap (A to
        # B and B to A) never meets the other name still in place.
        renamed = {
            original: current
            for original, current in survivors_by_original.items()
            if original != current
        }
        spares = spare_names(set(doc.get("layouts") or ()) | set(self._layouts))
        for original, spare in zip(renamed, spares, strict=False):
            rename_layout(doc, original, spare)
        for current, spare in zip(renamed.values(), spares, strict=False):
            rename_layout(doc, spare, current)

        # 3. Additions.
        already_written = set(survivors_by_original.values())
        for name, layout in self._layouts.items():
            if name in already_written:
                continue
            add_layout(doc, name, description=layout.description)

        # 4. Description + entries rewrite per new or changed layout.
        original_of = {
            current: original
            for original, current in survivors_by_original.items()
        }
        for name, layout in self._layouts.items():
            before = self._baseline.get(original_of.get(name, ""))
            if before is None or before.description != layout.description:
                set_layout_description(doc, name, layout.description)
            if before is not None and before.windows == layout.windows:
                continue
            # Rewrite the entries array wholesale. The AoT has no
            # public "replace-all" so we delete and re-add, which drops
            # the comments inside this layout's entries.
            existing_count = _existing_entry_count(doc, name)
            for _ in range(existing_count):
                delete_layout_entry(doc, name, 0)
            for entry in layout.windows:
                add_layout_entry(doc, name, entry)

    def mark_committed(self) -> None:
        # Refresh the originals snapshot so subsequent Apply passes
        # don't re-diff against the pre-commit state.
        self._dirty = False
        self._original_names = tuple(self._layouts.keys())
        self._baseline = dict(self._layouts)
        self._renames = {name: name for name in self._layouts}


def _existing_entry_count(document: Any, layout_name: str) -> int:
    """Return the current entry count of a layout, or 0 if missing."""
    layouts = document.get("layouts")
    if layouts is None:
        return 0
    entry = layouts.get(layout_name)
    if entry is None:
        return 0
    windows = entry.get("windows")
    if windows is None:
        return 0
    return len(windows)


class LayoutEntriesModel(QAbstractTableModel):
    """Table model for a single layout's entries (Match + Apply columns)."""

    COL_MATCH = 0
    COL_APPLY = 1
    COLUMN_COUNT = 2

    def __init__(self, entries: list[LayoutEntry]) -> None:
        super().__init__()
        self._entries: list[LayoutEntry] = list(entries)

    def set_entries(self, entries: list[LayoutEntry]) -> None:
        self.beginResetModel()
        self._entries = list(entries)
        self.endResetModel()

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        if parent.isValid():
            return 0
        return len(self._entries)

    def columnCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        if parent.isValid():
            return 0
        return self.COLUMN_COUNT

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if (
            role != Qt.ItemDataRole.DisplayRole
            or orientation != Qt.Orientation.Horizontal
        ):
            return None
        return (
            QCoreApplication.translate("perch.ui.dialog", "Match"),
            QCoreApplication.translate("perch.ui.dialog", "Apply"),
        )[section]

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        entry = self._entries[index.row()]
        if index.column() == self.COL_MATCH:
            return summarise_match(entry.match)
        if index.column() == self.COL_APPLY:
            return summarise_apply(entry.apply)
        return None
