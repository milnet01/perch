"""Apply-action editor: what a layout entry or a rule does to a window.

Edits an :class:`~perch.core.actions.ApplyAction`: one placement (a
geometry or a snap preset, or none) plus the optional monitor, desktop and
maximized fields. Shared by the layout-entry editor
(:mod:`perch.ui.entry_editor`) and the rule editor (:mod:`perch.ui.rule_editor`),
so both refuse the same values the loader refuses
(``docs/07-rules-engine.md`` §Validation).

Geometry and snap are exclusive — the radio buttons enforce the rule the
TOML parser applies at load time. Monitor and desktop are checked with the
loader's own parsers as they are typed; a bad value gets a red outline,
and the error as its tooltip and accessible description, as
:class:`~perch.ui.widgets.match_editor.MatchEditor` does. A monitor name
that is valid but not connected gets a warning icon and still saves.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QStackedWidget,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from perch.core.actions import (
    BUILTIN_PRESETS,
    ActionValidationError,
    ApplyAction,
    parse_desktop,
    parse_monitor,
)

from .geometry_editor import GeometryEditor
from .validation import FieldError, mark_field


class ApplyEditor(QWidget):
    """Compose / edit an :class:`ApplyAction` (placement + monitor / desktop /
    maximized). :meth:`value` raises :class:`ValueError` for a value the
    loader would refuse."""

    def __init__(
        self,
        *,
        user_snaps: tuple[str, ...] = (),
        connected_outputs: frozenset[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._connected_outputs = connected_outputs  # None: not known

        # ── Placement (geometry XOR snap) ──────────────────────────────
        self.placement_group = QGroupBox(self.tr("Placement"), self)
        placement_layout = QVBoxLayout(self.placement_group)

        mode_row = QHBoxLayout()
        self.geometry_radio = QRadioButton(self.tr("Geometry"))
        self.snap_radio = QRadioButton(self.tr("Snap preset"))
        self.none_radio = QRadioButton(self.tr("Don't move or resize"))
        # Nothing is placed unless the user picks a placement: starting on
        # Geometry saved its default 1x1 rectangle with a monitor-only rule.
        self.none_radio.setChecked(True)
        mode_row.addWidget(self.none_radio)
        mode_row.addWidget(self.geometry_radio)
        mode_row.addWidget(self.snap_radio)
        mode_row.addStretch(1)
        placement_layout.addLayout(mode_row)

        mode_group = QButtonGroup(self)
        mode_group.addButton(self.geometry_radio)
        mode_group.addButton(self.snap_radio)
        mode_group.addButton(self.none_radio)

        self.placement_stack = QStackedWidget(self)
        self.geometry_editor = GeometryEditor(parent=self)
        # Expose the user's presets so Preset mode's combo matches what the
        # [snaps] section defines.
        if user_snaps:
            self.geometry_editor.add_user_presets(user_snaps)
        self.placement_stack.addWidget(self.geometry_editor)

        snap_page = QWidget(self)
        snap_form = QFormLayout(snap_page)
        self.snap_combo = QComboBox()
        for preset_name in BUILTIN_PRESETS:
            self.snap_combo.addItem(preset_name, preset_name)
        for user_snap in user_snaps:
            self.snap_combo.addItem(user_snap, user_snap)
        snap_form.addRow(self.tr("Snap preset:"), self.snap_combo)
        self.placement_stack.addWidget(snap_page)

        none_page = QWidget(self)
        none_layout = QVBoxLayout(none_page)
        none_hint = QLabel(
            self.tr(
                "The window keeps its size and place; only the settings "
                "below apply."
            )
        )
        none_hint.setWordWrap(True)
        none_layout.addWidget(none_hint)
        none_layout.addStretch(1)
        self.placement_stack.addWidget(none_page)
        self._on_mode_changed()

        placement_layout.addWidget(self.placement_stack, 1)

        self.geometry_radio.toggled.connect(self._on_mode_changed)
        self.snap_radio.toggled.connect(self._on_mode_changed)
        self.none_radio.toggled.connect(self._on_mode_changed)

        # ── Monitor / desktop / maximized ──────────────────────────────
        self.extras_group = QGroupBox(self.tr("Also set"), self)
        extras_form = QFormLayout(self.extras_group)
        self.monitor_edit = QLineEdit()
        self.monitor_edit.setPlaceholderText(
            self.tr("output name, 'primary', 'current', or integer index")
        )
        extras_form.addRow(self.tr("Move to monitor:"), self.monitor_edit)
        self.monitor_edit.setAccessibleName(self.tr("Move to monitor"))
        self.monitor_warning = self.monitor_edit.addAction(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning),
            QLineEdit.ActionPosition.TrailingPosition,
        )
        self.monitor_warning.setVisible(False)

        self.desktop_edit = QLineEdit()
        self.desktop_edit.setPlaceholderText(
            self.tr("integer desktop index, 'current', or 'all'")
        )
        extras_form.addRow(self.tr("Move to desktop:"), self.desktop_edit)
        self.desktop_edit.setAccessibleName(self.tr("Move to desktop"))

        # Maximized is tri-state: unset / true / false.
        self.maximized_combo = QComboBox()
        self.maximized_combo.addItem(self.tr("unset"), None)
        self.maximized_combo.addItem(self.tr("true"), True)
        self.maximized_combo.addItem(self.tr("false"), False)
        extras_form.addRow(self.tr("Maximized:"), self.maximized_combo)
        self.maximized_combo.setAccessibleName(self.tr("Maximized"))

        self.monitor_edit.textChanged.connect(self._paint_validation)
        self.desktop_edit.textChanged.connect(self._paint_validation)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.placement_group, 1)
        root.addWidget(self.extras_group)

    # ── Loading ─────────────────────────────────────────────────────────
    def set_action(self, action: ApplyAction) -> None:
        """Show ``action`` in the fields."""
        if action.geometry is not None:
            self.geometry_radio.setChecked(True)
            self.geometry_editor.set_value(action.geometry)
        elif action.snap is not None:
            self.snap_radio.setChecked(True)
            idx = self.snap_combo.findData(action.snap)
            if idx < 0:
                self.snap_combo.addItem(action.snap, action.snap)
                idx = self.snap_combo.findData(action.snap)
            self.snap_combo.setCurrentIndex(idx)
        else:
            self.none_radio.setChecked(True)

        self.monitor_edit.setText(
            str(action.monitor) if action.monitor is not None else ""
        )
        self.desktop_edit.setText(
            str(action.desktop) if action.desktop is not None else ""
        )
        idx = self.maximized_combo.findData(action.maximized)
        if idx >= 0:
            self.maximized_combo.setCurrentIndex(idx)
        self._on_mode_changed()

    # ── Mode switching ──────────────────────────────────────────────────
    def _on_mode_changed(self) -> None:
        if self.geometry_radio.isChecked():
            self.placement_stack.setCurrentIndex(0)
        elif self.snap_radio.isChecked():
            self.placement_stack.setCurrentIndex(1)
        else:
            self.placement_stack.setCurrentIndex(2)

    # ── Validation ──────────────────────────────────────────────────────
    def _paint_validation(self, *_: object) -> None:
        error = self._monitor_error()
        mark_field(self.monitor_edit, error)
        warning = None if error else self._monitor_warning_text()
        self.monitor_warning.setVisible(warning is not None)
        if warning is not None:
            self.monitor_warning.setToolTip(warning)
            self.monitor_edit.setToolTip(warning)
            self.monitor_edit.setAccessibleDescription(warning)
        mark_field(self.desktop_edit, self._desktop_error())

    def set_connected_outputs(self, connected: frozenset[str] | None) -> None:
        """Take the monitors connected now; the warning follows."""
        self._connected_outputs = connected
        self._paint_validation()

    def _monitor_error(self) -> str | None:
        return _field_error(parse_monitor, self.monitor_edit, "monitor")

    def _monitor_warning_text(self) -> str | None:
        """Why the monitor named will not be found now, or None."""
        monitor = _int_or_text(self.monitor_edit.text())
        if (
            self._connected_outputs is None
            or not isinstance(monitor, str)
            or monitor in ("primary", "current")
            or monitor in self._connected_outputs
        ):
            return None
        return self.tr(
            "No monitor with this name is connected now. You can still save "
            "it; it takes effect when that monitor is connected."
        )

    def _desktop_error(self) -> str | None:
        return _field_error(parse_desktop, self.desktop_edit, "desktop")

    def value(self) -> ApplyAction:
        """Return a validated :class:`ApplyAction` from the current fields.

        Raises :class:`FieldError` (a :class:`ValueError` naming the field)
        when monitor or desktop holds a value the loader refuses (the message
        is the loader's own), when
        ``maximized=true`` is combined with a geometry or snap, or when the
        action has no effect at all.
        """
        geometry = None
        snap: str | None = None
        if self.geometry_radio.isChecked():
            geometry = self.geometry_editor.value()
        elif self.snap_radio.isChecked():
            data = self.snap_combo.currentData()
            if isinstance(data, str) and data:
                snap = data

        # The loader's own parsers, so the dialog cannot save a value the
        # next start refuses.
        error = self._monitor_error()
        if error is not None:
            raise FieldError(error, self.monitor_edit)
        error = self._desktop_error()
        if error is not None:
            raise FieldError(error, self.desktop_edit)
        monitor = parse_monitor(_int_or_text(self.monitor_edit.text()), "monitor")
        desktop = parse_desktop(_int_or_text(self.desktop_edit.text()), "desktop")

        maximized: bool | None = self.maximized_combo.currentData()

        if maximized is True and (geometry is not None or snap is not None):
            raise FieldError(
                self.tr(
                    "maximized=true cannot be combined with an explicit "
                    "geometry or snap preset."
                ),
                self.maximized_combo,
            )

        if (
            geometry is None
            and snap is None
            and monitor is None
            and desktop is None
            and maximized is None
        ):
            raise ValueError(
                self.tr(
                    "this has no effect — set at least one of geometry, "
                    "snap, monitor, desktop, or maximized."
                )
            )

        return ApplyAction(
            geometry=geometry,
            snap=snap,
            monitor=monitor,
            desktop=desktop,
            maximized=maximized,
        )


def _field_error(
    parse: Callable[[Any, str], object], edit: QLineEdit, name: str
) -> str | None:
    """The loader's complaint about ``edit``'s text, or None if it accepts it."""
    try:
        parse(_int_or_text(edit.text()), name)
    except ActionValidationError as exc:
        return str(exc)
    return None


def _int_or_text(text: str) -> int | str | None:
    """A field's value as the TOML would hold it: None, an int or a string."""
    text = text.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return text
