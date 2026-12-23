"""Helpers the Settings pages share: working state, table fitting, keyboard
lists, editor dialogs and the delete-and-compact step of a commit.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from PySide6.QtCore import (
    QAbstractItemModel,
    Qt,
    QTimer,
)
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QHeaderView,
    QListWidget,
    QPushButton,
    QTableView,
    QWidget,
)

from perch.config import Config
from perch.core.rules import Rule


def fit_columns_to_text(view: QTableView, *, live: bool = False) -> None:
    """Size every column to its text; the last one takes the spare width.

    Qt's default leaves each column 100 px wide, which cut identities,
    rule names and geometries off at any ordinary font size (PERC-0087).

    ``live`` is for a table the backend updates many times a second (the
    Windows page): measuring every row on each update cost about 5.6 ms
    with 60 windows. Its columns fit when rows come or go, and at most once
    a second while cells change.
    """
    header = _FittingHeader(view, live=live)
    view.setHorizontalHeader(header)  # takes the view's model, if it has one
    header.setSectionResizeMode(
        QHeaderView.ResizeMode.Interactive
        if live
        else QHeaderView.ResizeMode.ResizeToContents
    )
    header.setStretchLastSection(True)


class _FittingHeader(QHeaderView):
    """A horizontal header that re-fits its columns when the model changes.

    Normally the columns stay in ResizeToContents mode and every change
    re-fits them. A ``live`` header's columns are Interactive: rows coming
    or going re-fit them at once, cell changes after a one-second settle.

    Qt sizes ResizeToContents columns when the header lays out, not when the
    model changes: a rule added or edited later kept the old, narrower
    widths. The view calls :meth:`setModel` on its header whenever it gets a
    model, so the signals follow every model the view is given, before or
    after this header is installed. Connections to a header method end when
    the header is deleted.
    """

    def __init__(self, view: QTableView, *, live: bool = False) -> None:
        super().__init__(Qt.Orientation.Horizontal, view)
        self._watched: QAbstractItemModel | None = None
        self._live = live
        # A live table's cell changes wait here, so a burst fits once.
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(1000)
        self._settle.timeout.connect(self.refit)

    def setModel(self, model: QAbstractItemModel | None) -> None:
        old = self._watched
        if old is not None:
            for signal in _row_signals(old):
                signal.disconnect(self.refit)
            old.dataChanged.disconnect(self._on_data_changed)
        super().setModel(model)
        self._watched = model
        if model is not None:
            for signal in _row_signals(model):
                signal.connect(self.refit)
            model.dataChanged.connect(self._on_data_changed)

    def _on_data_changed(self, *_: object) -> None:
        if not self._live:
            self.refit()
        elif not self._settle.isActive():
            self._settle.start()

    def refit(self, *_: object) -> None:
        if self._live:
            # Interactive columns: fit them to their text once, now.
            self.resizeSections(QHeaderView.ResizeMode.ResizeToContents)
        else:
            self.resizeSections()


def _row_signals(model: QAbstractItemModel) -> tuple[Any, ...]:
    return (model.rowsInserted, model.rowsRemoved, model.modelReset)


@dataclass
class DialogState:
    """Mutable state the dialog edits; committed to disk on Apply/OK."""

    config: Config
    document: Any  # tomlkit TOMLDocument
    # Tuple of the rules as they exist at open time (re-based after each
    # save). The Rules page diffs against it to find what changed.
    original_rules: tuple[Rule, ...] = ()
    # Names of the monitors connected now, for the editors' warning; None
    # until read, or when they cannot be. The Profiles page keeps it current.
    connected_outputs: frozenset[str] | None = None

    def __post_init__(self) -> None:
        self.original_rules = tuple(self.config.rules)


_DELETE_KEYS = frozenset({int(Qt.Key.Key_Delete), int(Qt.Key.Key_Backspace)})


class DeleteKeyTableView(QTableView):
    """``QTableView`` that invokes a callback on Delete / Backspace.

    The plain ``QTableView.keyPressEvent`` swallows Delete (it tries to
    clear the current cell via the item-delegate edit pipeline), so a
    module-scoped ``QShortcut`` with ``WidgetWithChildrenShortcut``
    context doesn't fire reliably. Overriding ``keyPressEvent`` reaches
    the event before the built-in handler and keeps the keyboard idiom
    consistent with :class:`DeleteKeyListWidget`.

    Ctrl+Up / Ctrl+Down call ``on_move`` with -1 / +1, so a list that
    reorders by drag can be reordered from the keyboard too. Return / Enter
    call ``on_enter`` when given: the view's ``activated`` signal fires on a
    single click on some styles, so it cannot stand for "open the editor".
    """

    def __init__(
        self,
        on_delete: Callable[[], None],
        parent: QWidget | None = None,
        on_move: Callable[[int], None] | None = None,
        on_enter: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_delete = on_delete
        self._on_move = on_move
        self._on_enter = on_enter

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if _handle_list_key(event, self._on_delete, self._on_move):
            return
        if (
            self._on_enter is not None
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() in (
                Qt.KeyboardModifier.NoModifier,
                Qt.KeyboardModifier.KeypadModifier,
            )
        ):
            self._on_enter()
            event.accept()
            return
        super().keyPressEvent(event)


class DeleteKeyListWidget(QListWidget):
    """``QListWidget`` counterpart for :class:`DeleteKeyTableView`."""

    def __init__(
        self,
        on_delete: Callable[[], None],
        parent: QWidget | None = None,
        on_move: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_delete = on_delete
        self._on_move = on_move

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if _handle_list_key(event, self._on_delete, self._on_move):
            return
        super().keyPressEvent(event)


def _handle_list_key(
    event: QKeyEvent,
    on_delete: Callable[[], None],
    on_move: Callable[[int], None] | None,
) -> bool:
    """Run the Delete or Ctrl+Up/Down action for ``event``; True if handled."""
    key = int(event.key())
    if key in _DELETE_KEYS:
        on_delete()
    elif (
        on_move is not None
        and event.modifiers() == Qt.KeyboardModifier.ControlModifier
        and key in (int(Qt.Key.Key_Up), int(Qt.Key.Key_Down))
    ):
        on_move(-1 if key == int(Qt.Key.Key_Up) else 1)
    else:
        return False
    event.accept()
    return True


def move_buttons(
    parent: QWidget, on_move: Callable[[int], None]
) -> tuple[QPushButton, QPushButton]:
    """Move up / Move down buttons calling ``on_move(-1)`` / ``on_move(+1)``."""
    up = QPushButton(parent.tr("Move up"), parent)
    down = QPushButton(parent.tr("Move down"), parent)
    up.setToolTip(parent.tr("Ctrl+Up"))
    down.setToolTip(parent.tr("Ctrl+Down"))
    up.clicked.connect(lambda: on_move(-1))
    down.clicked.connect(lambda: on_move(1))
    return up, down


class _Editor[T](Protocol):
    """A modal editor dialog: run it, then read what it produced."""

    def exec(self) -> int: ...
    def value(self) -> T: ...
    def deleteLater(self) -> None: ...


def edited_value[T](dialog: _Editor[T]) -> T | None:
    """Run ``dialog`` and return its value, or None if the user cancelled.

    The dialog is freed either way; parented to its page, it would
    otherwise live until Settings closes.
    """
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.value()
        return None
    finally:
        dialog.deleteLater()


def delete_originals(
    document: Any,
    delete: Callable[[Any, int], None],
    count: int,
    deleted: set[int],
) -> dict[int, int]:
    """Delete the ``deleted`` entries of an array of ``count``, highest first.

    Returns where each surviving original index sits once the array has
    compacted. Rules, Exclusions and Profiles share it. A failed delete
    raises and stops the save: reporting success with the entry still on
    disk would be false, and the map would then point at the wrong entries.
    """
    for index in sorted(deleted, reverse=True):
        delete(document, index)
    survivors = (i for i in range(count) if i not in deleted)
    return {original: new for new, original in enumerate(survivors)}


_SPARE_PREFIX = "perch-rename-"


def spare_names(taken: set[str]) -> list[str]:
    """Names not in ``taken``, for a two-pass rename.

    Long enough for every rename one save can make; the dialog never shows
    them, and the save replaces each before it reaches disk.
    """
    spares: list[str] = []
    n = 0
    while len(spares) < len(taken) + 1:
        candidate = f"{_SPARE_PREFIX}{n}"
        if candidate not in taken:
            spares.append(candidate)
        n += 1
    return spares
