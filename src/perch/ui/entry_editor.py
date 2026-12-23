"""Modal editor for a single layout / profile-override entry.

A layout entry is a ``(match, apply)`` pair; the apply block can carry
``geometry``, ``snap``, ``monitor``, ``desktop``, and ``maximized``.
The editor composes :class:`MatchEditor` with the shared
:class:`ApplyEditor` (placement plus monitor / desktop / maximized), the
same section the rule editor uses, and returns a fully-parsed
:class:`LayoutEntry` on accept. Both refuse what the TOML parser refuses
at load time (``docs/07-rules-engine.md`` §Validation).
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from perch.core.layouts import LayoutEntry

from .plain_text import as_plain
from .widgets import ApplyEditor, FieldError, MatchEditor


class EntryEditorDialog(QDialog):
    """Modal dialog to add or edit a :class:`LayoutEntry`."""

    def __init__(
        self,
        entry: LayoutEntry | None = None,
        *,
        user_snaps: tuple[str, ...] = (),
        connected_outputs: frozenset[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            self.tr("Edit entry") if entry is not None else self.tr("Add entry")
        )
        self.resize(520, 620)

        match_group = QGroupBox(self.tr("Match"))
        match_layout = QVBoxLayout(match_group)
        self.match_editor = MatchEditor(parent=self)
        match_layout.addWidget(self.match_editor)

        self.apply_editor = ApplyEditor(
            user_snaps=user_snaps, connected_outputs=connected_outputs, parent=self
        )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        root = QVBoxLayout(self)
        root.addWidget(match_group, 1)
        root.addWidget(self.apply_editor, 1)
        root.addWidget(buttons)

        if entry is not None:
            self.match_editor.set_pattern(entry.match)
            self.apply_editor.set_action(entry.apply)

    # ── Accept ──────────────────────────────────────────────────────────
    def _on_accept(self) -> None:
        # Validate only; callers read value() once the dialog has closed.
        try:
            self.value()
        except ValueError as exc:
            QMessageBox.warning(self, self.tr("Invalid entry"), as_plain(str(exc)))
            # Focus the field the message is about; with no one field, stay.
            if isinstance(exc, FieldError) and exc.field is not None:
                exc.field.setFocus()
            return
        self.accept()

    def value(self) -> LayoutEntry:
        """Return a validated :class:`LayoutEntry` from the current fields.

        Raises :class:`ValueError` (a :class:`FieldError` naming the field
        where there is one) when:

        * The match pattern is empty (would match everything) and
          ``catch_all`` isn't set — the parser would reject it on load.
        * ``catch_all`` is set alongside another match field — raised by
          :meth:`MatchEditor.value`, and rejected on load for the same
          reason: the other fields would never be consulted.
        * ``pid`` / ``title`` field errors are still outstanding.
        * The apply part is refused by :meth:`ApplyEditor.value`
          (``maximized=true`` with a placement, no effect, or a monitor or
          desktop the loader refuses).
        """
        return LayoutEntry(
            match=self.match_editor.scoped_value(), apply=self.apply_editor.value()
        )
