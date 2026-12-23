"""Tray icon + dynamic menu.

Menu structure follows ``docs/08-ui.md`` §Menu structure. The module is
split into four responsibilities so the Qt-heavy pieces stay testable:

* :class:`TrayState` — the snapshot of reducer state the menu reads from.
  A frozen dataclass keeps tests declarative.
* :func:`build_tray_menu` — pure function: state → ``QMenu`` + actions
  wired to a ``TrayController``. Tested without a running tray host.
* :class:`TrayController` — emits :class:`~perch.ui.intents.Intent` values
  as a Qt signal. The core subscribes and translates intents into reducer
  work. Action triggers call controller methods which emit the signal;
  tests invoke those methods directly instead of simulating clicks.
* :class:`TrayIcon` — thin ``QSystemTrayIcon`` shell that listens to
  :meth:`TrayController.state_changed` and calls ``setContextMenu`` with a
  freshly-built menu. ``QMenu.aboutToShow`` is not used (QTBUG-55911 leaves
  it unemitted for tray-attached menus on Linux).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QObject, Signal
from PySide6.QtGui import QActionGroup, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from perch.core.identity import compute_identity
from perch.core.snaps import SnapPreset

from .icons import TrayIcons
from .intents import (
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
from .links import FUNDING_LINKS, ISSUES_URL

# ``pyside6-lupdate`` only extracts strings from literal
# ``QCoreApplication.translate("…", "…")`` or ``self.tr(…)`` calls and
# from ``QT_TR_NOOP("…")`` markers — a Python-level wrapper breaks
# extraction. The inline form in :func:`build_tray_menu` is verbose but
# is the idiomatic Qt-Linguist-compatible pattern.

if TYPE_CHECKING:
    from perch.backend.types import WindowInfo

log = logging.getLogger(__name__)


class TrayIconState(Enum):
    """Which variant the tray should currently display.

    Mapped from :class:`TrayState` by :meth:`TrayState.icon_state`.
    ``normal`` is the default; ``warning`` covers the degraded-backend
    and awaiting-extension cases per :file:`docs/08-ui.md` §Icon states;
    ``error`` is reserved for "no compatible compositor detected" when
    the backend selector returns :class:`BackendUnavailable`.
    """

    NORMAL = "normal"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class TrayState:
    """Read-only snapshot of the state the tray menu needs."""

    active_profile: str | None
    active_layout: str | None
    available_layouts: tuple[str, ...]
    user_snaps: tuple[SnapPreset, ...] = ()
    windows: tuple[WindowInfo, ...] = ()
    paused: bool = False
    #: "Revert layout" has windows to put back (Reducer.can_revert).
    can_revert: bool = False
    backend_degraded: bool = False
    awaiting_extension: bool = False
    compositor_missing: bool = False

    @property
    def header(self) -> str:
        prof = self.active_profile or QCoreApplication.translate(
            "perch.ui.tray", "idle"
        )
        layout = self.active_layout or QCoreApplication.translate(
            "perch.ui.tray", "no layout"
        )
        return QCoreApplication.translate(
            "perch.ui.tray", "Perch — {profile} / {layout}"
        ).format(profile=prof, layout=layout)

    @property
    def icon_state(self) -> TrayIconState:
        """Derive the tray-icon variant. ``error`` wins over ``warning``."""
        if self.compositor_missing:
            return TrayIconState.ERROR
        if self.backend_degraded or self.awaiting_extension:
            return TrayIconState.WARNING
        return TrayIconState.NORMAL

    @property
    def tooltip(self) -> str:
        """User-facing tooltip text, matching :file:`docs/08-ui.md`."""
        if self.compositor_missing:
            return QCoreApplication.translate(
                "perch.ui.tray", "Perch — no compatible compositor detected"
            )
        if self.backend_degraded:
            return QCoreApplication.translate(
                "perch.ui.tray", "Perch — backend disconnected"
            )
        if self.awaiting_extension:
            return QCoreApplication.translate(
                "perch.ui.tray",
                "Perch — install the GNOME Shell extension to enable window management",
            )
        return self.header


# Built-in snap presets — ``(preset_id, source_language_label)``. Labels
# are marked with ``QT_TRANSLATE_NOOP`` under the ``perch.ui.tray`` context
# so lupdate extracts them into the *same* context the menu-build translate
# call looks them up under (:func:`build_tray_menu`); a bare ``QT_TR_NOOP``
# would file them under the empty context and the lookup would never resolve.
# ``cast`` to ``str`` because PySide6's ``QT_TRANSLATE_NOOP`` typing stub
# returns ``object`` even though the runtime value is the source string.
BUILTIN_SNAP_MENU_ITEMS: tuple[tuple[str, str], ...] = (
    ("maximize", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Maximize on this monitor"))),
    ("left-half", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Left half"))),
    ("right-half", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Right half"))),
    ("top-left", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Top-left quarter"))),
    ("top-right", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Top-right quarter"))),
    ("bottom-left", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Bottom-left quarter"))),
    ("bottom-right", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Bottom-right quarter"))),
    # "Centre" keeps the current window size and repositions to the
    # centre of the work area; "Centre (60%)" is the legacy 60%-sized
    # rectangle. Both ride on the same preset pipeline.
    ("center-in-place", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Centre (keep size)"))),
    ("center-60", cast(str, QT_TRANSLATE_NOOP("perch.ui.tray", "Centre (60%)"))),
)


def _menu_text(name: str) -> str:
    """``name`` as QAction text shows it: a lone '&' marks a mnemonic."""
    return name.replace("&", "&&")


#: The most windows the Windows submenu lists; the rest are a click away in
#: Settings → Windows. A menu taller than the screen scrolls awkwardly.
MAX_WINDOW_ITEMS = 20
#: Longer titles are cut, so one browser tab cannot make the menu screen-wide.
_TITLE_CHARS = 50


def _window_app(info: WindowInfo) -> str:
    return info.app_id or info.wm_class or QCoreApplication.translate(
        "perch.ui.tray", "unknown app"
    )


def _printable(text: str) -> str:
    """``text`` with each control character (tab, newline, …) as a space: a
    menu label shows them as boxes or breaks the line."""
    return "".join(" " if not c.isprintable() else c for c in text)


def _window_label(info: WindowInfo) -> str:
    """'app — "title"', the title cut to _TITLE_CHARS."""
    title = _printable(info.title)
    if len(title) > _TITLE_CHARS:
        title = title[: _TITLE_CHARS - 1] + "…"
    return QCoreApplication.translate("perch.ui.tray", '{app} — "{title}"').format(
        app=_printable(_window_app(info)), title=title
    )


def _add_forget_and_exclude(
    window_menu: QMenu, info: WindowInfo, controller: TrayController
) -> None:
    """Forget and Exclude, for a window with an app_id or wm_class: both act
    on the application's name, so a nameless window gets neither."""
    forget = window_menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Forget this window")
    )
    identity = compute_identity(info)
    forget.triggered.connect(
        lambda _checked=False, _id=identity: controller.emit_intent(
            ForgetWindow(_id)
        )
    )
    exclude = window_menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Exclude this window from Perch")
    )
    exclude.triggered.connect(
        lambda _checked=False, _w=info: controller.emit_intent(ExcludeWindow(_w))
    )


def _add_windows_menu(
    menu: QMenu, state: TrayState, controller: TrayController
) -> None:
    """The Windows submenu: one submenu per managed window, sorted by
    application then title, each with Forget / Exclude / Show in settings."""
    windows_menu = menu.addMenu(
        QCoreApplication.translate("perch.ui.tray", "Windows")
    )
    ordered = sorted(
        state.windows,
        key=lambda w: (_window_app(w).casefold(), w.title.casefold(), w.id),
    )
    if not ordered:
        empty = windows_menu.addAction(
            QCoreApplication.translate("perch.ui.tray", "(no windows)")
        )
        empty.setEnabled(False)
        return
    for info in ordered[:MAX_WINDOW_ITEMS]:
        window_menu = windows_menu.addMenu(_menu_text(_window_label(info)))
        if info.app_id or info.wm_class:
            _add_forget_and_exclude(window_menu, info, controller)
        show = window_menu.addAction(
            QCoreApplication.translate("perch.ui.tray", "Show in settings")
        )
        show.triggered.connect(
            lambda _checked=False, _wid=info.id: controller.emit_intent(
                ShowWindowInSettings(_wid)
            )
        )
    hidden = len(ordered) - MAX_WINDOW_ITEMS
    if hidden > 0:
        windows_menu.addSeparator()
        more = windows_menu.addAction(
            QCoreApplication.translate(
                "perch.ui.tray", "{count} more — show all in settings…"
            ).format(count=hidden)
        )
        # "windows" is dialog.SECTION_WINDOWS; the dialog imports this module.
        more.triggered.connect(
            lambda _checked=False: controller.emit_intent(OpenConfigDialog("windows"))
        )


def _add_layout_tools(
    layouts_menu: QMenu, state: TrayState, controller: TrayController
) -> None:
    """Revert, Save current and Manage, below the layout list."""
    layouts_menu.addSeparator()
    revert = layouts_menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Revert layout")
    )
    revert.setEnabled(state.can_revert)
    revert.triggered.connect(
        lambda _checked=False: controller.emit_intent(RevertLayout())
    )
    save = layouts_menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Save current as new layout…")
    )
    save.triggered.connect(
        lambda _checked=False: controller.emit_intent(SaveCurrentLayout())
    )
    manage = layouts_menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Manage layouts…")
    )
    # "layouts" is dialog.SECTION_LAYOUTS; the dialog imports this module.
    manage.triggered.connect(
        lambda _checked=False: controller.emit_intent(OpenConfigDialog("layouts"))
    )


class TrayController(QObject):
    """State owner + intent emitter for the tray.

    The tray icon and the menu builder talk to this controller rather than
    to the core directly. The core subscribes to
    :attr:`intent` once and translates each emitted value into reducer
    or backend work.
    """

    intent = Signal(object)           # perch.ui.intents.Intent
    state_changed = Signal()

    def __init__(self, state: TrayState, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = state

    @property
    def state(self) -> TrayState:
        return self._state

    def set_state(self, state: TrayState) -> None:
        if state == self._state:
            return
        self._state = state
        self.state_changed.emit()

    # ── Slots the menu actions fire ────────────────────────────────────────
    def emit_intent(self, intent: Intent) -> None:
        """Public re-emit hook used both by action triggers and by tests."""
        log.debug("tray intent: %r", intent)
        self.intent.emit(intent)


def build_tray_menu(
    state: TrayState,
    controller: TrayController,
    parent: QWidget | None = None,
) -> QMenu:
    """Build a fresh ``QMenu`` reflecting ``state``.

    Pure in the sense that given the same (state, controller) the result
    has identical text, ordering and action wiring. Callers are expected
    to throw the previous menu away and ``setContextMenu(new_menu)``.

    ``parent`` must be a ``QWidget`` (or None) because ``QMenu`` inherits
    from ``QWidget`` — the ``QSystemTrayIcon`` that owns the menu is a
    ``QObject``, so callers from :class:`TrayIcon` pass ``None`` and keep
    the menu alive via a strong instance attribute.
    """
    menu = QMenu(parent)

    header = menu.addAction(_menu_text(state.header))
    header.setEnabled(False)
    if state.awaiting_extension:
        set_up = menu.addAction(
            QCoreApplication.translate("perch.ui.tray", "Set up the GNOME extension…")
        )
        set_up.triggered.connect(
            lambda _checked=False: controller.emit_intent(SetUpExtension())
        )
    menu.addSeparator()

    # Layouts submenu ------------------------------------------------------
    layouts_menu = menu.addMenu(
        QCoreApplication.translate("perch.ui.tray", "Layouts")
    )
    # Exclusive, so clicking the ticked layout leaves it ticked rather
    # than showing no layout active while one is.
    layout_group = QActionGroup(layouts_menu)
    layout_group.setExclusive(True)
    none_action = layouts_menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "(none)")
    )
    none_action.setCheckable(True)
    layout_group.addAction(none_action)
    none_action.setChecked(state.active_layout is None)
    none_action.triggered.connect(
        lambda _checked=False: controller.emit_intent(ActivateLayout(None))
    )
    for name in state.available_layouts:
        act = layouts_menu.addAction(_menu_text(name))
        act.setCheckable(True)
        layout_group.addAction(act)
        act.setChecked(state.active_layout == name)
        act.triggered.connect(
            lambda _checked=False, _n=name: controller.emit_intent(
                ActivateLayout(_n)
            )
        )
    _add_layout_tools(layouts_menu, state, controller)

    # Snap focused submenu -------------------------------------------------
    snap_menu = menu.addMenu(
        QCoreApplication.translate("perch.ui.tray", "Snap focused window")
    )
    for preset_id, label in BUILTIN_SNAP_MENU_ITEMS:
        # ``label`` is a ``QT_TRANSLATE_NOOP("perch.ui.tray", …)`` literal
        # extracted above; translate at display time against the same
        # ``perch.ui.tray`` context lupdate recorded for the NOOP marker.
        act = snap_menu.addAction(
            QCoreApplication.translate("perch.ui.tray", label)
        )
        act.triggered.connect(
            lambda _checked=False, _p=preset_id: controller.emit_intent(
                SnapFocused(_p)
            )
        )
    if state.user_snaps:
        snap_menu.addSeparator()
        for preset in state.user_snaps:
            act = snap_menu.addAction(_menu_text(preset.name))
            act.triggered.connect(
                lambda _checked=False, _p=preset.name: controller.emit_intent(
                    SnapFocused(_p)
                )
            )

    _add_windows_menu(menu, state, controller)

    menu.addSeparator()

    # Pause Perch + reapply -----------------------------------------------
    pause_action = menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Pause Perch")
    )
    pause_action.setCheckable(True)
    pause_action.setChecked(state.paused)
    pause_action.triggered.connect(
        lambda _checked=False: controller.emit_intent(TogglePause())
    )

    reapply = menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Reapply rules now")
    )
    reapply.triggered.connect(
        lambda _checked=False: controller.emit_intent(ReapplyRules())
    )

    menu.addSeparator()

    # Config + folder ------------------------------------------------------
    configure = menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Configure Perch…")
    )
    configure.triggered.connect(
        lambda _checked=False: controller.emit_intent(OpenConfigDialog(None))
    )
    folder = menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Open config folder")
    )
    folder.triggered.connect(
        lambda _checked=False: controller.emit_intent(OpenConfigFolder())
    )

    menu.addSeparator()

    # Support + feedback ----------------------------------------------------
    donate_menu = menu.addMenu(
        QCoreApplication.translate("perch.ui.tray", "Donate")
    )
    for link in FUNDING_LINKS:
        # Destination names are proper nouns, so they are not translated.
        act = donate_menu.addAction(link.label)
        act.triggered.connect(
            lambda _checked=False, url=link.url: controller.emit_intent(
                OpenUrl(url)
            )
        )
    report = menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Report an issue")
    )
    report.triggered.connect(
        lambda _checked=False: controller.emit_intent(OpenUrl(ISSUES_URL))
    )

    about = menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "About Perch")
    )
    about.triggered.connect(
        lambda _checked=False: controller.emit_intent(ShowAbout())
    )
    quit_action = menu.addAction(
        QCoreApplication.translate("perch.ui.tray", "Quit Perch")
    )
    quit_action.triggered.connect(
        lambda _checked=False: controller.emit_intent(Quit())
    )

    return menu


class TrayIcon(QSystemTrayIcon):
    """Thin ``QSystemTrayIcon`` shell driven by a :class:`TrayController`.

    The icon subscribes to the controller's ``state_changed`` signal and
    rebuilds its context menu each time. Activation (left/middle/right-
    click) is routed through :meth:`_on_activated` so tests can call it
    directly without simulating a real tray host — see
    ``docs/08-ui.md`` §Menu structure.
    """

    def __init__(
        self,
        controller: TrayController,
        icons: TrayIcons | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._icons = icons
        self._controller = controller
        self._update_icon()
        self._rebuild_menu()
        controller.state_changed.connect(self._on_state_changed)
        self.activated.connect(self._on_activated)
        self._update_tooltip()

    def _on_state_changed(self) -> None:
        self._update_icon()
        self._rebuild_menu()

    def _rebuild_menu(self) -> None:
        # parent=None because QSystemTrayIcon is a QObject, not a QWidget,
        # and QMenu requires a QWidget parent.
        menu = build_tray_menu(self._controller.state, self._controller, None)
        self.setContextMenu(menu)
        # Keep a strong ref; QSystemTrayIcon does not take ownership of
        # the menu on every platform.
        self._menu = menu
        self._update_tooltip()

    def _update_icon(self) -> None:
        """Swap ``setIcon`` to match the current :class:`TrayIconState`.

        No-op when constructed without a :class:`TrayIcons` bundle — tests
        that don't care about icon art pass ``icons=None`` and Qt draws a
        placeholder.
        """
        if self._icons is None:
            return
        state = self._controller.state.icon_state
        icon: QIcon
        if state is TrayIconState.ERROR:
            icon = self._icons.error
        elif state is TrayIconState.WARNING:
            icon = self._icons.warning
        else:
            icon = self._icons.normal
        self.setIcon(icon)

    def _update_tooltip(self) -> None:
        self.setToolTip(self._controller.state.tooltip)

    def _on_activated(
        self, reason: QSystemTrayIcon.ActivationReason
    ) -> None:
        """Handle tray-icon activation.

        * Left / right click → show the context menu. Qt does this for us
          when a ``contextMenu`` is set; the hook is here so subclasses or
          tests can override if needed.
        * Middle click → toggle "Pause Perch" (the panic switch per
          docs/08-ui.md §Menu structure).
        """
        if reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self._controller.emit_intent(TogglePause())
