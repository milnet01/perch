"""The dialog about Perch's GNOME extension: its text and button for each
status, and that only a click installs or switches on (PERC-0092 §4.7)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from perch.backend.mutter.install import ExtensionStatus
from perch.ui.gnome_extension import GnomeExtension, GnomeExtensionDialog, status_text


class _Extension(GnomeExtension):
    """Counts what the dialog asks for, and answers as told."""

    def __init__(
        self,
        status: str,
        *,
        enables: bool = True,
        error: OSError | None = None,
        restart_to_use: bool = False,
    ) -> None:
        self.installs = 0
        self.enable_calls = 0

        def install() -> None:
            self.installs += 1
            if error is not None:
                raise error

        async def enable() -> bool:
            self.enable_calls += 1
            return enables

        super().__init__(status, install, enable, Path("/home/me/ext"), restart_to_use)


def _dialog(qtbot: QtBot, extension: GnomeExtension) -> GnomeExtensionDialog:
    dialog = GnomeExtensionDialog(extension)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


@pytest.mark.parametrize("status", [s.name for s in ExtensionStatus])
def test_each_status_has_its_text_and_button(qtbot: QtBot, status: str) -> None:
    extension = _Extension(status)
    dialog = _dialog(qtbot, extension)
    assert dialog.message.text() == status_text(status)
    label = dialog.action.text() if dialog.action is not None else None
    assert label == {"NOT_INSTALLED": "Install", "DISABLED": "Turn on"}.get(status)
    # Opening and closing it changes nothing.
    dialog.reject()
    assert (extension.installs, extension.enable_calls) == (0, 0)


def test_the_texts_differ() -> None:
    assert len({status_text(s.name) for s in ExtensionStatus}) == len(ExtensionStatus)


def test_install_then_asks_for_a_login(qtbot: QtBot) -> None:
    extension = _Extension("NOT_INSTALLED")
    dialog = _dialog(qtbot, extension)
    assert dialog.action is not None
    dialog.action.click()
    assert (extension.installs, extension.enable_calls) == (1, 0)
    assert extension.status == "NEEDS_LOGIN"
    assert dialog.message.text() == status_text("NEEDS_LOGIN")
    assert dialog.isVisible() and dialog.action is None


def test_a_failed_install_names_the_folder_and_the_error(qtbot: QtBot) -> None:
    extension = _Extension("NOT_INSTALLED", error=PermissionError("Permission denied"))
    dialog = _dialog(qtbot, extension)
    assert dialog.action is not None
    dialog.action.click()
    assert "/home/me/ext" in dialog.message.text()
    assert "Permission denied" in dialog.message.text()
    assert extension.status == "NOT_INSTALLED"


async def test_turn_on_before_perch_starts_needs_nothing_more(qtbot: QtBot) -> None:
    extension = _Extension("DISABLED")
    dialog = _dialog(qtbot, extension)
    assert dialog.action is not None
    dialog.action.click()
    await _settle(dialog)
    assert extension.enable_calls == 1 and extension.ready
    assert not dialog.isVisible()


async def test_turn_on_from_the_tray_asks_for_a_restart(qtbot: QtBot) -> None:
    extension = _Extension("DISABLED", restart_to_use=True)
    dialog = _dialog(qtbot, extension)
    assert dialog.action is not None
    dialog.action.click()
    await _settle(dialog)
    assert dialog.isVisible()
    assert dialog.message.text() == status_text("READY")


async def test_gnome_refusing_is_said(qtbot: QtBot) -> None:
    extension = _Extension("DISABLED", enables=False)
    dialog = _dialog(qtbot, extension)
    assert dialog.action is not None
    dialog.action.click()
    await _settle(dialog)
    assert dialog.isVisible() and "did not switch" in dialog.message.text()
    assert extension.status == "DISABLED"


async def _settle(dialog: GnomeExtensionDialog) -> None:
    for task in list(dialog._tasks):
        await task
