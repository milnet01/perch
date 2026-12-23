"""Tests for the WindowsPage and WindowsTableModel."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from perch.backend.mock import MockBackend
from perch.backend.types import (
    Geometry,
    OutputInfo,
    WindowInfo,
    WindowState,
    WindowType,
)
from perch.config.loader import load_or_create
from perch.config.writer import load_document
from perch.core.state_store import StateStore
from perch.ui.dialog import SECTION_WINDOWS, ConfigDialog
from perch.ui.pages.windows import WindowsPage
from perch.ui.windows_model import (
    COL_GEOMETRY,
    COL_IDENTITY,
    COL_LAST_SEEN,
    COL_MONITOR,
    COL_TITLE,
    COLUMN_COUNT,
    WindowsTableModel,
)

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


def _window(
    wid: str, app_id: str, title: str, monitor: str = "HDMI-1", desktop: int = 0
) -> WindowInfo:
    return WindowInfo(
        id=wid,
        app_id=app_id,
        wm_class=app_id,
        title=title,
        pid=None,
        type=WindowType.NORMAL,
        state=WindowState.NORMAL,
        geometry=Geometry(10, 20, 800, 600),
        monitor=monitor,
        desktop=desktop,
    )


def _output(name: str = "HDMI-1") -> OutputInfo:
    return OutputInfo(
        name=name,
        geometry=Geometry(0, 0, 1920, 1080),
        work_area=Geometry(0, 24, 1920, 1056),
        scale=1.0,
        refresh_mhz=60000,
        is_primary=True,
        is_connected=True,
    )


# ── WindowsTableModel ───────────────────────────────────────────────────


def test_model_columns_cover_every_field() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    assert model.columnCount() == COLUMN_COUNT


def test_model_set_windows_populates_rows() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "Home"), _window("2", "konsole", "~")])
    assert model.rowCount() == 2
    assert model.data(model.index(0, COL_IDENTITY)) == "app:firefox"
    assert model.data(model.index(1, COL_IDENTITY)) == "app:konsole"


def test_model_title_and_monitor_display() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "My tab", "DP-2", 1)])
    assert model.data(model.index(0, COL_TITLE)) == "My tab"
    assert model.data(model.index(0, COL_MONITOR)) == "DP-2"


def test_model_geometry_formatted_wxh_at_xy() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "t")])
    assert model.data(model.index(0, COL_GEOMETRY)) == "800x600 @ (10, 20)"


def test_model_last_seen_column_uses_callback() -> None:
    seen = {"app:firefox"}
    model = WindowsTableModel(has_last_seen=lambda i: i in seen)
    model.set_windows(
        [_window("1", "firefox", "t"), _window("2", "konsole", "t")]
    )
    assert model.data(model.index(0, COL_LAST_SEEN)) == "✓"
    assert model.data(model.index(1, COL_LAST_SEEN)) == "—"


def test_model_upsert_inserts_new_then_updates_existing() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    info = _window("1", "firefox", "first")
    model.upsert(info)
    assert model.rowCount() == 1
    assert model.data(model.index(0, COL_TITLE)) == "first"

    model.upsert(replace(info, title="second"))
    assert model.rowCount() == 1
    assert model.data(model.index(0, COL_TITLE)) == "second"


def test_model_remove_drops_row() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "a"), _window("2", "konsole", "b")])
    model.remove("1")
    assert model.rowCount() == 1
    assert model.data(model.index(0, COL_IDENTITY)) == "app:konsole"


def test_model_remove_unknown_wid_noop() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "a")])
    model.remove("unknown")
    assert model.rowCount() == 1


def test_model_update_geometry_mutates_in_place() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "t")])
    model.update_geometry("1", Geometry(100, 200, 300, 400), "HDMI-2", 2)
    assert model.data(model.index(0, COL_GEOMETRY)) == "300x400 @ (100, 200)"
    assert model.data(model.index(0, COL_MONITOR)) == "HDMI-2"


def test_model_update_geometry_unknown_wid_noop() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "t")])
    model.update_geometry("nope", Geometry(0, 0, 1, 1), "X", 0)
    assert model.data(model.index(0, COL_GEOMETRY)) == "800x600 @ (10, 20)"


def test_model_desktop_all_renders_as_all() -> None:
    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "t", desktop=-1)])
    from perch.ui.windows_model import COL_DESKTOP

    assert model.data(model.index(0, COL_DESKTOP)) == "all"


# ── WindowsPage (page-level integration) ────────────────────────────────


@pytest.fixture
def backend() -> MockBackend:
    b = MockBackend()
    b._add_output(_output())
    return b


@pytest.fixture
def store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path / "state.json")


def test_page_null_backend_shows_inactive_label(qtbot: QtBot) -> None:
    page = WindowsPage(backend=None, state_store=None)
    qtbot.addWidget(page)
    assert page.model is None
    assert page.view is None
    assert page.is_dirty() is False


def test_page_live_window_opened_adds_row(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    assert page.model is not None
    assert page.model.rowCount() == 0

    backend._spawn_window(_window("99", "konsole", "shell"))
    assert page.model.rowCount() == 1


def test_page_window_closed_removes_row(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    assert page.model is not None

    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.model.rowCount() == 1

    backend._fire_close("1")
    assert page.model.rowCount() == 0


def test_page_geometry_changed_updates_row(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    assert page.model is not None

    backend._spawn_window(_window("1", "firefox", "t"))
    backend._move_window("1", Geometry(50, 50, 500, 500))
    assert page.model.data(page.model.index(0, COL_GEOMETRY)) == "500x500 @ (50, 50)"


def test_a_burst_of_moves_refits_the_columns_once(
    qtbot: QtBot,
    backend: MockBackend,
    store: StateStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PERC-0140: every geometry event re-measured every row of the live
    table (about 5.6 ms each with 60 windows), so a window being dragged
    cost that per frame. A burst now refits once, after it settles."""
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    assert page.view is not None
    backend._spawn_window(_window("1", "firefox", "t"))
    header = page.view.horizontalHeader()
    fits: list[object] = []
    real_resize = header.resizeSections

    def counting_resize(*args: object) -> None:
        fits.append(args)
        real_resize(*args)

    monkeypatch.setattr(header, "resizeSections", counting_resize)
    for x in range(20):
        backend._move_window("1", Geometry(x, 50, 500 + x, 500))
    assert fits == []
    long_geometry = Geometry(10_000_000, 10_000_000, 10_000_000, 10_000_000)
    backend._move_window("1", long_geometry)
    qtbot.waitUntil(lambda: len(fits) == 1, timeout=3000)
    assert page.view.columnWidth(COL_GEOMETRY) >= page.view.sizeHintForColumn(
        COL_GEOMETRY
    )


def test_save_button_records_last_seen_and_dirties_page(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.view is not None
    page.view.selectRow(0)
    page.save_button.click()

    # Held until Apply/OK (PERC-0119), but shown at once.
    assert store.get_last_seen("app:firefox") is None
    assert page.is_dirty() is True
    assert page.forget_button.isEnabled()
    page.commit()
    assert store.get_last_seen("app:firefox") is not None


def test_forget_button_drops_last_seen(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    store.record_window("app:firefox", Geometry(0, 0, 10, 10), "HDMI-1", 0)
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.view is not None
    page.view.selectRow(0)
    page.forget_button.click()

    # Held until Apply/OK (PERC-0119), but shown at once.
    assert store.get_last_seen("app:firefox") is not None
    assert page.is_dirty() is True
    assert not page.forget_button.isEnabled()
    page.commit()
    assert store.get_last_seen("app:firefox") is None


def test_forget_button_disabled_when_no_last_seen(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.view is not None
    page.view.selectRow(0)
    # selection triggers _update_button_state via the Qt signal
    assert page.save_button.isEnabled()
    assert not page.forget_button.isEnabled()


def test_commit_schedules_state_flush(
    qtbot: QtBot,
    backend: MockBackend,
    store: StateStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.view is not None
    page.view.selectRow(0)
    page.save_button.click()
    # record_window() sets the dirty flag by itself but schedules no write,
    # so the flag cannot show that commit() asked for one.
    scheduled: list[bool] = []
    monkeypatch.setattr(store, "mark_dirty", lambda: scheduled.append(True))

    assert page.is_dirty() is True
    page.commit()
    assert scheduled == [True]
    # commit() only performs the write; the page stays dirty until
    # mark_committed(), which ConfigDialog calls once the save has actually
    # landed on disk. A page that went clean inside commit() reported nothing
    # to re-commit after a failed save, so its edits were silently dropped.
    assert page.is_dirty() is True
    page.mark_committed()
    assert page.is_dirty() is False


def test_apply_preset_keeps_its_task_and_moves_the_window(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    """PERC-0058: the apply coroutine's task was discarded, and asyncio holds
    tasks weakly, so an in-flight apply could be collected mid-await."""
    import asyncio

    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.view is not None and page.preset_combo is not None
    page.view.selectRow(0)
    page.preset_combo.setCurrentIndex(page.preset_combo.findData("maximize"))

    async def run() -> None:
        assert page.apply_preset_button is not None
        page.apply_preset_button.click()
        page.apply_preset_button.click()
        # A second click must not drop the first task (PERC-0125).
        tasks = set(page._apply_tasks)
        assert len(tasks) == 2
        await asyncio.gather(*tasks)
        assert page._apply_tasks == set()

    asyncio.run(run())
    assert "set_geometry" in backend.commands.names()


def test_page_columns_fit_their_text(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    """PERC-0087: columns stayed at Qt's default width and cut text off."""
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    backend._spawn_window(_window("1", "org.kde.konsole", "a shell"))
    page.show()
    qtbot.waitExposed(page)
    assert page.view is not None and page.model is not None
    for column in range(page.model.columnCount()):
        assert page.view.columnWidth(column) >= page.view.sizeHintForColumn(
            column
        ), f"column {column} cuts its text off"


def _dialog(
    tmp_path: Path, backend: MockBackend, store: StateStore
) -> tuple[ConfigDialog, list[object]]:
    path = tmp_path / "config.toml"
    path.write_text('schema_version = 1\n\n[general]\ntheme = "auto"\n')
    saves: list[object] = []
    dialog = ConfigDialog(
        load_or_create(path),
        path,
        backend=backend,
        state_store=store,
        save_callback=lambda _p, doc: saves.append(doc),
        load_document_callback=load_document,
    )
    return dialog, saves


def test_cancel_drops_a_held_save_as_last_seen(
    qtbot: QtBot, tmp_path: Path, backend: MockBackend, store: StateStore
) -> None:
    """PERC-0119: Save as last-seen used to reach state.json before OK."""
    dialog, _saves = _dialog(tmp_path, backend, store)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_WINDOWS]
    assert isinstance(page, WindowsPage)
    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.view is not None
    page.view.selectRow(0)
    page.save_button.click()
    dialog.reject()
    assert store.get_last_seen("app:firefox") is None
    assert store.is_dirty() is False


def test_ok_with_only_windows_changes_leaves_config_toml_alone(
    qtbot: QtBot, tmp_path: Path, backend: MockBackend, store: StateStore
) -> None:
    """PERC-0125: a Windows-only save used to rewrite config.toml."""
    dialog, saves = _dialog(tmp_path, backend, store)
    qtbot.addWidget(dialog)
    page = dialog._pages[SECTION_WINDOWS]
    assert isinstance(page, WindowsPage)
    backend._spawn_window(_window("1", "firefox", "t"))
    assert page.view is not None
    page.view.selectRow(0)
    page.save_button.click()
    with qtbot.waitSignal(dialog.saved, timeout=1000):
        dialog._on_ok()
    assert saves == []
    assert store.get_last_seen("app:firefox") is not None
    assert page.is_dirty() is False


def test_title_tooltip_shows_markup_as_written() -> None:
    """PERC-0125: a title holding markup rendered as formatting."""
    from PySide6.QtCore import Qt

    model = WindowsTableModel(has_last_seen=lambda _i: False)
    model.set_windows([_window("1", "firefox", "<b>bold</b>")])
    tip = model.data(model.index(0, COL_TITLE), Qt.ItemDataRole.ToolTipRole)
    assert tip != "<b>bold</b>"
    assert "&lt;b&gt;" in str(tip)


# ── Show in settings: select one window (PERC-0043) ─────────────────────


def _selected_id(page: WindowsPage) -> str | None:
    info = page._current_window()
    return info.id if info is not None else None


def test_select_window_selects_a_listed_window(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    backend._spawn_window(_window("1", "firefox", "a"))
    backend._spawn_window(_window("2", "konsole", "b"))
    page.select_window("2")
    assert _selected_id(page) == "2"


def test_select_window_waits_for_a_window_not_listed_yet(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    page.select_window("5")
    backend._spawn_window(_window("4", "firefox", "a"))
    assert _selected_id(page) is None
    backend._spawn_window(_window("5", "konsole", "b"))
    assert _selected_id(page) == "5"


async def test_select_window_after_the_first_listing(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    import asyncio

    backend._spawn_window(_window("1", "firefox", "a"))
    backend._spawn_window(_window("2", "konsole", "b"))
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    page.select_window("2")
    for _ in range(5):
        await asyncio.sleep(0)
    assert _selected_id(page) == "2"


def test_the_dialog_opens_the_windows_section_on_a_window(
    qtbot: QtBot, backend: MockBackend, store: StateStore, tmp_path: Path
) -> None:
    path = tmp_path / "config.toml"
    path.write_text("schema_version = 1\n", encoding="utf-8")
    dialog = ConfigDialog(
        load_or_create(path),
        path,
        backend=backend,
        state_store=store,
        load_document_callback=load_document,
    )
    qtbot.addWidget(dialog)
    backend._spawn_window(_window("7", "kate", "notes"))
    dialog.select_window("7")
    page = dialog._pages[SECTION_WINDOWS]
    assert isinstance(page, WindowsPage)
    assert dialog._stack.currentWidget() is page
    assert _selected_id(page) == "7"



def test_a_pending_selection_gives_way_to_the_users_own(
    qtbot: QtBot, backend: MockBackend, store: StateStore
) -> None:
    """Review U5: a late window must not take the selection back."""
    page = WindowsPage(backend=backend, state_store=store)
    qtbot.addWidget(page)
    page.select_window("5")
    backend._spawn_window(_window("4", "firefox", "a"))
    assert page.view is not None
    page.view.selectRow(0)
    backend._spawn_window(_window("5", "konsole", "b"))
    assert _selected_id(page) == "4"
