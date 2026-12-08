"""Config dialog — QListWidget sidebar + QStackedWidget pages.

Layout per ``docs/08-ui.md`` §Config dialog. Pages:

* General — three toggles, the theme and log-verbosity combos, and the
  wizard and config-folder buttons.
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
import copy
import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import shiboken6
import tomlkit
import tomlkit.exceptions
from PySide6.QtCore import (
    QCoreApplication,
    Qt,
    Signal,
)
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from perch.backend.base import WindowBackend
from perch.backend.types import (
    WindowId,
)
from perch.config import Config
from perch.config.edit import (
    ConfigEditError,
)
from perch.config.loader import ConfigError, validate_text
from perch.config.writer import document_digest, load_document, write_document
from perch.core.layouts import LayoutEntry
from perch.core.state_store import StateStore

from .onboarding import run_setup_wizard
from .pages.exclusions import ExclusionsPage
from .pages.general import GeneralPage
from .pages.hotkeys import HotkeysPage
from .pages.import_export import ImportExportPage
from .pages.layouts import LayoutsPage
from .pages.profiles import ProfilesPage
from .pages.rules import RulesPage, RulesTrace
from .pages.shared import DialogState
from .pages.windows import WindowsPage
from .plain_text import as_plain
from .sni_probe import is_gnome_wayland, sni_host_available

log = logging.getLogger(__name__)


# Section identifiers: stable strings, used by the tray intent.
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


def _config_of(document: Any, config_path: Path) -> Config:
    """The :class:`Config` the loader reads from ``document``, or raise."""
    return validate_text(tomlkit.dumps(document), str(config_path))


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
    the tomlkit document (parsed from the file when the dialog opens) and
    calls ``writer.write_document`` to persist atomically.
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
            document = tomlkit.document()
        self._state = DialogState(config=config, document=document)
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
        # Free the window when it closes. Kept alive, its Windows page stays
        # connected to the backend and updates a table nobody sees.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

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
