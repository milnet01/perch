"""Top-level ``main()`` coroutine.

Implements the canonical event-loop bootstrap from
``docs/01-architecture.md`` §Event loop bootstrap — ``QApplication`` inside
the CLI wrapper (before ``QEventLoop`` is constructed by ``asyncio.run``),
``aboutToQuit → asyncio.Event`` handshake, ``await close_event`` as the
idle point.

Wires the app end-to-end: SNI probe → tray icon + controller → the selected
backend → reducer. Intents emitted by the tray drive reducer work via
:meth:`_handle_intent`. Backend selection is :func:`perch.backend.select`,
wrapped here by :func:`_select_backend`; :class:`MockBackend` is the
fallback when no compositor backend starts.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Callable, Coroutine
from dataclasses import replace
from typing import Any, Protocol, assert_never

import tomlkit
from PySide6.QtCore import QCoreApplication, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
from tomlkit.exceptions import TOMLKitError

from . import __version__, autostart, hostenv, paths
from .backend import (
    BackendError,
    BackendUnavailable,
    ExtensionMissing,
    WindowBackend,
    select,
)
from .backend.base import BackendUnsupported
from .backend.mock import MockBackend
from .backend.session_bus import open_session_bus
from .backend.types import WindowId, WindowInfo
from .config import Config, load_or_create
from .config.edit import add_exclusion
from .config.loader import ConfigError, validate_text
from .config.schema import GeneralSettings
from .config.writer import load_document, write_document
from .core.actions import ApplyAction, PresetGeometry
from .core.exclusions import exclusion_for_window
from .core.hotkeys import SnapHotkeys
from .core.layouts import LayoutEntry
from .core.reducer import Reducer
from .core.resolver import ResolveError, resolve_action
from .core.state_store import StateStore
from .i18n import install_translators
from .instance import InstanceChannel
from .logging_setup import apply_log_level
from .tasks import spawn
from .ui.dialog import SECTION_LAYOUTS, SECTION_WINDOWS, ConfigDialog
from .ui.gnome_extension import GnomeExtension, GnomeExtensionDialog
from .ui.icons import load_tray_icons
from .ui.intents import (
    ActivateLayout,
    ExcludeWindow,
    ForgetWindow,
    Intent,
    OpenConfigDialog,
    OpenConfigFolder,
    OpenUrl,
    Quit,
    ReapplyRules,
    RevertLayout,
    SaveCurrentLayout,
    SetUpExtension,
    ShowAbout,
    ShowWindowInSettings,
    SnapFocused,
    TogglePause,
)
from .ui.modal import show_modal
from .ui.onboarding import (
    WizardOutcome,
    appindicator_guidance,
    run_setup_wizard_async,
)
from .ui.sni_probe import is_gnome_wayland, sni_host_available
from .ui.status import (
    make_skipped_entries_notifier,
    make_warning_notifier,
    wire_backend_status,
)
from .ui.theming import apply_theme
from .ui.tray import TrayController, TrayIcon, TrayState

log = logging.getLogger(__name__)


def _appindicator_hint_box() -> QMessageBox:
    """The warning for GNOME Wayland users without the extension.

    Gated per ``docs/08-ui.md`` §Tray on GNOME Wayland — shown only when
    the SNI probe is negative AND the session is GNOME on Wayland. Other
    desktops with a negative probe just log a warning; they don't get a
    dialog because there's no standard install path to point them at.
    """
    box = QMessageBox()
    box.setWindowTitle(
        QCoreApplication.translate("perch.app", "Perch — tray icon unavailable")
    )
    box.setIcon(QMessageBox.Icon.Information)
    # Shared with the wizard's tray health-check row so the two cannot
    # drift; the helper keeps this string's ``perch.app`` context.
    box.setText(appindicator_guidance())
    box.setInformativeText(
        QCoreApplication.translate(
            "perch.app",
            "Perch will continue running in the background; the config dialog "
            "is still reachable from <code>perch --settings</code>.",
        )
    )
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    return box


# The open hint, held as the About box is.
_tray_hint: list[QMessageBox] = []


def _show_appindicator_hint() -> None:
    """Beside the running Perch, not before it: windows are restored and
    shortcuts work whether or not the user has answered."""
    box = _appindicator_hint_box()
    _tray_hint[:] = [box]
    box.show()


def _initial_tray_state(config: Config, *, backend: WindowBackend) -> TrayState:
    return TrayState(
        active_profile=None,
        active_layout=None,
        available_layouts=tuple(config.layouts.keys()),
        user_snaps=tuple(config.snaps.values()),
        # MockBackend is UI-only mode: nothing is managed, and docs/08-ui.md
        # §Icon states gives that the error icon and tooltip.
        compositor_missing=isinstance(backend, MockBackend),
    )


def _apply_saved_config(
    config: Config,
    *,
    controller: TrayController,
    reducer: Reducer,
    app: QApplication,
    hotkeys: SnapHotkeys | None = None,
    synced_login: bool | None = None,
) -> None:
    """Make a just-saved config live (docs/08 §When a save takes effect).

    ``synced_login`` is the "Start at login" value autostart was last
    synced to, or None if it never was (a start on a broken config skips
    the sync).
    """
    reducer.set_config(config)
    apply_log_level(config.general.log_level)
    if hotkeys is not None:
        _spawn(_sync_hotkeys(hotkeys, config))
    controller.set_state(_with_config(controller.state, config))
    # Toggle autostart when "Start at login" changed, so it takes effect
    # with no restart. Only then: on Flatpak each sync is a portal call.
    if config.general.start_at_login != synced_login:
        autostart.sync_from_config(config)
    # Re-apply the theme so a light↔dark flip on Apply takes effect live.
    # Qt propagates the new palette to every top-level widget, so open
    # dialogs re-paint without a reconstruction. ``"auto"`` re-probes the
    # platform colour scheme.
    apply_theme(app, config.general.theme)


def _with_config(state: TrayState, config: Config) -> TrayState:
    """``state`` with the config-derived fields refreshed after a save.

    The status flags (degraded, awaiting extension, compositor missing)
    describe the session, not the config, so a save must not reset them.
    """
    return replace(
        state,
        available_layouts=tuple(config.layouts.keys()),
        user_snaps=tuple(config.snaps.values()),
    )


def _select_backend() -> WindowBackend:
    """Pick a backend for the current session.

    Probes via :func:`perch.backend.select`. Falls back to
    :class:`MockBackend` when no real transport is detected — that
    keeps headless dev boxes (and CI smoke runs) usable without a
    compositor, at the cost of an inert Windows pane. A log line makes
    the fallback explicit so users debugging "my windows aren't showing
    up" can see the chosen backend at startup.
    """
    try:
        cls = select()
        backend = cls()
        log.info("backend: selected %s", cls.__name__)
        return backend
    except BackendUnavailable as exc:
        log.warning(
            "backend: no real transport detected (%s); falling back to MockBackend",
            exc,
        )
        return MockBackend()


# Background tasks launched from _handle_intent and snap hotkeys, held until
# they finish; teardown step 2 cancels them.
_intent_tasks: set[asyncio.Task[None]] = set()


def _spawn(coro: Coroutine[Any, Any, None]) -> None:
    spawn(coro, _intent_tasks, log=log, what="intent task")


async def _cancel_intent_tasks() -> None:
    """Cancel and await every in-flight intent task.

    ``docs/01-architecture.md`` §Teardown order makes this step 2, before
    ``backend.stop()`` — otherwise an ActivateLayout still mid-await can issue
    a geometry write against a transport that has already been torn down.
    """
    pending = [t for t in _intent_tasks if not t.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


# How long main() waits for the last background tasks to take their cancel.
_REMAINING_TASKS_GRACE_S = 2.0


async def _cancel_remaining_tasks() -> None:
    """Cancel and await every task but this one, while the loop still runs.

    After ``main()`` returns, qasync processes Qt events once more with the
    loop already marked stopped. Python 3.14 refuses to resume a task there
    ("is not the running loop") and the wakeup is lost, so ``asyncio.run``'s
    own cleanup then waits on that task forever (PERC-0100). A task woken
    during the wait can spawn another, hence the bounded rounds.
    """
    current = asyncio.current_task()
    for _ in range(3):
        pending = [t for t in asyncio.all_tasks() if t is not current]
        if not pending:
            return
        for task in pending:
            task.cancel()
        await asyncio.wait(pending, timeout=_REMAINING_TASKS_GRACE_S)
    left = [t for t in asyncio.all_tasks() if t is not current]
    if left:
        log.warning("background tasks still running at shutdown: %s", left)


class DialogOpener(Protocol):
    """Opens the config dialog on a section, on one window of the Windows
    section (the tray's "Show in settings"), or on Layouts with a captured
    layout to name (the tray's "Save current as new layout…")."""

    def __call__(
        self,
        section: str | None,
        window_id: WindowId | None = None,
        *,
        layout_entries: tuple[LayoutEntry, ...] | None = None,
    ) -> None: ...


def _handle_intent(
    intent: Intent,
    *,
    close_event: asyncio.Event,
    reducer: Reducer,
    open_dialog: DialogOpener | None = None,
    exclude_window: Callable[[WindowInfo], None] | None = None,
) -> None:
    """Translate a UI intent into core work.

    Kept as a plain function (rather than a controller method) so tests
    can exercise the intent→core translation without a QApplication.
    The final ``assert_never`` makes an intent with no branch here a
    mypy error, and an AssertionError if it is reached anyway.
    """
    match intent:
        case Quit():
            # Only trip the close_event; ``main()`` drains its async
            # cleanup in its finally block and then calls app.quit()
            # itself as the last step. Calling app.quit() here stops
            # the qasync loop (which uses Qt's event loop as its
            # engine) before the finally can run, producing the
            # "Event loop stopped before Future completed" traceback.
            close_event.set()
        case TogglePause():
            reducer.toggle_pause()
        case ReapplyRules():
            _spawn(reducer.reapply())
        case ActivateLayout(name):
            _spawn(reducer.activate_layout(name))
        case RevertLayout():
            _spawn(reducer.revert_layout())
        case SaveCurrentLayout():
            if open_dialog is not None:
                _spawn(_save_current_layout(reducer, open_dialog))
            else:
                log.info("save current layout (no dialog wired)")
        case SnapFocused(preset):
            _spawn(_snap_active_window(reducer, preset))
        case OpenConfigDialog(section):
            if open_dialog is not None:
                open_dialog(section)
            else:
                log.info("open config dialog: section=%r (no dialog wired)", section)
        case ForgetWindow(identity):
            reducer.state_store.forget_window(identity)
            reducer.state_store.mark_dirty()
            log.info("forgot the last position of %s", identity)
        case ExcludeWindow(window):
            if exclude_window is not None:
                exclude_window(window)
            else:
                log.info("exclude window %s (no config wired)", window.id)
        case ShowWindowInSettings(window_id):
            if open_dialog is not None:
                open_dialog(SECTION_WINDOWS, window_id)
            else:
                log.info("show window %s (no dialog wired)", window_id)
        case OpenConfigFolder():
            hostenv.open_in_file_manager(paths.config_dir())
        case OpenUrl(url):
            _open_url(url)
        case SetUpExtension():
            _spawn(_set_up_extension())
        case ShowAbout():
            _show_about_dialog()
        case _:
            assert_never(intent)


def _open_url(url: str) -> None:
    """Open ``url`` in the user's browser, outside the AppImage's libraries.

    Under Flatpak Qt routes this through the OpenURI portal, so no network
    or browser permission is needed in the manifest.
    """
    with hostenv.host_environment():
        opened = QDesktopServices.openUrl(QUrl(url))
    if not opened:
        log.warning("could not open %s in a browser", url)


# The open About box. A parentless widget is deleted with its last Python
# reference, and the box is shown without blocking.
_about_box: list[QMessageBox] = []


def _show_about_dialog() -> None:
    """Show the About box: version, license, project URL.

    Its link goes through :func:`_open_url` like every other link; left to
    Qt, the label would open it itself, outside the host environment.
    """
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return
    box = QMessageBox()
    box.setWindowTitle(
        QCoreApplication.translate("perch.app", "About Perch")
    )
    box.setIcon(QMessageBox.Icon.Information)
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setText(
        QCoreApplication.translate(
            "perch.app",
            "<h3>Perch {version}</h3>"
            "<p>Persistent, compositor-aware window geometry "
            "manager for Linux desktops.</p>"
            "<p>License: GPL-3.0-or-later<br>"
            "Home: <a href=\"https://github.com/milnet01/perch\">"
            "github.com/milnet01/perch</a></p>",
        ).format(version=__version__)
    )
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    # Qt's own object name for the message label.
    label = box.findChild(QLabel, "qt_msgbox_label")
    if label is not None:
        label.setOpenExternalLinks(False)
        label.linkActivated.connect(_open_url)
    _about_box[:] = [box]
    box.show()


async def _prepare_extension(backend: WindowBackend) -> GnomeExtension | None:
    """On GNOME, bring Perch's extension up to date and say how it stands;
    None on every other desktop."""
    if type(backend).__name__ != "MutterBackend":
        return None
    from .backend.mutter import install

    try:
        status = await install.prepare_extension()
    except Exception:
        # start() asks again and says what is missing.
        log.exception("could not check the GNOME extension")
        return None
    return _gnome_extension(status.name)


def _gnome_extension(status: str, *, restart_to_use: bool = False) -> GnomeExtension:
    from .backend.mutter import install

    return GnomeExtension(
        status=status,
        install=install.install_extension,
        enable=install.enable_extension,
        folder=install.extension_dir(),
        restart_to_use=restart_to_use,
    )


async def _missing_extension(controller: TrayController) -> GnomeExtension | None:
    """How the extension stands now, for a Perch that started without it."""
    if not controller.state.awaiting_extension:
        return None
    from .backend.mutter import install

    status = await install.extension_status()
    return _gnome_extension(status.name, restart_to_use=True)


# The open extension dialog, held as the About box is.
_extension_dialog: list[GnomeExtensionDialog] = []


async def _set_up_extension() -> None:
    """The tray's "Set up the GNOME extension…", with the status as it is now."""
    from .backend.mutter import install

    status = await install.extension_status()
    dialog = GnomeExtensionDialog(_gnome_extension(status.name, restart_to_use=True))
    _extension_dialog[:] = [dialog]
    dialog.show()


async def _save_current_layout(reducer: Reducer, open_dialog: DialogOpener) -> None:
    """Capture the open windows and open Settings → Layouts to name them
    (docs/09-layouts-profiles.md §"Save current as layout")."""
    try:
        entries = await reducer.capture_layout()
    except BackendError as exc:
        log.warning("save current layout: could not list windows: %s", exc)
        return
    # From Qt's loop, not this task: the name prompt runs a nested event
    # loop, which inside a task stops every other task (perch.ui.modal).
    QTimer.singleShot(
        0, lambda: open_dialog(SECTION_LAYOUTS, layout_entries=entries)
    )


async def _sync_hotkeys(hotkeys: SnapHotkeys, config: Config) -> None:
    """Register the config's snap hotkeys; failures are logged by ``sync``."""
    await hotkeys.sync(config.snaps, config.builtin_hotkeys)


def _snap_hotkeys(backend: WindowBackend, reducer: Reducer) -> SnapHotkeys:
    """Route a snap hotkey's press to the same path as the tray's Snap menu."""
    return SnapHotkeys(
        backend,
        on_snap=lambda name: _spawn(_snap_active_window(reducer, name)),
        describe=lambda name: QCoreApplication.translate(
            "perch.app", "Snap window: {name}"
        ).format(name=name),
    )


async def _snap_active_window(reducer: Reducer, preset: str) -> None:
    """Query the active window and apply ``preset`` to it.

    Uses the reducer's already-live references (backend + config) so
    we pick up the user's current ``[snaps]`` table. Failure modes
    are logged at WARNING and swallowed — the tray menu can't surface
    a modal, so a silent no-op is the least-surprising behaviour.
    """
    backend = reducer.backend
    try:
        info = await backend.get_active_window()
    except BackendUnsupported:
        log.warning(
            "snap focused: backend %s does not report focus — use the "
            "Windows pane's Apply preset button instead",
            type(backend).__name__,
        )
        return
    except BackendError as exc:
        log.warning("snap focused: get_active_window failed: %s", exc)
        return
    if info is None:
        log.info(
            "snap focused: no focused normal window; ignoring (tried %r)",
            preset,
        )
        return

    try:
        outputs = await backend.list_outputs()
    except BackendError as exc:
        log.warning("snap focused: list_outputs failed: %s", exc)
        return

    action = ApplyAction(geometry=PresetGeometry(preset))
    try:
        placement = resolve_action(
            action, info, outputs, reducer.config.snaps
        )
    except ResolveError as exc:
        log.warning(
            "snap focused: cannot resolve preset %r: %s", preset, exc
        )
        return
    if placement.geometry is None or placement.monitor is None:
        log.warning(
            "snap focused: preset %r resolved to an empty placement", preset
        )
        return
    try:
        await backend.set_geometry(
            info.id, placement.geometry, placement.monitor
        )
    except BackendError as exc:
        log.warning(
            "snap focused: backend rejected set_geometry: %s", exc
        )


class _SettingsRequests:
    """Holds ``perch --settings`` requests until the dialog can open.

    A request can arrive while startup still awaits the backend or a
    dialog; the sender has already been told it was delivered, so it
    must not be dropped (docs/01 §Startup step 1).
    """

    def __init__(self, channel: InstanceChannel | None) -> None:
        self._open: Callable[[str | None], None] | None = None
        self._pending = False
        if channel is not None:
            channel.settings_requested.connect(self._on_request)

    def _on_request(self) -> None:
        log.info("opening settings: requested by `perch --settings`")
        if self._open is None:
            self._pending = True
        else:
            self._open(None)

    def deliver_to(
        self, open_dialog: Callable[[str | None], None], *, already_open: bool
    ) -> None:
        """Open requests from now on; open one held request, unless the
        dialog is already open for another reason."""
        self._open = open_dialog
        if self._pending and not already_open:
            open_dialog(None)
        self._pending = False


async def _run_startup_dialogs(
    config: Config,
    backend: WindowBackend,
    *,
    have_host: bool,
    gnome: bool,
    stop: asyncio.Event,
    extension: GnomeExtension | None = None,
) -> tuple[Config, WizardOutcome | None]:
    """First run gets the setup wizard; a later launch on GNOME gets the
    extension dialog when Perch's extension is not on.

    Both come before the backend starts, so an extension switched on here
    is used at once. Both are awaited rather than ``exec()``-ed, so
    background tasks keep running and a stop signal closes them. See
    ``docs/08-ui.md`` §First-run setup wizard.
    """
    if not config.general.onboarding_completed:
        outcome = await run_setup_wizard_async(
            config,
            backend,
            stop=stop,
            have_host=have_host,
            gnome=gnome,
            extension=extension,
        )
        if outcome is not None:
            config = outcome.config
        return config, outcome
    if extension is not None and not extension.ready and not stop.is_set():
        await show_modal(GnomeExtensionDialog(extension), stop)
    return config, None


async def _start_backend(
    backend: WindowBackend, controller: TrayController, tray: TrayIcon
) -> WindowBackend:
    """Start ``backend``; on failure, fall back to MockBackend (UI-only mode).

    Status signals are wired before start() so a synchronous
    backend_connected still updates the tray. docs/01-architecture.md
    §Startup step 4: "If none match, log an error and run in UI-only mode".
    start() is a documented raiser on three backends — the ordinary trigger
    is a second Perch failing to take the bus name.
    """
    unwire = wire_backend_status(backend, controller, tray)
    try:
        await backend.start()
    except ExtensionMissing as exc:
        # GNOME without Perch's extension: the warning state that says what
        # to install, not "no compatible compositor" (docs/08 §Icon states).
        log.error("%s; continuing in UI-only mode", exc)
        unwire()
        backend = MockBackend()
        controller.set_state(
            replace(controller.state, awaiting_extension=True, compositor_missing=False)
        )
        wire_backend_status(backend, controller, tray)
        await backend.start()
    except BackendError as exc:
        log.error(
            "backend %s failed to start (%s); continuing in UI-only mode",
            type(backend).__name__,
            exc,
        )
        # Unwired first: the failed backend's stop() and any late signal
        # must not mark the tray degraded or connected.
        unwire()
        with contextlib.suppress(Exception):
            await backend.stop()
        backend = MockBackend()
        controller.set_state(replace(controller.state, compositor_missing=True))
        wire_backend_status(backend, controller, tray)
        await backend.start()
    return backend


def _tray_feed(controller: TrayController) -> Callable[[Reducer], None]:
    """The reducer's ``on_active_changed``: copy its active profile,
    layout, pause flag and whether a layout can be reverted into the tray
    state."""

    def update(reducer: Reducer) -> None:
        profile, layout = reducer.active_profile, reducer.active_layout
        controller.set_state(
            replace(
                controller.state,
                active_profile=profile.name if profile is not None else None,
                active_layout=layout.name if layout is not None else None,
                paused=reducer.paused,
                can_revert=reducer.can_revert,
            )
        )

    return update


#: Quiet period before the tray's Windows menu is rebuilt. A terminal or a
#: browser can retitle itself many times a second; one rebuild per burst.
_WINDOWS_MENU_DELAY_MS = 500


def _tray_windows_feed(
    controller: TrayController, *, delay_ms: int = _WINDOWS_MENU_DELAY_MS
) -> Callable[[Reducer], None]:
    """The reducer's ``on_windows_changed``: copy the windows it manages into
    the tray state, so the Windows menu is rebuilt (docs/08 §Menu structure).

    Calls within ``delay_ms`` of each other make one rebuild, from the list as
    it stands when the burst ends. The timer is a child of ``controller``, so
    it cannot fire into a deleted tray.
    """
    timer = QTimer(controller)
    timer.setSingleShot(True)
    timer.setInterval(delay_ms)
    latest: list[Reducer] = []

    def flush() -> None:
        if latest:
            controller.set_state(
                replace(controller.state, windows=latest[-1].managed_windows())
            )
            latest.clear()

    timer.timeout.connect(flush)

    def update(reducer: Reducer) -> None:
        latest[:] = [reducer]
        timer.start()  # restarts the quiet period

    return update


def _window_excluder(
    *,
    app: QApplication,
    controller: TrayController,
    reducer: Reducer,
    hotkeys: SnapHotkeys | None,
    notify: Callable[[str], None],
) -> Callable[[WindowInfo], None]:
    """Return ``exclude(window)`` for the tray's "Exclude this window from Perch".

    Adds a pattern for the window's application to ``[exclusions]`` in
    config.toml, keeping the user's comments, and applies the whole file as a
    dialog save does. A file the loader would refuse is not written. A
    failure (no name to exclude by, a config.toml that does not parse or
    that the loader refuses, a malformed ``[exclusions]``, a failed write) is
    logged and passed to ``notify``, which tells the user.
    """

    def exclude(window: WindowInfo) -> None:
        pattern = exclusion_for_window(window)
        if pattern is None:
            log.warning("cannot exclude window %s: it has no app_id or wm_class", window.id)
            notify(
                QCoreApplication.translate(
                    "perch.app",
                    "This window has no application name, so Perch cannot "
                    "exclude it.",
                )
            )
            return
        name = pattern.app_id or pattern.wm_class or ""
        path = paths.config_file()
        try:
            document = load_document(path)
            if not add_exclusion(document, pattern):
                log.info("window %s: its application is already excluded", window.id)
                return
            config = validate_text(tomlkit.dumps(document), str(path))
            write_document(path, document)
        except (OSError, ValueError, ConfigError, TOMLKitError) as exc:
            log.warning("could not exclude %s: %s", name, exc)
            notify(
                QCoreApplication.translate(
                    "perch.app",
                    "Could not exclude {app}: {reason}\n"
                    "Fix config.toml, or use Settings → Exclusions.",
                ).format(app=name, reason=exc)
            )
            return
        log.info("excluded %s from Perch", name)
        _apply_saved_config(
            config, controller=controller, reducer=reducer, app=app, hotkeys=hotkeys
        )

    return exclude


def _dialog_opener(
    *,
    app: QApplication,
    backend: WindowBackend,
    state_store: StateStore,
    controller: TrayController,
    reducer: Reducer,
    hotkeys: SnapHotkeys,
    synced_login: bool | None,
) -> DialogOpener:
    """Return ``open_dialog(section)`` for the tray and ``perch --settings``.

    Each call closes the open dialog, if any, and builds a fresh one from
    the config on disk, so the working copy starts clean. The dialog frees
    itself when it closes (``WA_DeleteOnClose``); the reference held here
    names the open one, and is dropped when it closes.
    """
    dialog_ref: list[ConfigDialog | None] = [None]
    # What autostart was last synced to; see _apply_saved_config.
    last_login: list[bool | None] = [synced_login]

    def forget(dialog: ConfigDialog) -> None:
        if dialog_ref[0] is dialog:
            dialog_ref[0] = None

    def on_saved() -> None:
        config = load_or_create()
        _apply_saved_config(
            config,
            controller=controller,
            reducer=reducer,
            app=app,
            hotkeys=hotkeys,
            synced_login=last_login[0],
        )
        last_login[0] = config.general.start_at_login

    def open_dialog(
        section: str | None,
        window_id: WindowId | None = None,
        *,
        layout_entries: tuple[LayoutEntry, ...] | None = None,
    ) -> None:
        current = dialog_ref[0]
        if current is not None:
            current.close()
        dialog = ConfigDialog(
            _config_for_dialog(reducer),
            paths.config_file(),
            backend=backend,
            state_store=state_store,
            rules_trace=reducer,
            gnome_extension=lambda: _missing_extension(controller),
        )
        if window_id is not None:
            dialog.select_window(window_id)
        elif section is not None:
            dialog.select_section(section)
        dialog.saved.connect(on_saved)
        dialog.finished.connect(lambda _result: forget(dialog))
        dialog_ref[0] = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if layout_entries is not None:
            # After show(): the name prompt is the dialog's child.
            dialog.capture_layout(layout_entries)

    return open_dialog


def _intent_slot(
    *,
    close_event: asyncio.Event,
    reducer: Reducer,
    open_dialog: DialogOpener,
    exclude_window: Callable[[WindowInfo], None] | None = None,
) -> Callable[[Intent], None]:
    """The slot for ``TrayController.intent``.

    Drops every intent once shutdown has begun (docs/01 §Teardown order
    step 1: the close event is the shutdown flag). Logs, rather than
    raises, what a handler throws: an exception escaping a Qt slot goes to
    stderr only, so a menu item that failed would leave no trace in
    ``perch.log``.
    """

    def slot(intent: Intent) -> None:
        if close_event.is_set():
            log.info("shutting down; ignoring %r", intent)
            return
        try:
            _handle_intent(
                intent,
                close_event=close_event,
                reducer=reducer,
                open_dialog=open_dialog,
                exclude_window=exclude_window,
            )
        except Exception:
            log.exception("tray action %r failed", intent)

    return slot


def _load_startup_config() -> tuple[Config, str | None]:
    """The config to start on, and the load error if it is not the user's.

    When neither config.toml nor its backup loads, Perch starts on the
    built-in defaults instead of exiting (docs/08 §Validation and error
    surfacing). They are held in memory only: nothing here writes, so the
    broken file stays for the user to fix, and Settings opens read-only on
    it. The defaults count as onboarded because the setup wizard saves
    config.toml.
    """
    try:
        return load_or_create(), None
    except ConfigError as exc:
        log.error("config error: %s; running on built-in defaults", exc)
        return Config(general=GeneralSettings(onboarding_completed=True)), str(exc)


def _config_for_dialog(reducer: Reducer) -> Config:
    """The config Settings shows when config.toml itself does not load.

    The dialog builds its pages from the file; this copy only fills the
    read-only view of a broken file, so it is the one Perch is running on
    when no backup loads either.
    """
    try:
        return load_or_create()
    except ConfigError:
        return reducer.config


async def main(
    *,
    have_sni_host: bool | None = None,
    gnome_wayland: bool | None = None,
    settings_requests: InstanceChannel | None = None,
    open_settings: bool = False,
    on_shutdown: Callable[[], None] | None = None,
) -> int:
    """Run Perch. Returns the process exit code.

    ``on_shutdown`` is called once, as teardown begins; ``cli()`` arms its
    exit watchdog from it (``docs/01-architecture.md`` §Teardown order).

    Loads config, chooses a backend via :func:`perch.backend.select`,
    runs the first-run dialogs, shows the tray icon and wires the reducer.

    ``have_sni_host`` and ``gnome_wayland`` are probed synchronously in
    :func:`perch.__main__.cli` before the asyncio loop starts —
    sdbus's sync-read API refuses to run with an active loop attached.
    Callers can override both for tests (e.g. to simulate a negative
    SNI probe on GNOME Wayland); ``None`` probes live.
    """
    config, load_error = _load_startup_config()
    apply_log_level(config.general.log_level)
    log.info(
        "perch started: schema_version=%s, %d rules, %d layouts, %d profiles",
        config.schema_version,
        len(config.rules),
        len(config.layouts),
        len(config.profiles),
    )

    app = QApplication.instance()
    if not isinstance(app, QApplication):
        # Not an assert: ``python -O`` strips those.
        raise RuntimeError("main() requires a QApplication to exist first")

    install_translators(app)
    apply_theme(app, config.general.theme)

    # Perch is a tray app — closing the Preferences dialog must not
    # terminate the process. Qt's default ``quitOnLastWindowClosed``
    # treats a ``QSystemTrayIcon`` as "not a window" and fires
    # ``aboutToQuit`` the moment the user clicks ✕ on the dialog,
    # which races the async teardown in ``main()``'s finally block
    # ("Event loop stopped before Future completed"). Opting out here
    # makes the tray icon + asyncio-loop the authoritative lifetime
    # owners; the dialog close button only hides the dialog.
    app.setQuitOnLastWindowClosed(False)

    # First of all the bus calls: in a Flatpak sdbus does not find the bus by
    # itself. Without one, Perch still runs in UI-only mode.
    try:
        open_session_bus()
    except Exception as exc:
        log.warning("no session bus: %s", exc)

    # Reconcile autostart with the current ``start_at_login`` value. On
    # Flatpak this schedules the portal call as a background task, which
    # runs on while the startup dialogs below are open. Not on the built-in
    # defaults: their value is not the user's choice.
    if load_error is None:
        autostart.sync_from_config(config)

    close_event = asyncio.Event()
    app.aboutToQuit.connect(close_event.set)
    # Held from here, so a request during startup is not lost.
    settings = _SettingsRequests(settings_requests)

    # SIGINT (Ctrl+C at the terminal) and SIGTERM (logout) take the same
    # clean-shutdown path as the tray's Quit. The handler only trips
    # ``close_event``: calling ``app.quit()`` here would stop the qasync
    # loop before ``main()``'s finally block can run its async teardown.
    def _on_stop_signal() -> None:
        log.info("signal received; shutting down")
        close_event.set()

    _install_signal_handlers(asyncio.get_running_loop(), _on_stop_signal)

    # A negative SNI probe on GNOME Wayland surfaces the AppIndicator hint;
    # on other desktops the tray is still created, because the watcher
    # probe can miss transient or older hosts and the fallthrough is just
    # "icon never becomes visible".
    have_host = sni_host_available() if have_sni_host is None else have_sni_host
    gnome = is_gnome_wayland() if gnome_wayland is None else gnome_wayland
    needs_appindicator = False
    if not have_host:
        if gnome:
            needs_appindicator = True
        else:
            log.warning(
                "no StatusNotifierHost detected; tray icon may be invisible"
            )

    # Backend selection falls back to MockBackend when no real transport is
    # available (headless dev boxes, ``PERCH_BACKEND=mock``). It runs ahead
    # of tray bring-up because the wizard's Compositor row needs it.
    backend = _select_backend()
    extension = await _prepare_extension(backend)
    config, wizard_outcome = await _run_startup_dialogs(
        config,
        backend,
        have_host=have_host,
        gnome=gnome,
        stop=close_event,
        extension=extension,
    )
    if close_event.is_set():
        # Stopped (logout, Ctrl+C, a quit) while a startup dialog was open:
        # nothing has started yet, so there is nothing to tear down.
        log.info("stopped during startup")
        if on_shutdown is not None:
            on_shutdown()
        await _cancel_remaining_tasks()
        app.quit()
        return 0

    controller = TrayController(_initial_tray_state(config, backend=backend))
    tray = TrayIcon(controller, icons=load_tray_icons())
    tray.show()
    backend = await _start_backend(backend, controller, tray)
    # From here on the backend is running, so every exit — including a
    # raise from reducer.start() or the dialog before the loop is reached —
    # must pass through the teardown below. Otherwise the KWin script stays
    # loaded and the bus name held.
    reducer: Reducer | None = None
    try:
        state_store = StateStore(paths.state_dir() / "state.json")
        try:
            state_store.load()
        except Exception:
            # load() is contracted to degrade to an empty store rather than raise,
            # but a store that somehow does raise must not take startup with it:
            # the user loses restore-on-open, not the application.
            log.exception("state.json could not be loaded; starting with empty state")
        reducer = Reducer(
            backend=backend,
            config=config,
            state_store=state_store,
            notify_skipped=make_skipped_entries_notifier(tray),
            on_active_changed=_tray_feed(controller),
            on_windows_changed=_tray_windows_feed(controller),
        )
        reducer.bind_signals()
        await reducer.start()
        hotkeys = _snap_hotkeys(backend, reducer)
        await _sync_hotkeys(hotkeys, config)

        open_dialog = _dialog_opener(
            app=app,
            backend=backend,
            state_store=state_store,
            controller=controller,
            reducer=reducer,
            hotkeys=hotkeys,
            synced_login=(
                config.general.start_at_login if load_error is None else None
            ),
        )
        # "Show me what else Perch can do" on the wizard's last page,
        # `perch --settings` starting this copy, or a config.toml the user
        # must fix: Settings names the error or the skipped entries.
        open_now = (
            open_settings
            or load_error is not None
            or bool(config.warnings)
            or (wizard_outcome is not None and wizard_outcome.show_config_dialog)
        )
        if open_now:
            open_dialog(None)
        settings.deliver_to(open_dialog, already_open=open_now)
        if needs_appindicator and wizard_outcome is None:
            _show_appindicator_hint()  # the wizard has said it already
        controller.intent.connect(
            _intent_slot(
                close_event=close_event,
                reducer=reducer,
                open_dialog=open_dialog,
                exclude_window=_window_excluder(
                    app=app,
                    controller=controller,
                    reducer=reducer,
                    hotkeys=hotkeys,
                    notify=make_warning_notifier(tray),
                ),
            )
        )

        await close_event.wait()
    finally:
        if on_shutdown is not None:
            on_shutdown()
        # docs/01-architecture.md §Teardown order: cancel background tasks and
        # gather (step 2) before stopping the backend (step 3).
        await _cancel_intent_tasks()
        # Each stop is independent. reducer.stop() flushes state.json, which
        # raises OSError on a full or read-only $XDG_STATE_HOME — and that must
        # not leave the KWin script loaded and the bus name held.
        if reducer is not None:
            try:
                await reducer.stop()
            except Exception:
                log.exception("reducer shutdown failed; continuing to stop backend")
        try:
            await backend.stop()
        except Exception:
            log.exception("backend shutdown failed")
        await _cancel_remaining_tasks()

    # Async cleanup is done — now tell Qt to wind down. ``app.quit()``
    # stops the qasync loop, which ``asyncio.run`` then closes cleanly.
    # This is the only place that calls ``app.quit()``; putting it in
    # the Quit-intent handler or the SIGINT handler would stop the
    # loop mid-finally (qasync: "Event loop stopped before Future
    # completed").
    app.quit()
    return 0


def _install_signal_handlers(
    loop: asyncio.AbstractEventLoop, handler: Callable[[], None]
) -> None:
    """Route SIGINT and SIGTERM to ``handler``, each independently.

    Windows' ProactorEventLoop does not implement add_signal_handler; qasync
    on Linux does. One refusal must not skip the other signal — SIGTERM is
    what the session manager sends at logout.
    """
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, handler)


def allow_headless_bootstrap() -> None:
    """Set ``QT_QPA_PLATFORM=offscreen`` when no display is available.

    Used by ``cli()`` before it builds the QApplication (keeps CI smoke runs
    working without a display) and by tests. No-op when ``DISPLAY`` / ``WAYLAND_DISPLAY``
    are already set or the variable is pre-configured.
    """
    if os.environ.get("QT_QPA_PLATFORM"):
        return
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

