"""Field validation shared by the config dialog's editors.

:func:`mark_field` shows a field's error: a red outline, with the message as
its tooltip and accessible description, so the error is not signalled by
colour alone and a screen reader announces it. :class:`FieldError` is the
:class:`ValueError` an editor's ``value()`` raises, naming the field the
message is about, so the dialog can move focus there.
"""

from __future__ import annotations

from PySide6.QtWidgets import QLineEdit, QWidget

#: Outline drawn round an invalid field. Red on purpose: it is the one
#: colour here that means "error", and it is never the only signal.
_INVALID_STYLE = "QLineEdit { border: 2px solid #da4453; }"


def mark_field(edit: QLineEdit, error: str | None) -> None:
    """Outline ``edit`` in red and carry ``error`` as text; clear on None."""
    edit.setStyleSheet(_INVALID_STYLE if error else "")
    edit.setToolTip(error or "")
    edit.setAccessibleDescription(error or "")


class FieldError(ValueError):
    """A refused value, and the field it is about (None: no one field)."""

    def __init__(self, message: str, field: QWidget | None = None) -> None:
        super().__init__(message)
        self.field = field
