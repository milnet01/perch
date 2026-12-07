"""as_plain: outside text shown as written on surfaces that guess rich text."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from PySide6.QtGui import Qt, QTextDocument

from perch.ui.plain_text import as_plain

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


@pytest.mark.parametrize(
    "text", ["plain", "A & B", "<b>bold</b> title", "line one\n<i>two</i>"]
)
def test_text_renders_as_written(qtbot: QtBot, text: str) -> None:
    shown = as_plain(text)
    if not Qt.mightBeRichText(shown):
        assert shown == text
        return
    document = QTextDocument()
    document.setHtml(shown)
    rendered = document.toPlainText().replace("\N{LINE SEPARATOR}", "\n")
    assert rendered == text
