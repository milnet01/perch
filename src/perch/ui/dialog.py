"""Config dialog — QListWidget sidebar + QStackedWidget pages.

Layout per ``docs/08-ui.md`` §Config dialog. Pages:

* General — the four toggles / combo edit-and-save round-trip.
* Windows — live table of currently-open windows the active backend
  reports, with "Save as last-seen" / "Forget last-seen" actions that
  mutate :class:`~perch.core.state_store.StateStore`.
* Rules — add, edit, delete and reorder over :class:`RulesModel`, with the
  rule editor, the dry-run toggle and the Rules trace.
* Layouts — per-layout entry editor using ``MatchEditor`` +
  ``GeometryEditor``.
* Profiles — per-profile topology + overrides editor reusing the
  layout-entry editor.
* Hotkeys — live :class:`HotkeyEdit` per snap, built-in and user-defined;
  persists to ``config.toml``, and the app re-registers them once the save
  lands.
* Exclusions — drag-reorder + delete.
* Import / Export — file-picker based config transfer with a dry-run
  diff panel.

Save path: the dialog holds the tomlkit :class:`TOMLDocument` parsed from
``config.toml`` at open time and mutates it via :mod:`perch.config.edit`.
``writer.write_document`` then performs the atomic-replace recipe. The
user's comments survive.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

import shiboken6
from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractTableModel,
    QCoreApplication,
    QItemSelection,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QFontDatabase, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from perch import hostenv, paths
from perch.backend.base import WindowBackend
from perch.backend.types import (
    DesktopIndex,
    Geometry,
    OutputName,
    WindowId,
    WindowInfo,
)
from perch.config import Config
from perch.config.edit import (
    ConfigEditError,
    add_layout,
    add_layout_entry,
    add_rule,
    apply_general,
    delete_exclusion,
    delete_layout,
    delete_layout_entry,
    delete_rule,
    rename_layout,
    reorder_exclusions,
    reorder_rules,
    set_layout_description,
    update_rule,
)
from perch.config.schema import VALID_THEMES, GeneralSettings
from perch.config.writer import document_digest, load_document, write_document
from perch.core.engine import ApplyActionDecision, RestoreLastSeen
from perch.core.identity import compute_identity
from perch.core.layouts import Layout, LayoutEntry
from perch.core.profiles import Profile, ProfileOverride, compute_topology_key
from perch.core.reducer import TOPOLOGY_DEBOUNCE_SECONDS, TRACE_LENGTH, TraceEntry
from perch.core.rules import Rule
from perch.core.state_store import StateStore

from .entry_editor import EntryEditorDialog
from .onboarding import run_setup_wizard
from .plain_text import as_plain
from .rule_editor import RuleEditorDialog
from .rules_model import RulesModel, summarise_apply, summarise_match
from .sni_probe import is_gnome_wayland, sni_host_available
from .tray import BUILTIN_SNAP_MENU_ITEMS
from .widgets import HotkeyEdit
from .windows_model import WindowsTableModel

log = logging.getLogger(__name__)


# ── Section identifiers (stable strings, used by the tray intent) ───────

SECTION_GENERAL = "general"
SECTION_WINDOWS = "windows"
SECTION_RULES = "rules"
SECTION_LAYOUTS = "layouts"
SECTION_PROFILES = "profiles"
SECTION_HOTKEYS = "hotkeys"
SECTION_EXCLUSIONS = "exclusions"
SECTION_IMPORT_EXPORT = "import_export"

SECTION_ORDER: tuple[str, ...] = (
    SECTION_GENERAL,
    SECTION_WINDOWS,
    SECTION_RULES,
    SECTION_LAYOUTS,
    SECTION_PROFILES,
    SECTION_HOTKEYS,
    SECTION_EXCLUSIONS,
    SECTION_IMPORT_EXPORT,
)


def _section_label(section: str) -> str:
    """Translated display label for a sidebar row."""
    context = "perch.ui.dialog"
    labels = {
        SECTION_GENERAL: QCoreApplication.translate(context, "General"),
        SECTION_WINDOWS: QCoreApplication.translate(context, "Windows"),
        SECTION_RULES: QCoreApplication.translate(context, "Rules"),
        SECTION_LAYOUTS: QCoreApplication.translate(context, "Layouts"),
        SECTION_PROFILES: QCoreApplication.translate(context, "Profiles"),
        SECTION_HOTKEYS: QCoreApplication.translate(context, "Hotkeys"),
        SECTION_EXCLUSIONS: QCoreApplication.translate(context, "Exclusions"),
        SECTION_IMPORT_EXPORT: QCoreApplication.translate(
            context, "Import / Export"
        ),
    }
    return labels[section]


def _fit_columns_to_text(view: QTableView) -> None:
    """Size every column to its text; the last one takes the spare width.

    Qt's default leaves each column 100 px wide, which cut identities,
    rule names and geometries off at any ordinary font size (PERC-0087).
    """
    header = _FittingHeader(view)
    view.setHorizontalHeader(header)  # takes the view's model, if it has one
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setStretchLastSection(True)


class _FittingHeader(QHeaderView):
    """A horizontal header that re-fits its columns when the model changes.

    Qt sizes ResizeToContents columns when the header lays out, not when the
    model changes: a rule added or edited later kept the old, narrower
    widths. The view calls :meth:`setModel` on its header whenever it gets a
    model, so the signals follow every model the view is given, before or
    after this header is installed. Connections to a header method end when
    the header is deleted.
    """

    def __init__(self, view: QTableView) -> None:
        super().__init__(Qt.Orientation.Horizontal, view)
        self._watched: QAbstractItemModel | None = None

    def setModel(self, model: QAbstractItemModel | None) -> None:
        old = self._watched
        if old is not None:
            for signal in _refit_signals(old):
                signal.disconnect(self.refit)
        super().setModel(model)
        self._watched = model
        if model is not None:
            for signal in _refit_signals(model):
                signal.connect(self.refit)

    def refit(self, *_: object) -> None:
        self.resizeSections()


def _refit_signals(model: QAbstractItemModel) -> tuple[Any, ...]:
    return (
        model.rowsInserted,
        model.rowsRemoved,
        model.dataChanged,
        model.modelReset,
    )


# ── Working state held across edits ─────────────────────────────────────

@dataclass
class _DialogState:
    """Mutable state the dialog edits; committed to disk on Apply/OK."""

    config: Config
    document: Any  # tomlkit TOMLDocument; Any to keep this module test-importable
    # Tuple of the rules as they exist at open time (re-based after each
    # save). The Rules page diffs against it to find what changed.
    original_rules: tuple[Rule, ...] = ()

    def __post_init__(self) -> None:
        self.original_rules = tuple(self.config.rules)


# ── Section pages ───────────────────────────────────────────────────────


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
        self, state: _DialogState, parent: QWidget | None = None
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


class WindowsPage(QWidget):
    """Live table of currently-open windows + last-seen actions.

    The backend's four lifecycle signals (``window_opened`` / ``_closed``
    / ``_changed`` / ``geometry_changed``) drive a
    :class:`WindowsTableModel`; ``backend.list_windows()`` seeds it when
    the page first becomes visible.

    Two row actions mutate :class:`StateStore`:

    * **Save as last-seen** — record the current geometry/monitor/desktop
      under the window's identity so the next reopen restores here.
    * **Forget last-seen** — drop the identity from ``state.json``.

    Both actions are held on the page and shown in the table at once;
    Apply/OK hands them to the store, and Cancel drops them with the
    store untouched. Neither writes config.toml, so ``writes_document``
    is false and a save with only this page dirty leaves that file alone.
    """

    writes_document = False

    def __init__(
        self,
        backend: WindowBackend | None,
        state_store: StateStore | None,
        config: Config | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._state_store = state_store
        # Live user-snap table, so the preset combo reflects the user's
        # named presets alongside the built-ins. When ``config`` is None
        # (tests) only the built-ins show.
        self._user_snaps: dict[str, Any] = (
            dict(config.snaps) if config is not None else {}
        )
        self._outputs_cache: dict[str, Any] = {}
        self._dirty = False
        # Last-seen actions waiting for Apply/OK, by identity: the
        # (geometry, monitor, desktop) to record, or None to forget.
        self._pending: dict[
            str, tuple[Geometry, OutputName, DesktopIndex] | None
        ] = {}
        self._apply_tasks: set[asyncio.Task[None]] = set()
        # A window to select once it is listed (select_window before the
        # first listing has arrived).
        self._wanted: WindowId | None = None

        layout = QVBoxLayout(self)

        if backend is None or state_store is None:
            # Null-wiring path — only hit by tests that don't pass these.
            # The production ``ConfigDialog`` always passes both.
            label = QLabel(
                self.tr(
                    "No backend attached; the Windows pane is inactive."
                )
            )
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)
            layout.addWidget(label)
            self.model: WindowsTableModel | None = None
            self.view: QTableView | None = None
            self.preset_combo: QComboBox | None = None
            self.apply_preset_button: QPushButton | None = None
            return

        self.model = WindowsTableModel(
            has_last_seen=self._has_last_seen, parent=self
        )

        self.view = QTableView(self)
        self.view.setAccessibleName(self.tr("Managed windows"))
        self.view.setAccessibleDescription(
            self.tr(
                "Live list of windows Perch is tracking. Select a row "
                "and use the buttons below to save or forget the "
                "remembered geometry for that window's identity."
            )
        )
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.view.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        _fit_columns_to_text(self.view)
        self.view.verticalHeader().setVisible(False)

        hint = QLabel(
            self.tr(
                "Windows tracked by the active backend. Pick a preset "
                "below and click Apply preset to resize/reposition the "
                "selected window. Save as last-seen records the current "
                "geometry so Perch restores it on next open."
            )
        )
        hint.setWordWrap(True)

        # Preset row: [preset combo] [Apply preset]
        self.preset_combo = QComboBox(self)
        self._populate_presets()

        self.apply_preset_button = QPushButton(self.tr("Apply preset"))
        self.apply_preset_button.setEnabled(False)
        self.apply_preset_button.clicked.connect(self._on_apply_preset)

        preset_row = QHBoxLayout()
        preset_label = QLabel(self.tr("&Preset:"))
        preset_label.setBuddy(self.preset_combo)
        preset_row.addWidget(preset_label)
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(self.apply_preset_button)

        self.save_button = QPushButton(self.tr("Save as last-seen"))
        self.forget_button = QPushButton(self.tr("Forget last-seen"))
        self.save_button.setEnabled(False)
        self.forget_button.setEnabled(False)
        self.save_button.clicked.connect(self._on_save_clicked)
        self.forget_button.clicked.connect(self._on_forget_clicked)

        self.view.selectionModel().selectionChanged.connect(
            lambda *_: self._update_button_state()
        )
        self.view.selectionModel().selectionChanged.connect(self._drop_wanted)

        buttons_row = QHBoxLayout()
        buttons_row.addWidget(self.save_button)
        buttons_row.addWidget(self.forget_button)
        buttons_row.addStretch(1)

        layout.addWidget(hint)
        layout.addWidget(self.view, 1)
        layout.addLayout(preset_row)
        layout.addLayout(buttons_row)

        # Wire live events. ``window_opened`` and ``window_changed`` both
        # deliver a full ``WindowInfo``; the model's ``upsert`` handles
        # both uniformly. ``geometry_changed`` is a narrower update we
        # apply in place so scroll/selection stay put.
        backend.window_opened.connect(self._on_window_opened)
        backend.window_changed.connect(self._on_window_changed)
        backend.window_closed.connect(self._on_window_closed)
        backend.geometry_changed.connect(self._on_geometry_changed)

        # Seed the model from the backend's current snapshot.
        self._seed_initial_windows()

    # ── Initial seed ────────────────────────────────────────────────────
    def _seed_initial_windows(self) -> None:
        """Populate the model from ``backend.list_windows()``.

        Scheduled on the running asyncio loop (qasync in the live app).
        A failure here is logged but not fatal — live backend events
        still populate the table going forward. Tests that construct
        the page without a running loop skip the seed path and rely on
        ``window_opened`` signals to fill the table, matching the
        production behaviour for windows that open after dialog load.
        """
        if self._backend is None or self.model is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _seed() -> None:
            assert self._backend is not None
            assert self.model is not None
            try:
                windows = await self._backend.list_windows()
            except Exception:
                log.exception("WindowsPage: list_windows() failed")
                return
            self.model.set_windows(windows)
            self._select_wanted()

        self._seed_task: asyncio.Task[None] = loop.create_task(_seed())

    # ── Event handlers (backend → model) ────────────────────────────────
    def _on_window_opened(self, info: WindowInfo) -> None:
        if self.model is not None:
            self.model.upsert(info)
            self._select_wanted()

    def select_window(self, window_id: WindowId) -> None:
        """Select ``window_id``'s row, now or as soon as it is listed."""
        self._wanted = window_id
        self._select_wanted()

    def _select_wanted(self) -> None:
        if self._wanted is None or self.model is None or self.view is None:
            return
        for row in range(self.model.rowCount()):
            info = self.model.window_at(row)
            if info is not None and info.id == self._wanted:
                self._wanted = None
                self.view.selectRow(row)
                self.view.scrollTo(self.model.index(row, 0))
                return

    def _drop_wanted(self, selected: QItemSelection, *_: object) -> None:
        """The user selected a row: a window still to come must not take the
        selection back. _select_wanted clears the wish before it selects, so
        only the user's own selection reaches this with a wish pending."""
        if not selected.isEmpty():
            self._wanted = None

    def _on_window_changed(self, info: WindowInfo) -> None:
        if self.model is not None:
            self.model.upsert(info)

    def _on_window_closed(self, wid: WindowId) -> None:
        if self.model is not None:
            self.model.remove(wid)

    def _on_geometry_changed(
        self,
        wid: WindowId,
        geom: Geometry,
        monitor: OutputName,
        desktop: DesktopIndex,
    ) -> None:
        if self.model is not None:
            self.model.update_geometry(wid, geom, monitor, desktop)

    # ── Button actions ──────────────────────────────────────────────────
    def _current_window(self) -> WindowInfo | None:
        if self.model is None or self.view is None:
            return None
        rows = [i.row() for i in self.view.selectionModel().selectedRows()]
        if not rows:
            return None
        return self.model.window_at(rows[0])

    def _update_button_state(self) -> None:
        if self._state_store is None:
            return
        info = self._current_window()
        if info is None:
            self.save_button.setEnabled(False)
            self.forget_button.setEnabled(False)
            if self.apply_preset_button is not None:
                self.apply_preset_button.setEnabled(False)
            return
        self.save_button.setEnabled(True)
        self.forget_button.setEnabled(
            self._has_last_seen(compute_identity(info))
        )
        if self.apply_preset_button is not None:
            self.apply_preset_button.setEnabled(True)

    # ── Preset handling ─────────────────────────────────────────────────
    def _populate_presets(self) -> None:
        """Fill the preset combo with built-ins + user [snaps] entries.

        Each item's ``userData`` is the preset's name (str) so the apply
        path round-trips through :class:`PresetGeometry`. User snaps are
        suffixed with "(snap)" so the user can tell them apart from the
        built-in rectangles.
        """
        if self.preset_combo is None:
            return
        from perch.core.actions import BUILTIN_PRESETS

        self.preset_combo.clear()
        labels = {
            preset_id: QCoreApplication.translate("perch.ui.tray", label)
            for preset_id, label in BUILTIN_SNAP_MENU_ITEMS
        }
        for name in BUILTIN_PRESETS:
            self.preset_combo.addItem(labels.get(name, name), name)
        for name in self._user_snaps:
            self.preset_combo.addItem(
                self.tr("{name} (snap)").format(name=name), name
            )

    def _on_apply_preset(self) -> None:
        """Resolve the selected preset against the selected window and apply.

        Runs through :func:`perch.core.resolver.resolve_action`, so the
        same percent→pixel math that the rules engine uses serves the
        dialog too. Failure (unknown output, missing snap, backend
        error) surfaces a ``QMessageBox.warning`` with the specific
        problem — the user gets a real diagnostic rather than silent
        no-op.
        """
        if self._backend is None or self.preset_combo is None:
            return
        info = self._current_window()
        if info is None:
            return
        preset_name = self.preset_combo.currentData()
        if not preset_name:
            return

        from perch.core.actions import ApplyAction, PresetGeometry
        from perch.core.resolver import ResolveError, resolve_action

        async def _apply() -> None:
            assert self._backend is not None  # narrowed above; re-assert for mypy
            try:
                outputs = await self._backend.list_outputs()
            except Exception as exc:
                log.exception("WindowsPage: list_outputs() failed")
                QMessageBox.warning(
                    self,
                    self.tr("Apply preset failed"),
                    as_plain(
                        self.tr("Could not read outputs: {err}").format(
                            err=str(exc)
                        )
                    ),
                )
                return
            action = ApplyAction(geometry=PresetGeometry(preset_name))
            try:
                placement = resolve_action(
                    action, info, outputs, self._user_snaps
                )
            except ResolveError as exc:
                QMessageBox.warning(
                    self,
                    self.tr("Apply preset failed"),
                    as_plain(str(exc)),
                )
                return
            except Exception as exc:
                # Anything else would end the task with the error unseen.
                log.exception("WindowsPage: resolving the preset failed")
                QMessageBox.warning(
                    self,
                    self.tr("Apply preset failed"),
                    as_plain(str(exc)),
                )
                return
            if placement.geometry is None or placement.monitor is None:
                QMessageBox.warning(
                    self,
                    self.tr("Apply preset failed"),
                    self.tr("Preset resolved to an empty placement."),
                )
                return
            try:
                await self._backend.set_geometry(
                    info.id, placement.geometry, placement.monitor
                )
            except Exception as exc:
                log.exception("WindowsPage: set_geometry failed")
                QMessageBox.warning(
                    self,
                    self.tr("Apply preset failed"),
                    as_plain(
                        self.tr("Backend rejected set_geometry: {err}").format(
                            err=str(exc)
                        )
                    ),
                )

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        # Held on the page: asyncio keeps only a weak reference to a task,
        # so a discarded one can be collected mid-await and the window
        # never moves. A set, so a second click does not drop the first.
        task = loop.create_task(_apply())
        self._apply_tasks.add(task)
        task.add_done_callback(self._apply_tasks.discard)

    def _has_last_seen(self, identity: str) -> bool:
        """Whether ``identity`` has a last-seen entry, pending actions included."""
        if identity in self._pending:
            return self._pending[identity] is not None
        return (
            self._state_store is not None
            and self._state_store.get_last_seen(identity) is not None
        )

    def _on_save_clicked(self) -> None:
        info = self._current_window()
        if info is None:
            return
        self._queue(
            compute_identity(info), (info.geometry, info.monitor, info.desktop)
        )

    def _on_forget_clicked(self) -> None:
        info = self._current_window()
        if info is None:
            return
        self._queue(compute_identity(info), None)

    def _queue(
        self,
        identity: str,
        action: tuple[Geometry, OutputName, DesktopIndex] | None,
    ) -> None:
        if self.model is None:
            return
        self._pending[identity] = action
        self._dirty = True
        self.model.refresh_last_seen()
        self._update_button_state()

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        """``True`` when there are pending state-store mutations to flush."""
        return self._dirty

    def commit(self) -> None:
        """Hand the held actions to the ``StateStore`` and schedule a flush.

        The store owns atomic write + debounce; here we only trip
        ``mark_dirty`` so the next loop tick (or clean shutdown) writes.
        A failure mid-flush is surfaced via the store's own log, not
        here — the dialog considers the commit successful once the
        mutation is scheduled. Recording or forgetting twice is harmless,
        so a commit repeated after a failed save does no damage.
        """
        if not self._dirty or self._state_store is None:
            return
        for identity, action in self._pending.items():
            if action is None:
                self._state_store.forget_window(identity)
            else:
                self._state_store.record_window(identity, *action)
        self._state_store.mark_dirty()

    def mark_committed(self) -> None:
        self._dirty = False
        self._pending.clear()


_DELETE_KEYS = frozenset({int(Qt.Key.Key_Delete), int(Qt.Key.Key_Backspace)})


class _DeleteKeyTableView(QTableView):
    """``QTableView`` that invokes a callback on Delete / Backspace.

    The plain ``QTableView.keyPressEvent`` swallows Delete (it tries to
    clear the current cell via the item-delegate edit pipeline), so a
    module-scoped ``QShortcut`` with ``WidgetWithChildrenShortcut``
    context doesn't fire reliably. Overriding ``keyPressEvent`` reaches
    the event before the built-in handler and keeps the keyboard idiom
    consistent with :class:`_DeleteKeyListWidget`.

    Ctrl+Up / Ctrl+Down call ``on_move`` with -1 / +1, so a list that
    reorders by drag can be reordered from the keyboard too. Return / Enter
    call ``on_enter`` when given: the view's ``activated`` signal fires on a
    single click on some styles, so it cannot stand for "open the editor".
    """

    def __init__(
        self,
        on_delete: Callable[[], None],
        parent: QWidget | None = None,
        on_move: Callable[[int], None] | None = None,
        on_enter: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_delete = on_delete
        self._on_move = on_move
        self._on_enter = on_enter

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if _handle_list_key(event, self._on_delete, self._on_move):
            return
        if (
            self._on_enter is not None
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() in (
                Qt.KeyboardModifier.NoModifier,
                Qt.KeyboardModifier.KeypadModifier,
            )
        ):
            self._on_enter()
            event.accept()
            return
        super().keyPressEvent(event)


class _DeleteKeyListWidget(QListWidget):
    """``QListWidget`` counterpart for :class:`_DeleteKeyTableView`."""

    def __init__(
        self,
        on_delete: Callable[[], None],
        parent: QWidget | None = None,
        on_move: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_delete = on_delete
        self._on_move = on_move

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if _handle_list_key(event, self._on_delete, self._on_move):
            return
        super().keyPressEvent(event)


def _handle_list_key(
    event: QKeyEvent,
    on_delete: Callable[[], None],
    on_move: Callable[[int], None] | None,
) -> bool:
    """Run the Delete or Ctrl+Up/Down action for ``event``; True if handled."""
    key = int(event.key())
    if key in _DELETE_KEYS:
        on_delete()
    elif (
        on_move is not None
        and event.modifiers() == Qt.KeyboardModifier.ControlModifier
        and key in (int(Qt.Key.Key_Up), int(Qt.Key.Key_Down))
    ):
        on_move(-1 if key == int(Qt.Key.Key_Up) else 1)
    else:
        return False
    event.accept()
    return True


def _move_buttons(
    parent: QWidget, on_move: Callable[[int], None]
) -> tuple[QPushButton, QPushButton]:
    """Move up / Move down buttons calling ``on_move(-1)`` / ``on_move(+1)``."""
    up = QPushButton(parent.tr("Move up"), parent)
    down = QPushButton(parent.tr("Move down"), parent)
    up.setToolTip(parent.tr("Ctrl+Up"))
    down.setToolTip(parent.tr("Ctrl+Down"))
    up.clicked.connect(lambda: on_move(-1))
    down.clicked.connect(lambda: on_move(1))
    return up, down


class RulesTrace(Protocol):
    """What the Rules page needs from the running reducer.

    :class:`~perch.core.reducer.Reducer` provides it; the page is given
    one only when Perch is running (not in tests or UI-only mode).
    """

    dry_run: bool

    @property
    def trace(self) -> Iterable[TraceEntry]: ...

    @property
    def trace_listeners(self) -> list[Callable[[TraceEntry], None]]: ...


class RulesPage(QWidget):
    """Rules table: add, edit, delete and reorder; dry run and the Rules trace.

    Per ``docs/08-ui.md`` §Sections, Rules. Add and Edit (or a double-click)
    open :class:`RuleEditorDialog`. The dry-run toggle and the trace panel
    talk to the running reducer through :class:`RulesTrace`; without one
    they are disabled with a note.
    """

    def __init__(
        self,
        state: _DialogState,
        parent: QWidget | None = None,
        *,
        rules_trace: RulesTrace | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._trace_source = rules_trace

        self.model = RulesModel(state.config.rules, self)

        self.view = _DeleteKeyTableView(
            self._on_delete_clicked,
            self,
            on_move=self._on_move,
            on_enter=self._on_edit_clicked,
        )
        self.view.setAccessibleName(self.tr("Rules table"))
        self.view.setAccessibleDescription(
            self.tr(
                "Rules in evaluation order. Press Enter or double-click a "
                "rule, or use Edit, to change it. Use Delete or Backspace to "
                "remove the "
                "selected rule, and Ctrl+Up or Ctrl+Down to move it."
            )
        )
        self.view.setModel(self.model)
        self.view.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        # InternalMove must not overwrite target rows — per docs/08-ui.md
        # §Rules and the research notes from the drag-reorder spike.
        self.view.setDragDropOverwriteMode(False)
        self.view.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.verticalHeader().setSectionsMovable(False)
        _fit_columns_to_text(self.view)
        self.view.doubleClicked.connect(lambda index: self._edit_row(index.row()))

        self.add_button = QPushButton(self.tr("Add rule…"))
        self.add_button.clicked.connect(self._on_add_clicked)
        self.edit_button = QPushButton(self.tr("Edit…"))
        self.edit_button.clicked.connect(self._on_edit_clicked)
        self.delete_button = QPushButton(self.tr("Delete rule"))
        self.delete_button.clicked.connect(self._on_delete_clicked)
        self.up_button, self.down_button = _move_buttons(self, self._on_move)
        self.view.selectionModel().selectionChanged.connect(
            lambda *_: self._update_buttons()
        )
        # A drag moves the selected row without changing the selection.
        self.model.rowsMoved.connect(lambda *_: self._update_buttons())
        self._update_buttons()

        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.up_button)
        buttons.addWidget(self.down_button)
        buttons.addStretch(1)

        # ── Dry run and the Rules trace ────────────────────────────────
        self.dry_run_check = QCheckBox(
            self.tr("Dry run: show what rules would do, without moving windows")
        )
        self.trace_toggle = QToolButton(self)
        self.trace_toggle.setText(self.tr("Rules trace"))
        self.trace_toggle.setCheckable(True)
        self.trace_toggle.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.trace_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.trace_toggle.toggled.connect(self._show_trace)

        self.trace_table = QTableWidget(0, 4, self)
        self.trace_table.setHorizontalHeaderLabels(
            [self.tr("Time"), self.tr("Window"), self.tr("Chosen by"), self.tr("Decision")]
        )
        self.trace_table.setAccessibleName(self.tr("Rules trace table"))
        self.trace_table.setAccessibleDescription(
            self.tr(
                "The last {count} times Perch checked a window against the "
                "rules, newest first."
            ).format(count=TRACE_LENGTH)
        )
        self.trace_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.trace_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.trace_table.verticalHeader().setVisible(False)
        _fit_columns_to_text(self.trace_table)
        self._show_trace(False)  # hidden; the toggle's text and name say so

        self.trace_note = QLabel(
            self.tr("Dry run and the Rules trace work only while Perch is running.")
        )
        self.trace_note.setWordWrap(True)

        if rules_trace is None:
            self.dry_run_check.setEnabled(False)
            self.trace_toggle.setEnabled(False)
        else:
            self.trace_note.setVisible(False)
            self.dry_run_check.setChecked(rules_trace.dry_run)
            for entry in rules_trace.trace:
                self._add_trace_row(entry)
            rules_trace.trace_listeners.append(self._add_trace_row)
        self.dry_run_check.toggled.connect(self._on_dry_run_toggled)

        layout = QVBoxLayout(self)
        hint = QLabel(
            self.tr(
                "Rules are evaluated top-to-bottom; first match wins. Drag "
                "a row, or use Move up and Move down, to change the order."
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(self.view, 2)
        layout.addLayout(buttons)
        layout.addWidget(self.dry_run_check)
        layout.addWidget(self.trace_toggle)
        layout.addWidget(self.trace_table, 1)
        layout.addWidget(self.trace_note)

    def _selected_row(self) -> int | None:
        rows = [i.row() for i in self.view.selectionModel().selectedRows()]
        return rows[0] if rows else None

    def _update_buttons(self) -> None:
        row = self._selected_row()
        self.edit_button.setEnabled(row is not None)
        self.delete_button.setEnabled(row is not None)
        self.up_button.setEnabled(row is not None and row > 0)
        self.down_button.setEnabled(
            row is not None and row < self.model.rowCount() - 1
        )

    # ── Add / edit ──────────────────────────────────────────────────────
    def _run_editor(self, rule: Rule | None) -> Rule | None:
        """Open the rule editor on ``rule`` (None: a new rule).

        Returns the accepted rule, or None when the user cancelled.
        """
        config = self._state.config
        dialog = RuleEditorDialog(
            rule,
            profiles=[p.name for p in config.profiles],
            layouts=list(config.layouts),
            user_snaps=tuple(config.snaps),
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.value()
        return None

    def _on_add_clicked(self) -> None:
        rule = self._run_editor(None)
        if rule is None:
            return
        row = self.model.add_rule(rule)
        self.view.selectRow(row)
        self._update_buttons()

    def _on_edit_clicked(self) -> None:
        row = self._selected_row()
        if row is not None:
            self._edit_row(row)

    def _edit_row(self, row: int) -> None:
        if not 0 <= row < self.model.rowCount():
            return
        rule = self._run_editor(self.model.rules()[row])
        if rule is not None:
            self.model.replace_rule(row, rule)

    def _on_delete_clicked(self) -> None:
        rows = [i.row() for i in self.view.selectionModel().selectedRows()]
        if not rows:
            return
        # One row at a time under SingleSelection, but deleting from high
        # to low protects against index shift if this ever relaxes.
        for row in sorted(rows, reverse=True):
            self.model.remove_rule(row)
        self._update_buttons()

    def _on_move(self, delta: int) -> None:
        row = self._selected_row()
        if row is None or not 0 <= row + delta < self.model.rowCount():
            return
        # moveRows takes the destination before the move, so moving down
        # one row means "before the row after next".
        dest = row + delta if delta < 0 else row + delta + 1
        self.model.moveRows(QModelIndex(), row, 1, QModelIndex(), dest)
        self.view.selectRow(row + delta)
        self._update_buttons()

    # ── Dry run and the Rules trace ─────────────────────────────────────
    def _on_dry_run_toggled(self, checked: bool) -> None:
        if self._trace_source is None:
            return
        self._trace_source.dry_run = checked
        if checked:
            # Show the trace, where dry run's effect is visible.
            self.trace_toggle.setChecked(True)

    def _show_trace(self, shown: bool) -> None:
        self.trace_table.setVisible(shown)
        self.trace_toggle.setArrowType(
            Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow
        )
        # The text says what a press does, so a screen reader announces
        # the state with the name.
        text = self.tr("Hide rules trace") if shown else self.tr("Show rules trace")
        self.trace_toggle.setText(text)
        self.trace_toggle.setAccessibleName(text)

    def _add_trace_row(self, entry: TraceEntry) -> None:
        """Put ``entry`` at the top of the trace, keeping the last TRACE_LENGTH."""
        table = self.trace_table
        table.insertRow(0)
        for column, text in enumerate(self._trace_texts(entry)):
            table.setItem(0, column, QTableWidgetItem(text))
        while table.rowCount() > TRACE_LENGTH:
            table.removeRow(table.rowCount() - 1)

    def _trace_texts(self, entry: TraceEntry) -> tuple[str, str, str, str]:
        """Time, window, chosen-by and decision text for one trace row."""
        when = entry.when.astimezone().strftime("%H:%M:%S")
        window = (
            self.tr('{identity} — "{title}"').format(
                identity=entry.identity, title=entry.title
            )
            if entry.title
            else entry.identity
        )
        decision = entry.decision
        if isinstance(decision, ApplyActionDecision):
            chosen = self._source_text(decision.source)
            action = summarise_apply(decision.action)
            # Pause wins: a paused Perch applies nothing, dry run or not.
            if entry.paused:
                outcome = self.tr("Not applied: Perch is paused")
            elif entry.dry_run:
                outcome = self.tr("Would apply {action} (dry run)").format(
                    action=action
                )
            else:
                outcome = self.tr("Apply {action}").format(action=action)
        elif isinstance(decision, RestoreLastSeen):
            chosen = self.tr("Last position")
            outcome = (
                self.tr("Not restored: Perch is paused")
                if entry.paused
                else self.tr("Restore last position")
            )
        else:
            chosen = self._source_text(decision.source)
            outcome = self.tr("Leave alone")
        return when, window, chosen, outcome

    def _source_text(self, source: str) -> str:
        """A decision source (engine.py) in words."""
        kind, _, name = source.partition(":")
        if kind == "rule":
            if name.startswith("[") and name.endswith("]") and name[1:-1].isdigit():
                # The running config's position, which can differ from the
                # table's rows while edits are unsaved.
                return self.tr("Unnamed rule {number} in the saved file").format(
                    number=int(name[1:-1]) + 1
                )
            return self.tr("Rule: {name}").format(name=name)
        if kind == "layout":
            return self.tr("Layout: {name}").format(name=name)
        return {
            "builtin-exclusion": self.tr("Never managed (system window)"),
            "user-exclusion": self.tr("Excluded"),
            "no-match": self.tr("Nothing matched"),
        }.get(source, source)

    def release_trace(self) -> None:
        """Turn dry run off and stop listening (the dialog is closing).

        Dry run is never left on behind a closed dialog: Perch would go on
        not placing windows with nothing on screen saying why.
        """
        source = self._trace_source
        if source is None:
            return
        source.dry_run = False
        with contextlib.suppress(ValueError):
            source.trace_listeners.remove(self._add_trace_row)
        self._trace_source = None
        self.dry_run_check.blockSignals(True)
        self.dry_run_check.setChecked(False)
        self.dry_run_check.blockSignals(False)
        self.dry_run_check.setEnabled(False)

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        return tuple(self.model.rules()) != self._state.original_rules

    def commit(self) -> None:
        """Replay edits, deletes, adds and the final order onto the document.

        Each row knows the file entry it came from (:meth:`RulesModel.origins`),
        so a rule the user did not touch is never rewritten and keeps its
        comments:

        1. An edited rule is rewritten in place, at its original index.
        2. Deleted rules are dropped, highest index first.
        3. Added rules are appended, in row order.
        4. The array is put in the table's order.
        """
        current = self.model.rules()
        originals = self._state.original_rules
        if current == originals:
            return
        document = self._state.document
        origins = self.model.origins()

        for rule, origin in zip(current, origins, strict=True):
            if origin is not None and rule != originals[origin]:
                update_rule(document, origin, rule)

        kept = {origin for origin in origins if origin is not None}
        for index in sorted(set(range(len(originals))) - kept, reverse=True):
            delete_rule(document, index)

        # Where each kept rule sits once the deletes have compacted the array.
        compacted = {
            origin: i for i, origin in enumerate(sorted(kept))
        }
        order: list[int] = []
        appended = len(kept)
        for rule, origin in zip(current, origins, strict=True):
            if origin is None:
                add_rule(document, rule)
                order.append(appended)
                appended += 1
            else:
                order.append(compacted[origin])
        if order != list(range(len(order))):
            reorder_rules(document, order)

    def mark_committed(self) -> None:
        """Freeze the committed rules as the next baseline.

        Without this the page stays dirty after a successful Apply, and the
        next commit replays the same edits against the new file: an added
        rule is added twice, and a delete addresses a rule the user never
        touched. The rows' origins re-base with it.
        """
        self._state.original_rules = tuple(self.model.rules())
        self.model.rebase()


class ExclusionsPage(QWidget):
    """Exclusions list — drag-reorder + delete for M3.b."""

    def __init__(
        self, state: _DialogState, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._original = tuple(state.config.exclusions)
        # Working copy is a plain list of indices into the original —
        # reorder by shuffling indices; delete removes one.
        self._order: list[int] = list(range(len(self._original)))

        self.list = _DeleteKeyListWidget(
            self._on_delete_clicked, self, on_move=self._on_move
        )
        self.list.setAccessibleName(self.tr("Exclusion patterns"))
        self.list.setAccessibleDescription(
            self.tr(
                "Windows matching any pattern are ignored by Perch. Use "
                "Delete or Backspace to remove the selected pattern, and "
                "Ctrl+Up or Ctrl+Down to move it."
            )
        )
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._repopulate()
        self.list.model().rowsMoved.connect(self._on_rows_moved)

        self.delete_button = QPushButton(self.tr("Delete pattern"))
        self.delete_button.clicked.connect(self._on_delete_clicked)
        self.up_button, self.down_button = _move_buttons(self, self._on_move)
        self.list.currentRowChanged.connect(lambda _row: self._update_buttons())
        self._update_buttons()

        buttons = QHBoxLayout()
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.up_button)
        buttons.addWidget(self.down_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        hint = QLabel(
            self.tr(
                "Windows matching any of these patterns are ignored by Perch."
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(self.list, 1)
        layout.addLayout(buttons)

    def _repopulate(self) -> None:
        self.list.clear()
        for original_index in self._order:
            pattern = self._original[original_index]
            parts: list[str] = []
            if pattern.catch_all:
                parts.append("catch_all")
            if pattern.app_id:
                parts.append(f"app_id={pattern.app_id}")
            if pattern.wm_class:
                parts.append(f"wm_class={pattern.wm_class}")
            if pattern.title is not None:
                parts.append(f"title=~{pattern.title.pattern}")
            if pattern.types:
                parts.append("type=" + ",".join(t.value for t in pattern.types))
            summary = " ".join(parts) or self.tr("<empty>")
            item = QListWidgetItem(summary)
            # Store the original index so rowsMoved can read back the new
            # order from the list's current rows.
            item.setData(Qt.ItemDataRole.UserRole, original_index)
            self.list.addItem(item)

    def _on_rows_moved(self, *_: Any) -> None:
        self._order = [
            self.list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list.count())
        ]
        self._update_buttons()

    def _update_buttons(self) -> None:
        row = self.list.currentRow()
        self.delete_button.setEnabled(row >= 0)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < self.list.count() - 1)

    def _on_delete_clicked(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        del self._order[row]
        self._repopulate()

    def _on_move(self, delta: int) -> None:
        row = self.list.currentRow()
        if row < 0 or not 0 <= row + delta < len(self._order):
            return
        moved = self._order.pop(row)
        self._order.insert(row + delta, moved)
        self._repopulate()
        self.list.setCurrentRow(row + delta)

    def is_dirty(self) -> bool:
        return self._order != list(range(len(self._original)))

    def commit(self) -> None:
        if not self.is_dirty():
            return
        # Apply deletes relative to the original indices (high-first).
        original_indices = set(range(len(self._original)))
        deleted = sorted(original_indices - set(self._order), reverse=True)
        for idx in deleted:
            delete_exclusion(self._state.document, idx)

        remaining = [i for i in range(len(self._original)) if i not in set(deleted)]
        remap = {orig: new for new, orig in enumerate(remaining)}
        new_order = [remap[i] for i in self._order]
        if new_order and new_order != list(range(len(new_order))):
            reorder_exclusions(self._state.document, new_order)

    def mark_committed(self) -> None:
        """Freeze the surviving exclusions as the next baseline.

        Same defect and same fix as :meth:`RulesPage.mark_committed` — left
        dirty, a second Apply re-deletes the original index, which after the
        first delete addresses a different pattern.
        """
        self._original = tuple(self._original[i] for i in self._order)
        self._order = list(range(len(self._original)))


class LayoutsPage(QWidget):
    """Per-layout entry editor.

    Structure:

    * Left: ``QListWidget`` of layout names + Add / Rename / Delete buttons.
    * Right: description ``QLineEdit`` + ``QTableView`` of entries with
      Add / Edit / Delete / Up / Down row actions.

    The page keeps a working copy of the layouts dict and defers
    mutation of the tomlkit document until :meth:`commit`, which
    applies the add / delete / rename + per-entry mutators in the
    correct order. Cancel discards the working copy.

    ``layouts_changed`` carries the current layout names and, for a rename,
    the ``(old, new)`` pair (else ``None``), so the Profiles page can offer
    and follow them before anything is saved.
    """

    layouts_changed = Signal(object, object)

    def __init__(
        self, state: _DialogState, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._state = state
        # Deep copy so Cancel doesn't leak back to the dialog's state.
        self._layouts: dict[str, Layout] = {
            name: layout for name, layout in state.config.layouts.items()
        }
        self._original_names = tuple(self._layouts.keys())
        # Track renames so the commit path can map between old↔new names.
        self._renames: dict[str, str] = {}  # original name → current name
        for name in self._original_names:
            self._renames[name] = name

        self._user_snap_names: tuple[str, ...] = tuple(
            state.config.snaps.keys()
        )
        self._current_layout: str | None = None
        self._dirty = False

        # ── Left side: layout list ─────────────────────────────────────
        self.layouts_list = QListWidget(self)
        self.layouts_list.setAccessibleName(self.tr("Layouts"))
        self.layouts_list.setAccessibleDescription(
            self.tr("User-defined named layouts.")
        )
        for name in self._layouts:
            self.layouts_list.addItem(name)
        self.layouts_list.currentTextChanged.connect(self._on_layout_selected)

        self.add_layout_button = QPushButton(self.tr("Add layout"))
        self.rename_layout_button = QPushButton(self.tr("Rename"))
        self.delete_layout_button = QPushButton(self.tr("Delete"))
        self.add_layout_button.clicked.connect(self._on_add_layout)
        self.rename_layout_button.clicked.connect(self._on_rename_layout)
        self.delete_layout_button.clicked.connect(self._on_delete_layout)

        layout_buttons = QHBoxLayout()
        layout_buttons.addWidget(self.add_layout_button)
        layout_buttons.addWidget(self.rename_layout_button)
        layout_buttons.addWidget(self.delete_layout_button)
        layout_buttons.addStretch(1)

        left = QVBoxLayout()
        left.addWidget(QLabel(self.tr("Layouts")))
        left.addWidget(self.layouts_list, 1)
        left.addLayout(layout_buttons)

        # ── Right side: details of selected layout ─────────────────────
        self.description_edit = QLineEdit(self)
        self.description_edit.setPlaceholderText(
            self.tr("Short description of this layout (optional)")
        )
        self.description_edit.textEdited.connect(self._on_description_edited)

        self.entries_view = QTableView(self)
        self.entries_view.setAccessibleName(self.tr("Layout entries"))
        self.entries_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.entries_view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        _fit_columns_to_text(self.entries_view)
        self.entries_view.verticalHeader().setVisible(False)
        self.entries_view.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.entries_view.doubleClicked.connect(lambda _i: self._on_edit_entry())
        self._entries_model: _LayoutEntriesModel | None = None

        self.add_entry_button = QPushButton(self.tr("Add entry"))
        self.edit_entry_button = QPushButton(self.tr("Edit"))
        self.delete_entry_button = QPushButton(self.tr("Delete"))
        self.up_entry_button = QPushButton(self.tr("Move up"))
        self.down_entry_button = QPushButton(self.tr("Move down"))
        self.add_entry_button.clicked.connect(self._on_add_entry)
        self.edit_entry_button.clicked.connect(self._on_edit_entry)
        self.delete_entry_button.clicked.connect(self._on_delete_entry)
        self.up_entry_button.clicked.connect(lambda: self._on_move_entry(-1))
        self.down_entry_button.clicked.connect(lambda: self._on_move_entry(+1))

        entry_buttons = QHBoxLayout()
        entry_buttons.addWidget(self.add_entry_button)
        entry_buttons.addWidget(self.edit_entry_button)
        entry_buttons.addWidget(self.delete_entry_button)
        entry_buttons.addWidget(self.up_entry_button)
        entry_buttons.addWidget(self.down_entry_button)
        entry_buttons.addStretch(1)

        right = QVBoxLayout()
        description_label = QLabel(self.tr("&Description:"))
        description_label.setBuddy(self.description_edit)
        right.addWidget(description_label)
        right.addWidget(self.description_edit)
        right.addWidget(QLabel(self.tr("Entries:")))
        right.addWidget(self.entries_view, 1)
        right.addLayout(entry_buttons)

        root = QHBoxLayout(self)
        root.addLayout(left, 1)
        root.addLayout(right, 2)

        # Initial selection
        if self._layouts:
            first_name = next(iter(self._layouts))
            self.layouts_list.setCurrentRow(0)
            self._on_layout_selected(first_name)
        else:
            self._on_layout_selected("")
        self._update_button_state()

    # ── Selection / disabling ────────────────────────────────────────────
    def _update_button_state(self) -> None:
        has_layout = self._current_layout is not None
        self.rename_layout_button.setEnabled(has_layout)
        self.delete_layout_button.setEnabled(has_layout)
        self.description_edit.setEnabled(has_layout)
        self.entries_view.setEnabled(has_layout)
        self.add_entry_button.setEnabled(has_layout)
        selected = bool(
            self.entries_view.selectionModel()
            and self.entries_view.selectionModel().selectedRows()
        )
        self.edit_entry_button.setEnabled(has_layout and selected)
        self.delete_entry_button.setEnabled(has_layout and selected)
        self.up_entry_button.setEnabled(has_layout and selected)
        self.down_entry_button.setEnabled(has_layout and selected)

    def _on_layout_selected(self, name: str) -> None:
        if not name or name not in self._layouts:
            self._current_layout = None
            self._entries_model = _LayoutEntriesModel([])
            self.entries_view.setModel(self._entries_model)
            self.description_edit.clear()
            self._update_button_state()
            return
        self._current_layout = name
        layout = self._layouts[name]
        self.description_edit.blockSignals(True)
        self.description_edit.setText(layout.description)
        self.description_edit.blockSignals(False)
        self._entries_model = _LayoutEntriesModel(list(layout.windows))
        self.entries_view.setModel(self._entries_model)
        self.entries_view.selectionModel().selectionChanged.connect(
            lambda *_: self._update_button_state()
        )
        self._update_button_state()

    # ── Layout CRUD ─────────────────────────────────────────────────────
    def _on_add_layout(self) -> None:
        self._add_layout(self.tr("Add layout"), ())

    def add_captured_layout(self, entries: tuple[LayoutEntry, ...]) -> None:
        """Ask for a name and add ``entries`` as a new layout, unsaved, so
        the user can trim them before OK (the tray's "Save current as new
        layout…", docs/09-layouts-profiles.md §"Save current as layout")."""
        self._add_layout(self.tr("Save current as new layout"), entries)

    def _add_layout(self, title: str, entries: tuple[LayoutEntry, ...]) -> None:
        name, ok = QInputDialog.getText(self, title, self.tr("Layout name:"))
        if not ok:
            return
        name = name.strip()
        if not name:
            QMessageBox.warning(
                self,
                self.tr("Invalid name"),
                self.tr("Layout name must not be empty."),
            )
            return
        if name in self._layouts:
            QMessageBox.warning(
                self,
                self.tr("Duplicate name"),
                self.tr("A layout with that name already exists."),
            )
            return
        self._layouts[name] = Layout(name=name, description="", windows=entries)
        self.layouts_list.addItem(name)
        self.layouts_list.setCurrentRow(self.layouts_list.count() - 1)
        self._dirty = True
        self.layouts_changed.emit(tuple(self._layouts), None)

    def _on_rename_layout(self) -> None:
        if self._current_layout is None:
            return
        old = self._current_layout
        new, ok = QInputDialog.getText(
            self,
            self.tr("Rename layout"),
            self.tr("New name:"),
            text=old,
        )
        if not ok:
            return
        new = new.strip()
        if not new or new == old:
            return
        if new in self._layouts:
            QMessageBox.warning(
                self,
                self.tr("Duplicate name"),
                self.tr("A layout with that name already exists."),
            )
            return
        # Rebuild ordered dict so iteration order is preserved.
        rebuilt: dict[str, Layout] = {}
        for existing_name, layout in self._layouts.items():
            if existing_name == old:
                rebuilt[new] = Layout(
                    name=new, description=layout.description,
                    windows=layout.windows,
                )
            else:
                rebuilt[existing_name] = layout
        self._layouts = rebuilt
        # Track the rename lineage back to the original name.
        for original, current in list(self._renames.items()):
            if current == old:
                self._renames[original] = new
                break
        # No lineage entry means this layout was ADDED in this session:
        # _renames is seeded with every original name mapping to itself, so
        # only an addition can miss. Registering it here made commit() treat
        # it as a survivor and skip the add step, then write a description to
        # a table that was never created; and where the new name collided
        # with a renamed original, it overwrote that original's lineage.
        # Refresh the list widget.
        row = self.layouts_list.currentRow()
        self.layouts_list.blockSignals(True)
        self.layouts_list.clear()
        for existing_name in self._layouts:
            self.layouts_list.addItem(existing_name)
        self.layouts_list.blockSignals(False)
        self.layouts_list.setCurrentRow(row)
        self._current_layout = new
        self._dirty = True
        self.layouts_changed.emit(tuple(self._layouts), (old, new))

    def _on_delete_layout(self) -> None:
        if self._current_layout is None:
            return
        name = self._current_layout
        reply = QMessageBox.question(
            self,
            self.tr("Delete layout"),
            as_plain(self.tr("Delete layout {name}?").format(name=name)),
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        del self._layouts[name]
        # Drop the rename mapping if the deleted layout was renamed.
        for original, current in list(self._renames.items()):
            if current == name:
                del self._renames[original]
        row = self.layouts_list.currentRow()
        self.layouts_list.takeItem(row)
        self._dirty = True
        if self._layouts:
            self.layouts_list.setCurrentRow(
                min(row, self.layouts_list.count() - 1)
            )
        else:
            self._on_layout_selected("")
        self.layouts_changed.emit(tuple(self._layouts), None)

    def _on_description_edited(self, text: str) -> None:
        if self._current_layout is None:
            return
        layout = self._layouts[self._current_layout]
        self._layouts[self._current_layout] = Layout(
            name=layout.name, description=text, windows=layout.windows,
        )
        self._dirty = True

    # ── Entry CRUD ──────────────────────────────────────────────────────
    def _current_entries(self) -> list[LayoutEntry] | None:
        if self._current_layout is None:
            return None
        return list(self._layouts[self._current_layout].windows)

    def _write_entries(self, entries: list[LayoutEntry]) -> None:
        assert self._current_layout is not None
        layout = self._layouts[self._current_layout]
        self._layouts[self._current_layout] = Layout(
            name=layout.name,
            description=layout.description,
            windows=tuple(entries),
        )
        assert self._entries_model is not None
        self._entries_model.set_entries(entries)
        self._dirty = True
        self._update_button_state()

    def _selected_entry_row(self) -> int | None:
        sel = self.entries_view.selectionModel()
        # sel is never None once the view has a model, but the typestub
        # still annotates it as Optional — fall through explicitly.
        rows = [i.row() for i in sel.selectedRows()]
        return rows[0] if rows else None

    def _on_add_entry(self) -> None:
        entries = self._current_entries()
        if entries is None:
            return
        dialog = EntryEditorDialog(
            None, user_snaps=self._user_snap_names, parent=self
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            entries.append(dialog.value())
            self._write_entries(entries)

    def _on_edit_entry(self) -> None:
        entries = self._current_entries()
        row = self._selected_entry_row()
        if entries is None or row is None:
            return
        dialog = EntryEditorDialog(
            entries[row], user_snaps=self._user_snap_names, parent=self
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            entries[row] = dialog.value()
            self._write_entries(entries)

    def _on_delete_entry(self) -> None:
        entries = self._current_entries()
        row = self._selected_entry_row()
        if entries is None or row is None:
            return
        del entries[row]
        self._write_entries(entries)

    def _on_move_entry(self, delta: int) -> None:
        entries = self._current_entries()
        row = self._selected_entry_row()
        if entries is None or row is None:
            return
        new_row = row + delta
        if not 0 <= new_row < len(entries):
            return
        entries[row], entries[new_row] = entries[new_row], entries[row]
        self._write_entries(entries)
        self.entries_view.selectRow(new_row)

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        return self._dirty

    def commit(self) -> None:
        """Replay the working-copy diffs onto the tomlkit document.

        Strategy:
        1. Deletions — any original name not in ``self._layouts`` or
           whose rename-lineage points at a deleted layout — are
           applied first.
        2. Renames — original→current mapping for surviving names.
        3. Additions — names not present in the originals.
        4. For every surviving layout: rewrite description if it
           changed; rewrite the entries array wholesale.

        The layout-entry rewrite is the loud option — rather than
        diffing per entry, we delete every existing entry and re-add
        in order. That trades minor comment loss inside
        ``[[layouts.*.windows]]`` for simpler code; top-level
        ``[layouts.*]`` comments are still preserved because the
        tables themselves aren't destroyed.
        """
        if not self._dirty:
            return
        doc = self._state.document

        # Build the final-current → current-name mapping so we know
        # which originals still exist and under what name.
        survivors_by_original: dict[str, str] = {}
        for original, current in self._renames.items():
            if current in self._layouts:
                survivors_by_original[original] = current

        # 1. Deletions.
        for original in self._original_names:
            current_name = self._renames.get(original)
            if current_name is None or current_name not in self._layouts:
                # Treat already-absent (e.g. original was later re-added
                # with the same name) as a no-op.
                with contextlib.suppress(ConfigEditError):
                    delete_layout(doc, original)

        # 2. Renames, before the adds so a rename to the name of a later add
        # does not collide. Two passes through spare names, so a swap (A to
        # B and B to A) never meets the other name still in place.
        renamed = {
            original: current
            for original, current in survivors_by_original.items()
            if original != current
        }
        spares = _spare_names(set(doc.get("layouts") or ()) | set(self._layouts))
        for original, spare in zip(renamed, spares, strict=False):
            rename_layout(doc, original, spare)
        for current, spare in zip(renamed.values(), spares, strict=False):
            rename_layout(doc, spare, current)

        # 3. Additions.
        already_written = set(survivors_by_original.values())
        for name, layout in self._layouts.items():
            if name in already_written:
                continue
            add_layout(doc, name, description=layout.description)

        # 4. Description + entries rewrite per surviving or new layout.
        for name, layout in self._layouts.items():
            # Idempotent description write — cheap and safe.
            set_layout_description(doc, name, layout.description)

            # Rewrite the entries array wholesale. The AoT has no
            # public "replace-all" so we delete and re-add. This is
            # the only section whose internal comments don't survive;
            # layout-entries are fully dialog-edited so it's acceptable.
            existing_count = _existing_entry_count(doc, name)
            for _ in range(existing_count):
                delete_layout_entry(doc, name, 0)
            for entry in layout.windows:
                add_layout_entry(doc, name, entry)

    def mark_committed(self) -> None:
        # Refresh the originals snapshot so subsequent Apply passes
        # don't re-diff against the pre-commit state.
        self._dirty = False
        self._original_names = tuple(self._layouts.keys())
        self._renames = {name: name for name in self._layouts}


_SPARE_PREFIX = "perch-rename-"


def _spare_names(taken: set[str]) -> list[str]:
    """Names not in ``taken``, for a two-pass rename.

    Long enough for every rename one save can make; the dialog never shows
    them, and the save replaces each before it reaches disk.
    """
    spares: list[str] = []
    n = 0
    while len(spares) < len(taken) + 1:
        candidate = f"{_SPARE_PREFIX}{n}"
        if candidate not in taken:
            spares.append(candidate)
        n += 1
    return spares


def _existing_entry_count(document: Any, layout_name: str) -> int:
    """Return the current entry count of a layout, or 0 if missing."""
    layouts = document.get("layouts")
    if layouts is None:
        return 0
    entry = layouts.get(layout_name)
    if entry is None:
        return 0
    windows = entry.get("windows")
    if windows is None:
        return 0
    return len(windows)


class _LayoutEntriesModel(QAbstractTableModel):
    """Table model for a single layout's entries (Match + Apply columns)."""

    COL_MATCH = 0
    COL_APPLY = 1
    COLUMN_COUNT = 2

    def __init__(self, entries: list[LayoutEntry]) -> None:
        super().__init__()
        self._entries: list[LayoutEntry] = list(entries)

    def set_entries(self, entries: list[LayoutEntry]) -> None:
        self.beginResetModel()
        self._entries = list(entries)
        self.endResetModel()

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        if parent.isValid():
            return 0
        return len(self._entries)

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
            QCoreApplication.translate("perch.ui.dialog", "Match"),
            QCoreApplication.translate("perch.ui.dialog", "Apply"),
        )[section]

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        entry = self._entries[index.row()]
        if index.column() == self.COL_MATCH:
            return summarise_match(entry.match)
        if index.column() == self.COL_APPLY:
            return summarise_apply(entry.apply)
        return None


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
        state: _DialogState,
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
        _fit_columns_to_text(self.overrides_view)
        self.overrides_view.verticalHeader().setVisible(False)
        self.overrides_view.doubleClicked.connect(
            lambda _i: self._on_edit_override()
        )
        self._overrides_model: _OverridesModel | None = None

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
            self._overrides_model = _OverridesModel([])
            self.overrides_view.setModel(self._overrides_model)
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
        self._overrides_model = _OverridesModel(list(profile.overrides))
        self.overrides_view.setModel(self._overrides_model)
        self.overrides_view.selectionModel().selectionChanged.connect(
            lambda *_: self._update_button_state()
        )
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
            self._set_live_topology("", readable=False)
            return

        async def read() -> None:
            readable = True
            try:
                outputs = await backend.list_outputs()
            except Exception:
                log.exception("ProfilesPage: list_outputs() failed")
                key, readable = "", False
            else:
                key = compute_topology_key(outputs)
            # The dialog may have closed while the read was out.
            if shiboken6.isValid(self):
                self._set_live_topology(key, readable=readable)

        if self._topology_task is not None:
            self._topology_task.cancel()
        self._topology_task = loop.create_task(read())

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
            Profile(
                name=new_name,
                topology=profile.topology,
                default_layout=profile.default_layout,
                overrides=profile.overrides,
            ),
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
            Profile(
                name=profile.name,
                topology=profile.topology,
                default_layout=new_default,
                overrides=profile.overrides,
            ),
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
            Profile(
                name=profile.name,
                topology=profile.topology,
                default_layout=profile.default_layout,
                overrides=tuple(overrides),
            ),
        )
        assert self._overrides_model is not None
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
        dialog = _OverrideEditorDialog(
            override=None,
            available_layouts=self._available_layouts,
            user_snaps=self._user_snap_names,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            overrides.append(dialog.value())
            self._write_overrides(overrides)

    def _on_edit_override(self) -> None:
        overrides = self._override_rows()
        row = self._selected_override_row()
        if overrides is None or row is None:
            return
        dialog = _OverrideEditorDialog(
            override=overrides[row],
            available_layouts=self._available_layouts,
            user_snaps=self._user_snap_names,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            overrides[row] = dialog.value()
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

        # 1. Deletions on the original array (high indices first so the
        # remaining originals keep their positions).
        # A delete that does NOT happen must not shift the remap below, or
        # every later set_profile_field writes to the wrong profile. So record
        # what actually went, rather than assuming the requested set did.
        # A delete that fails stops the save: the user asked for it, and
        # reporting success with the profile still on disk would be false.
        deleted = set(self._deleted_originals)
        for original_idx in sorted(deleted, reverse=True):
            delete_profile(doc, original_idx)

        # 2. After deletions, the surviving-originals compact. Build a
        # remap so we can still index into them for rewrites.
        remaining = [
            i for i in range(len(self._originals)) if i not in deleted
        ]
        remap = {orig: new_pos for new_pos, orig in enumerate(remaining)}

        # 3. Apply field rewrites for each surviving profile. A name that
        # moves to another profile (a swap) would meet the uniqueness check
        # while the other still holds it, so every changed one first goes to
        # a spare name nothing else uses. A topology is never edited here.
        spare_names = iter(
            _spare_names(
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
                set_profile_field(doc, doc_idx, "name", next(spare_names))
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

        # 4. Additions (appended last so their final indices equal the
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


class _OverrideEditorDialog(QDialog):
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
        _fit_columns_to_text(self.entries_view)
        self.entries_view.verticalHeader().setVisible(False)
        self._model = _LayoutEntriesModel(self._entries)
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

    def _selected_row(self) -> int | None:
        sel = self.entries_view.selectionModel()
        rows = [i.row() for i in sel.selectedRows()]
        return rows[0] if rows else None

    def _on_add(self) -> None:
        dialog = EntryEditorDialog(
            None, user_snaps=self._user_snaps, parent=self
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._entries.append(dialog.value())
            self._model.set_entries(self._entries)

    def _on_edit(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        dialog = EntryEditorDialog(
            self._entries[row], user_snaps=self._user_snaps, parent=self
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._entries[row] = dialog.value()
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
        state: _DialogState,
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


class ImportExportPage(QWidget):
    """File-picker based config transfer with a dry-run diff panel.

    * **Export** — offers `QFileDialog.getSaveFileName`, writes the
      current on-disk ``config.toml`` (serialised from the tomlkit
      document so any pending edits from other panes are captured
      once they commit — the export button saves what's currently
      on disk, not the working copy).
    * **Import** — lets the user pick a TOML file, parses it through
      :func:`perch.config.loader._load_and_validate` to reject
      malformed input before a single byte touches disk, shows a
      unified diff of the current vs candidate file, and only on
      confirmation overwrites ``config.toml`` atomically.

    ``imported`` fires once an import has been written, so the dialog can
    tell the app to apply it at once, as it does for any save.

    The page never sets ``is_dirty()`` — it performs its side effects
    directly rather than deferring to the Apply / OK gate. A shown
    diff is *advisory*; nothing lands until the user clicks "Confirm
    import".
    """

    imported = Signal()

    def __init__(
        self,
        state: _DialogState,
        config_path: Path,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = state
        self._config_path = config_path

        hint = QLabel(
            self.tr(
                "Export writes the current config.toml to a file of your "
                "choice. Import loads a file, validates it, and shows a "
                "diff before replacing your current config."
            )
        )
        hint.setWordWrap(True)

        self.export_button = QPushButton(self.tr("Export…"))
        self.import_button = QPushButton(self.tr("Import…"))
        self.export_button.clicked.connect(self._on_export)
        self.import_button.clicked.connect(self._on_import)

        button_row = QHBoxLayout()
        button_row.addWidget(self.export_button)
        button_row.addWidget(self.import_button)
        button_row.addStretch(1)

        self.diff_label = QLabel(
            self.tr(
                "Pick a file with Import… to see what would change."
            )
        )
        self.diff_label.setWordWrap(True)

        self.diff_view = QTextEdit(self)
        self.diff_view.setReadOnly(True)
        self.diff_view.setPlaceholderText(
            self.tr("Dry-run diff appears here after you pick a file.")
        )
        self.diff_view.setAccessibleName(self.tr("Import differences"))
        self.diff_view.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )

        self.confirm_import_button = QPushButton(self.tr("Confirm import"))
        self.cancel_import_button = QPushButton(self.tr("Cancel"))
        self.confirm_import_button.setEnabled(False)
        self.cancel_import_button.setEnabled(False)
        self.confirm_import_button.clicked.connect(self._on_confirm_import)
        self.cancel_import_button.clicked.connect(self._on_cancel_import)

        confirm_row = QHBoxLayout()
        confirm_row.addWidget(self.confirm_import_button)
        confirm_row.addWidget(self.cancel_import_button)
        confirm_row.addStretch(1)

        root = QVBoxLayout(self)
        root.addWidget(hint)
        root.addLayout(button_row)
        root.addWidget(self.diff_label)
        root.addWidget(self.diff_view, 1)
        root.addLayout(confirm_row)

        self._pending_import_path: Path | None = None
        self._pending_import_text: str | None = None

    # ── Export ──────────────────────────────────────────────────────────
    def _on_export(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        target, _filter = QFileDialog.getSaveFileName(
            self,
            self.tr("Export config"),
            str(self._config_path.with_suffix(".exported.toml")),
            self.tr("TOML files (*.toml);;All files (*)"),
        )
        if not target:
            return
        try:
            text = self._config_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            QMessageBox.critical(
                self, self.tr("Export failed"), as_plain(str(exc))
            )
            return
        try:
            Path(target).write_text(text, encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(
                self, self.tr("Export failed"), as_plain(str(exc))
            )
            return
        QMessageBox.information(
            self,
            self.tr("Export complete"),
            as_plain(self.tr("Wrote {target}.").format(target=target)),
        )

    # ── Import ──────────────────────────────────────────────────────────
    def _on_import(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        source, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Import config"),
            str(self._config_path.parent),
            self.tr("TOML files (*.toml);;All files (*)"),
        )
        if not source:
            return
        source_path = Path(source)
        try:
            candidate_text = source_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            # A binary file is reachable through the "All files (*)" filter.
            QMessageBox.critical(
                self, self.tr("Import failed"), as_plain(str(exc))
            )
            return

        # Validate the bytes just read, not the path — re-reading the file
        # would let one that changed in between be written unvalidated.
        # Imported late so this page stays importable even when
        # perch.config.loader pulls in heavy deps.
        from perch.config.loader import ConfigError, validate_text
        from perch.config.schema import SchemaError

        try:
            validate_text(candidate_text, str(source_path))
        except (SchemaError, ConfigError) as exc:
            QMessageBox.critical(
                self,
                self.tr("Invalid TOML"),
                as_plain(self.tr("Schema error: {err}").format(err=str(exc))),
            )
            return
        except tomllib_exceptions() as exc:
            QMessageBox.critical(
                self,
                self.tr("Invalid TOML"),
                as_plain(self.tr("Parse error: {err}").format(err=str(exc))),
            )
            return

        # Render unified diff vs the current file.
        import difflib

        try:
            current_text = self._config_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            current_text = ""
        diff_lines = list(
            difflib.unified_diff(
                current_text.splitlines(keepends=True),
                candidate_text.splitlines(keepends=True),
                fromfile=str(self._config_path),
                tofile=str(source_path),
            )
        )
        if not diff_lines:
            self.diff_view.setPlainText(
                self.tr("(no differences — current file and import are identical)")
            )
            self.confirm_import_button.setEnabled(False)
            self.cancel_import_button.setEnabled(False)
            self._pending_import_path = None
            self._pending_import_text = None
            return

        self.diff_view.setPlainText("".join(diff_lines))
        self.diff_label.setText(
            self.tr(
                "Pending import: {source}. Click Confirm import to replace "
                "the current config, or Cancel to discard."
            ).format(source=source_path)
        )
        self.confirm_import_button.setEnabled(True)
        self.cancel_import_button.setEnabled(True)
        self._pending_import_path = source_path
        self._pending_import_text = candidate_text

    def _on_confirm_import(self) -> None:
        if self._pending_import_path is None or self._pending_import_text is None:
            return
        # The config-aware write: it validates again and will not rotate a
        # broken current file over the good backup.
        from perch.config.loader import ConfigError
        from perch.config.writer import write_config_text

        try:
            write_config_text(self._config_path, self._pending_import_text)
        # ValueError covers SchemaError and TOMLDecodeError.
        except (OSError, ValueError, ConfigError) as exc:
            QMessageBox.critical(
                self, self.tr("Import failed"), as_plain(str(exc))
            )
            return
        self.imported.emit()
        QMessageBox.information(
            self,
            self.tr("Import complete"),
            as_plain(self.tr(
                "Imported from {source}. This dialog will close; reopen it "
                "to edit the new config."
            ).format(source=self._pending_import_path)),
        )
        self._reset_pending()
        # Close rather than leaving the dialog holding the PRE-import
        # document it parsed at open time. Left open, the next Apply from any
        # other pane serialises that stale document over the file just
        # imported, silently undoing the import.
        window = self.window()
        if window is not None and window is not self:
            window.close()

    def _on_cancel_import(self) -> None:
        self._reset_pending()

    def _reset_pending(self) -> None:
        self._pending_import_path = None
        self._pending_import_text = None
        self.confirm_import_button.setEnabled(False)
        self.cancel_import_button.setEnabled(False)
        self.diff_view.clear()
        self.diff_label.setText(
            self.tr("Pick a file with Import… to see what would change.")
        )

    # ── _Page protocol ──────────────────────────────────────────────────
    def is_dirty(self) -> bool:
        # Import and Export both commit immediately via explicit buttons.
        return False

    def commit(self) -> None:
        return None

    def mark_committed(self) -> None:
        return None


def _config_of(document: Any, config_path: Path) -> Config:
    """The :class:`Config` the loader reads from ``document``, or raise."""
    import tomlkit

    from perch.config.loader import validate_text

    return validate_text(tomlkit.dumps(document), str(config_path))


def _empty_document() -> Any:
    import tomlkit

    return tomlkit.document()


def tomllib_exceptions() -> tuple[type[BaseException], ...]:
    """Return the tomllib/tomlkit exception classes used by import validation.

    Kept as a helper so the page module doesn't unconditionally import
    ``tomllib`` / ``tomlkit`` at load time — those pull in non-trivial
    bytecode on Python 3.12+.
    """
    import tomllib

    import tomlkit.exceptions

    return (tomllib.TOMLDecodeError, tomlkit.exceptions.TOMLKitError)


# ── Dialog shell ────────────────────────────────────────────────────────

_Page = (
    GeneralPage
    | WindowsPage
    | RulesPage
    | LayoutsPage
    | ProfilesPage
    | ExclusionsPage
    | HotkeysPage
    | ImportExportPage
)


class ConfigDialog(QDialog):
    """Sidebar-plus-stack settings dialog.

    Constructed with a loaded :class:`Config` and a path to the
    ``config.toml`` on disk. OK / Apply commits every dirty page into
    the tomlkit document (loaded lazily the first time a section
    commits) and calls ``writer.write_document`` to persist atomically.
    Cancel drops the working copy and leaves disk untouched.

    ``saved`` fires after a successful write so the tray controller can
    refresh its state snapshot.
    """

    saved = Signal()

    def __init__(
        self,
        config: Config,
        config_path: Path,
        parent: QWidget | None = None,
        *,
        backend: WindowBackend | None = None,
        state_store: StateStore | None = None,
        # The running reducer, for the Rules page's dry run and trace. None
        # (tests, or no Perch running) disables both with a note.
        rules_trace: RulesTrace | None = None,
        # Injected for tests so the "save" side-effect can be observed
        # without touching a real path; production callers leave it as
        # None and the dialog writes via ``writer.write_document``.
        save_callback: Callable[[Path, Any], None] | None = None,
        load_document_callback: Callable[[Path], Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Perch — Preferences"))
        self.resize(720, 480)

        self._config_path = config_path
        self._backend = backend
        self._state_store = state_store
        self._rules_trace = rules_trace
        self._load_doc = load_document_callback or load_document
        # Pages edit rules, exclusions and profiles by position, so they are
        # built from the file they will write, not from ``config``: when
        # config.toml is broken the app runs on the backup, and positions
        # taken from that would land on different entries in the file.
        # A file that does not load opens read-only (load_error is set).
        self._load_error: str | None = None
        try:
            document = self._load_doc(config_path)
            config = _config_of(document, config_path)
        except Exception as exc:
            log.warning("config dialog: %s does not load: %s", config_path, exc)
            self._load_error = str(exc)
            document = _empty_document()
        self._state = _DialogState(config=config, document=document)
        # Fingerprint of the file the document above was parsed from. Apply
        # replaces config.toml whole, so anything edited on disk in the
        # meantime would be discarded without this.
        self._loaded_digest = document_digest(config_path)
        self._save = save_callback or write_document
        self._wizard_probe: asyncio.Task[None] | None = None

        self._sidebar = QListWidget(self)
        self._sidebar.setAccessibleName(self.tr("Sections"))
        self._stack = QStackedWidget(self)
        self._pages: dict[str, _Page] = {}

        for section in SECTION_ORDER:
            item = QListWidgetItem(_section_label(section), self._sidebar)
            item.setData(Qt.ItemDataRole.UserRole, section)
            page = self._build_page(section)
            self._pages[section] = page
            self._stack.addWidget(page)
            if isinstance(page, ImportExportPage):
                page.imported.connect(self.saved.emit)
            if isinstance(page, GeneralPage):
                # Held typed so the wizard hand-off can reach the two
                # methods ``_Page`` does not declare.
                self._general_page = page
                page.rerun_wizard_requested.connect(self._on_rerun_wizard)

        layouts_page = self._pages.get(SECTION_LAYOUTS)
        profiles_page = self._pages.get(SECTION_PROFILES)
        if isinstance(layouts_page, LayoutsPage) and isinstance(
            profiles_page, ProfilesPage
        ):
            layouts_page.layouts_changed.connect(profiles_page.on_layouts_changed)

        self._fit_sidebar()
        self._sidebar.currentRowChanged.connect(self._stack.setCurrentIndex)
        self._sidebar.setCurrentRow(0)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        apply_button.clicked.connect(self._on_apply)

        body = QHBoxLayout()
        body.addWidget(self._sidebar)
        body.addWidget(self._stack, 1)

        root = QVBoxLayout(self)
        self.load_error_banner: QLabel | None = None
        if self._load_error is not None:
            self.load_error_banner = QLabel(
                self.tr(
                    "config.toml has an error, so Perch is not using it. "
                    "What is shown here is the copy Perch is running on, "
                    "and nothing can be saved from this window. Fix the "
                    "file, or replace it from Import / Export, then reopen "
                    "this window.\n\n{error}"
                ).format(error=self._load_error),
                self,
            )
            self.load_error_banner.setTextFormat(Qt.TextFormat.PlainText)
            self.load_error_banner.setWordWrap(True)
            self.load_error_banner.setAccessibleName(self.tr("Config error"))
            root.addWidget(self.load_error_banner)
            buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
            apply_button.setEnabled(False)
            # The wizard saves the dialog first, which read-only refuses.
            self._general_page.rerun_wizard.setEnabled(False)
        self.warnings_banner: QLabel | None = None
        skipped = self._state.config.warnings
        if self._load_error is None and skipped:
            # docs/07 §Validation: an entry with an empty name is skipped
            # and the rest of the file loads; this is where the user sees it.
            self.warnings_banner = QLabel(
                self.tr(
                    "Perch skipped these entries in config.toml and is "
                    "using the rest of the file. Fix or remove them:"
                )
                + "".join(f"\n• {message}" for message in skipped),
                self,
            )
            self.warnings_banner.setTextFormat(Qt.TextFormat.PlainText)
            self.warnings_banner.setWordWrap(True)
            self.warnings_banner.setAccessibleName(self.tr("Skipped entries"))
            root.addWidget(self.warnings_banner)
        root.addLayout(body, 1)
        root.addWidget(buttons)

        # Explicit tab-order so the sidebar (section picker) always
        # receives focus first, followed by the active page, then the
        # OK/Apply/Cancel row. Qt auto-derives tab-order from widget
        # construction order in most cases but the sidebar-before-stack
        # layout is load-bearing for keyboard navigation and is worth
        # pinning explicitly — see :file:`docs/08-ui.md` §Accessibility.
        self.setTabOrder(self._sidebar, self._stack)
        self.setTabOrder(self._stack, buttons)
        self._sidebar.setFocus()

        # OK, Cancel and the window's close button all end in done(), which
        # emits finished: dry run must not outlive the dialog.
        self.finished.connect(self._on_finished)

    # ── Page factory ────────────────────────────────────────────────────
    def _build_page(self, section: str) -> _Page:
        if section == SECTION_GENERAL:
            return GeneralPage(self._state)
        if section == SECTION_WINDOWS:
            return WindowsPage(
                self._backend, self._state_store, self._state.config
            )
        if section == SECTION_RULES:
            return RulesPage(self._state, rules_trace=self._rules_trace)
        if section == SECTION_LAYOUTS:
            return LayoutsPage(self._state)
        if section == SECTION_PROFILES:
            return ProfilesPage(self._state, backend=self._backend)
        if section == SECTION_EXCLUSIONS:
            return ExclusionsPage(self._state)
        if section == SECTION_HOTKEYS:
            return HotkeysPage(
                self._state,
                can_register=self._backend is None
                or self._backend.capabilities.can_register_hotkeys,
            )
        if section == SECTION_IMPORT_EXPORT:
            return ImportExportPage(self._state, self._config_path)
        raise ValueError(f"unknown section: {section!r}")

    # ── Actions ─────────────────────────────────────────────────────────
    def _fit_sidebar(self) -> None:
        """Size the sidebar to its widest label, never below the old 160 px.

        A fixed width clipped translated labels longer than the English.
        """
        needed = (
            self._sidebar.sizeHintForColumn(0)
            + 2 * self._sidebar.frameWidth()
            + self._sidebar.verticalScrollBar().sizeHint().width()
        )
        self._sidebar.setFixedWidth(max(160, needed))

    def select_section(self, section: str) -> None:
        """Programmatically switch to ``section`` (tray intent entry point)."""
        if section not in SECTION_ORDER:
            raise ValueError(f"unknown section: {section!r}")
        self._sidebar.setCurrentRow(SECTION_ORDER.index(section))

    def capture_layout(self, entries: tuple[LayoutEntry, ...]) -> None:
        """Show Layouts and offer ``entries`` as a new layout to name (the
        tray's "Save current as new layout…"). A read-only dialog, whose
        config.toml does not load, shows the page but cannot save one."""
        self.select_section(SECTION_LAYOUTS)
        page = self._pages[SECTION_LAYOUTS]
        if isinstance(page, LayoutsPage) and self._load_error is None:
            page.add_captured_layout(entries)

    def select_window(self, window_id: WindowId) -> None:
        """Show the Windows section with ``window_id`` selected (the tray's
        "Show in settings")."""
        self.select_section(SECTION_WINDOWS)
        page = self._pages[SECTION_WINDOWS]
        if isinstance(page, WindowsPage):
            page.select_window(window_id)

    def _on_finished(self, _result: int) -> None:
        page = self._pages.get(SECTION_RULES)
        if isinstance(page, RulesPage):
            page.release_trace()

    def _on_apply(self) -> None:
        self._commit_and_save()

    def _on_rerun_wizard(self) -> None:
        """Save the dialog, run the setup wizard, then re-seed the page.

        Applying first matters both ways round: the wizard reads current
        config rather than a stale value, and its Finish cannot overwrite
        an unsaved dialog edit. Re-seeding afterwards matters because this
        page also owns ``Start at login`` — a stale checkbox would be
        committed back on the next OK and revert what the wizard saved.

        The tray probe asks the session bus, so it runs on a worker thread
        first: on the loop's own thread it would hold up window restores
        while D-Bus answers (docs/ui-standards.md §Async in the UI).
        """
        if self._wizard_probe is not None and not self._wizard_probe.done():
            return
        if not self._commit_and_save():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No event loop (a test, or a caller outside the app): nothing
            # else is waiting on this thread.
            self._run_wizard(sni_host_available())
            return

        async def probe() -> None:
            have_host = await asyncio.to_thread(sni_host_available)
            # The wizard runs its own nested event loop, so it is started
            # from a plain callback rather than inside this task.
            loop.call_soon(self._run_wizard, have_host)

        self._wizard_probe = loop.create_task(probe())

    def _run_wizard(self, have_host: bool) -> None:
        if not shiboken6.isValid(self) or not self.isVisible():
            # Closed while the probe ran: the user has moved on.
            return
        config = replace(
            self._state.config, general=self._general_page.current_general()
        )
        outcome = run_setup_wizard(
            config,
            self._backend,
            self,
            config_path=self._config_path,
            have_host=have_host,
            gnome=is_gnome_wayland(),
            load_document_callback=self._load_doc,
            save_callback=self._save,
        )
        self._general_page.reload(outcome.config.general)
        # The wizard wrote config behind the dialog's back. Re-read the
        # document, or the next save writes the one parsed at open over the
        # wizard's change; and adopt the new bytes as the baseline, or the
        # next Apply reports the wizard's own write as an external edit.
        self._state.document = self._load_doc(self._config_path)
        self._loaded_digest = document_digest(self._config_path)
        # Tell the app so the tray snapshot, autostart and theme reconcile
        # as on any save.
        self.saved.emit()

    def _on_ok(self) -> None:
        if self._commit_and_save():
            self.accept()

    def _confirm_no_external_edit(self) -> bool:
        """True if it is safe to replace ``config.toml`` with the staged doc.

        Apply writes the document whole, so anything edited on disk since
        this dialog parsed it is discarded. ``docs/02-state-format.md``
        offers hand-editing as a supported workflow, so the user is asked
        rather than told after the fact.
        """
        if document_digest(self._config_path) == self._loaded_digest:
            return True
        choice = QMessageBox.warning(
            self,
            self.tr("Perch — config.toml changed on disk"),
            self.tr(
                "config.toml has been edited since this window opened. "
                "Saving now replaces that file with what is shown here, "
                "and the other edit is lost.\n\n"
                "Cancel, then close and reopen this window to work from "
                "the current file."
            ),
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return choice == QMessageBox.StandardButton.Save

    def _commit_and_save(self) -> bool:
        """Commit dirty pages into the document and persist to disk.

        Returns False if persistence raised — the dialog stays open so
        the user can correct the error.
        """
        if self._load_error is not None:
            # Read-only: the file did not load (see __init__).
            return False
        dirty_pages = [p for p in self._pages.values() if p.is_dirty()]
        if not dirty_pages:
            return True
        # Pages that write elsewhere (the Windows page writes state.json)
        # commit only once config.toml has landed, so a failed save leaves
        # them untouched too, and on their own they do not rewrite the file.
        other_pages = [
            p for p in dirty_pages if not getattr(p, "writes_document", True)
        ]
        dirty_pages = [p for p in dirty_pages if p not in other_pages]
        if dirty_pages and not self._save_document(dirty_pages):
            return False
        for page in other_pages:
            page.commit()
            page.mark_committed()
        self.saved.emit()
        return True

    def _save_document(self, dirty_pages: list[_Page]) -> bool:
        """Commit ``dirty_pages`` into the document and write config.toml.

        Returns False, with every page still dirty and the document as it
        was, if a page, the loader or the write refuses.
        """
        # Work on a deep copy so a mid-commit failure leaves the dialog's
        # document pristine. tomlkit nodes deep-copy cleanly; fall through
        # to the in-place document on success.
        staged = copy.deepcopy(self._state.document)
        original_document = self._state.document
        self._state.document = staged
        failing_page: _Page | None = None
        try:
            # commit() writes into the staged document and nothing else;
            # freezing each page's baseline is mark_committed()'s job and
            # happens only once the write to disk has actually landed. Doing
            # it inside commit() meant a later page raising left the earlier
            # ones reporting clean against a document that was rolled back,
            # so their edits were never committed again and were simply lost.
            for page in dirty_pages:
                failing_page = page
                page.commit()
        except ConfigEditError as exc:
            # A page refused its own input with a message written for the
            # user: show it, and put them on the page that holds it.
            self._state.document = original_document
            log.warning("config dialog: commit refused: %s", exc)
            if failing_page is not None:
                self._sidebar.setCurrentRow(self._stack.indexOf(failing_page))
            QMessageBox.critical(
                self,
                self.tr("Perch — save failed"),
                as_plain(self.tr("{reason}\n\nYour changes were not saved.").format(
                    reason=str(exc)
                )),
            )
            return False
        except Exception:
            self._state.document = original_document
            log.exception("config dialog: commit failed")
            QMessageBox.critical(
                self,
                self.tr("Perch — save failed"),
                self.tr(
                    "Could not apply your changes to the config. See the "
                    "log for details. Your changes were not saved."
                ),
            )
            return False

        # Check the result as the loader will read it. A document it rejects
        # (a profile naming a deleted layout, say) would make the next start
        # fall back to config.toml.bak and drop this save.
        import tomlkit

        from perch.config.loader import ConfigError, validate_text

        try:
            validate_text(tomlkit.dumps(staged), str(self._config_path))
        except (ValueError, ConfigError) as exc:
            self._state.document = original_document
            log.warning("config dialog: save refused: %s", exc)
            QMessageBox.critical(
                self,
                self.tr("Perch — save failed"),
                as_plain(self.tr(
                    "These changes would leave config.toml invalid:\n\n"
                    "{reason}\n\nYour changes were not saved."
                ).format(reason=str(exc))),
            )
            return False

        if not self._confirm_no_external_edit():
            self._state.document = original_document
            return False

        try:
            self._save(self._config_path, staged)
        except Exception:
            self._state.document = original_document
            log.exception("config dialog: write_document failed")
            QMessageBox.critical(
                self,
                self.tr("Perch — save failed"),
                self.tr(
                    "Could not write config.toml. See the log for details. "
                    "Your changes were not saved."
                ),
            )
            return False

        self._loaded_digest = document_digest(self._config_path)

        # Only now is it true that the pages' edits are on disk, so only now
        # may they stop reporting dirty. Both failure paths above return with
        # every page still dirty, so the next Apply re-commits all of them.
        for page in dirty_pages:
            page.mark_committed()
        return True
