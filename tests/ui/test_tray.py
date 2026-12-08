"""Tests for the tray menu + controller.

Per the pytest-qt + qasync research (see docs/11-roadmap.md §Phase 2.5
research log), these tests never instantiate a real ``QSystemTrayIcon``.
The tray is a thin shell; the menu is a pure function of state, and the
controller's intent emission is the testable contract.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QMenu

from perch.backend.types import Geometry, WindowInfo, WindowState, WindowType
from perch.core.actions import AbsoluteGeometry
from perch.core.snaps import SnapPreset
from perch.ui.intents import (
    ActivateLayout,
    ExcludeWindow,
    ForgetWindow,
    OpenConfigDialog,
    OpenConfigFolder,
    OpenUrl,
    Quit,
    ReapplyRules,
    RevertLayout,
    SaveCurrentLayout,
    ShowAbout,
    ShowWindowInSettings,
    SnapFocused,
    TogglePause,
)
from perch.ui.links import FUNDING_LINKS, ISSUES_URL
from perch.ui.tray import (
    BUILTIN_SNAP_MENU_ITEMS,
    MAX_WINDOW_ITEMS,
    TrayController,
    TrayState,
    build_tray_menu,
)

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _empty_state() -> TrayState:
    return TrayState(
        active_profile=None,
        active_layout=None,
        available_layouts=(),
    )


def _populated_state() -> TrayState:
    user_snap = SnapPreset(
        name="my-center",
        geometry=AbsoluteGeometry(100, 100, 800, 600),
        monitor=None,
    )
    return TrayState(
        active_profile="docked",
        active_layout="coding",
        available_layouts=("coding", "writing", "media"),
        user_snaps=(user_snap,),
        paused=True,
    )


def _action_texts(menu: QMenu) -> list[str]:
    """Return visible top-level action labels (skip separators)."""
    return [a.text() for a in menu.actions() if not a.isSeparator()]


# ── Menu structure ──────────────────────────────────────────────────────


def test_build_menu_has_documented_top_level_entries(qtbot: QtBot) -> None:
    """docs/08-ui.md §Menu structure pins the top-level ordering."""
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    texts = _action_texts(menu)
    assert texts == [
        "Perch — idle / no layout",
        "Layouts",
        "Snap focused window",
        "Windows",
        "Pause Perch",
        "Reapply rules now",
        "Configure Perch…",
        "Open config folder",
        "Donate",
        "Report an issue",
        "About Perch",
        "Quit Perch",
    ]


def test_header_reflects_active_profile_and_layout(qtbot: QtBot) -> None:
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    header = next(a for a in menu.actions() if not a.isSeparator())
    assert header.text() == "Perch — docked / coding"
    assert not header.isEnabled()


def _submenu(menu: QMenu, parent_text: str) -> QMenu:
    """Return the submenu attached to the action with ``parent_text``.

    The returned Python wrapper is held in the caller's local; to keep
    the shiboken wrapper alive we access the QMenu through the parent
    menu's internal child-menu list (PySide6 sometimes releases the
    wrapper returned by ``QAction.menu()`` between lookups under qtbot's
    cleanup).
    """
    submenu = None
    for child in menu.findChildren(QMenu):
        if child.title() == parent_text:
            submenu = child
            break
    assert submenu is not None, f"no submenu titled {parent_text!r}"
    return submenu


def test_layouts_submenu_lists_available_layouts_with_active_checked(
    qtbot: QtBot,
) -> None:
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    layouts = _submenu(menu, "Layouts")
    sub_texts = [a.text() for a in layouts.actions()]
    assert sub_texts == [
        "(none)",
        "coding",
        "writing",
        "media",
        "",
        "Revert layout",
        "Save current as new layout…",
        "Manage layouts…",
    ]

    active = next(a for a in layouts.actions() if a.text() == "coding")
    assert active.isCheckable()
    assert active.isChecked()

    none_entry = next(a for a in layouts.actions() if a.text() == "(none)")
    assert not none_entry.isChecked()


def test_snap_submenu_contains_all_builtins_in_order(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    snap = _submenu(menu, "Snap focused window")
    labels = [a.text() for a in snap.actions()]
    assert labels == [lbl for _, lbl in BUILTIN_SNAP_MENU_ITEMS]


def test_snap_submenu_appends_user_snaps_after_separator(
    qtbot: QtBot,
) -> None:
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    snap = _submenu(menu, "Snap focused window")
    actions = snap.actions()

    # First N builtins, separator, one user preset.
    builtin_count = len(BUILTIN_SNAP_MENU_ITEMS)
    assert [a.text() for a in actions[:builtin_count]] == [
        lbl for _, lbl in BUILTIN_SNAP_MENU_ITEMS
    ]
    assert actions[builtin_count].isSeparator()
    assert actions[builtin_count + 1].text() == "my-center"


def test_pause_action_reflects_state(qtbot: QtBot) -> None:
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    pause = next(a for a in menu.actions() if a.text() == "Pause Perch")
    assert pause.isCheckable()
    assert pause.isChecked()


# ── Intent emission ─────────────────────────────────────────────────────


def _trigger(menu: QMenu, text: str) -> None:
    """Trigger the top-level action with that text."""
    action = next(a for a in menu.actions() if a.text() == text)
    action.trigger()


def _trigger_sub(menu: QMenu, parent_text: str, child_text: str) -> None:
    submenu = _submenu(menu, parent_text)
    child = next(a for a in submenu.actions() if a.text() == child_text)
    child.trigger()


def test_quit_action_emits_quit_intent(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger(menu, "Quit Perch")
    assert isinstance(blocker.args[0], Quit)


def test_reapply_rules_action_emits_reapply_intent(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger(menu, "Reapply rules now")
    assert isinstance(blocker.args[0], ReapplyRules)


def test_pause_action_emits_toggle_intent(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger(menu, "Pause Perch")
    assert isinstance(blocker.args[0], TogglePause)


def test_configure_action_emits_open_config_dialog(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger(menu, "Configure Perch…")
    assert isinstance(blocker.args[0], OpenConfigDialog)


def test_open_config_folder_action_emits_open_folder(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger(menu, "Open config folder")
    assert isinstance(blocker.args[0], OpenConfigFolder)


def test_about_action_emits_show_about(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger(menu, "About Perch")
    assert isinstance(blocker.args[0], ShowAbout)


def test_report_an_issue_emits_open_url_intent(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger(menu, "Report an issue")
    intent = blocker.args[0]
    assert isinstance(intent, OpenUrl)
    assert intent.url == ISSUES_URL


def test_donate_submenu_lists_every_funding_destination(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    donate = next(a for a in menu.actions() if a.text() == "Donate").menu()
    assert isinstance(donate, QMenu)
    assert _action_texts(donate) == [link.label for link in FUNDING_LINKS]


def test_donate_entry_emits_its_own_url(qtbot: QtBot) -> None:
    """Each entry must carry its own URL, not the last one bound.

    A lambda closing over the loop variable would give every entry the
    final destination — the classic late-binding bug, and one nobody
    would notice until they clicked the wrong link.
    """
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    for link in FUNDING_LINKS:
        with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
            _trigger_sub(menu, "Donate", link.label)
        intent = blocker.args[0]
        assert isinstance(intent, OpenUrl)
        assert intent.url == link.url


def test_layout_selection_emits_activate_layout_intent(qtbot: QtBot) -> None:
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger_sub(menu, "Layouts", "writing")
    intent = blocker.args[0]
    assert isinstance(intent, ActivateLayout)
    assert intent.name == "writing"


def test_layout_none_deactivates(qtbot: QtBot) -> None:
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger_sub(menu, "Layouts", "(none)")
    intent = blocker.args[0]
    assert isinstance(intent, ActivateLayout)
    assert intent.name is None


def test_snap_selection_emits_snap_focused_intent(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger_sub(menu, "Snap focused window", "Left half")
    intent = blocker.args[0]
    assert isinstance(intent, SnapFocused)
    assert intent.preset == "left-half"


def test_user_snap_selection_emits_by_name(qtbot: QtBot) -> None:
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger_sub(menu, "Snap focused window", "my-center")
    intent = blocker.args[0]
    assert isinstance(intent, SnapFocused)
    assert intent.preset == "my-center"


# ── Controller state management ──────────────────────────────────────────


def test_set_state_noop_when_unchanged(qtbot: QtBot) -> None:
    state = _empty_state()
    controller = TrayController(state)
    # Signal should not fire when identical state is pushed.
    # qtbot.assertNotEmitted is the idiomatic negative check but only
    # exists in pytest-qt 4.2+, which is satisfied here.
    with qtbot.assertNotEmitted(controller.state_changed, wait=100):
        controller.set_state(state)


def test_set_state_emits_state_changed(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())

    with qtbot.waitSignal(controller.state_changed, timeout=500):
        controller.set_state(_populated_state())

    assert controller.state.active_layout == "coding"


# ── TrayIcon integration (no real tray host) ─────────────────────────────


def test_tray_icon_rebuilds_menu_on_state_change(qtbot: QtBot) -> None:
    # Import locally — TrayIcon constructs a QSystemTrayIcon which is
    # fine under offscreen but not worth loading when most tests don't
    # need it.
    from perch.ui.tray import TrayIcon

    controller = TrayController(_empty_state())
    tray = TrayIcon(controller)
    # QSystemTrayIcon is a QObject not a QWidget; pytest-qt's addWidget
    # works regardless but skipping it here — Qt owns the lifetime via
    # parent=None and the test-local ref keeps it alive.

    first_menu = tray.contextMenu()
    assert first_menu is not None
    assert "idle" in first_menu.actions()[0].text()

    controller.set_state(_populated_state())

    new_menu = tray.contextMenu()
    assert new_menu is not first_menu
    assert "docked" in new_menu.actions()[0].text()

    # Explicit hide avoids a "QSystemTrayIcon::setVisible" warning at
    # teardown on offscreen platforms where show() is a silent no-op.
    tray.hide()


def test_tray_middle_click_toggles_pause(qtbot: QtBot) -> None:
    from PySide6.QtWidgets import QSystemTrayIcon

    from perch.ui.tray import TrayIcon

    controller = TrayController(_empty_state())
    tray = TrayIcon(controller)

    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        # The signal, not the slot, so a dropped connect() fails here.
        tray.activated.emit(QSystemTrayIcon.ActivationReason.MiddleClick)

    assert isinstance(blocker.args[0], TogglePause)
    tray.hide()


# ── PERC-0126: exclusive layout ticks, literal ampersands ──────────────────


def _layouts_submenu(menu: QMenu) -> QMenu:
    for action in menu.actions():
        sub = action.menu()
        if isinstance(sub, QMenu) and sub.title() == "Layouts":
            return sub
    raise AssertionError("no Layouts submenu")


def test_clicking_the_active_layout_keeps_it_ticked(qtbot: QtBot) -> None:
    """Independent checkables: a click on the ticked one unticked it, so the
    list showed no layout active while one was."""
    del qtbot
    controller = TrayController(_populated_state())
    menu = build_tray_menu(controller.state, controller)
    layouts = _layouts_submenu(menu)
    active = next(a for a in layouts.actions() if a.text() == "coding")
    active.trigger()
    assert active.isChecked()
    assert [a.text() for a in layouts.actions() if a.isChecked()] == ["coding"]


def test_ampersands_in_names_are_shown_literally(qtbot: QtBot) -> None:
    """QAction text treats '&' as a mnemonic marker, so 'R&D' showed as 'RD'."""
    del qtbot
    snap = SnapPreset(name="A&B", geometry=AbsoluteGeometry(0, 0, 10, 10), monitor=None)
    state = TrayState(
        active_profile="P&Q",
        active_layout="R&D",
        available_layouts=("R&D",),
        user_snaps=(snap,),
    )
    controller = TrayController(state)
    menu = build_tray_menu(state, controller)
    assert "P&&Q" in menu.actions()[0].text()
    assert [a.text() for a in _layouts_submenu(menu).actions()][1:2] == ["R&&D"]
    snap_texts = [
        a.text() for action in menu.actions() if isinstance(sub := action.menu(), QMenu)
        for a in sub.actions()
    ]
    assert "A&&B" in snap_texts


# ── Windows submenu (PERC-0043) ─────────────────────────────────────────


def _win(wid: str, app_id: str, title: str, wm_class: str = "") -> WindowInfo:
    return WindowInfo(
        id=wid,
        app_id=app_id,
        wm_class=wm_class or app_id,
        title=title,
        pid=1,
        type=WindowType.NORMAL,
        state=WindowState.NORMAL,
        geometry=Geometry(0, 0, 100, 100),
        monitor="DP-1",
        desktop=0,
    )


def _windows_menu(
    qtbot: QtBot, *windows: WindowInfo
) -> tuple[QMenu, TrayController, QMenu]:
    """The Windows submenu, its controller, and the whole menu — which the
    caller must hold, or Qt deletes the submenu with it."""
    controller = TrayController(replace(_empty_state(), windows=windows))
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)
    return _submenu(menu, "Windows"), controller, menu


def _window_menus(windows: QMenu) -> list[QMenu]:
    """The per-window submenus, in menu order."""
    return [m for a in windows.actions() if isinstance(m := a.menu(), QMenu)]


def test_windows_submenu_without_windows_says_so(qtbot: QtBot) -> None:
    windows, _, _menu = _windows_menu(qtbot)
    actions = windows.actions()
    assert [a.text() for a in actions] == ["(no windows)"]
    assert not actions[0].isEnabled()


def test_windows_submenu_lists_windows_sorted_and_named_as_written(
    qtbot: QtBot,
) -> None:
    windows, _, _menu = _windows_menu(
        qtbot,
        _win("w1", "konsole", "~/perch"),
        _win("w2", "", "Tom & Jerry", wm_class="Gimp"),
        _win("w3", "firefox", "Mozilla Firefox"),
    )
    titles = [m.title() for m in _window_menus(windows)]
    assert titles == [
        'firefox — "Mozilla Firefox"',
        'Gimp — "Tom && Jerry"',
        'konsole — "~/perch"',
    ]


def test_each_window_has_three_actions_emitting_its_intents(
    qtbot: QtBot,
) -> None:
    info = _win("w1", "org.kde.dolphin", "Home", wm_class="dolphin")
    windows, controller, _menu = _windows_menu(qtbot, info)
    window_menu = _window_menus(windows)[0]
    actions = window_menu.actions()
    assert [a.text() for a in actions] == [
        "Forget this window",
        "Exclude this window from Perch",
        "Show in settings",
    ]
    emitted: list[object] = []
    controller.intent.connect(emitted.append)
    for action in actions:
        action.trigger()
    assert emitted == [
        ForgetWindow("app:org.kde.dolphin"),
        ExcludeWindow(info),
        ShowWindowInSettings("w1"),
    ]


def test_a_long_window_list_is_cut_with_a_way_to_see_the_rest(
    qtbot: QtBot,
) -> None:
    many = [_win(f"w{i:02}", f"app{i:02}", "t") for i in range(MAX_WINDOW_ITEMS + 5)]
    windows, controller, _menu = _windows_menu(qtbot, *many)
    assert len(_window_menus(windows)) == MAX_WINDOW_ITEMS
    last = windows.actions()[-1]
    assert last.menu() is None and last.isEnabled()
    emitted: list[object] = []
    controller.intent.connect(emitted.append)
    last.trigger()
    assert emitted == [OpenConfigDialog("windows")]


def test_a_long_title_is_shortened(qtbot: QtBot) -> None:
    windows, _, _menu = _windows_menu(qtbot, _win("w1", "app", "x" * 200))
    title = _window_menus(windows)[0].title()
    assert len(title) < 100
    assert title.endswith('…"')



def test_a_nameless_window_offers_only_show_in_settings(qtbot: QtBot) -> None:
    """Review C4: Forget and Exclude need an app_id or wm_class to act on."""
    windows, _, _menu = _windows_menu(qtbot, _win("w1", "", "Untitled"))
    actions = _window_menus(windows)[0].actions()
    assert [a.text() for a in actions] == ["Show in settings"]


def test_control_characters_in_names_become_spaces(qtbot: QtBot) -> None:
    """Review C7: a tab or newline in a title must not reach a menu label."""
    windows, _, _menu = _windows_menu(qtbot, _win("w1", "app\x07", "a\tb\nc\r"))
    assert _window_menus(windows)[0].title() == 'app  — "a b c "'


# ── PERC-0109 / PERC-0110: Save, Manage and Revert in the Layouts menu ────


def test_save_current_layout_emits_its_intent(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)
    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger_sub(menu, "Layouts", "Save current as new layout…")
    assert isinstance(blocker.args[0], SaveCurrentLayout)


def test_manage_layouts_opens_settings_on_layouts(qtbot: QtBot) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)
    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger_sub(menu, "Layouts", "Manage layouts…")
    assert blocker.args[0] == OpenConfigDialog("layouts")


def test_revert_layout_is_greyed_out_until_there_is_something_to_revert(
    qtbot: QtBot,
) -> None:
    controller = TrayController(_empty_state())
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)
    revert = next(
        a for a in _submenu(menu, "Layouts").actions() if a.text() == "Revert layout"
    )
    assert not revert.isEnabled()

    controller = TrayController(replace(_empty_state(), can_revert=True))
    menu = build_tray_menu(controller.state, controller)
    qtbot.addWidget(menu)
    with qtbot.waitSignal(controller.intent, timeout=500) as blocker:
        _trigger_sub(menu, "Layouts", "Revert layout")
    assert isinstance(blocker.args[0], RevertLayout)
