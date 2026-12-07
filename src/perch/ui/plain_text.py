"""Show outside text exactly as written where Qt guesses rich text."""

from __future__ import annotations

import html

# QtGui's Qt namespace: PySide6 puts mightBeRichText there, not in QtCore.
from PySide6.QtGui import Qt


def as_plain(text: str) -> str:
    """``text`` for a Qt surface that guesses rich text from its content.

    Static QMessageBox functions and tooltips render text that looks like
    markup as markup, so a window title, file name or error message could
    show as formatting. Text that would be taken as rich comes back
    escaped inside a paragraph; any other text comes back unchanged.
    """
    if not Qt.mightBeRichText(text):
        return text
    escaped = html.escape(text).replace("\n", "<br>")
    return f"<p>{escaped}</p>"
