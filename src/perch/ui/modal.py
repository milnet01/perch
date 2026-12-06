"""Show a modal dialog without blocking the asyncio loop.

``QDialog.exec()`` runs a nested event loop. Called inside a task, as
``perch.app.main()`` is, it holds that task open while other tasks try to
run inside the nested loop, and qasync refuses them ("Cannot enter into
task"). It also hides the stop signal: SIGTERM only sets an event, which
nothing reads until ``exec()`` returns. :func:`show_modal` shows the dialog
and awaits its result instead, and closes it when ``stop`` is set first.
"""

from __future__ import annotations

import asyncio
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog


async def show_modal(dialog: QDialog, stop: asyncio.Event) -> int | None:
    """Show ``dialog`` application-modal; return its result code.

    Returns ``None`` when ``stop`` was set before the user answered; the
    dialog is then rejected and closed.
    """
    loop = asyncio.get_running_loop()
    answered: asyncio.Future[int] = loop.create_future()

    def on_finished(result: int) -> None:
        if not answered.done():
            answered.set_result(result)

    dialog.finished.connect(on_finished)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.show()
    stopped: asyncio.Future[Any] = asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait({answered, stopped}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stopped.cancel()
    if answered.done():
        return answered.result()
    answered.cancel()
    dialog.reject()
    return None
