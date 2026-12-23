"""app.main() startup and shutdown seams (PERC-0064)."""

from __future__ import annotations

import asyncio
import signal
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from PySide6.QtWidgets import QApplication

from perch import app as perch_app
from perch import autostart
from perch.backend.base import WindowBackend
from perch.backend.mock import MockBackend
from perch.config import Config, load_or_create
from perch.config.schema import GeneralSettings
from perch.core.reducer import Reducer
from perch.ui.gnome_extension import GnomeExtension, GnomeExtensionDialog
from perch.ui.onboarding import WizardOutcome

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


class _Loop:
    """Records add_signal_handler calls; refuses the ones listed."""

    def __init__(self, refuse: set[int]) -> None:
        self.refuse = refuse
        self.installed: list[int] = []

    def add_signal_handler(self, sig: int, handler: Any) -> None:
        if sig in self.refuse:
            raise NotImplementedError
        self.installed.append(sig)


def test_a_refused_sigint_still_installs_sigterm() -> None:
    """One suppress round both calls meant a SIGINT failure silently
    skipped SIGTERM — the signal the session manager sends at logout."""
    loop = _Loop(refuse={signal.SIGINT})
    perch_app._install_signal_handlers(loop, lambda: None)  # type: ignore[arg-type]
    assert loop.installed == [signal.SIGTERM]


async def test_main_refuses_to_run_without_a_qapplication(
    monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    """An assert here vanished under ``python -O``."""
    del xdg_env
    monkeypatch.setattr(QApplication, "instance", staticmethod(lambda: None))
    with pytest.raises(RuntimeError, match="QApplication"):
        await perch_app.main(have_sni_host=True, gnome_wayland=False)


async def test_backend_is_stopped_when_startup_fails_after_it_started(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    """Between a successful backend.start() and the main loop, a raise from
    reducer.start() skipped backend.stop() — leaving the KWin script
    loaded and the bus name held."""
    del qtbot, xdg_env
    backend = MockBackend()
    stopped: list[bool] = []
    real_stop = backend.stop

    async def stop() -> None:
        stopped.append(True)
        await real_stop()

    monkeypatch.setattr(backend, "stop", stop)
    monkeypatch.setattr(perch_app, "_select_backend", lambda: backend)
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: None)

    config = load_or_create()
    general = replace(config.general, onboarding_completed=True)
    monkeypatch.setattr(
        "perch.app.load_or_create", lambda: replace(config, general=general)
    )

    async def failing_start(self: Any) -> None:
        raise OSError("state flush failed")

    monkeypatch.setattr(Reducer, "start", failing_start)
    with pytest.raises(OSError, match="state flush failed"):
        await perch_app.main(have_sni_host=True, gnome_wayland=False)
    assert stopped == [True]


# ── PERC-0043: the tray's error state ──────────────────────────────────────


def test_ui_only_mode_shows_the_error_state(xdg_env: Path) -> None:
    """compositor_missing was set nowhere, so the documented error icon and
    "no compatible compositor detected" tooltip could never appear."""
    del xdg_env
    from perch.ui.tray import TrayIconState

    config = load_or_create()
    state = perch_app._initial_tray_state(config, backend=MockBackend())
    assert state.icon_state is TrayIconState.ERROR


def test_saving_settings_keeps_the_live_status_flags(xdg_env: Path) -> None:
    """A save rebuilt TrayState from defaults, wiping backend_degraded and
    awaiting_extension until the next restart."""
    del xdg_env
    config = load_or_create()
    live = replace(
        perch_app._initial_tray_state(config, backend=MockBackend()),
        backend_degraded=True,
        awaiting_extension=True,
    )
    refreshed = perch_app._with_config(live, config)
    assert refreshed.backend_degraded is True
    assert refreshed.awaiting_extension is True
    assert refreshed.compositor_missing is True


# ── PERC-0075: a settings save reaches the reducer ─────────────────────────


def test_a_settings_save_hands_the_new_config_to_the_reducer(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    tmp_path: Path,
) -> None:
    """_on_saved refreshed the tray, autostart and theme but never the
    reducer, so edited rules and exclusions waited for a restart."""
    del xdg_env
    from perch.core.state_store import StateStore
    from perch.ui.tray import TrayController

    monkeypatch.setattr(autostart, "sync_from_config", lambda _config: None)
    old = load_or_create()
    backend = MockBackend()
    reducer = Reducer(backend, old, StateStore(tmp_path / "state.json"))
    controller = TrayController(perch_app._initial_tray_state(old, backend=backend))
    fresh = replace(old)

    perch_app._apply_saved_config(fresh, controller=controller, reducer=reducer, app=qapp)

    assert reducer.config is fresh


def test_a_save_syncs_autostart_only_when_start_at_login_changes(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    tmp_path: Path,
) -> None:
    """PERC-0140: every save re-synced autostart, which on Flatpak is a
    portal call, even when "Start at login" had not changed."""
    del xdg_env
    from perch.core.state_store import StateStore
    from perch.ui.tray import TrayController

    synced: list[bool] = []
    monkeypatch.setattr(
        autostart, "sync_from_config",
        lambda config: synced.append(config.general.start_at_login),
    )
    old = load_or_create()
    backend = MockBackend()
    reducer = Reducer(backend, old, StateStore(tmp_path / "state.json"))
    controller = TrayController(perch_app._initial_tray_state(old, backend=backend))

    same = replace(old)
    synced_login = old.general.start_at_login
    perch_app._apply_saved_config(
        same, controller=controller, reducer=reducer, app=qapp,
        synced_login=synced_login,
    )
    assert synced == []

    flipped = replace(
        same,
        general=replace(
            same.general, start_at_login=not same.general.start_at_login
        ),
    )
    perch_app._apply_saved_config(
        flipped, controller=controller, reducer=reducer, app=qapp,
        synced_login=synced_login,
    )
    assert synced == [flipped.general.start_at_login]

    # A start on a broken config never synced, so the first save does, even
    # when it saves the value the running config already holds.
    assert reducer.config.general.start_at_login == flipped.general.start_at_login
    synced.clear()
    perch_app._apply_saved_config(
        flipped, controller=controller, reducer=reducer, app=qapp, synced_login=None
    )
    assert synced == [flipped.general.start_at_login]


# ── PERC-0099: Quit always quits ───────────────────────────────────────────


async def test_main_reports_the_start_of_shutdown(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    """cli() arms its exit watchdog from this hook, so it must fire whenever
    main() winds down — a failed startup included."""
    del qtbot, xdg_env
    monkeypatch.setattr(perch_app, "_select_backend", MockBackend)
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: None)
    config = load_or_create()
    general = replace(config.general, onboarding_completed=True)
    monkeypatch.setattr(
        "perch.app.load_or_create", lambda: replace(config, general=general)
    )

    async def failing_start(self: Any) -> None:
        raise OSError("boom")

    monkeypatch.setattr(Reducer, "start", failing_start)
    calls: list[bool] = []
    with pytest.raises(OSError, match="boom"):
        await perch_app.main(
            have_sni_host=True, gnome_wayland=False,
            on_shutdown=lambda: calls.append(True),
        )
    assert calls == [True]



# ── PERC-0218: snap hotkeys are registered and run ─────────────────────────


async def test_main_registers_snap_hotkeys_and_runs_the_snap_on_a_press(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    """Nothing outside perch.backend called register_hotkey or listened to
    hotkey_fired, so a hotkey set in Settings did nothing."""
    import asyncio

    from perch.core.hotkeys import callback_id
    from perch.core.snaps import parse_snaps

    del xdg_env
    backend = MockBackend()
    monkeypatch.setattr(perch_app, "_select_backend", lambda: backend)
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: None)
    config = load_or_create()
    config = replace(
        config,
        general=replace(config.general, onboarding_completed=True),
        snaps=parse_snaps({
            "center-60": {
                "geometry": {"x": "20%", "y": "20%", "w": "60%", "h": "60%"},
                "hotkey": "Meta+C",
            }
        }),
    )
    monkeypatch.setattr("perch.app.load_or_create", lambda: config)
    snapped: list[str] = []

    async def fake_snap(_reducer: Any, preset: str) -> None:
        snapped.append(preset)

    monkeypatch.setattr(perch_app, "_snap_active_window", fake_snap)
    seen: dict[str, Any] = {}

    async def drive() -> None:
        # main() cancels every other task as it shuts down, so it runs as
        # this test's own task and this helper drives it.
        try:
            for _ in range(100):
                if backend.hotkeys:
                    break
                await asyncio.sleep(0.02)
            seen["registered"] = dict(backend.hotkeys)
            backend._fire_hotkey(callback_id("center-60"))
            for _ in range(50):
                if snapped:
                    break
                await asyncio.sleep(0.02)
        finally:
            QApplication.instance().aboutToQuit.emit()  # type: ignore[union-attr]

    driver = asyncio.ensure_future(drive())
    await asyncio.wait_for(
        perch_app.main(have_sni_host=True, gnome_wayland=False), timeout=10
    )
    assert driver.done()
    assert seen["registered"] == {callback_id("center-60"): "Meta+C"}
    assert snapped == ["center-60"]
    del qtbot


async def test_a_settings_save_re_registers_snap_hotkeys(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    tmp_path: Path,
) -> None:
    import asyncio

    from perch.core.hotkeys import SnapHotkeys, callback_id
    from perch.core.snaps import parse_snaps
    from perch.core.state_store import StateStore
    from perch.ui.tray import TrayController

    del xdg_env
    monkeypatch.setattr(autostart, "sync_from_config", lambda _config: None)
    old = load_or_create()
    backend = MockBackend()
    await backend.start()
    reducer = Reducer(backend, old, StateStore(tmp_path / "state.json"))
    controller = TrayController(perch_app._initial_tray_state(old, backend=backend))
    hotkeys = SnapHotkeys(backend, on_snap=lambda _name: None)
    fresh = replace(
        old,
        snaps=parse_snaps({
            "left": {
                "geometry": {"x": "0%", "y": "0%", "w": "50%", "h": "100%"},
                "hotkey": "Meta+Left",
            }
        }),
    )

    perch_app._apply_saved_config(
        fresh, controller=controller, reducer=reducer, app=qapp, hotkeys=hotkeys
    )
    for _ in range(50):
        if backend.hotkeys:
            break
        await asyncio.sleep(0.02)
    assert backend.hotkeys == {callback_id("left"): "Meta+Left"}


# ── PERC-0092: GNOME without Perch's extension ─────────────────────────────


async def test_missing_gnome_extension_shows_the_awaiting_state(
    qapp: QApplication,
) -> None:
    """It showed "no compatible compositor" (the error state); docs/08
    §Icon states gives it the warning state that says what to install."""
    from perch.backend import ExtensionMissing
    from perch.ui.icons import load_tray_icons
    from perch.ui.tray import TrayController, TrayIcon, TrayIconState, TrayState

    class _NoExtension(MockBackend):
        async def start(self) -> None:
            raise ExtensionMissing("Perch GNOME Shell extension is not reachable")

    controller = TrayController(TrayState(None, None, ()))
    tray = TrayIcon(controller, icons=load_tray_icons())
    backend = await perch_app._start_backend(_NoExtension(), controller, tray)
    assert type(backend) is MockBackend
    assert controller.state.awaiting_extension is True
    assert controller.state.compositor_missing is False
    assert controller.state.icon_state is TrayIconState.WARNING


def _extension(status: str) -> GnomeExtension:
    async def enable() -> bool:
        return True

    return GnomeExtension(status=status, install=lambda: None, enable=enable, folder=Path("/x"))


@pytest.mark.parametrize(
    ("status", "onboarded", "shown"),
    [
        ("DISABLED", True, True),
        ("READY", True, False),
        (None, True, False),
        ("DISABLED", False, False),  # the wizard's row offers it instead
    ],
)
async def test_startup_offers_the_extension_once(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    status: str | None,
    onboarded: bool,
    shown: bool,
) -> None:
    dialogs: list[object] = []

    async def modal(dialog: object, _stop: asyncio.Event) -> int:
        dialogs.append(dialog)
        return 0

    given: list[object] = []

    async def wizard(*_a: object, extension: object, **_k: object) -> None:
        given.append(extension)

    monkeypatch.setattr(perch_app, "show_modal", modal)
    monkeypatch.setattr(perch_app, "run_setup_wizard_async", wizard)
    extension = _extension(status) if status is not None else None
    await perch_app._run_startup_dialogs(
        Config(general=GeneralSettings(onboarding_completed=onboarded)),
        MockBackend(),
        have_host=True,
        gnome=True,
        stop=asyncio.Event(),
        extension=extension,
    )
    assert [type(d) for d in dialogs] == ([GnomeExtensionDialog] if shown else [])
    assert given == ([] if onboarded else [extension])


async def test_only_gnome_prepares_the_extension(monkeypatch: pytest.MonkeyPatch) -> None:
    from perch.backend.mutter import install

    calls: list[None] = []

    async def prepare() -> install.ExtensionStatus:
        calls.append(None)
        return install.ExtensionStatus.DISABLED

    monkeypatch.setattr(install, "prepare_extension", prepare)
    assert await perch_app._prepare_extension(MockBackend()) is None
    assert calls == []
    mutter = cast(WindowBackend, type("MutterBackend", (), {})())
    extension = await perch_app._prepare_extension(mutter)
    assert extension is not None and extension.status == "DISABLED"


async def test_settings_learns_of_the_extension_only_while_it_is_missing(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    from perch.backend.mutter import install
    from perch.ui.tray import TrayController, TrayState

    async def status() -> install.ExtensionStatus:
        return install.ExtensionStatus.NOT_INSTALLED

    monkeypatch.setattr(install, "extension_status", status)
    controller = TrayController(TrayState(None, None, ()))
    assert await perch_app._missing_extension(controller) is None
    controller.set_state(replace(controller.state, awaiting_extension=True))
    extension = await perch_app._missing_extension(controller)
    assert extension is not None and extension.restart_to_use
    assert extension.status == "NOT_INSTALLED"


async def test_the_tray_offers_the_extension_only_while_it_is_missing(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    from perch.backend.mutter import install
    from perch.ui.intents import SetUpExtension
    from perch.ui.tray import TrayController, TrayState, build_tray_menu

    def entries(state: TrayState) -> list[Any]:
        controller = TrayController(state)
        intents: list[Any] = []
        controller.intent.connect(intents.append)
        menu = build_tray_menu(state, controller)
        for action in menu.actions():
            if "GNOME extension" in action.text():
                action.trigger()
        return intents

    assert entries(TrayState(None, None, ())) == []
    assert entries(TrayState(None, None, (), awaiting_extension=True)) == [SetUpExtension()]

    async def status() -> install.ExtensionStatus:
        return install.ExtensionStatus.DISABLED

    monkeypatch.setattr(install, "extension_status", status)
    await perch_app._set_up_extension()
    dialog = perch_app._extension_dialog[0]
    assert dialog.isVisible() and dialog.action is not None
    assert dialog._extension.restart_to_use
    dialog.reject()
    perch_app._extension_dialog.clear()


async def test_the_session_bus_is_open_before_anything_uses_it(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, xdg_env: Path
) -> None:
    """In a Flatpak sdbus cannot find the bus by itself. The extension check
    and the autostart request came first and failed (PERC-0255)."""
    del qtbot, xdg_env
    order: list[str] = []

    async def prepare(_backend: WindowBackend) -> None:
        order.append("extension")
        raise RuntimeError("far enough")

    monkeypatch.setattr(perch_app, "open_session_bus", lambda: order.append("bus"))
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: order.append("autostart"))
    monkeypatch.setattr(perch_app, "_select_backend", MockBackend)
    monkeypatch.setattr(perch_app, "_prepare_extension", prepare)
    with pytest.raises(RuntimeError, match="far enough"):
        await perch_app.main(have_sni_host=True, gnome_wayland=True)
    assert order == ["bus", "autostart", "extension"]


async def test_perch_starts_without_a_session_bus(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    xdg_env: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    del qtbot, xdg_env

    def no_bus() -> None:
        raise OSError("no bus")

    async def prepare(_backend: WindowBackend) -> None:
        raise RuntimeError("far enough")

    monkeypatch.setattr(perch_app, "open_session_bus", no_bus)
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: None)
    monkeypatch.setattr(perch_app, "_select_backend", MockBackend)
    monkeypatch.setattr(perch_app, "_prepare_extension", prepare)
    with pytest.raises(RuntimeError, match="far enough"):
        await perch_app.main(have_sni_host=True, gnome_wayland=False)
    assert "session bus" in caplog.text


@pytest.mark.parametrize("onboarded", [True, False])
async def test_the_tray_hint_does_not_hold_up_perch(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, xdg_env: Path, onboarded: bool
) -> None:
    """On GNOME without a tray, Perch restored nothing at login until the
    user had clicked OK (PERC-0255). The wizard says it on the first run."""
    del qtbot, xdg_env
    config = load_or_create()
    config = replace(config, general=replace(config.general, onboarding_completed=onboarded))
    monkeypatch.setattr("perch.app.load_or_create", lambda: config)
    monkeypatch.setattr(perch_app, "_select_backend", MockBackend)
    monkeypatch.setattr(autostart, "sync_from_config", lambda _c: None)

    async def wizard(*_a: object, **_k: object) -> WizardOutcome:
        return WizardOutcome(config=config, accepted=True, show_config_dialog=False)

    monkeypatch.setattr(perch_app, "run_setup_wizard_async", wizard)
    monkeypatch.setattr(perch_app, "_tray_hint", [])
    started = asyncio.Event()
    real_start = Reducer.start

    async def start(self: Reducer) -> None:
        await real_start(self)
        started.set()

    monkeypatch.setattr(Reducer, "start", start)
    shown: list[bool] = []

    async def drive() -> None:
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            await asyncio.sleep(0.2)
            shown.extend(box.isVisible() for box in perch_app._tray_hint)
        finally:
            QApplication.instance().aboutToQuit.emit()  # type: ignore[union-attr]

    driver = asyncio.ensure_future(drive())
    await asyncio.wait_for(perch_app.main(have_sni_host=False, gnome_wayland=True), timeout=10)
    assert started.is_set() and driver.done()
    assert shown == ([True] if onboarded else [])
