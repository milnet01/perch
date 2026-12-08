"""The Exclusions page of Settings (docs/08-ui.md §Sections, Exclusions).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import (
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from perch.config.edit import (
    delete_exclusion,
    reorder_exclusions,
)

from ..summaries import summarise_match
from .shared import DeleteKeyListWidget, DialogState, delete_originals, move_buttons


class ExclusionsPage(QWidget):
    """Exclusions list — drag-reorder + delete for M3.b."""

    def __init__(
        self, state: DialogState, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._original = tuple(state.config.exclusions)
        # Working copy is a plain list of indices into the original —
        # reorder by shuffling indices; delete removes one.
        self._order: list[int] = list(range(len(self._original)))

        self.list = DeleteKeyListWidget(
            self._on_delete_clicked, self, on_move=self._on_move
        )
        self.list.setAccessibleName(self.tr("Exclusion patterns"))
        self.list.setAccessibleDescription(
            self.tr(
                "Windows matching any pattern are ignored by Perch. Use "
                "Delete or Backspace to remove the selected pattern, and "
                "Ctrl+Up or Ctrl+Down to move it."
            )
        )
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._repopulate()
        self.list.model().rowsMoved.connect(self._on_rows_moved)

        self.delete_button = QPushButton(self.tr("Delete pattern"))
        self.delete_button.clicked.connect(self._on_delete_clicked)
        self.up_button, self.down_button = move_buttons(self, self._on_move)
        self.list.currentRowChanged.connect(lambda _row: self._update_buttons())
        self._update_buttons()

        buttons = QHBoxLayout()
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.up_button)
        buttons.addWidget(self.down_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        hint = QLabel(
            self.tr(
                "Windows matching any of these patterns are ignored by Perch."
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(self.list, 1)
        layout.addLayout(buttons)

    def _repopulate(self) -> None:
        self.list.clear()
        for original_index in self._order:
            item = QListWidgetItem(summarise_match(self._original[original_index]))
            # Store the original index so rowsMoved can read back the new
            # order from the list's current rows.
            item.setData(Qt.ItemDataRole.UserRole, original_index)
            self.list.addItem(item)

    def _on_rows_moved(self, *_: Any) -> None:
        self._order = [
            self.list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list.count())
        ]
        self._update_buttons()

    def _update_buttons(self) -> None:
        row = self.list.currentRow()
        self.delete_button.setEnabled(row >= 0)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < self.list.count() - 1)

    def _on_delete_clicked(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        del self._order[row]
        self._repopulate()

    def _on_move(self, delta: int) -> None:
        row = self.list.currentRow()
        if row < 0 or not 0 <= row + delta < len(self._order):
            return
        moved = self._order.pop(row)
        self._order.insert(row + delta, moved)
        self._repopulate()
        self.list.setCurrentRow(row + delta)

    def is_dirty(self) -> bool:
        return self._order != list(range(len(self._original)))

    def commit(self) -> None:
        if not self.is_dirty():
            return
        count = len(self._original)
        remap = delete_originals(
            self._state.document, delete_exclusion, count,
            set(range(count)) - set(self._order),
        )
        new_order = [remap[i] for i in self._order]
        if new_order and new_order != list(range(len(new_order))):
            reorder_exclusions(self._state.document, new_order)

    def mark_committed(self) -> None:
        """Freeze the surviving exclusions as the next baseline.

        Same defect and same fix as :meth:`RulesPage.mark_committed` — left
        dirty, a second Apply re-deletes the original index, which after the
        first delete addresses a different pattern.
        """
        self._original = tuple(self._original[i] for i in self._order)
        self._order = list(range(len(self._original)))
