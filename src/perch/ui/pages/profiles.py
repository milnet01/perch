"""The Profiles page of Settings and its override editor (docs/08-ui.md §Sections, Profiles).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

import shiboken6
from PySide6.QtCore import (
    QAbstractTableModel,
    QCoreApplication,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from perch.backend.base import WindowBackend
from perch.config.edit import (
    ConfigEditError,
)
from perch.core.layouts import LayoutEntry
from perch.core.profiles import Profile, ProfileOverride, compute_topology_key
from perch.core.reducer import TOPOLOGY_DEBOUNCE_SECONDS

from ..entry_editor import EntryEditorDialog
from ..widgets.apply_editor import ApplyEditor
from .layouts import LayoutEntriesModel
from .shared import DialogState, delete_originals, edited_value, fit_columns_to_text, spare_names

log = logging.getLogger(__name__)


class ProfilesPage(QWidget):
    """Per-profile topology + default_layout + overrides editor.

    Profiles are stored as an array-of-tables (``[[profiles]]``), so
    this page keeps a working copy indexed by the original position in
    the array and replays add / delete / rename / field-set /
    overrides-replace on commit.

    The user never types a topology key (docs/09 §Creating a profile):
    the page reads the connected monitors from ``backend`` and *Name this
    profile…* adds a profile for them. Without a backend it cannot.
    """

    def __init__(
        self,
        state: DialogState,
        parent: QWidget | None = None,
        *,
        backend: WindowBackend | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._backend = backend
        # The connected monitors' topology key: None until read, "" when
        # no monitor is connected or the monitors cannot be read.
        self._live_topology: str | None = None
        self._topology_readable = False
        self._topology_task: asyncio.Task[None] | None = None
        self._profiles: list[Profile] = list(state.config.profiles)
        self._originals: list[Profile] = list(state.config.profiles)
        # Deleted original indices (for the commit-time delete pass).
        self._deleted_originals: list[int] = []
        # Maps current list position → original profile index, or None
        # for freshly-added profiles that commit will ``add_profile``.
        self._origin: list[int | None] = list(range(len(self._profiles)))
        self._available_layouts: tuple[str, ...] = tuple(
            state.config.layouts.keys()
        )
        self._user_snap_names: tuple[str, ...] = tuple(
            state.config.snaps.keys()
        )
        self._current_index: int | None = None
        self._dirty = False

        # ── Left: profile list ─────────────────────────────────────────
        self.profiles_list = QListWidget(self)
        self.profiles_list.setAccessibleName(self.tr("Profiles"))
        self._repopulate_profiles_list()
        self.profiles_list.currentRowChanged.connect(self._on_profile_selected)

        self.delete_profile_button = QPushButton(self.tr("Delete"))
        self.delete_profile_button.clicked.connect(self._on_delete_profile)

        profile_buttons = QHBoxLayout()
        profile_buttons.addWidget(self.delete_profile_button)
        profile_buttons.addStretch(1)

        left = QVBoxLayout()
        left.addWidget(QLabel(self.tr("Profiles")))
        left.addWidget(self.profiles_list, 1)
        left.addLayout(profile_buttons)

        # ── Right: detail view ─────────────────────────────────────────
        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText(self.tr("Profile name"))
        self.name_edit.editingFinished.connect(self._on_name_edited)

        # Shown, never typed: Perch fills it in from the live monitors.
        self.topology_edit = QLineEdit(self)
        self.topology_edit.setReadOnly(True)

        self.default_layout_combo = QComboBox(self)
        self._fill_layout_combo(None)
        self.default_layout_combo.currentIndexChanged.connect(
            self._on_default_layout_changed
        )

        # Overrides table: one row per ProfileOverride.
        self.overrides_view = QTableView(self)
        self.overrides_view.setAccessibleName(self.tr("Layout overrides"))
        self.overrides_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.overrides_view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.overrides_view.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        fit_columns_to_text(self.overrides_view)
        self.overrides_view.verticalHeader().setVisible(False)
        self.overrides_view.doubleClicked.connect(
            lambda _i: self._on_edit_override()
        )
        # One model for the page's life, as on the Layouts page.
        self._overrides_model = _OverridesModel([])
        self.overrides_view.setModel(self._overrides_model)
        self.overrides_view.selectionModel().selectionChanged.connect(
            lambda *_: self._update_button_state()
        )

        self.add_override_button = QPushButton(self.tr("Add override"))
        self.edit_override_button = QPushButton(self.tr("Edit"))
        self.delete_override_button = QPushButton(self.tr("Delete"))
        self.add_override_button.clicked.connect(self._on_add_override)
        self.edit_override_button.clicked.connect(self._on_edit_override)
        self.delete_override_button.clicked.connect(
            self._on_delete_override
        )

        override_buttons = QHBoxLayout()
        override_buttons.addWidget(self.add_override_button)
        override_buttons.addWidget(self.edit_override_button)
        override_buttons.addWidget(self.delete_override_button)
        override_buttons.addStretch(1)

        detail_form = QFormLayout()
        detail_form.addRow(self.tr("Name:"), self.name_edit)
        detail_form.addRow(self.tr("Topology:"), self.topology_edit)
        detail_form.addRow(
            self.tr("Default layout:"), self.default_layout_combo
        )

        right = QVBoxLayout()
        right.addLayout(detail_form)
        right.addWidget(QLabel(self.tr("Per-layout overrides:")))
        right.addWidget(self.overrides_view, 1)
        right.addLayout(override_buttons)

        # ── Top: the monitors connected now ────────────────────────────
        self.current_topology_label = QLabel(self)
        self.current_topology_label.setTextFormat(Qt.TextFormat.PlainText)
        self.current_topology_label.setWordWrap(True)
        self.current_topology_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.name_profile_button = QPushButton(self.tr("Name this profile…"))
        self.name_profile_button.clicked.connect(self._on_name_this_profile)
        current_row = QHBoxLayout()
        current_row.addWidget(QLabel(self.tr("Monitors now:")))
        current_row.addWidget(self.current_topology_label, 1)
        current_row.addWidget(self.name_profile_button)

        columns = QHBoxLayout()
        columns.addLayout(left, 1)
        columns.addLayout(right, 2)

        root = QVBoxLayout(self)
        root.addLayout(current_row)
        root.addLayout(columns, 1)

        # Output signals come in bursts while a monitor is reconfigured, so
        # wait for them to settle, as the reducer does (docs/09 §Activation).
        self._topology_debounce = QTimer(self)
        self._topology_debounce.setSingleShot(True)
        self._topology_debounce.setInterval(int(TOPOLOGY_DEBOUNCE_SECONDS * 1000))
        self._topology_debounce.timeout.connect(self._read_live_topology)
        if backend is not None:
            for signal in (
                backend.output_added,
                backend.output_removed,
                backend.output_changed,
            ):
                signal.connect(self._topology_debounce.start)
        self._read_live_topology()

        if self._profiles:
            self.profiles_list.setCurrentRow(0)
        else:
            self._on_profile_selected(-1)
        self._update_button_state()

    # ── Helpers ─────────────────────────────────────────────────────────
    def _repopulate_profiles_list(self) -> None:
        self.profiles_list.blockSignals(True)
        self.profiles_list.clear()
        for profile in self._profiles:
            item = QListWidgetItem(
                profile.name or self.tr("<unnamed>")
            )
            self.profiles_list.addItem(item)
        self.profiles_list.blockSignals(False)

    def _update_button_state(self) -> None:
        has_profile = self._current_index is not None
        self.delete_profile_button.setEnabled(has_profile)
        self.name_edit.setEnabled(has_profile)
        self.topology_edit.setEnabled(has_profile)
        self.default_layout_combo.setEnabled(has_profile)
        self.overrides_view.setEnabled(has_profile)
        self.add_override_button.setEnabled(has_profile)
        sel = self.overrides_view.selectionModel()
        selected = bool(sel and sel.selectedRows())
        self.edit_override_button.setEnabled(has_profile and selected)
        self.delete_override_button.setEnabled(has_profile and selected)

        live = self._live_topology
        owner = self._live_topology_owner()
        if live is None:
            text = self.tr("Reading the monitors…")
        elif not self._topology_readable:
            text = self.tr("Not available: Perch cannot read the monitors here.")
        elif not live:
            text = self.tr("No monitor is connected.")
        elif owner is not None:
            text = self.tr("{topology} (profile {name})").format(
                topology=live, name=owner
            )
        else:
            text = live
        self.current_topology_label.setText(text)
        self.name_profile_button.setEnabled(bool(live) and owner is None)

    def _on_profile_selected(self, index: int) -> None:
        if not 0 <= index < len(self._profiles):
            self._current_index = None
            self.name_edit.clear()
            self.topology_edit.clear()
            self.default_layout_combo.setCurrentIndex(0)
            self._overrides_model.set_overrides([])
            self._update_button_state()
            return
        self._current_index = index
        profile = self._profiles[index]
        self.name_edit.blockSignals(True)
        self.topology_edit.blockSignals(True)
        self.default_layout_combo.blockSignals(True)
        self.name_edit.setText(profile.name)
        self.topology_edit.setText(profile.topology)
        self._fill_layout_combo(profile.default_layout)
        self.name_edit.blockSignals(False)
        self.topology_edit.blockSignals(False)
        self.default_layout_combo.blockSignals(False)
        self._overrides_model.set_overrides(list(profile.overrides))
        self._update_button_state()

    def _fill_layout_combo(self, current: str | None) -> None:
        """List ``<none>`` and every layout, and select ``current``.

        A ``current`` naming no layout (deleted on the Layouts page) is
        listed as missing rather than shown as ``<none>``, so the user sees
        why the save is refused and can pick ``<none>`` to clear it.
        """
        combo = self.default_layout_combo
        blocked = combo.blockSignals(True)
        combo.clear()
        combo.addItem(self.tr("<none>"), None)
        for name in self._available_layouts:
            combo.addItem(name, name)
        if current is not None and current not in self._available_layouts:
            combo.addItem(self.tr("{name} (missing)").format(name=current), current)
        combo.setCurrentIndex(max(combo.findData(current), 0))
        combo.blockSignals(blocked)

    def on_layouts_changed(
        self, names: tuple[str, ...], rename: tuple[str, str] | None
    ) -> None:
        """Take the Layouts page's current names, following a rename.

        The rename reaches the document through ``edit.rename_layout``; it
        is applied here too, or this page's next commit writes the old name
        back.
        """
        self._available_layouts = tuple(names)
        if rename is not None:
            old, new = rename

            def follow(profile: Profile) -> Profile:
                return replace(
                    profile,
                    default_layout=(
                        new if profile.default_layout == old else profile.default_layout
                    ),
                    overrides=tuple(
                        replace(ov, layout=new) if ov.layout == old else ov
                        for ov in profile.overrides
                    ),
                )

            self._profiles = [follow(p) for p in self._profiles]
            self._originals = [follow(p) for p in self._originals]
        current = (
            None
            if self._current_index is None
            else self._profiles[self._current_index].default_layout
        )
        self._fill_layout_combo(current)
        if rename is not None and self._current_index is not None:
            self._on_profile_selected(self._current_index)

    def _write_profile(self, index: int, profile: Profile) -> None:
        self._profiles[index] = profile
        self._dirty = True
        # Refresh the sidebar label in case the name changed.
        item = self.profiles_list.item(index)
        if item is not None:
            item.setText(profile.name or self.tr("<unnamed>"))
        self._update_button_state()

    # ── Profile-level actions ───────────────────────────────────────────
    def _read_live_topology(self, *_: object) -> None:
        """Read the connected monitors' topology key, off the event loop.

        Runs when the page is built and once output signals settle. With no
        backend, or no running loop (tests), the monitors cannot be read
        and *Name this profile…* stays off.
        """
        backend = self._backend
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if backend is None or loop is None:
            self._state.connected_outputs = None
            self._set_live_topology("", readable=False)
            return

        async def read() -> None:
            readable = True
            connected: frozenset[str] | None = None
            try:
                outputs = await backend.list_outputs()
            except Exception:
                log.exception("ProfilesPage: list_outputs() failed")
                key, readable = "", False
            else:
                key = compute_topology_key(outputs)
                connected = frozenset(o.name for o in outputs if o.is_connected)
            self._state.connected_outputs = connected
            # The dialog may have closed while the read was out.
            if shiboken6.isValid(self):
                self._set_live_topology(key, readable=readable)
                self._update_open_editors(connected)

        if self._topology_task is not None:
            self._topology_task.cancel()
        self._topology_task = loop.create_task(read())

    def _update_open_editors(self, connected: frozenset[str] | None) -> None:
        """Tell the editors open on any page which monitors are connected."""
        settings = self.window()
        for override_editor in settings.findChildren(OverrideEditorDialog):
            override_editor.set_connected_outputs(connected)
        for apply_editor in settings.findChildren(ApplyEditor):
            apply_editor.set_connected_outputs(connected)

    def _set_live_topology(self, key: str, *, readable: bool) -> None:
        self._live_topology = key
        self._topology_readable = readable
        self._update_button_state()

    def _live_topology_owner(self) -> str | None:
        """The name of the profile already set to the live monitors."""
        if not self._live_topology:
            return None
        for profile in self._profiles:
            if profile.topology == self._live_topology:
                return profile.name
        return None

    def _on_name_this_profile(self) -> None:
        topology = self._live_topology
        if not topology or self._live_topology_owner() is not None:
            return
        name, ok = QInputDialog.getText(
            self,
            self.tr("Name this profile"),
            self.tr("Profile name for the monitors connected now:"),
        )
        if not ok:
            return
        name = name.strip()
        if not name:
            return
        if any(p.name == name for p in self._profiles):
            QMessageBox.warning(
                self,
                self.tr("Duplicate name"),
                self.tr("A profile with that name already exists."),
            )
            return
        self._profiles.append(
            Profile(name=name, topology=topology, default_layout=None)
        )
        self._origin.append(None)  # new profile — ``add_profile`` at commit
        self._repopulate_profiles_list()
        self.profiles_list.setCurrentRow(len(self._profiles) - 1)
        self._dirty = True

    def _on_delete_profile(self) -> None:
        if self._current_index is None:
            return
        index = self._current_index
        reply = QMessageBox.question(
            self,
            self.tr("Delete profile"),
            self.tr("Delete this profile?"),
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        origin = self._origin[index]
        if origin is not None:
            self._deleted_originals.append(origin)
        del self._profiles[index]
        del self._origin[index]
        self._repopulate_profiles_list()
        self._dirty = True
        if self._profiles:
            self.profiles_list.setCurrentRow(
                min(index, len(self._profiles) - 1)
            )
        else:
            self._on_profile_selected(-1)

    def _on_name_edited(self) -> None:
        if self._current_index is None:
            return
        new_name = self.name_edit.text().strip()
        profile = self._profiles[self._current_index]
        if new_name == profile.name:
            return
        # Reject duplicate in the current list.
        for i, existing in enumerate(self._profiles):
            if i != self._current_index and existing.name == new_name:
                QMessageBox.warning(
                    self,
                    self.tr("Duplicate name"),
                    self.tr("A profile with that name already exists."),
                )
                # Revert the edit visually.
                self.name_edit.setText(profile.name)
                return
        self._write_profile(
            self._current_index,
            replace(profile, name=new_name),
        )

    def _on_default_layout_changed(self, _idx: int) -> None:
        if self._current_index is None:
            return
        profile = self._profiles[self._current_index]
        new_default = self.default_layout_combo.currentData()
        if new_default == profile.default_layout:
            return
        self._write_profile(
            self._current_index,
            replace(profile, default_layout=new_default),
        )

    # ── Override-level actions ──────────────────────────────────────────
    def _override_rows(self) -> list[ProfileOverride] | None:
        if self._current_index is None:
            return None
        return list(self._profiles[self._current_index].overrides)

    def _write_overrides(self, overrides: list[ProfileOverride]) -> None:
        assert self._current_index is not None
        profile = self._profiles[self._current_index]
        self._write_profile(
            self._current_index,
            replace(profile, overrides=tuple(overrides)),
        )
        self._overrides_model.set_overrides(overrides)
        self._update_button_state()

    def _selected_override_row(self) -> int | None:
        sel = self.overrides_view.selectionModel()
        rows = [i.row() for i in sel.selectedRows()]
        return rows[0] if rows else None

    def _on_add_override(self) -> None:
        overrides = self._override_rows()
        if overrides is None:
            return
        override = edited_value(
            OverrideEditorDialog(
                override=None,
                available_layouts=self._available_layouts,
                user_snaps=self._user_snap_names,
                connected_outputs=self._state.connected_outputs,
                parent=self,
            )
        )
        if override is not None:
            overrides.append(override)
            self._write_overrides(overrides)

    def _on_edit_override(self) -> None:
        overrides = self._override_rows()
        row = self._selected_override_row()
        if overrides is None or row is None:
            return
        override = edited_value(
            OverrideEditorDialog(
                override=overrides[row],
                available_layouts=self._available_layouts,
                user_snaps=self._user_snap_names,
                connected_outputs=self._state.connected_outputs,
                parent=self,
            )
        )
        if override is not None:
            overrides[row] = override
            self._write_overrides(overrides)

    def _on_delete_override(self) -> None:
        overrides = self._override_rows()
        row = self._selected_override_row()
        if overrides is None or row is None:
            return
        del overrides[row]
        self._write_overrides(overrides)

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        return self._dirty

    def commit(self) -> None:
        if not self._dirty:
            return
        from perch.config.edit import (
            add_profile,
            delete_profile,
            set_profile_field,
            set_profile_overrides,
        )

        # Pre-validate before touching the document: the loader's schema
        # rejects an empty ``name``, so writing one would break the next
        # startup. (A topology is never empty: it comes from the loaded file
        # or from the live monitors.) Raise here and the dialog's commit
        # gate leaves disk untouched with a readable error message.
        for profile in self._profiles:
            if not profile.name.strip():
                raise ConfigEditError(
                    self.tr(
                        "A profile is missing a name. Fill in the Name field "
                        "or delete the row before saving."
                    )
                )

        doc = self._state.document

        # 1. Deletions, then where each surviving original now sits.
        remap = delete_originals(
            doc, delete_profile, len(self._originals),
            set(self._deleted_originals),
        )

        # 2. Apply field rewrites for each surviving profile. A name that
        # moves to another profile (a swap) would meet the uniqueness check
        # while the other still holds it, so every changed one first goes to
        # a spare name nothing else uses. A topology is never edited here.
        spares = iter(
            spare_names(
                {p.name for p in self._profiles}
                | {str(e.get("name")) for e in doc.get("profiles") or ()}
            )
        )
        for ui_idx, profile in enumerate(self._profiles):
            origin = self._origin[ui_idx]
            if origin is None:
                continue
            doc_idx = remap[origin]
            entry = doc["profiles"][doc_idx]
            if entry.get("name") != profile.name:
                set_profile_field(doc, doc_idx, "name", next(spares))
        for ui_idx, profile in enumerate(self._profiles):
            origin = self._origin[ui_idx]
            if origin is None:
                continue
            doc_idx = remap[origin]
            set_profile_field(doc, doc_idx, "name", profile.name)
            set_profile_field(
                doc, doc_idx, "default_layout", profile.default_layout
            )
            set_profile_overrides(
                doc,
                doc_idx,
                [
                    (ov.layout, list(ov.windows))
                    for ov in profile.overrides
                ],
            )

        # 3. Additions (appended last so their final indices equal the
        # current doc length at that point).
        for ui_idx, profile in enumerate(self._profiles):
            if self._origin[ui_idx] is not None:
                continue
            add_profile(
                doc,
                name=profile.name,
                topology=profile.topology,
                default_layout=profile.default_layout,
            )
            # The just-added profile sits at the end of the doc's AoT.
            aot = doc.get("profiles")
            new_doc_idx = len(aot) - 1
            set_profile_overrides(
                doc,
                new_doc_idx,
                [
                    (ov.layout, list(ov.windows))
                    for ov in profile.overrides
                ],
            )

    def mark_committed(self) -> None:
        # Freeze the new state as the next "original" snapshot so a
        # second Apply doesn't re-diff against the pre-commit state.
        self._dirty = False
        self._originals = list(self._profiles)
        self._deleted_originals = []
        self._origin = list(range(len(self._profiles)))


class _OverridesModel(QAbstractTableModel):
    """Table model for a profile's override list."""

    COL_LAYOUT = 0
    COL_ENTRIES = 1
    COLUMN_COUNT = 2

    def __init__(self, overrides: list[ProfileOverride]) -> None:
        super().__init__()
        self._overrides: list[ProfileOverride] = list(overrides)

    def set_overrides(self, overrides: list[ProfileOverride]) -> None:
        self.beginResetModel()
        self._overrides = list(overrides)
        self.endResetModel()

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        if parent.isValid():
            return 0
        return len(self._overrides)

    def columnCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        if parent.isValid():
            return 0
        return self.COLUMN_COUNT

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if (
            role != Qt.ItemDataRole.DisplayRole
            or orientation != Qt.Orientation.Horizontal
        ):
            return None
        return (
            QCoreApplication.translate("perch.ui.dialog", "Layout"),
            QCoreApplication.translate("perch.ui.dialog", "Entries"),
        )[section]

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        override = self._overrides[index.row()]
        if index.column() == self.COL_LAYOUT:
            return override.layout
        if index.column() == self.COL_ENTRIES:
            return str(len(override.windows))
        return None


class OverrideEditorDialog(QDialog):
    """Modal editor for a single ProfileOverride.

    Picks a layout name (from the available layouts combo), then
    maintains an entry table identical in shape to the Layouts page's
    one. Entries reuse :class:`EntryEditorDialog`.
    """

    def __init__(
        self,
        override: ProfileOverride | None,
        *,
        available_layouts: tuple[str, ...],
        user_snaps: tuple[str, ...],
        connected_outputs: frozenset[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            self.tr("Edit override")
            if override is not None
            else self.tr("Add override")
        )
        self.resize(560, 540)
        self._user_snaps = user_snaps
        self._connected_outputs = connected_outputs

        self._entries: list[LayoutEntry] = (
            list(override.windows) if override is not None else []
        )

        self.layout_combo = QComboBox()
        for name in available_layouts:
            self.layout_combo.addItem(name, name)
        if override is not None:
            idx = self.layout_combo.findData(override.layout)
            if idx < 0:
                self.layout_combo.addItem(override.layout, override.layout)
                idx = self.layout_combo.findData(override.layout)
            self.layout_combo.setCurrentIndex(idx)

        self.entries_view = QTableView(self)
        self.entries_view.setAccessibleName(self.tr("Override entries"))
        self.entries_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.entries_view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.entries_view.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        fit_columns_to_text(self.entries_view)
        self.entries_view.verticalHeader().setVisible(False)
        self._model = LayoutEntriesModel(self._entries)
        self.entries_view.setModel(self._model)
        self.entries_view.doubleClicked.connect(lambda _i: self._on_edit())

        self.add_button = QPushButton(self.tr("Add entry"))
        self.edit_button = QPushButton(self.tr("Edit"))
        self.delete_button = QPushButton(self.tr("Delete"))
        self.add_button.clicked.connect(self._on_add)
        self.edit_button.clicked.connect(self._on_edit)
        self.delete_button.clicked.connect(self._on_delete)

        buttons_row = QHBoxLayout()
        buttons_row.addWidget(self.add_button)
        buttons_row.addWidget(self.edit_button)
        buttons_row.addWidget(self.delete_button)
        buttons_row.addStretch(1)

        ok_cancel = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        ok_cancel.accepted.connect(self.accept)
        ok_cancel.rejected.connect(self.reject)
        if self.layout_combo.count() == 0:
            # An override applies to a layout; with none to pick, OK would
            # save one naming no layout, which the loader refuses.
            ok_button = ok_cancel.button(QDialogButtonBox.StandardButton.Ok)
            ok_button.setEnabled(False)
            ok_button.setToolTip(
                self.tr("Add a layout on the Layouts page first.")
            )

        form = QFormLayout()
        form.addRow(self.tr("Layout:"), self.layout_combo)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addWidget(QLabel(self.tr("Override entries:")))
        root.addWidget(self.entries_view, 1)
        root.addLayout(buttons_row)
        root.addWidget(ok_cancel)

    def set_connected_outputs(self, connected: frozenset[str] | None) -> None:
        """Take the monitors connected now, for the next entry editor."""
        self._connected_outputs = connected

    def _selected_row(self) -> int | None:
        sel = self.entries_view.selectionModel()
        rows = [i.row() for i in sel.selectedRows()]
        return rows[0] if rows else None

    def _on_add(self) -> None:
        entry = edited_value(
            EntryEditorDialog(
                None,
                user_snaps=self._user_snaps,
                connected_outputs=self._connected_outputs,
                parent=self,
            )
        )
        if entry is not None:
            self._entries.append(entry)
            self._model.set_entries(self._entries)

    def _on_edit(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        entry = edited_value(
            EntryEditorDialog(
                self._entries[row],
                user_snaps=self._user_snaps,
                connected_outputs=self._connected_outputs,
                parent=self,
            )
        )
        if entry is not None:
            self._entries[row] = entry
            self._model.set_entries(self._entries)

    def _on_delete(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        del self._entries[row]
        self._model.set_entries(self._entries)

    def value(self) -> ProfileOverride:
        return ProfileOverride(
            layout=self.layout_combo.currentData(),
            windows=tuple(self._entries),
        )
