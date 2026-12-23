"""The Rules page of Settings (docs/08-ui.md §Sections, Rules).
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable
from typing import Protocol

from PySide6.QtCore import (
    QModelIndex,
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from perch.config.edit import (
    add_rule,
    delete_rule,
    reorder_rules,
    update_rule,
)
from perch.core.engine import ApplyActionDecision, RestoreLastSeen
from perch.core.reducer import TRACE_LENGTH, TraceEntry
from perch.core.rules import Rule

from ..rule_editor import RuleEditorDialog
from ..rules_model import RulesModel
from ..summaries import summarise_apply
from .shared import (
    DeleteKeyTableView,
    DialogState,
    delete_originals,
    edited_value,
    fit_columns_to_text,
    move_buttons,
)


class RulesTrace(Protocol):
    """What the Rules page needs from the running reducer.

    :class:`~perch.core.reducer.Reducer` provides it; the page is given
    one only when Perch is running (not in tests or UI-only mode).
    """

    dry_run: bool

    @property
    def trace(self) -> Iterable[TraceEntry]: ...

    @property
    def trace_listeners(self) -> list[Callable[[TraceEntry], None]]: ...


class RulesPage(QWidget):
    """Rules table: add, edit, delete and reorder; dry run and the Rules trace.

    Per ``docs/08-ui.md`` §Sections, Rules. Add and Edit (or a double-click)
    open :class:`RuleEditorDialog`. The dry-run toggle and the trace panel
    talk to the running reducer through :class:`RulesTrace`; without one
    they are disabled with a note.
    """

    def __init__(
        self,
        state: DialogState,
        parent: QWidget | None = None,
        *,
        rules_trace: RulesTrace | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._trace_source = rules_trace

        self.model = RulesModel(state.config.rules, self)

        self.view = DeleteKeyTableView(
            self._on_delete_clicked,
            self,
            on_move=self._on_move,
            on_enter=self._on_edit_clicked,
        )
        self.view.setAccessibleName(self.tr("Rules table"))
        self.view.setAccessibleDescription(
            self.tr(
                "Rules in evaluation order. Press Enter or double-click a "
                "rule, or use Edit, to change it. Use Delete or Backspace to "
                "remove the "
                "selected rule, and Ctrl+Up or Ctrl+Down to move it."
            )
        )
        self.view.setModel(self.model)
        self.view.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        # InternalMove must not overwrite target rows — per docs/08-ui.md
        # §Rules and the research notes from the drag-reorder spike.
        self.view.setDragDropOverwriteMode(False)
        self.view.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.verticalHeader().setSectionsMovable(False)
        fit_columns_to_text(self.view)
        self.view.doubleClicked.connect(lambda index: self._edit_row(index.row()))

        self.add_button = QPushButton(self.tr("Add rule…"))
        self.add_button.clicked.connect(self._on_add_clicked)
        self.edit_button = QPushButton(self.tr("Edit…"))
        self.edit_button.clicked.connect(self._on_edit_clicked)
        self.delete_button = QPushButton(self.tr("Delete rule"))
        self.delete_button.clicked.connect(self._on_delete_clicked)
        self.up_button, self.down_button = move_buttons(self, self._on_move)
        self.view.selectionModel().selectionChanged.connect(
            lambda *_: self._update_buttons()
        )
        # A drag moves the selected row without changing the selection.
        self.model.rowsMoved.connect(lambda *_: self._update_buttons())
        self._update_buttons()

        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.up_button)
        buttons.addWidget(self.down_button)
        buttons.addStretch(1)

        # ── Dry run and the Rules trace ────────────────────────────────
        self.dry_run_check = QCheckBox(
            self.tr("Dry run: show what rules would do, without moving windows")
        )
        self.trace_toggle = QToolButton(self)
        self.trace_toggle.setText(self.tr("Rules trace"))
        self.trace_toggle.setCheckable(True)
        self.trace_toggle.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.trace_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.trace_toggle.toggled.connect(self._show_trace)

        self.trace_table = QTableWidget(0, 4, self)
        self.trace_table.setHorizontalHeaderLabels(
            [self.tr("Time"), self.tr("Window"), self.tr("Chosen by"), self.tr("Decision")]
        )
        self.trace_table.setAccessibleName(self.tr("Rules trace table"))
        self.trace_table.setAccessibleDescription(
            self.tr(
                "The last {count} times Perch checked a window against the "
                "rules, newest first."
            ).format(count=TRACE_LENGTH)
        )
        self.trace_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.trace_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.trace_table.verticalHeader().setVisible(False)
        fit_columns_to_text(self.trace_table)
        self._show_trace(False)  # hidden; the toggle's text and name say so

        self.trace_note = QLabel(
            self.tr("Dry run and the Rules trace work only while Perch is running.")
        )
        self.trace_note.setWordWrap(True)

        if rules_trace is None:
            self.dry_run_check.setEnabled(False)
            self.trace_toggle.setEnabled(False)
        else:
            self.trace_note.setVisible(False)
            self.dry_run_check.setChecked(rules_trace.dry_run)
            for entry in rules_trace.trace:
                self._add_trace_row(entry)
            rules_trace.trace_listeners.append(self._add_trace_row)
        self.dry_run_check.toggled.connect(self._on_dry_run_toggled)

        layout = QVBoxLayout(self)
        hint = QLabel(
            self.tr(
                "Rules are evaluated top-to-bottom; first match wins. Drag "
                "a row, or use Move up and Move down, to change the order."
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(self.view, 2)
        layout.addLayout(buttons)
        layout.addWidget(self.dry_run_check)
        layout.addWidget(self.trace_toggle)
        layout.addWidget(self.trace_table, 1)
        layout.addWidget(self.trace_note)

    def _selected_row(self) -> int | None:
        rows = [i.row() for i in self.view.selectionModel().selectedRows()]
        return rows[0] if rows else None

    def _update_buttons(self) -> None:
        row = self._selected_row()
        self.edit_button.setEnabled(row is not None)
        self.delete_button.setEnabled(row is not None)
        self.up_button.setEnabled(row is not None and row > 0)
        self.down_button.setEnabled(
            row is not None and row < self.model.rowCount() - 1
        )

    # ── Add / edit ──────────────────────────────────────────────────────
    def _run_editor(self, rule: Rule | None) -> Rule | None:
        """Open the rule editor on ``rule`` (None: a new rule).

        Returns the accepted rule, or None when the user cancelled.
        """
        config = self._state.config
        dialog = RuleEditorDialog(
            rule,
            profiles=[p.name for p in config.profiles],
            layouts=list(config.layouts),
            user_snaps=tuple(config.snaps),
            connected_outputs=self._state.connected_outputs,
            parent=self,
        )
        return edited_value(dialog)

    def _on_add_clicked(self) -> None:
        rule = self._run_editor(None)
        if rule is None:
            return
        row = self.model.add_rule(rule)
        self.view.selectRow(row)
        self._update_buttons()

    def _on_edit_clicked(self) -> None:
        row = self._selected_row()
        if row is not None:
            self._edit_row(row)

    def _edit_row(self, row: int) -> None:
        if not 0 <= row < self.model.rowCount():
            return
        rule = self._run_editor(self.model.rules()[row])
        if rule is not None:
            self.model.replace_rule(row, rule)

    def _on_delete_clicked(self) -> None:
        rows = [i.row() for i in self.view.selectionModel().selectedRows()]
        if not rows:
            return
        # One row at a time under SingleSelection, but deleting from high
        # to low protects against index shift if this ever relaxes.
        for row in sorted(rows, reverse=True):
            self.model.remove_rule(row)
        self._update_buttons()

    def _on_move(self, delta: int) -> None:
        row = self._selected_row()
        if row is None or not 0 <= row + delta < self.model.rowCount():
            return
        # moveRows takes the destination before the move, so moving down
        # one row means "before the row after next".
        dest = row + delta if delta < 0 else row + delta + 1
        self.model.moveRows(QModelIndex(), row, 1, QModelIndex(), dest)
        self.view.selectRow(row + delta)
        self._update_buttons()

    # ── Dry run and the Rules trace ─────────────────────────────────────
    def _on_dry_run_toggled(self, checked: bool) -> None:
        if self._trace_source is None:
            return
        self._trace_source.dry_run = checked
        if checked:
            # Show the trace, where dry run's effect is visible.
            self.trace_toggle.setChecked(True)

    def _show_trace(self, shown: bool) -> None:
        self.trace_table.setVisible(shown)
        self.trace_toggle.setArrowType(
            Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow
        )
        # The text says what a press does, so a screen reader announces
        # the state with the name.
        text = self.tr("Hide rules trace") if shown else self.tr("Show rules trace")
        self.trace_toggle.setText(text)
        self.trace_toggle.setAccessibleName(text)

    def _add_trace_row(self, entry: TraceEntry) -> None:
        """Put ``entry`` at the top of the trace, keeping the last TRACE_LENGTH."""
        table = self.trace_table
        table.insertRow(0)
        for column, text in enumerate(self._trace_texts(entry)):
            table.setItem(0, column, QTableWidgetItem(text))
        while table.rowCount() > TRACE_LENGTH:
            table.removeRow(table.rowCount() - 1)

    def _trace_texts(self, entry: TraceEntry) -> tuple[str, str, str, str]:
        """Time, window, chosen-by and decision text for one trace row."""
        when = entry.when.astimezone().strftime("%H:%M:%S")
        window = (
            self.tr('{identity} — "{title}"').format(
                identity=entry.identity, title=entry.title
            )
            if entry.title
            else entry.identity
        )
        decision = entry.decision
        if isinstance(decision, ApplyActionDecision):
            chosen = self._source_text(decision.source)
            action = summarise_apply(decision.action)
            # Pause wins: a paused Perch applies nothing, dry run or not.
            if entry.paused:
                outcome = self.tr("Not applied: Perch is paused")
            elif entry.dry_run:
                outcome = self.tr("Would apply {action} (dry run)").format(
                    action=action
                )
            else:
                outcome = self.tr("Apply {action}").format(action=action)
        elif isinstance(decision, RestoreLastSeen):
            chosen = self.tr("Last position")
            outcome = (
                self.tr("Not restored: Perch is paused")
                if entry.paused
                else self.tr("Restore last position")
            )
        else:
            chosen = self._source_text(decision.source)
            outcome = self.tr("Leave alone")
        return when, window, chosen, outcome

    def _source_text(self, source: str) -> str:
        """A decision source (engine.py) in words."""
        kind, _, name = source.partition(":")
        if kind == "rule":
            if name.startswith("[") and name.endswith("]") and name[1:-1].isdigit():
                # The running config's position, which can differ from the
                # table's rows while edits are unsaved.
                return self.tr("Unnamed rule {number} in the saved file").format(
                    number=int(name[1:-1]) + 1
                )
            return self.tr("Rule: {name}").format(name=name)
        if kind == "layout":
            return self.tr("Layout: {name}").format(name=name)
        return {
            "builtin-exclusion": self.tr("Never managed (system window)"),
            "user-exclusion": self.tr("Excluded"),
            "no-match": self.tr("Nothing matched"),
        }.get(source, source)

    def release_trace(self) -> None:
        """Turn dry run off and stop listening (the dialog is closing).

        Dry run is never left on behind a closed dialog: Perch would go on
        not placing windows with nothing on screen saying why.
        """
        source = self._trace_source
        if source is None:
            return
        source.dry_run = False
        with contextlib.suppress(ValueError):
            source.trace_listeners.remove(self._add_trace_row)
        self._trace_source = None
        self.dry_run_check.blockSignals(True)
        self.dry_run_check.setChecked(False)
        self.dry_run_check.blockSignals(False)
        self.dry_run_check.setEnabled(False)

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        return tuple(self.model.rules()) != self._state.original_rules

    def commit(self) -> None:
        """Replay edits, deletes, adds and the final order onto the document.

        Each row knows the file entry it came from (:meth:`RulesModel.origins`),
        so a rule the user did not touch is never rewritten and keeps its
        comments:

        1. An edited rule is rewritten in place, at its original index.
        2. Deleted rules are dropped, highest index first.
        3. Added rules are appended, in row order.
        4. The array is put in the table's order.
        """
        current = self.model.rules()
        originals = self._state.original_rules
        if current == originals:
            return
        document = self._state.document
        origins = self.model.origins()

        for rule, origin in zip(current, origins, strict=True):
            if origin is not None and rule != originals[origin]:
                update_rule(document, origin, rule)

        kept = {origin for origin in origins if origin is not None}
        compacted = delete_originals(
            document, delete_rule, len(originals),
            set(range(len(originals))) - kept,
        )
        order: list[int] = []
        appended = len(kept)
        for rule, origin in zip(current, origins, strict=True):
            if origin is None:
                add_rule(document, rule)
                order.append(appended)
                appended += 1
            else:
                order.append(compacted[origin])
        if order != list(range(len(order))):
            reorder_rules(document, order)

    def mark_committed(self) -> None:
        """Freeze the committed rules as the next baseline.

        Without this the page stays dirty after a successful Apply, and the
        next commit replays the same edits against the new file: an added
        rule is added twice, and a delete addresses a rule the user never
        touched. The rows' origins re-base with it.
        """
        self._state.original_rules = tuple(self.model.rules())
        self.model.rebase()
