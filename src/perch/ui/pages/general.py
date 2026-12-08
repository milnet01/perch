"""The General page of Settings (docs/08-ui.md §Sections, General).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from PySide6.QtCore import (
    Signal,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QMessageBox,
    QPushButton,
    QWidget,
)

from perch import hostenv, paths
from perch.config.edit import (
    apply_general,
)
from perch.config.schema import VALID_THEMES, GeneralSettings

from ..plain_text import as_plain
from .shared import DialogState

log = logging.getLogger(__name__)


class GeneralPage(QWidget):
    """The General section — toggles, theme and log combos, two buttons.

    ``onboarding_completed`` has no checkbox here: it is not a user-facing
    setting. The page carries the loaded value through :meth:`commit` so a
    General save never rewrites it — miss that and every save re-triggers
    the first-run wizard.
    """

    #: Emitted by "Run setup wizard again…". :class:`ConfigDialog` owns what
    #: happens next; this page knows nothing of the wizard or the backend.
    rerun_wizard_requested = Signal()

    def __init__(
        self, state: DialogState, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._changed = False

        layout = QFormLayout(self)
        layout.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )

        self.start_at_login = QCheckBox(self.tr("Start Perch at login"))
        self.start_at_login.setChecked(state.config.general.start_at_login)
        self.start_at_login.toggled.connect(self._mark_changed)

        self.restore_on_open = QCheckBox(
            self.tr("Restore remembered geometry when a window reopens")
        )
        self.restore_on_open.setChecked(state.config.general.restore_on_open)
        self.restore_on_open.toggled.connect(self._mark_changed)

        self.notify_on_restore = QCheckBox(
            self.tr("Show a notification when Perch restores a window")
        )
        self.notify_on_restore.setChecked(
            state.config.general.notify_on_restore
        )
        self.notify_on_restore.toggled.connect(self._mark_changed)

        self.theme = QComboBox()
        for value in VALID_THEMES:
            self.theme.addItem(self._theme_label(value), value)
        self._select_theme(state.config.general.theme)
        self.theme.currentIndexChanged.connect(self._mark_changed)

        self.log_level = QComboBox()
        self.log_level.addItem(self.tr("Info"), "info")
        self.log_level.addItem(self.tr("Debug"), "debug")
        self._select_log_level(state.config.general.log_level)
        self.log_level.currentIndexChanged.connect(self._mark_changed)

        # Opens at once, as the tray's item does: it saves nothing.
        self.open_config_folder = QPushButton(self.tr("Open config folder"))
        self.open_config_folder.clicked.connect(self._on_open_config_folder)

        self.rerun_wizard = QPushButton(self.tr("Run setup wizard again…"))
        self.rerun_wizard.clicked.connect(
            lambda: self.rerun_wizard_requested.emit()
        )

        layout.addRow(self.start_at_login)
        layout.addRow(self.restore_on_open)
        layout.addRow(self.notify_on_restore)
        layout.addRow(self.tr("Theme:"), self.theme)
        layout.addRow(self.tr("Log verbosity:"), self.log_level)
        layout.addRow(self.open_config_folder)
        layout.addRow(self.rerun_wizard)

    def _mark_changed(self, *_: Any) -> None:
        self._changed = True

    def _on_open_config_folder(self) -> None:
        folder = paths.config_dir()
        try:
            hostenv.open_in_file_manager(folder)
        except OSError as exc:
            # A Qt slot's exception reaches stderr only; say it here.
            log.warning("could not open %s: %s", folder, exc)
            QMessageBox.warning(
                self,
                self.tr("Open config folder"),
                as_plain(
                    self.tr("Could not open {folder}: {reason}").format(
                        folder=folder, reason=exc
                    )
                ),
            )

    def is_dirty(self) -> bool:
        return self._changed

    def current_general(self) -> GeneralSettings:
        """The ``[general]`` block as this page's widgets now express it.

        One source of truth for :meth:`commit` and for the wizard hand-off,
        so the two cannot map the widgets differently.
        """
        return GeneralSettings(
            start_at_login=self.start_at_login.isChecked(),
            restore_on_open=self.restore_on_open.isChecked(),
            notify_on_restore=self.notify_on_restore.isChecked(),
            theme=self.theme.currentData(),
            log_level=self.log_level.currentData(),
            onboarding_completed=self._state.config.general.onboarding_completed,
        )

    def _theme_label(self, value: str) -> str:
        """Translated display label for a raw theme value."""
        labels = {
            "auto": self.tr("Auto"),
            "light": self.tr("Light"),
            "dark": self.tr("Dark"),
        }
        return labels.get(value, value)

    def _select_theme(self, value: str) -> None:
        """Select the combo item whose raw value is ``value``."""
        index = self.theme.findData(value)
        if index >= 0:
            self.theme.setCurrentIndex(index)

    def _select_log_level(self, value: str) -> None:
        """Select the log-level item whose raw value is ``value``."""
        index = self.log_level.findData(value)
        if index >= 0:
            self.log_level.setCurrentIndex(index)

    def reload(self, general: GeneralSettings) -> None:
        """Re-seed the widgets from ``general`` and drop the dirty flag.

        Used after the wizard writes config from underneath this page: a
        stale checkbox would be committed back on the next OK and silently
        revert what the wizard just saved.
        """
        self._state.config = replace(self._state.config, general=general)
        self.start_at_login.setChecked(general.start_at_login)
        self.restore_on_open.setChecked(general.restore_on_open)
        self.notify_on_restore.setChecked(general.notify_on_restore)
        self._select_theme(general.theme)
        self._select_log_level(general.log_level)
        self._changed = False

    def commit(self) -> None:
        """Apply the page's state into the ``[general]`` table."""
        general = self.current_general()
        apply_general(
            self._state.document,
            start_at_login=general.start_at_login,
            restore_on_open=general.restore_on_open,
            notify_on_restore=general.notify_on_restore,
            theme=general.theme,
            log_level=general.log_level,
            onboarding_completed=general.onboarding_completed,
        )

    def mark_committed(self) -> None:
        self._changed = False
