"""The Hotkeys page of Settings (docs/08-ui.md §Sections, Hotkeys).
"""

from __future__ import annotations

from PySide6.QtCore import (
    QCoreApplication,
)
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..tray import BUILTIN_SNAP_MENU_ITEMS
from ..widgets import HotkeyEdit
from .shared import DialogState

#: "Load suggested bindings" on the Hotkeys page (docs/08-ui.md §Default
#: bindings), in Qt's own spelling of each chord. Ctrl+Alt+Meta keeps clear of
#: the keys desktops bind by default:
#: KDE uses Meta+arrows for its own tiling, GNOME Ctrl+Alt+arrows for workspaces.
SUGGESTED_HOTKEYS: dict[str, str] = {
    "left-half": "Meta+Ctrl+Alt+Left",
    "right-half": "Meta+Ctrl+Alt+Right",
    "maximize": "Meta+Ctrl+Alt+Up",
    "center-in-place": "Meta+Ctrl+Alt+Down",
    "center-60": "Meta+Ctrl+Alt+C",
    "top-left": "Meta+Ctrl+Alt+U",
    "top-right": "Meta+Ctrl+Alt+I",
    "bottom-left": "Meta+Ctrl+Alt+J",
    "bottom-right": "Meta+Ctrl+Alt+K",
}


class HotkeysPage(QWidget):
    """One :class:`HotkeyEdit` per snap: the built-in snaps the tray offers,
    then the user's own ``[snaps]``. A user snap of a built-in's name replaces
    the built-in's row.

    Commit writes ``[snaps.<name>].hotkey`` via
    :func:`perch.config.edit.apply_snap_hotkey` (a hotkey-only entry for a
    built-in); the app registers the new set as soon as the save lands.
    Where the backend cannot register hotkeys the rows are greyed out and a
    note says to bind keys in the compositor's own settings.
    """

    def __init__(
        self,
        state: DialogState,
        parent: QWidget | None = None,
        *,
        can_register: bool = True,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._edits: dict[str, HotkeyEdit] = {}
        config = state.config
        rows: list[tuple[str, str, str]] = [
            (name, QCoreApplication.translate("perch.ui.tray", label),
             config.builtin_hotkeys.get(name, ""))
            for name, label in BUILTIN_SNAP_MENU_ITEMS
            if name not in config.snaps
        ]
        rows += [(name, name, preset.hotkey or "") for name, preset in config.snaps.items()]
        self._original: dict[str, str] = {name: key for name, _label, key in rows}

        root = QVBoxLayout(self)
        self.unsupported_label: QLabel | None = None
        unsupported_note = self.tr(
            "This desktop does not let Perch register global hotkeys. "
            "Bind keys to Perch in the compositor's own settings instead."
        )
        if not can_register:
            self.unsupported_label = QLabel(unsupported_note)
            self.unsupported_label.setWordWrap(True)
            root.addWidget(self.unsupported_label)
        else:
            hint = QLabel(self.tr("New bindings take effect when you press OK or Apply."))
            hint.setWordWrap(True)
            root.addWidget(hint)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        for name, label, key in rows:
            edit = HotkeyEdit(self)
            if key:
                edit.set_accel(key)
            edit.setEnabled(can_register)
            if not can_register:
                edit.setToolTip(unsupported_note)
            self._edits[name] = edit
            form.addRow(label, edit)
        root.addLayout(form)

        self.suggest_button = QPushButton(self.tr("Load suggested bindings"))
        self.suggest_button.setToolTip(
            self.tr("Fill empty rows with a common set of keys. Nothing is saved until OK.")
        )
        self.suggest_button.setEnabled(can_register)
        self.suggest_button.clicked.connect(self._load_suggested)
        buttons = QHBoxLayout()
        buttons.addWidget(self.suggest_button)
        buttons.addStretch(1)
        root.addLayout(buttons)
        root.addStretch(1)

    def _load_suggested(self) -> None:
        """Fill empty rows from :data:`SUGGESTED_HOTKEYS`, skipping a key
        another row already uses."""
        used = {edit.accel() for edit in self._edits.values() if edit.accel()}
        for name, key in SUGGESTED_HOTKEYS.items():
            edit = self._edits.get(name)
            if edit is None or edit.accel() or key in used:
                continue
            edit.set_accel(key)
            used.add(key)

    def _current_accels(self) -> dict[str, str]:
        return {name: edit.accel() for name, edit in self._edits.items()}

    def is_dirty(self) -> bool:
        return self._current_accels() != self._original

    def commit(self) -> None:
        """Write any changed bindings to ``[snaps.<name>].hotkey``."""
        from perch.config.edit import apply_snap_hotkey

        current = self._current_accels()
        for name, new_accel in current.items():
            if new_accel == self._original.get(name, ""):
                continue
            apply_snap_hotkey(self._state.document, name, new_accel or None)

    def mark_committed(self) -> None:
        # Freeze the new bindings so a second Apply doesn't re-diff.
        self._original = self._current_accels()
