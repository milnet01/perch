"""The one dialog about Perch's GNOME Shell extension: what is wrong, and a
button that fixes it when Perch can.

Perch installs or switches the extension on only from a click here. Opened by
the setup wizard, at startup and from the tray (docs/08-ui.md §GNOME extension
dialog). :mod:`perch.ui` never imports a backend, so :mod:`perch.app` passes
the status and the two actions in as a :class:`GnomeExtension`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import shiboken6
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..tasks import spawn

log = logging.getLogger(__name__)


@dataclass
class GnomeExtension:
    """The extension as the UI sees it; the dialog's actions move ``status``."""

    #: A name from :class:`perch.backend.mutter.install.ExtensionStatus`.
    status: str
    #: Copies the extension's files; raises ``OSError``.
    install: Callable[[], None]
    #: Asks GNOME to switch the extension on; False when it did not.
    enable: Callable[[], Awaitable[bool]]
    folder: Path
    #: Perch is already running without the extension, so switching it on
    #: works only after a restart of Perch.
    restart_to_use: bool = False

    @property
    def ready(self) -> bool:
        return self.status == "READY"


def status_text(status: str) -> str:
    """What ``status`` means for the user, and what to do about it."""
    texts = {
        "READY": QCoreApplication.translate(
            "perch.ui.gnome_extension",
            "Perch's GNOME Shell extension is on. Quit Perch and start it "
            "again to use it.",
        ),
        "NOT_INSTALLED": QCoreApplication.translate(
            "perch.ui.gnome_extension",
            "On GNOME, Perch needs its own small GNOME Shell extension to move "
            "windows. Perch can install it for your user account. Then log out "
            "and back in once.",
        ),
        "DISABLED": QCoreApplication.translate(
            "perch.ui.gnome_extension",
            "Perch's GNOME Shell extension is installed but switched off. "
            "Until it is on, Perch cannot move windows.",
        ),
        "NEEDS_LOGIN": QCoreApplication.translate(
            "perch.ui.gnome_extension",
            "Perch's GNOME Shell extension is installed. Log out and back in "
            "so that GNOME loads it. Until then, Perch cannot move windows.",
        ),
        "EXTENSIONS_OFF": QCoreApplication.translate(
            "perch.ui.gnome_extension",
            "GNOME Shell extensions are switched off for your account, so "
            "Perch cannot move windows. Switch them on in the Extensions app, "
            "then start Perch again.",
        ),
        "UNSUPPORTED_GNOME": QCoreApplication.translate(
            "perch.ui.gnome_extension",
            "This version of Perch does not support your version of GNOME "
            "yet, so it cannot move windows. A newer Perch may.",
        ),
        "FAILED": QCoreApplication.translate(
            "perch.ui.gnome_extension",
            "GNOME could not load Perch's extension, so Perch cannot move "
            "windows. Log out and back in to try again. If that does not "
            "help, please report it.",
        ),
    }
    return texts[status]


class GnomeExtensionDialog(QDialog):
    """Says how the extension stands and offers the one step Perch can take."""

    def __init__(
        self,
        extension: GnomeExtension,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._extension = extension
        self._tasks: set[asyncio.Task[None]] = set()
        self.setWindowTitle(
            QCoreApplication.translate("perch.ui.gnome_extension", "Perch — GNOME extension")
        )
        self.message = QLabel(status_text(extension.status))
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        # Readable with the keyboard and by a screen reader.
        self.message.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self._buttons = QDialogButtonBox()
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        #: Install or Turn on; None when there is nothing Perch can do.
        self.action: QPushButton | None = None
        if extension.status == "NOT_INSTALLED":
            self._offer(
                QCoreApplication.translate("perch.ui.gnome_extension", "Install"),
                self._install,
            )
        elif extension.status == "DISABLED":
            self._offer(
                QCoreApplication.translate("perch.ui.gnome_extension", "Turn on"),
                self._turn_on,
            )
        else:
            self._buttons.setStandardButtons(QDialogButtonBox.StandardButton.Ok)
        layout = QVBoxLayout(self)
        layout.addWidget(self.message)
        layout.addWidget(self._buttons)
        self.setMinimumWidth(420)

    def _offer(self, label: str, run: Callable[[], None]) -> None:
        # ActionRole: the click does the work, and the dialog stays to say
        # how it went.
        self.action = self._buttons.addButton(label, QDialogButtonBox.ButtonRole.ActionRole)
        self.action.setDefault(True)
        self.action.clicked.connect(run)
        self._buttons.addButton(
            QCoreApplication.translate("perch.ui.gnome_extension", "Not now"),
            QDialogButtonBox.ButtonRole.RejectRole,
        )

    def _show_result(self, text: str) -> None:
        self.message.setText(text)
        self.action = None
        self._buttons.clear()
        ok = self._buttons.addButton(QDialogButtonBox.StandardButton.Ok)
        ok.setFocus()

    def _install(self) -> None:
        try:
            self._extension.install()
        except OSError as exc:
            log.warning("could not install the GNOME extension: %s", exc)
            self._show_result(
                QCoreApplication.translate(
                    "perch.ui.gnome_extension",
                    "Perch could not install its extension into {folder}.\n\n{error}",
                ).format(folder=self._extension.folder, error=exc)
            )
            return
        self._extension.status = "NEEDS_LOGIN"
        self._show_result(status_text("NEEDS_LOGIN"))

    def _turn_on(self) -> None:
        if self.action is not None:
            self.action.setEnabled(False)
        spawn(self._ask_gnome(), self._tasks, log=log, what="switching the extension on")

    async def _ask_gnome(self) -> None:
        enabled = await self._extension.enable()
        if enabled:
            self._extension.status = "READY"
        if not shiboken6.isValid(self):
            return  # closed with its parent while GNOME answered
        if not enabled:
            self._show_result(
                QCoreApplication.translate(
                    "perch.ui.gnome_extension",
                    "GNOME did not switch the extension on. You can switch "
                    "Perch on in the Extensions app.",
                )
            )
        elif self._extension.restart_to_use:
            self._show_result(status_text("READY"))
        else:
            self.accept()


__all__ = ["GnomeExtension", "GnomeExtensionDialog", "status_text"]
