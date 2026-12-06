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
from perch.config import Config, load_or_create
from perch.core.layouts import Layout
from perch.core.reducer import Reducer
from perch.ui.intents import ActivateLayout, OpenConfigFolder, TogglePause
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
    for _ in range(int(timeout_s / 0.02)):
        if predicate():
            return True
        await asyncio.sleep(0.02)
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
    config: Config,
    backend: MockBackend | None = None,
    select: Callable[[], MockBackend] | None = None,
    **main_kwargs: Any,
) -> None:
    """Run main() until ``drive`` finishes, then quit; re-raise its failure."""
    monkeypatch.setattr(
        perch_app, "_select_backend", select or (lambda: backend or MockBackend())
    )
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: None)
    monkeypatch.setattr("perch.app.load_or_create", lambda: config)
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

    monkeypatch.setattr(perch_app, "_open_in_file_manager", read_only)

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
    """Reject any open dialog after ``after_ms``, so a red run fails instead
    of hanging. The list it yields records whether it had to.

    A Qt timer, so it fires only inside a nested Qt loop (``exec()``): the
    tests run on a plain asyncio loop, which never runs Qt timers.
    """
    fired: list[bool] = []

    def close_dialogs() -> None:
        fired.append(True)
        _reject_open_dialogs()

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(close_dialogs)
    timer.start(after_ms)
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
