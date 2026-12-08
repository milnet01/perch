"""Qt model for the Rules table in the config dialog.

Implements the design pinned in ``docs/08-ui.md`` §Rules — a
``QAbstractTableModel`` backed by its own list of the rules (a shallow
copy: a :class:`~perch.core.rules.Rule` is frozen, so it is shared, never
changed in place), with ``moveRows`` wired to
``QAbstractItemView.InternalMove`` so rows drag-reorder into a valid
permutation. The caller's original list is untouched on Cancel.

The model is read-only at the cell level. Rows are reordered, deleted,
added and replaced through its methods; a rule's fields are edited in the
rule editor (:mod:`perch.ui.rule_editor`), not in the table. Each row
remembers which entry of the file it came from (:meth:`RulesModel.origins`),
so the page can write back only what changed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractTableModel,
    QCoreApplication,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    Qt,
)

from perch.core.rules import Rule

from .summaries import summarise_apply, summarise_match

_Index = QModelIndex | QPersistentModelIndex

COL_NAME: Final[int] = 0
COL_MATCH: Final[int] = 1
COL_APPLY: Final[int] = 2
COL_CONTEXT: Final[int] = 3
COLUMN_COUNT: Final[int] = 4

def _summarise_context(rule: Rule) -> str:
    ctx = rule.context
    parts: list[str] = []
    if ctx.profile is not None:
        parts.append(f"profile={ctx.profile}")
    if ctx.layout is not None:
        parts.append(f"layout={ctx.layout}")
    if ctx.desktop is not None:
        parts.append(f"desktop={ctx.desktop}")
    return " ".join(parts) or QCoreApplication.translate(
        "perch.ui.rules_model", "any"
    )


class RulesModel(QAbstractTableModel):
    """Table model over a working copy of the rules list.

    The caller constructs the model with the current rules; the working
    copy is owned here and returned by :meth:`rules` at OK time. Alongside
    each row it keeps the row's origin: its index in the list the model
    was built (or last re-based) with, or None for a rule added since.
    """

    def __init__(
        self,
        rules: Sequence[Rule],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        # Rules are immutable ``frozen=True`` dataclasses so a shallow
        # copy of the list is enough — we never mutate a Rule in place.
        self._rules: list[Rule] = list(rules)
        self._origins: list[int | None] = list(range(len(self._rules)))

    # ── Qt model API ────────────────────────────────────────────────────
    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rules)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else COLUMN_COUNT

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < COLUMN_COUNT
        ):
            return (
                self.tr("Name"),
                self.tr("Match"),
                self.tr("Apply"),
                self.tr("Context"),
            )[section]
        if (
            orientation == Qt.Orientation.Vertical
            and role == Qt.ItemDataRole.DisplayRole
        ):
            return str(section + 1)
        return None

    def data(
        self,
        index: _Index,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rules):
            return None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        rule = self._rules[index.row()]
        col = index.column()
        if col == COL_NAME:
            return rule.name if rule.name is not None else ""
        if col == COL_MATCH:
            return summarise_match(rule.match)
        if col == COL_APPLY:
            return summarise_apply(rule.apply)
        if col == COL_CONTEXT:
            return _summarise_context(rule)
        return None

    def flags(self, index: _Index) -> Qt.ItemFlag:
        base = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if not index.isValid():
            # Drop-between-rows targets "invalid" parent indices; allow drop.
            return base | Qt.ItemFlag.ItemIsDropEnabled
        return base | Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    def supportedDragActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    def moveRows(
        self,
        source_parent: _Index,
        source_row: int,
        count: int,
        destination_parent: _Index,
        destination_row: int,
    ) -> bool:
        if count <= 0:
            return False
        if source_parent.isValid() or destination_parent.isValid():
            return False
        n = len(self._rules)
        if not 0 <= source_row < n:
            return False
        if source_row + count > n:
            return False
        if destination_row < 0 or destination_row > n:
            return False
        # Dropping onto a position within the moved range is a no-op.
        if source_row <= destination_row <= source_row + count:
            return False
        if not self.beginMoveRows(
            source_parent,
            source_row,
            source_row + count - 1,
            destination_parent,
            destination_row,
        ):
            return False
        moved = [
            (self._rules.pop(source_row), self._origins.pop(source_row))
            for _ in range(count)
        ]
        insert_at = (
            destination_row if destination_row < source_row else destination_row - count
        )
        for offset, (rule, origin) in enumerate(moved):
            self._rules.insert(insert_at + offset, rule)
            self._origins.insert(insert_at + offset, origin)
        self.endMoveRows()
        return True

    # ── Public helpers ──────────────────────────────────────────────────
    def rules(self) -> tuple[Rule, ...]:
        """Return the current working copy as an immutable tuple."""
        return tuple(self._rules)

    def origins(self) -> list[int | None]:
        """Each row's origin, in current order: its index in the list the
        model was built or last re-based with, or None for an added rule.

        A deleted rule's index does not appear, so a reorder gives a
        permutation and a delete gives a shorter list.
        """
        return list(self._origins)

    def rebase(self) -> None:
        """Make the current rows the new originals (after a save)."""
        self._origins = list(range(len(self._rules)))

    def remove_rule(self, row: int) -> None:
        """Remove the rule at ``row`` from the working copy."""
        if not 0 <= row < len(self._rules):
            raise IndexError(f"rule row {row} out of range")
        self.beginRemoveRows(QModelIndex(), row, row)
        del self._rules[row]
        del self._origins[row]
        self.endRemoveRows()

    def add_rule(self, rule: Rule) -> int:
        """Append ``rule`` as a new row; return its row."""
        row = len(self._rules)
        self.beginInsertRows(QModelIndex(), row, row)
        self._rules.append(rule)
        self._origins.append(None)
        self.endInsertRows()
        return row

    def replace_rule(self, row: int, rule: Rule) -> None:
        """Put ``rule`` in place of the rule at ``row``; the origin stays."""
        if not 0 <= row < len(self._rules):
            raise IndexError(f"rule row {row} out of range")
        self._rules[row] = rule
        self.dataChanged.emit(
            self.index(row, 0), self.index(row, COLUMN_COUNT - 1)
        )


__all__ = [
    "COLUMN_COUNT",
    "COL_APPLY",
    "COL_CONTEXT",
    "COL_MATCH",
    "COL_NAME",
    "RulesModel",
]
