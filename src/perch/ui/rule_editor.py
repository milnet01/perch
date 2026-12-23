"""Modal editor for one ``[[rules]]`` entry (Settings → Rules).

Fields per ``docs/08-ui.md`` §Sections, Rules: a name, the match
(:class:`MatchEditor`), the apply part (the shared :class:`ApplyEditor`,
as the layout-entry editor uses) and the context — the profile, layout and
desktop the rule is limited to (:class:`~perch.core.rules.Context`).

It refuses what the loader refuses (``docs/07-rules-engine.md``
§Validation): the obvious mistakes get a plain message and a red outline on
the field, and the finished rule is then run through the loader's own
parser (:func:`perch.config.edit.check_rule`), so the dialog cannot save a
rule the next start rejects.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from perch.config.edit import check_rule
from perch.core.rules import Context, Rule

from .plain_text import as_plain
from .widgets import ApplyEditor, FieldError, MatchEditor, mark_field


class RuleEditorDialog(QDialog):
    """Modal dialog to add or edit a :class:`Rule`."""

    def __init__(
        self,
        rule: Rule | None = None,
        *,
        profiles: Sequence[str] = (),
        layouts: Sequence[str] = (),
        user_snaps: tuple[str, ...] = (),
        connected_outputs: frozenset[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            self.tr("Edit rule") if rule is not None else self.tr("Add rule")
        )
        self.resize(560, 720)

        name_form = QFormLayout()
        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText(self.tr("Optional"))
        name_form.addRow(self.tr("Name:"), self.name_edit)

        match_group = QGroupBox(self.tr("Windows it applies to"))
        match_layout = QVBoxLayout(match_group)
        self.match_editor = MatchEditor(parent=self)
        match_layout.addWidget(self.match_editor)

        self.apply_editor = ApplyEditor(
            user_snaps=user_snaps, connected_outputs=connected_outputs, parent=self
        )

        context_group = QGroupBox(self.tr("Only when"))
        context_form = QFormLayout(context_group)
        self.profile_combo = _choice_combo(self.tr("Any profile"), profiles)
        context_form.addRow(self.tr("Profile:"), self.profile_combo)
        self.layout_combo = _choice_combo(self.tr("Any layout"), layouts)
        context_form.addRow(self.tr("Layout:"), self.layout_combo)
        self.context_desktop_edit = QLineEdit(self)
        self.context_desktop_edit.setPlaceholderText(
            self.tr("Any desktop (or a desktop number, from 0)")
        )
        self.context_desktop_edit.textChanged.connect(
            lambda _text: mark_field(
                self.context_desktop_edit, self._context_desktop_error()
            )
        )
        context_form.addRow(self.tr("Only on desktop:"), self.context_desktop_edit)
        self.context_desktop_edit.setAccessibleName(self.tr("Only on desktop"))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        root = QVBoxLayout(self)
        root.addLayout(name_form)
        root.addWidget(match_group, 1)
        root.addWidget(self.apply_editor, 1)
        root.addWidget(context_group)
        root.addWidget(buttons)

        if rule is not None:
            self._load(rule)

    def _load(self, rule: Rule) -> None:
        self.name_edit.setText(rule.name or "")
        self.match_editor.set_pattern(rule.match)
        self.apply_editor.set_action(rule.apply)
        _select(self.profile_combo, rule.context.profile)
        _select(self.layout_combo, rule.context.layout)
        if rule.context.desktop is not None:
            self.context_desktop_edit.setText(str(rule.context.desktop))

    # ── Validation ──────────────────────────────────────────────────────
    def _context_desktop_error(self) -> str | None:
        text = self.context_desktop_edit.text().strip()
        if not text:
            return None
        try:
            value = int(text)
        except ValueError:
            return self.tr("a desktop number, such as 0 or 1")
        if value < 0:
            return self.tr("a desktop number cannot be negative")
        return None

    def _on_accept(self) -> None:
        # Validate only; callers read value() once the dialog has closed.
        try:
            self.value()
        except ValueError as exc:
            QMessageBox.warning(self, self.tr("Invalid rule"), as_plain(str(exc)))
            # Focus the field the message is about; with no one field, stay.
            if isinstance(exc, FieldError) and exc.field is not None:
                exc.field.setFocus()
            return
        self.accept()

    def value(self) -> Rule:
        """Return a validated :class:`Rule` from the current fields.

        Raises :class:`ValueError` (a :class:`FieldError` naming the field
        where there is one) for an empty match, an apply part
        :meth:`ApplyEditor.value` refuses, a bad context desktop, or
        anything else the loader's parser refuses.
        """
        pattern = self.match_editor.scoped_value()
        action = self.apply_editor.value()
        error = self._context_desktop_error()
        if error is not None:
            raise FieldError(
                self.tr("Only on desktop: {error}").format(error=error),
                self.context_desktop_edit,
            )
        desktop_text = self.context_desktop_edit.text().strip()
        rule = Rule(
            name=self.name_edit.text().strip() or None,
            match=pattern,
            apply=action,
            context=Context(
                profile=self.profile_combo.currentData(),
                layout=self.layout_combo.currentData(),
                desktop=int(desktop_text) if desktop_text else None,
            ),
        )
        check_rule(rule)  # ConfigEditError is a ValueError
        return rule


def _choice_combo(any_label: str, names: Sequence[str]) -> QComboBox:
    """A combo offering "any" (data None) and then each name as written."""
    combo = QComboBox()
    combo.addItem(any_label, None)
    for name in names:
        combo.addItem(name, name)
    return combo


def _select(combo: QComboBox, name: str | None) -> None:
    """Select ``name``, adding it when the combo does not offer it.

    A rule can name a profile or layout that no longer exists; dropping it
    silently would widen the rule when the user only meant to look.
    """
    if name is None:
        combo.setCurrentIndex(0)
        return
    index = combo.findData(name)
    if index < 0:
        combo.addItem(name, name)
        index = combo.count() - 1
    combo.setCurrentIndex(index)
