"""App shell and tray fixes from the 2026-11-30 review (batch 7).

Each test drives the real ``perch.app.main()`` with MockBackend, the way
tests/test_app_startup.py does, and records what the tray controller saw.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import replace
from typing import TYPE_CHECKING, Any, ClassVar

import pytest
from PySide6.QtCore import QMetaMethod, QObject, QTimer, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox

from perch import app as perch_app
from perch import autostart, hostenv
from perch.backend import BackendError
from perch.backend.mock import MockBackend
from perch.backend.types import (
    Geometry,
    OutputInfo,
    WindowInfo,
    WindowState,
    WindowType,
)
from perch.config import Config, load_or_create
from perch.config.loader import ConfigError
from perch.core.layouts import Layout
from perch.core.profiles import Profile, compute_topology_key
from perch.core.reducer import Reducer
from perch.ui.intents import (
    ActivateLayout,
    ExcludeWindow,
    ForgetWindow,
    OpenConfigFolder,
    RevertLayout,
    SaveCurrentLayout,
    ShowWindowInSettings,
    TogglePause,
)
from perch.ui.tray import TrayController

if TYPE_CHECKING:
    from pathlib import Path

    from pytestqt.qtbot import QtBot

Drive = Callable[[TrayController], Awaitable[None]]


def _qapp() -> QApplication:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    return app


def _intent_connected(controller: TrayController) -> bool:
    return controller.isSignalConnected(QMetaMethod.fromSignal(controller.intent))


async def _wait_for(predicate: Callable[[], bool], timeout_s: float = 3.0) -> bool:
    # The loop here is asyncio's, not Qt's: Qt timers (the tray's debounced
    # Windows menu) fire only when Qt's events are processed.
    for _ in range(int(timeout_s / 0.02)):
        _qapp().processEvents()
        if predicate():
            return True
        await asyncio.sleep(0.02)
    _qapp().processEvents()
    return predicate()


def _config(*, onboarded: bool = True, layouts: tuple[str, ...] = ()) -> Config:
    config = load_or_create()
    return replace(
        config,
        general=replace(config.general, onboarding_completed=onboarded),
        layouts={name: Layout(name=name) for name in layouts},
    )


@pytest.fixture
def controllers(monkeypatch: pytest.MonkeyPatch) -> list[TrayController]:
    """Every TrayController main() builds, so a test can drive the tray."""
    made: list[TrayController] = []

    class Recording(TrayController):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(perch_app, "TrayController", Recording)
    return made


async def _run_main(
    monkeypatch: pytest.MonkeyPatch,
    controllers: list[TrayController],
    drive: Drive,
    *,
    config: Config | None,
    backend: MockBackend | None = None,
    select: Callable[[], MockBackend] | None = None,
    load_error: ConfigError | None = None,
    synced: list[Config] | None = None,
    **main_kwargs: Any,
) -> None:
    """Run main() until ``drive`` finishes, then quit; re-raise its failure.

    ``load_error`` makes every load of config.toml raise it; ``synced``
    records each config autostart is reconciled from. ``config=None``
    leaves the real loader reading the test's config.toml.
    """
    monkeypatch.setattr(
        perch_app, "_select_backend", select or (lambda: backend or MockBackend())
    )
    monkeypatch.setattr(
        autostart,
        "sync_from_config",
        synced.append if synced is not None else (lambda _c: None),
    )

    def load() -> Config:
        if load_error is not None:
            raise load_error
        assert config is not None
        return config

    if config is not None or load_error is not None:
        monkeypatch.setattr("perch.app.load_or_create", load)
    failure: list[BaseException] = []

    async def driver() -> None:
        try:
            assert await _wait_for(
                lambda: bool(controllers) and _intent_connected(controllers[0])
            ), "main() never wired the tray"
            await drive(controllers[0])
        except BaseException as exc:  # handed back to the test below
            failure.append(exc)
        finally:
            _qapp().aboutToQuit.emit()

    task = asyncio.ensure_future(driver())
    main_kwargs.setdefault("have_sni_host", True)
    main_kwargs.setdefault("gnome_wayland", False)
    await asyncio.wait_for(perch_app.main(**main_kwargs), timeout=10)
    del task
    if failure:
        raise failure[0]


# ── PERC-0219: the tray shows the reducer's state ──────────────────────────


async def test_the_tray_follows_the_active_layout_and_pause(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """Nothing fed the reducer's state back, so the header and ticks stayed
    at 'idle / no layout' after choosing a layout or pausing."""
    del qtbot, xdg_env

    async def drive(controller: TrayController) -> None:
        controller.emit_intent(ActivateLayout("work"))
        assert await _wait_for(lambda: controller.state.active_layout == "work")
        controller.emit_intent(TogglePause())
        assert await _wait_for(lambda: controller.state.paused)
        controller.emit_intent(ActivateLayout(None))
        assert await _wait_for(lambda: controller.state.active_layout is None)

    await _run_main(
        monkeypatch, controllers, drive, config=_config(layouts=("work",))
    )


# ── PERC-0222: a failing menu action reaches perch.log ─────────────────────


async def test_a_failing_menu_action_is_logged(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
    caplog: pytest.LogCaptureFixture,
) -> None:
    del qtbot, xdg_env

    def read_only(_directory: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(hostenv, "open_in_file_manager", read_only)

    async def drive(controller: TrayController) -> None:
        controller.emit_intent(OpenConfigFolder())

    with caplog.at_level(logging.ERROR, logger="perch.app"):
        await _run_main(monkeypatch, controllers, drive, config=_config())
    failures = [
        r for r in caplog.records
        if r.name == "perch.app" and r.exc_info and isinstance(r.exc_info[1], OSError)
    ]
    assert failures, "the OSError never reached the log"


# ── PERC-0224: intents during teardown, early --settings, failed backend ──


async def test_no_intent_runs_once_shutdown_has_begun(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """docs/01 §Teardown order step 1: the UI stops dispatching intents."""
    del qtbot, xdg_env
    activated: list[str | None] = []
    real = Reducer.activate_layout

    def recording(self: Reducer, name: str | None) -> Any:
        activated.append(name)
        return real(self, name)

    monkeypatch.setattr(Reducer, "activate_layout", recording)

    def late_click() -> None:
        controllers[0].emit_intent(ActivateLayout("work"))

    async def drive(_controller: TrayController) -> None:
        return

    await _run_main(
        monkeypatch, controllers, drive,
        config=_config(layouts=("work",)), on_shutdown=late_click,
    )
    assert activated == []


class _Requests(QObject):
    settings_requested = Signal()


class _FakeDialog(QObject):
    saved = Signal()
    finished = Signal(int)
    opened: ClassVar[list[_FakeDialog]] = []

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        super().__init__()
        _FakeDialog.opened.append(self)

    def select_section(self, _section: str) -> None: ...
    def show(self) -> None: ...
    def raise_(self) -> None: ...
    def activateWindow(self) -> None: ...
    def close(self) -> bool:
        return True


async def test_a_settings_request_during_startup_is_not_lost(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """The sender reported success, but a request that arrived before
    main() connected its slot opened nothing."""
    del qtbot, xdg_env
    requests = _Requests()
    _FakeDialog.opened = []
    monkeypatch.setattr(perch_app, "ConfigDialog", _FakeDialog)
    backend = MockBackend()

    def select_while_a_request_arrives() -> MockBackend:
        requests.settings_requested.emit()
        return backend

    async def drive(_controller: TrayController) -> None:
        assert await _wait_for(lambda: bool(_FakeDialog.opened), 1.0)

    await _run_main(
        monkeypatch, controllers, drive, config=_config(),
        select=select_while_a_request_arrives, settings_requests=requests,
    )
    assert len(_FakeDialog.opened) == 1


async def test_a_failed_backend_no_longer_drives_the_tray(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env

    class Failing(MockBackend):
        async def start(self) -> None:
            raise BackendError("bus name taken")

    failed = Failing()

    async def drive(controller: TrayController) -> None:
        failed.backend_connected.emit()
        assert controller.state.compositor_missing
        failed.backend_disconnected.emit("late signal from the dead backend")
        assert not controller.state.backend_degraded

    await _run_main(monkeypatch, controllers, drive, config=_config(), backend=failed)


# ── PERC-0220: startup dialogs do not block background work or a stop ─────


@contextlib.contextmanager
def _fallback_closer(after_ms: int) -> Iterator[list[bool]]:
    """Reject any open dialog after ``after_ms`` of Qt event loop, so a red
    run fails instead of hanging. The list it yields records whether it had to.

    A Qt timer, so it runs only inside a nested Qt loop (``exec()``): the
    tests run on a plain asyncio loop, which never runs Qt timers. It counts
    ticks, not time since the start: on a busy machine startup alone can
    outlast ``after_ms``, and one ``processEvents()`` would then fire an
    overdue single-shot timer with no nested loop at all.
    """
    fired: list[bool] = []
    tick_ms = 50
    ticks = 0

    def tick() -> None:
        nonlocal ticks
        ticks += 1
        if ticks * tick_ms >= after_ms and not fired:
            fired.append(True)
            _reject_open_dialogs()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(tick_ms)
    try:
        yield fired
    finally:
        timer.stop()


def _reject_open_dialogs() -> None:
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, QDialog) and widget.isVisible():
            widget.reject()


async def test_background_tasks_keep_running_while_the_wizard_is_open(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """exec() ran a nested Qt loop inside main()'s task, so no other task
    ran while the wizard was open: the Flatpak autostart portal call
    scheduled before it never finished."""
    del qtbot, xdg_env
    progressed: list[bool] = []
    seen_while_open: list[bool] = []

    async def portal_call() -> None:
        await asyncio.sleep(0.05)
        progressed.append(True)

    async def answer_the_wizard() -> None:
        await asyncio.sleep(0.5)
        seen_while_open.append(bool(progressed))
        _reject_open_dialogs()

    background = asyncio.ensure_future(portal_call())
    closer = asyncio.ensure_future(answer_the_wizard())

    async def drive(_controller: TrayController) -> None:
        return

    with _fallback_closer(1500) as fallback:
        await _run_main(
            monkeypatch, controllers, drive, config=_config(onboarded=False)
        )
    assert fallback == [], "the wizard blocked every other task"
    assert seen_while_open == [True]
    background.cancel()
    closer.cancel()


@pytest.mark.parametrize("modal", ["wizard", "tray hint"])
async def test_a_stop_signal_closes_a_startup_dialog(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    modal: str,
) -> None:
    """SIGTERM only set close_event, which nobody looked at while a modal
    ran, so logging out left Perch running behind the open dialog."""
    del qtbot
    monkeypatch.setattr(perch_app, "_select_backend", MockBackend)
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: None)
    config = _config(onboarded=modal != "wizard")
    monkeypatch.setattr("perch.app.load_or_create", lambda: config)

    async def log_out() -> None:
        await asyncio.sleep(0.3)
        _qapp().aboutToQuit.emit()

    stopper = asyncio.ensure_future(log_out())
    with _fallback_closer(3000) as fallback:
        await asyncio.wait_for(
            perch_app.main(have_sni_host=False, gnome_wayland=True), timeout=10
        )
    stopper.cancel()
    assert fallback == [], "the dialog stayed open after the stop signal"
    if modal == "wizard":
        # Nobody answered it, so it must come back next login.
        written = (xdg_env / "config" / "perch" / "config.toml").read_text()
        assert "onboarding_completed = true" not in written


# ── PERC-0223: the About link opens through the host environment ──────────


def test_the_about_link_opens_through_the_host_environment(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Qt opened the link itself, outside hostenv.host_environment(), so the
    browser inherited the AppImage's LD_LIBRARY_PATH."""
    del qtbot
    boxes: list[QMessageBox] = []

    def capture(self: QMessageBox) -> int:
        boxes.append(self)
        return 0

    for method in ("exec", "show", "open"):
        monkeypatch.setattr(QMessageBox, method, capture)
    inside: list[bool] = []
    opened: list[tuple[str, bool]] = []

    @contextlib.contextmanager
    def host_environment() -> Iterator[None]:
        inside.append(True)
        try:
            yield
        finally:
            inside.pop()

    def open_url(url: Any) -> bool:
        opened.append((url.toString(), bool(inside)))
        return True

    monkeypatch.setattr(hostenv, "host_environment", host_environment)
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(open_url))

    perch_app._show_about_dialog()
    assert boxes
    label = boxes[0].findChild(QLabel, "qt_msgbox_label")
    assert label is not None
    assert not label.openExternalLinks()
    label.linkActivated.emit("https://github.com/milnet01/perch")
    assert opened == [("https://github.com/milnet01/perch", True)]


# ── PERC-0143: a forgotten intent is not a silent no-op ───────────────────


def test_an_unhandled_intent_raises() -> None:
    class NewIntent:
        pass

    with pytest.raises(AssertionError):
        perch_app._handle_intent(
            NewIntent(),  # type: ignore[arg-type]
            close_event=asyncio.Event(),
            reducer=None,  # type: ignore[arg-type]
        )



# ── PERC-0043: the tray's Windows menu ─────────────────────────────────────


def _app_window(wid: str, app_id: str) -> WindowInfo:
    return WindowInfo(
        id=wid,
        app_id=app_id,
        wm_class=app_id,
        title=f"{app_id} window",
        pid=1,
        type=WindowType.NORMAL,
        state=WindowState.NORMAL,
        geometry=Geometry(0, 0, 400, 300),
        monitor="DP-1",
        desktop=0,
    )


async def test_the_tray_lists_the_windows_perch_manages(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env
    backend = MockBackend()
    backend._spawn_window(_app_window("w1", "kate"))

    async def drive(controller: TrayController) -> None:
        assert await _wait_for(
            lambda: [w.id for w in controller.state.windows] == ["w1"]
        )
        backend._spawn_window(_app_window("w2", "konsole"))
        assert await _wait_for(lambda: len(controller.state.windows) == 2)
        backend._fire_close("w1")
        assert await _wait_for(
            lambda: [w.id for w in controller.state.windows] == ["w2"]
        )

    await _run_main(monkeypatch, controllers, drive, config=_config(), backend=backend)


async def test_excluding_a_window_saves_the_pattern_and_applies_it(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env
    from perch import paths

    config_path = paths.config_file()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("# mine\nschema_version = 1\n", encoding="utf-8")
    backend = MockBackend()
    dolphin = _app_window("w1", "org.kde.dolphin")
    backend._spawn_window(dolphin)

    async def drive(controller: TrayController) -> None:
        assert await _wait_for(lambda: len(controller.state.windows) == 1)
        controller.emit_intent(ExcludeWindow(dolphin))
        # Applied at once: the reducer no longer manages it, so the menu drops it.
        assert await _wait_for(lambda: controller.state.windows == ())

    await _run_main(monkeypatch, controllers, drive, config=_config(), backend=backend)
    text = config_path.read_text(encoding="utf-8")
    assert text.startswith("# mine")
    assert load_or_create(config_path).exclusions[-1].app_id == "org.kde.dolphin"


async def test_forget_this_window_drops_its_last_seen(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from perch.core.state_store import StateStore

    store = StateStore(tmp_path / "state.json")
    store.load()
    store.record_window("app:kate", Geometry(1, 2, 3, 4), "DP-1", 0)
    perch_app._handle_intent(
        ForgetWindow("app:kate"),
        close_event=asyncio.Event(),
        reducer=SimpleNamespace(state_store=store),  # type: ignore[arg-type]
    )
    assert store.get_last_seen("app:kate") is None
    assert store.is_dirty()
    await store.close()


async def test_show_in_settings_opens_the_dialog_on_that_window(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env

    class Dialog(_FakeDialog):
        made: ClassVar[list[Dialog]] = []

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.kwargs = kwargs
            self.selected: list[str] = []
            Dialog.made.append(self)

        def select_window(self, window_id: str) -> None:
            self.selected.append(window_id)

    monkeypatch.setattr(perch_app, "ConfigDialog", Dialog)

    async def drive(controller: TrayController) -> None:
        controller.emit_intent(ShowWindowInSettings("w9"))
        assert await _wait_for(lambda: bool(Dialog.made))

    await _run_main(monkeypatch, controllers, drive, config=_config())
    assert Dialog.made[0].selected == ["w9"]
    # The dialog gets the reducer for its dry-run toggle and Rules trace.
    assert isinstance(Dialog.made[0].kwargs["rules_trace"], Reducer)



def test_window_list_changes_are_coalesced_into_one_rebuild(qtbot: QtBot) -> None:
    """Review C2: a terminal retitling itself many times a second must not
    rebuild the tray menu each time."""
    from types import SimpleNamespace

    from perch.ui.tray import TrayState

    controller = TrayController(
        TrayState(active_profile=None, active_layout=None, available_layouts=())
    )
    rebuilds: list[int] = []
    controller.state_changed.connect(lambda: rebuilds.append(1))
    window = _app_window("w1", "konsole")
    reducer = SimpleNamespace(managed_windows=lambda: (window,))
    feed = perch_app._tray_windows_feed(controller, delay_ms=50)
    for _ in range(5):
        feed(reducer)  # type: ignore[arg-type]
    assert controller.state.windows == ()
    qtbot.waitUntil(lambda: controller.state.windows == (window,), timeout=1000)
    qtbot.wait(100)
    assert rebuilds == [1]


def _excluder(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Callable[[WindowInfo], None], list[str], list[Config]]:
    told: list[str] = []
    applied: list[Config] = []
    monkeypatch.setattr(
        perch_app, "_apply_saved_config", lambda config, **_k: applied.append(config)
    )
    exclude = perch_app._window_excluder(
        app=_qapp(),
        controller=None,  # type: ignore[arg-type]
        reducer=None,  # type: ignore[arg-type]
        hotkeys=None,
        notify=told.append,
    )
    return exclude, told, applied


def _config_file(text: str) -> Path:
    from perch import paths

    path = paths.config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "text",
    [
        "schema_version = 1\n[general\n",  # does not parse
        "schema_version = 1\n[general]\ntheme = 'purple'\n",  # loader refuses
        "schema_version = 1\nexclusions = 3\n",  # not a table
    ],
)
def test_an_exclude_that_fails_tells_the_user_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, xdg_env: Path, text: str
) -> None:
    """Review C3: a failed Exclude was only logged."""
    del xdg_env
    path = _config_file(text)
    exclude, told, applied = _excluder(monkeypatch)
    exclude(_app_window("w1", "kate"))
    assert len(told) == 1 and "kate" in told[0]
    assert applied == []
    assert path.read_text(encoding="utf-8") == text


def test_excluding_an_already_excluded_app_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    del xdg_env
    text = 'schema_version = 1\n[exclusions]\npatterns = [{ app_id = "kate" }]\n'
    path = _config_file(text)
    exclude, told, applied = _excluder(monkeypatch)
    exclude(_app_window("w1", "kate"))
    assert applied == [] and told == []
    assert path.read_text(encoding="utf-8") == text


def test_excluding_a_nameless_window_tells_the_user(
    monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    del xdg_env
    text = "schema_version = 1\n"
    path = _config_file(text)
    exclude, told, applied = _excluder(monkeypatch)
    exclude(replace(_app_window("w1", ""), wm_class=""))
    assert len(told) == 1 and applied == []
    assert path.read_text(encoding="utf-8") == text


# ── PERC-0109 / PERC-0110: Save current as new layout, Revert layout ───────


def _desk_output() -> OutputInfo:
    return OutputInfo(
        name="DP-1",
        geometry=Geometry(0, 0, 1600, 1200),
        work_area=Geometry(0, 0, 1600, 1200),
        scale=1.0,
        refresh_mhz=60000,
        is_primary=True,
        is_connected=True,
    )


async def test_save_current_layout_opens_settings_with_the_windows_captured(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env
    from perch.core.layouts import LayoutEntry

    class Dialog(_FakeDialog):
        made: ClassVar[list[Dialog]] = []

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.captured: list[tuple[LayoutEntry, ...]] = []
            self.inside: list[bool] = []
            Dialog.made.append(self)

        def capture_layout(self, entries: tuple[LayoutEntry, ...]) -> None:
            # Its name prompt runs a nested event loop: never inside a task
            # step of the capture (perch.ui.modal explains why).
            task = asyncio.current_task()
            self.inside.append(
                task is not None and task.get_coro().__name__ == "_save_current_layout"  # type: ignore[union-attr]
            )
            self.captured.append(entries)

    monkeypatch.setattr(perch_app, "ConfigDialog", Dialog)
    backend = MockBackend()
    backend._add_output(_desk_output())
    backend._spawn_window(_app_window("w1", "kate"))

    async def drive(controller: TrayController) -> None:
        controller.emit_intent(SaveCurrentLayout())
        assert await _wait_for(lambda: bool(Dialog.made) and bool(Dialog.made[0].captured))

    await _run_main(monkeypatch, controllers, drive, config=_config(), backend=backend)
    (entries,) = Dialog.made[0].captured
    assert [e.match.app_id for e in entries] == ["kate"]
    assert Dialog.made[0].inside == [False]


async def test_revert_layout_from_the_tray_puts_the_window_back(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env
    from perch.config.schema import validate

    config = replace(
        _config(),
        layouts=validate(
            {"layouts": {"full": {"windows": [
                {"match": {"app_id": "kate"}, "geometry": "maximize", "monitor": "DP-1"}
            ]}}}
        ).layouts,
    )
    backend = MockBackend()
    backend._add_output(_desk_output())
    backend._spawn_window(_app_window("w1", "kate"))

    async def drive(controller: TrayController) -> None:
        controller.emit_intent(ActivateLayout("full"))
        assert await _wait_for(lambda: controller.state.can_revert)
        assert (await backend.get_window("w1")).geometry == Geometry(0, 0, 1600, 1200)
        controller.emit_intent(RevertLayout())
        assert await _wait_for(
            lambda: not controller.state.can_revert
            and controller.state.active_layout is None
        )
        assert (await backend.get_window("w1")).geometry == Geometry(0, 0, 400, 300)

    await _run_main(monkeypatch, controllers, drive, config=config, backend=backend)


# ── PERC-0114: a config.toml that does not load ────────────────────────────


class _RecordingDialog(_FakeDialog):
    configs: ClassVar[list[Config]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        _RecordingDialog.configs.append(args[0])


async def test_a_config_that_does_not_load_opens_settings_on_defaults(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """It printed to stderr and exited 1; docs/08 §Validation and error
    surfacing promises Settings with a banner instead."""
    del qtbot, xdg_env
    _FakeDialog.opened = []
    _RecordingDialog.configs = []
    monkeypatch.setattr(perch_app, "ConfigDialog", _RecordingDialog)
    wizard_runs: list[Config] = []

    async def no_wizard(config: Config, *_a: Any, **_k: Any) -> None:
        wizard_runs.append(config)

    monkeypatch.setattr(perch_app, "run_setup_wizard_async", no_wizard)
    synced: list[Config] = []

    async def drive(_controller: TrayController) -> None:
        assert await _wait_for(lambda: bool(_FakeDialog.opened), 1.0)

    await _run_main(
        monkeypatch, controllers, drive, config=_config(),
        load_error=ConfigError("config.toml failed to load and no backup exists"),
        synced=synced,
    )
    assert len(_FakeDialog.opened) == 1
    # Settings shows the defaults Perch runs on; the dialog itself reads
    # config.toml and puts its error in the banner.
    shown = _RecordingDialog.configs[0]
    assert (shown.rules, shown.layouts, shown.profiles) == ([], {}, [])
    # Nothing that writes: no wizard (it saves config.toml), no autostart
    # change made from values the user never chose.
    assert wizard_runs == []
    assert synced == []


async def test_skipped_entries_open_settings_at_startup(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env
    _FakeDialog.opened = []
    monkeypatch.setattr(perch_app, "ConfigDialog", _FakeDialog)

    async def drive(_controller: TrayController) -> None:
        assert await _wait_for(lambda: bool(_FakeDialog.opened), 1.0)

    config = replace(_config(), warnings=["[[rules]][0].name is empty"])
    await _run_main(monkeypatch, controllers, drive, config=config)
    assert len(_FakeDialog.opened) == 1


async def test_a_config_that_loads_cleanly_opens_nothing_at_startup(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    del qtbot, xdg_env
    _FakeDialog.opened = []
    monkeypatch.setattr(perch_app, "ConfigDialog", _FakeDialog)
    synced: list[Config] = []

    async def drive(_controller: TrayController) -> None:
        await asyncio.sleep(0.2)

    await _run_main(monkeypatch, controllers, drive, config=_config(), synced=synced)
    assert _FakeDialog.opened == []
    assert len(synced) == 1


async def test_a_broken_config_without_a_backup_is_left_untouched(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """The real loader on a real file: running on defaults writes nothing."""
    del qtbot
    from perch import paths

    path = paths.config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    broken = 'schema_version = 1\n[general\ntheme = "auto"\n'
    path.write_text(broken, encoding="utf-8")
    _FakeDialog.opened = []
    monkeypatch.setattr(perch_app, "ConfigDialog", _FakeDialog)

    async def drive(_controller: TrayController) -> None:
        assert await _wait_for(lambda: bool(_FakeDialog.opened), 1.0)

    await _run_main(monkeypatch, controllers, drive, config=None)
    assert path.read_text(encoding="utf-8") == broken
    assert sorted(p.name for p in path.parent.iterdir()) == ["config.toml"]
    del xdg_env


async def test_the_config_log_level_applies_at_startup(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """PERC-0112: Log verbosity set to Debug reaches the perch logger."""
    del qtbot, xdg_env
    logging.getLogger("perch").setLevel(logging.INFO)
    config = _config()
    config = replace(config, general=replace(config.general, log_level="debug"))
    seen: list[int] = []

    async def drive(_controller: TrayController) -> None:
        seen.append(logging.getLogger("perch").level)

    await _run_main(monkeypatch, controllers, drive, config=config)
    assert seen == [logging.DEBUG]


# ── PERC-0204: features that worked but had no end-to-end test ─────────────


async def test_a_position_survives_a_restart(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """Move a window, quit, start again and reopen it: it goes back."""
    del qtbot, xdg_env
    config = _config()
    moved = Geometry(300, 200, 900, 700)

    first = MockBackend()
    first._add_output(_desk_output())

    async def move_a_window(controller: TrayController) -> None:
        first._spawn_window(_app_window("w1", "org.example.Editor"))
        assert await _wait_for(lambda: len(controller.state.windows) == 1)
        first._move_window("w1", moved)

    await _run_main(
        monkeypatch, controllers, move_a_window, config=config, backend=first
    )

    controllers.clear()
    second = MockBackend()
    second._add_output(_desk_output())

    async def reopen_it(_controller: TrayController) -> None:
        second._spawn_window(_app_window("w2", "org.example.Editor"))
        assert await _wait_for(lambda: "set_geometry" in second.commands.names())

    await _run_main(
        monkeypatch, controllers, reopen_it, config=config, backend=second
    )
    placed = [a for n, a in second.commands.entries if n == "set_geometry"]
    assert [(p[0], p[1]) for p in placed] == [("w2", moved)]


async def test_plugging_a_monitor_in_switches_the_profile(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    controllers: list[TrayController],
) -> None:
    """From the backend's own signals, through the wait for them to settle,
    to the profile the tray shows."""
    del qtbot, xdg_env
    laptop = _desk_output()
    monitor = replace(
        laptop,
        name="HDMI-1",
        geometry=replace(laptop.geometry, x=laptop.geometry.w),
        is_primary=False,
    )
    config = replace(
        _config(),
        profiles=[
            Profile(name="Docked", topology=compute_topology_key([laptop, monitor]))
        ],
    )
    backend = MockBackend()
    backend._add_output(laptop)

    async def drive(controller: TrayController) -> None:
        assert controller.state.active_profile is None
        backend._add_output(monitor)
        assert await _wait_for(lambda: controller.state.active_profile == "Docked")
        backend._remove_output("HDMI-1")
        assert await _wait_for(lambda: controller.state.active_profile is None)

    await _run_main(monkeypatch, controllers, drive, config=config, backend=backend)
