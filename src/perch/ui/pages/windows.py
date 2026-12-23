"""The Windows page of Settings: the live window table (docs/08-ui.md §Sections, Windows).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, cast

from PySide6.QtCore import (
    QT_TRANSLATE_NOOP,
    QCoreApplication,
    QItemSelection,
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from perch.backend.base import WindowBackend
from perch.backend.types import (
    DesktopIndex,
    Geometry,
    OutputName,
    WindowId,
    WindowInfo,
)
from perch.config import Config
from perch.core.identity import compute_identity
from perch.core.state_store import StateStore

from ..plain_text import as_plain
from ..tray import BUILTIN_SNAP_MENU_ITEMS
from ..windows_model import WindowsTableModel
from .shared import fit_columns_to_text

log = logging.getLogger(__name__)

# Built-in presets the tray menu does not offer. The context is the tray's,
# so both label tables are looked up the same way.
_MORE_PRESET_LABELS: tuple[tuple[str, str], ...] = (
    ("center", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Centre (50%)"))),
    ("top-half", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Top half"))),
    ("bottom-half", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Bottom half"))),
)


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
        fit_columns_to_text(self.view, live=True)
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
            for preset_id, label in (*BUILTIN_SNAP_MENU_ITEMS, *_MORE_PRESET_LABELS)
        }
        for name in BUILTIN_PRESETS:
            if name in labels:  # the "-quarter" names repeat a labelled shape
                self.preset_combo.addItem(labels[name], name)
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
