"""Integration tests for :mod:`perch.core.reducer`.

Drives :class:`MockBackend` through scripted event sequences and asserts
on the backend commands + ``state.json`` contents. This is the M2 exit
criterion "Feeding a scripted event sequence into MockBackend produces
the expected ``set_geometry`` calls — verified by a table-driven pytest."
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from perch.backend import BackendDisconnected
from perch.backend.mock import MockBackend
from perch.backend.types import (
    Geometry,
    OutputInfo,
    WindowInfo,
    WindowState,
    WindowType,
)
from perch.config.schema import Config, GeneralSettings, validate
from perch.core.reducer import Reducer
from perch.core.state_store import StateStore


@pytest.fixture(autouse=True)
def _require_qapp(qapp: object) -> None: ...


def _outputs() -> list[OutputInfo]:
    return [
        OutputInfo(
            name="DP-1",
            geometry=Geometry(0, 0, 2560, 1440),
            work_area=Geometry(0, 0, 2560, 1400),
            scale=1.0, refresh_mhz=144000,
            is_primary=True, is_connected=True,
        ),
        OutputInfo(
            name="HDMI-1",
            geometry=Geometry(2560, 360, 1920, 1080),
            work_area=Geometry(2560, 360, 1920, 1040),
            scale=1.0, refresh_mhz=60000,
            is_primary=False, is_connected=True,
        ),
    ]


def _window(
    wid: str = "w1",
    *,
    app_id: str = "firefox",
    title: str = "Mozilla Firefox",
    monitor: str = "DP-1",
    type_: WindowType = WindowType.NORMAL,
    parent: str | None = None,
    resizable: bool = True,
) -> WindowInfo:
    return WindowInfo(
        id=wid,
        app_id=app_id,
        wm_class=app_id,
        title=title,
        pid=1000,
        type=type_,
        state=WindowState.NORMAL,
        geometry=Geometry(100, 100, 800, 600),
        monitor=monitor,
        desktop=0,
        parent=parent,
        resizable=resizable,
    )


async def _make(
    config_doc: dict[str, Any] | None = None,
    tmp_path: Path | None = None,
) -> tuple[MockBackend, Reducer, StateStore]:
    backend = MockBackend()
    await backend.start()
    for o in _outputs():
        backend._add_output(o)

    config = validate(config_doc or {})
    state_path = (
        (tmp_path / "state.json")
        if tmp_path is not None
        else Path("/dev/null")  # never flushed unless tests want it
    )
    store = StateStore(state_path)
    store.load()

    reducer = Reducer(
        backend, config, store, topology_debounce_seconds=0.0
    )
    return backend, reducer, store


# ── Startup ────────────────────────────────────────────────────────────────
async def test_start_enumerates_open_windows(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "maximize", "monitor": "HDMI-1"},
                }
            ]
        },
        tmp_path,
    )
    backend._spawn_window(_window())
    # Opened before reducer.start — the signal went nowhere. start() must
    # pick it up via list_windows().

    await reducer.start()

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert len(geom_calls) == 1
    wid, geom, monitor, _desktop = geom_calls[0]
    assert wid == "w1"
    assert monitor == "HDMI-1"
    assert geom == Geometry(2560, 360, 1920, 1040)


# ── Live window_opened ─────────────────────────────────────────────────────
async def test_window_opened_fires_matching_rule(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "name": "FF on external",
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "left-half", "monitor": "HDMI-1"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert geom_calls == [
        ("w1", Geometry(2560, 360, 960, 1040), "HDMI-1", None),
    ]


async def test_non_matching_window_not_touched(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "maximize"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    window = _window(app_id="konsole")
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    assert backend.commands.names() == []


async def test_builtin_excluded_type_not_touched(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"catch_all": True},
                    "apply": {"geometry": "maximize"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    backend._spawn_window(
        _window("w", app_id="plasmashell", type_=WindowType.DOCK)
    )
    await reducer.handle_window_opened(
        _window("w", app_id="plasmashell", type_=WindowType.DOCK)
    )
    assert backend.commands.names() == []


# ── Last-seen restore ──────────────────────────────────────────────────────
async def test_restore_last_seen(tmp_path: Path) -> None:
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window(
        "app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 2
    )
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert geom_calls == [
        ("w1", Geometry(500, 300, 1200, 800), "DP-1", 2),
    ]


async def _open(backend: MockBackend, reducer: Reducer, window: WindowInfo) -> None:
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)


@pytest.mark.parametrize("open_at_start", [False, True])
async def test_a_position_saved_under_the_old_name_is_restored(
    tmp_path: Path, open_at_start: bool
) -> None:
    """PERC-0246: Perch 2.0.2 saved KDE apps under their program file's name."""
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window("app:konsole", Geometry(500, 300, 1200, 800), "DP-1", 2)
    window = replace(_window(app_id="org.kde.konsole"), old_app_id="konsole")
    if open_at_start:
        backend._spawn_window(window)
        await reducer.start()
    else:
        await reducer.start()
        await _open(backend, reducer, window)

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert geom_calls == [("w1", Geometry(500, 300, 1200, 800), "DP-1", 2)]
    assert store.get_last_seen("app:konsole") is None


async def test_a_forgotten_window_is_not_brought_back_by_its_old_name(
    tmp_path: Path,
) -> None:
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window("app:konsole", Geometry(500, 300, 1200, 800), "DP-1", 2)
    await reducer.start()
    window = replace(_window(app_id="org.kde.konsole"), old_app_id="konsole")
    await _open(backend, reducer, window)
    assert store.get_last_seen("app:org.kde.konsole") is not None

    store.forget_window("app:org.kde.konsole")
    reducer.handle_window_closed("w1")
    backend.commands.entries.clear()
    await _open(backend, reducer, replace(window, id="w2"))

    assert backend.commands.names() == []


@pytest.mark.parametrize(
    ("config", "change"),
    [
        ({"exclusions": {"patterns": [{"app_id": "org.example.*"}]}}, {}),
        ({}, {"resizable": False}),
    ],
    ids=["excluded", "not a main window"],
)
async def test_an_unremembered_window_takes_no_position(
    tmp_path: Path, config: dict[str, Any], change: dict[str, Any]
) -> None:
    """The shared old name may be another app's position (PERC-0246)."""
    backend, reducer, store = await _make(config, tmp_path)
    store.record_window("app:python3.12", Geometry(1, 2, 300, 400), "DP-1", 0)
    await reducer.start()
    window = replace(
        _window(app_id="org.example.Probe"), old_app_id="python3.12", **change
    )
    await _open(backend, reducer, window)

    assert list(store.state.windows) == ["app:python3.12"]


async def test_restore_suppressed_when_restore_on_open_false(
    tmp_path: Path,
) -> None:
    config = validate({"general": {"restore_on_open": False}})
    state_path = tmp_path / "state.json"
    store = StateStore(state_path)
    store.load()
    store.record_window(
        "app:firefox", Geometry(0, 0, 100, 100), "DP-1", 0
    )

    backend = MockBackend()
    await backend.start()
    for o in _outputs():
        backend._add_output(o)
    reducer = Reducer(backend, config, store, topology_debounce_seconds=0.0)
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    assert backend.commands.names() == []


# ── Pause Perch ────────────────────────────────────────────────────────────
async def test_pause_suppresses_rule_placement(tmp_path: Path) -> None:
    """Pause Perch drops every placement decision — including a matching
    rule, which the old narrow "pause restore" let through. No window is
    moved while paused. See docs/08-ui.md §Menu structure."""
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "left-half", "monitor": "HDMI-1"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    assert reducer.toggle_pause() is True  # now paused

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    assert backend.commands.names() == []


async def test_unpause_re_enables_placement(tmp_path: Path) -> None:
    """Flipping Pause Perch back off lets the next window_opened place again."""
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "left-half", "monitor": "HDMI-1"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    reducer.toggle_pause()  # paused
    reducer.toggle_pause()  # unpaused again

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert geom_calls == [
        ("w1", Geometry(2560, 360, 960, 1040), "HDMI-1", None),
    ]


# ── Reapply rules ──────────────────────────────────────────────────────────
async def test_reapply_reevaluates_with_unchanged_topology(
    tmp_path: Path,
) -> None:
    """"Reapply rules now" re-evaluates every open window even when the
    monitor topology is unchanged. The old wiring routed the intent through
    ``recompute_topology``, whose topology-key early-return swallowed it, so
    the tray action was a silent no-op. See ``ui/intents.py::ReapplyRules``."""
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "left-half", "monitor": "HDMI-1"},
                }
            ]
        },
        tmp_path,
    )
    window = _window()
    backend._spawn_window(window)
    await reducer.start()  # places it once

    def _geom() -> list[Any]:
        return [
            args
            for name, args in backend.commands.entries
            if name == "set_geometry"
        ]

    assert len(_geom()) == 1

    # Topology has not changed since start(); reapply must still re-place.
    await reducer.reapply()

    assert len(_geom()) == 2
    assert _geom()[-1] == ("w1", Geometry(2560, 360, 960, 1040), "HDMI-1", None)


# ── Feedback-loop prevention ───────────────────────────────────────────────
@pytest.mark.parametrize("call", ["set_geometry", "set_state"])
async def test_one_windows_failure_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: str
) -> None:
    """A backend error that is none of the named kinds, or a lost connection."""
    action = {"geometry": "left-half"} if call == "set_geometry" else {"maximized": True}
    backend, reducer, _ = await _make(
        {"rules": [{"match": {"app_id": a}, "apply": action} for a in ("one", "two")]}, tmp_path
    )
    real = getattr(backend, call)

    async def fail_first(wid: str, *args: Any, **kwargs: Any) -> None:
        if wid == "w1":
            raise BackendDisconnected("the screen was locked")
        await real(wid, *args, **kwargs)

    monkeypatch.setattr(backend, call, fail_first)
    backend._spawn_window(_window("w1", app_id="one"))
    backend._spawn_window(_window("w2", app_id="two"))
    await reducer.start()
    assert [args[0] for name, args in backend.commands.entries if name == call] == ["w2"]


async def test_set_geometry_echo_is_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # last_seen has one-second resolution, so without a clock that moves on
    # every read a recorded echo would carry the same stamp and pass.
    ticks = iter(range(10_000))
    monkeypatch.setattr(
        "perch.core.state_store._utc_now_iso",
        lambda: f"2026-01-01T00:00:{next(ticks):02d}+00:00",
    )
    backend, reducer, store = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "maximize"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    # The mock emits geometry_changed from inside set_geometry. Capture it:
    expected_geom = Geometry(0, 0, 2560, 1400)
    ts_before = store.state.windows["app:firefox"].last_seen

    # Round-trip the echo manually (simulates the signal the reducer would
    # receive in the live app — the mock fires it synchronously inside
    # set_geometry, but the reducer isn't listening to Qt signals in tests).
    reducer.handle_geometry_changed("w1", expected_geom, "DP-1", 0)

    # last_seen must not have advanced: the echo was consumed, not recorded.
    assert store.state.windows["app:firefox"].last_seen == ts_before


async def test_user_drag_updates_state(tmp_path: Path) -> None:
    backend, reducer, store = await _make({}, tmp_path)
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    dragged = Geometry(200, 200, 900, 700)
    reducer.handle_geometry_changed("w1", dragged, "DP-1", 0)

    record = store.state.windows["app:firefox"]
    assert record.geometry == dragged


# ── window_closed drops the identity cache ─────────────────────────────────
async def test_window_closed_clears_expected_geometry(
    tmp_path: Path,
) -> None:
    backend, reducer, store = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "maximize"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()
    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    placed = store.state.windows["app:firefox"].geometry

    reducer.handle_window_closed("w1")
    # A late geometry_changed is ignored because the WindowInfo cache is
    # gone: the remembered geometry stays the placed one.
    reducer.handle_geometry_changed("w1", Geometry(1, 2, 3, 4), "DP-1", 0)
    assert store.state.windows["app:firefox"].geometry == placed == Geometry(0, 0, 2560, 1400)


# ── Topology / profile switching ───────────────────────────────────────────
async def test_output_add_activates_matching_profile(tmp_path: Path) -> None:
    topology_key = (
        "DP-1:2560x1440@0,0;HDMI-1:1920x1080@2560,360"
    )
    _backend, reducer, store = await _make(
        {
            "profiles": [
                {
                    "name": "Docked",
                    "topology": topology_key,
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    assert reducer.active_profile is not None
    assert reducer.active_profile.name == "Docked"
    assert store.state.active_profile == "Docked"


async def test_output_removed_deactivates_profile(tmp_path: Path) -> None:
    topology_key = (
        "DP-1:2560x1440@0,0;HDMI-1:1920x1080@2560,360"
    )
    _backend, reducer, _ = await _make(
        {"profiles": [{"name": "Docked", "topology": topology_key}]},
        tmp_path,
    )
    await reducer.start()
    assert reducer.active_profile is not None

    await reducer.handle_output_removed("HDMI-1")
    await reducer.recompute_topology()

    assert reducer.active_profile is None


# ── Every monitor off (screen powered down) ────────────────────────────────
async def _go_dark_and_back(reducer: Reducer) -> None:
    """Every monitor goes away, then the same ones come back."""
    for o in _outputs():
        await reducer.handle_output_removed(o.name)
    await reducer.recompute_topology()
    for o in _outputs():
        await reducer.handle_output_added(o)
    await reducer.recompute_topology()


async def test_screen_off_and_on_moves_no_window(tmp_path: Path) -> None:
    """Turning the screen off and on is not a new monitor setup: the
    windows stay where they are (docs/09 §Edge cases)."""
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    await reducer.start()
    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    placed = len(backend.commands.entries)

    await _go_dark_and_back(reducer)

    assert backend.commands.entries[placed:] == []


async def test_window_moves_while_every_monitor_is_off_are_not_remembered(
    tmp_path: Path,
) -> None:
    """The compositor squeezes windows onto a stand-in screen while the
    monitor is off; that is not where they belong."""
    backend, reducer, store = await _make({}, tmp_path)
    await reducer.start()
    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    dragged = Geometry(200, 200, 900, 700)
    reducer.handle_geometry_changed("w1", dragged, "DP-1", 0)

    for o in _outputs():
        await reducer.handle_output_removed(o.name)
    reducer.handle_geometry_changed("w1", Geometry(0, 0, 640, 480), "Placeholder-1", 0)

    assert store.state.windows["app:firefox"].geometry == dragged


# ── Layout activation ──────────────────────────────────────────────────────
async def test_activate_layout_applies_to_matching_windows(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make(
        {
            "layouts": {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "code"},
                            "geometry": "left-half",
                            "monitor": "DP-1",
                        }
                    ],
                }
            }
        },
        tmp_path,
    )
    await reducer.start()

    window = _window(app_id="code")
    backend._spawn_window(window)

    backend.commands.clear()
    await reducer.activate_layout("coding")

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert len(geom_calls) == 1
    _, geom, monitor, _ = geom_calls[0]
    assert monitor == "DP-1"
    assert geom == Geometry(0, 0, 1280, 1400)


async def test_activate_unknown_layout_raises(tmp_path: Path) -> None:
    _, reducer, _ = await _make({}, tmp_path)
    await reducer.start()
    with pytest.raises(ValueError, match="unknown layout"):
        await reducer.activate_layout("nonexistent")


# ── Maximized via set_state ────────────────────────────────────────────────
async def test_maximized_true_calls_set_state(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"maximized": True, "monitor": "HDMI-1"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    # The reducer first moves to HDMI-1 (monitor change), then maximizes.
    names = backend.commands.names()
    assert "set_geometry" in names
    assert "set_state" in names
    assert names.index("set_geometry") < names.index("set_state")
    geom_calls = [
        args for n, args in backend.commands.entries if n == "set_geometry"
    ]
    # The move keeps the window's offset: (100, 100) on DP-1's work area is
    # (100, 100) on HDMI-1's, which starts at (2560, 360).
    assert geom_calls == [("w1", Geometry(2660, 460, 800, 600), "HDMI-1", None)]

    # set_state arg was MAXIMIZED
    state_calls = [
        args for n, args in backend.commands.entries if n == "set_state"
    ]
    assert state_calls[-1] == ("w1", WindowState.MAXIMIZED)


async def test_maximized_true_unsupported_falls_back_to_geometry(
    tmp_path: Path,
) -> None:
    """Sway/Hyprland compromise: MAXIMIZED raises; reducer substitutes
    work-area geometry. See docs/06-backend-stubs.md + docs/07 §Apply order."""
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"maximized": True},
                }
            ]
        },
        tmp_path,
    )
    backend._fail_state(WindowState.MAXIMIZED)
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    # First we see a failed set_state (recorded), then a fallback
    # set_geometry matching DP-1's work area.
    geom_calls = [
        args for n, args in backend.commands.entries if n == "set_geometry"
    ]
    assert geom_calls[-1] == (
        "w1", Geometry(0, 0, 2560, 1400), "DP-1", 0,
    )


# ── unmaximize-first ordering ──────────────────────────────────────────────
async def test_maximized_false_with_geometry_unmaximizes_first(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "left-half", "maximized": False},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    names = backend.commands.names()
    # set_state(NORMAL) before set_geometry, and no trailing set_state after.
    assert names[0] == "set_state"
    assert names[1] == "set_geometry"
    state_calls = [
        args for n, args in backend.commands.entries if n == "set_state"
    ]
    assert state_calls == [("w1", WindowState.NORMAL)]


# ── Identity + state_store wiring ──────────────────────────────────────────
async def test_set_geometry_records_state_after_rule_fires(
    tmp_path: Path,
) -> None:
    backend, reducer, store = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "maximize"},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    assert "app:firefox" in store.state.windows
    record = store.state.windows["app:firefox"]
    assert record.geometry == Geometry(0, 0, 2560, 1400)


# ── Config edge: non-default profile from validate() ───────────────────────
async def test_validate_plus_reducer_end_to_end(tmp_path: Path) -> None:
    """Full end-to-end: TOML-style document → validate → reducer applies."""
    config: Config = validate(
        {
            "rules": [
                {
                    "name": "signal top-right",
                    "match": {"app_id": "signal"},
                    "apply": {"snap": "top-right-quarter"},
                }
            ]
        }
    )
    # Config.general is the default.
    assert isinstance(config.general, GeneralSettings)

    backend = MockBackend()
    await backend.start()
    for o in _outputs():
        backend._add_output(o)
    store = StateStore(tmp_path / "state.json")
    store.load()
    reducer = Reducer(backend, config, store, topology_debounce_seconds=0.0)
    await reducer.start()

    backend._spawn_window(_window("sig", app_id="signal"))
    await reducer.handle_window_opened(_window("sig", app_id="signal"))

    geom_calls = [
        args for n, args in backend.commands.entries if n == "set_geometry"
    ]
    assert len(geom_calls) == 1
    wid, geom, _monitor, _desktop = geom_calls[0]
    assert wid == "sig"
    # top-right-quarter of DP-1's 2560x1400 work area = (1280, 0, 1280, 700)
    assert geom == Geometry(1280, 0, 1280, 700)


# ── Profile overrides on layouts ───────────────────────────────────────────
async def test_profile_override_replaces_layout_entry(tmp_path: Path) -> None:
    """Per docs/09 §Per-profile overrides: under the Docked profile, the
    coding layout's `code` entry is replaced with a full-screen override."""
    topology_key = "DP-1:2560x1440@0,0;HDMI-1:1920x1080@2560,360"
    backend, reducer, _ = await _make(
        {
            "layouts": {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "code"},
                            "geometry": "left-half",
                            "monitor": "DP-1",
                        }
                    ],
                }
            },
            "profiles": [
                {
                    "name": "Docked",
                    "topology": topology_key,
                    "default_layout": "coding",
                    "override": [
                        {
                            "layout": "coding",
                            "windows": [
                                {
                                    "match": {"app_id": "code"},
                                    "geometry": "maximize",
                                    "monitor": "HDMI-1",
                                }
                            ],
                        }
                    ],
                }
            ],
        },
        tmp_path,
    )
    await reducer.start()
    assert reducer.active_profile is not None

    backend._spawn_window(_window(app_id="code"))
    backend.commands.clear()
    await reducer.activate_layout("coding")

    geom_calls = [
        args for n, args in backend.commands.entries if n == "set_geometry"
    ]
    assert len(geom_calls) == 1
    _, geom, monitor, _ = geom_calls[0]
    # Override replaced left-half@DP-1 with maximize@HDMI-1.
    assert monitor == "HDMI-1"
    assert geom == Geometry(2560, 360, 1920, 1040)


async def test_profile_override_with_no_matching_base_is_appended(
    tmp_path: Path,
) -> None:
    """Overrides whose match doesn't exist in the base layout are appended."""
    topology_key = "DP-1:2560x1440@0,0;HDMI-1:1920x1080@2560,360"
    backend, reducer, _ = await _make(
        {
            "layouts": {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "code"},
                            "geometry": "left-half",
                        }
                    ],
                }
            },
            "profiles": [
                {
                    "name": "Docked",
                    "topology": topology_key,
                    "override": [
                        {
                            "layout": "coding",
                            "windows": [
                                {
                                    "match": {"app_id": "signal"},
                                    "geometry": "maximize",
                                    "monitor": "HDMI-1",
                                }
                            ],
                        }
                    ],
                }
            ],
        },
        tmp_path,
    )
    await reducer.start()

    backend._spawn_window(_window("sig", app_id="signal"))
    backend.commands.clear()
    await reducer.activate_layout("coding")

    geom_calls = [
        args for n, args in backend.commands.entries if n == "set_geometry"
    ]
    # signal was not in the base layout; the override adds it.
    assert geom_calls == [("sig", Geometry(2560, 360, 1920, 1040), "HDMI-1", None)]


# ── Profile default_layout ────────────────────────────────────────────────
async def test_profile_default_layout_is_activated_on_start(
    tmp_path: Path,
) -> None:
    """docs/09 §Activation step 2: activating a profile applies its layout.

    Without this the field parses, seeds the sample config and is editable
    in the dialog, and no window is ever placed by it.
    """
    backend, reducer, _ = await _make(
        {
            "layouts": {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "firefox"},
                            "geometry": "right-half",
                        }
                    ]
                }
            },
            "profiles": [
                {
                    "name": "Docked",
                    "topology": (
                        "DP-1:2560x1440@0,0;HDMI-1:1920x1080@2560,360"
                    ),
                    "default_layout": "coding",
                }
            ],
        },
        tmp_path,
    )
    backend._spawn_window(_window())

    await reducer.start()

    assert reducer.active_layout is not None
    assert reducer.active_layout.name == "coding"
    geom_calls = [
        args for n, args in backend.commands.entries if n == "set_geometry"
    ]
    assert geom_calls[-1][1] == Geometry(1280, 0, 1280, 1400)


# ── What must never reach state.json ──────────────────────────────────────
async def test_excluded_window_is_not_remembered(tmp_path: Path) -> None:
    """An excluded window is not managed, so remembering it would restore
    it later — exactly what the exclusion asked Perch not to do."""
    backend, reducer, store = await _make(
        {"exclusions": {"patterns": [{"app_id": "signal"}]}},
        tmp_path,
    )
    await reducer.start()

    window = _window("w9", app_id="signal")
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    reducer.handle_geometry_changed("w9", Geometry(5, 5, 50, 50), "DP-1", 0)

    assert store.get_last_seen("app:signal") is None


async def test_window_without_app_id_or_wm_class_is_not_remembered(
    tmp_path: Path,
) -> None:
    """Every such window shares one identity, so one would overwrite the
    next. compute_identity's docstring has always promised this skip."""
    backend, reducer, store = await _make({}, tmp_path)
    await reducer.start()

    window = _window("w8", app_id="")
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    reducer.handle_geometry_changed("w8", Geometry(5, 5, 50, 50), "DP-1", 0)

    assert store.get_last_seen("app:unknown") is None


# ── Last-seen covers an app's main window only ────────────────────────────
@pytest.mark.parametrize(
    ("type_", "parent"),
    [
        (WindowType.DIALOG, None),
        (WindowType.UTILITY, None),
        (WindowType.TOOLBAR, None),
        (WindowType.UNKNOWN, None),
        (WindowType.NORMAL, "main"),
    ],
)
async def test_secondary_window_is_neither_restored_nor_remembered(
    tmp_path: Path, type_: WindowType, parent: str | None
) -> None:
    """A dialog or tool window shares its app's identity. Restoring the main
    window's geometry onto it (or the reverse) opened dialogs at title-bar
    size. Menus and splash screens never get this far: the built-in
    exclusion stops them (``test_exclusions.py``)."""
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    await reducer.start()

    window = _window("d1", type_=type_, parent=parent)
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    reducer.handle_geometry_changed("d1", Geometry(5, 5, 50, 50), "DP-1", 0)

    assert backend.commands.names() == []
    record = store.get_last_seen("app:firefox")
    assert record is not None
    assert record.geometry == Geometry(500, 300, 1200, 800)


async def test_second_window_of_an_open_app_is_not_restored(
    tmp_path: Path,
) -> None:
    """Two windows share one remembered geometry; placing the second on
    top of the first is never what the user wants."""
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    await reducer.start()

    first = _window("w1")
    backend._spawn_window(first)
    await reducer.handle_window_opened(first)
    second = _window("w2")
    backend._spawn_window(second)
    await reducer.handle_window_opened(second)

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert [c[0] for c in geom_calls] == ["w1"]


async def test_only_the_first_open_window_of_an_app_is_remembered(
    tmp_path: Path,
) -> None:
    """A compose window moved while the main window is open must not
    overwrite the main window's geometry."""
    backend, reducer, store = await _make({}, tmp_path)
    await reducer.start()

    first = _window("w1")
    second = _window("w2")
    for w in (first, second):
        backend._spawn_window(w)
        await reducer.handle_window_opened(w)
    reducer.handle_geometry_changed("w2", Geometry(5, 5, 50, 50), "DP-1", 0)
    assert store.get_last_seen("app:firefox") is None

    reducer.handle_geometry_changed("w1", Geometry(10, 10, 900, 700), "DP-1", 0)
    record = store.get_last_seen("app:firefox")
    assert record is not None
    assert record.geometry == Geometry(10, 10, 900, 700)

    reducer.handle_window_closed("w1")
    reducer.handle_geometry_changed("w2", Geometry(20, 20, 640, 480), "DP-1", 0)
    record = store.get_last_seen("app:firefox")
    assert record is not None
    assert record.geometry == Geometry(20, 20, 640, 480)


async def test_fixed_size_window_does_not_overwrite_its_apps_main_window(
    tmp_path: Path,
) -> None:
    """PERC-0101. An app that locks by closing its main window and showing a
    fixed-size password window: that window was the app's only main window,
    took the record, could not grow to it, and its echo was saved as a user
    resize. The main window then reopened at the password window's size."""
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    await reducer.start()

    prompt = _window("p1", resizable=False)
    backend._spawn_window(prompt)
    await reducer.handle_window_opened(prompt)
    reducer.handle_geometry_changed("p1", Geometry(1250, 596, 380, 288), "DP-1", 0)
    reducer.handle_window_closed("p1")

    assert backend.commands.names() == []
    record = store.get_last_seen("app:firefox")
    assert record is not None
    assert record.geometry == Geometry(500, 300, 1200, 800)

    main = _window("w1")
    backend._spawn_window(main)
    await reducer.handle_window_opened(main)
    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert [(c[0], c[1]) for c in geom_calls] == [
        ("w1", Geometry(500, 300, 1200, 800))
    ]


async def test_open_fixed_size_window_does_not_block_the_main_window(
    tmp_path: Path,
) -> None:
    """A fixed-size window still open when the main window opens does not
    make the main window a "second window" of its app."""
    backend, reducer, store = await _make({}, tmp_path)
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    await reducer.start()

    prompt = _window("p1", resizable=False)
    main = _window("w1")
    for w in (prompt, main):
        backend._spawn_window(w)
        await reducer.handle_window_opened(w)

    geom_calls = [
        args for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert [c[0] for c in geom_calls] == ["w1"]


# ── Maximize fallback target ──────────────────────────────────────────────
async def test_maximize_fallback_uses_the_resolved_target_monitor(
    tmp_path: Path,
) -> None:
    """docs/02 §Apply actions: the substitute geometry is the *target*
    monitor's work area. The window's own monitor is where it sat before
    this action moved it, so the fallback would land on the wrong screen."""
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "match": {"app_id": "firefox"},
                    "apply": {"maximized": True, "monitor": "HDMI-1"},
                }
            ]
        },
        tmp_path,
    )
    backend._fail_state(WindowState.MAXIMIZED)
    await reducer.start()

    window = _window()  # currently on DP-1
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    geom_calls = [
        args for n, args in backend.commands.entries if n == "set_geometry"
    ]
    assert geom_calls[-1] == (
        "w1", Geometry(2560, 360, 1920, 1040), "HDMI-1", 0,
    )


# ── Skipped layout entries (docs/09 §Apply semantics step 4) ──────────────
async def test_layout_entries_skipped_for_an_absent_output_are_reported_once(
    tmp_path: Path,
) -> None:
    """One notification per apply pass, listing the entries that were
    skipped — not one log line per window and nothing the user can see."""
    backend, reducer, _ = await _make(
        {
            "layouts": {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "firefox"},
                            "geometry": "left-half",
                            "monitor": "DP-9",
                        },
                        {
                            "match": {"app_id": "konsole"},
                            "geometry": "right-half",
                            "monitor": "DP-9",
                        },
                    ]
                }
            }
        },
        tmp_path,
    )
    reported: list[list[str]] = []
    reducer.notify_skipped = reported.append
    # Two entries, one window each: two windows on ONE entry would now
    # yield one placement (docs/09 §Apply semantics step 2).
    backend._spawn_window(_window())
    backend._spawn_window(_window("w2", app_id="konsole"))
    await reducer.start()

    await reducer.activate_layout("coding")

    assert len(reported) == 1
    assert len(reported[0]) == 2
    assert all("DP-9" in entry for entry in reported[0])


async def test_a_lone_window_event_does_not_notify(tmp_path: Path) -> None:
    """The pass is the unit docs/09 reports on. A single window arriving
    outside one logs, and must not queue a notification for the next pass."""
    backend, reducer, _ = await _make(
        {
            "layouts": {
                "coding": {
                    "windows": [
                        {
                            "match": {"app_id": "firefox"},
                            "geometry": "left-half",
                            "monitor": "DP-9",
                        }
                    ]
                }
            }
        },
        tmp_path,
    )
    reported: list[list[str]] = []
    reducer.notify_skipped = reported.append
    await reducer.start()
    await reducer.activate_layout("coding")
    assert reported == []

    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    assert reported == []

    # The next pass reports its own skipped entry once, with nothing the
    # lone event might have queued.
    await reducer.activate_layout("coding")
    assert len(reported) == 1
    assert len(reported[0]) == 1
    assert "DP-9" in reported[0][0]


# ── PERC-0066: one window per layout entry ─────────────────────────────────
_TWO_CODE_WINDOWS_LAYOUT = {
    "layouts": {
        "coding": {
            "windows": [
                {"match": {"app_id": "code"}, "geometry": "left-half", "monitor": "DP-1"}
            ],
        }
    }
}


def _placed(backend: MockBackend) -> list[str]:
    return [args[0] for name, args in backend.commands.entries if name == "set_geometry"]


async def test_a_layout_entry_moves_the_focused_match_only(tmp_path: Path) -> None:
    """Two windows matching one entry were both placed, stacked on one spot."""
    backend, reducer, _ = await _make(_TWO_CODE_WINDOWS_LAYOUT, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("a", app_id="code"))
    backend._spawn_window(_window("b", app_id="code"))
    backend._set_active_window("b")
    backend.commands.clear()
    await reducer.activate_layout("coding")
    assert _placed(backend) == ["b"]


async def test_with_no_focused_match_the_first_is_moved(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(_TWO_CODE_WINDOWS_LAYOUT, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("a", app_id="code"))
    backend._spawn_window(_window("b", app_id="code"))
    backend._spawn_window(_window("c", app_id="konsole"))
    backend._set_active_window("c")
    backend.commands.clear()
    await reducer.activate_layout("coding")
    assert _placed(backend) == ["a"]


# ── A settings save reaches the reducer (PERC-0075) ───────────────────────
_FIREFOX_LEFT_HALF = {
    "rules": [
        {
            "match": {"app_id": "firefox"},
            "apply": {"geometry": "left-half", "monitor": "DP-1"},
        }
    ]
}


async def test_set_config_applies_a_new_rule_to_the_next_window(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make({}, tmp_path)
    await reducer.start()

    reducer.set_config(validate(_FIREFOX_LEFT_HALF))
    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    geom_calls = [args for n, args in backend.commands.entries if n == "set_geometry"]
    assert geom_calls == [("w1", Geometry(0, 0, 1280, 1400), "DP-1", None)]


async def test_set_config_applies_a_new_exclusion_to_the_next_window(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make(_FIREFOX_LEFT_HALF, tmp_path)
    await reducer.start()

    reducer.set_config(
        validate({**_FIREFOX_LEFT_HALF, "exclusions": {"patterns": [{"app_id": "firefox"}]}})
    )
    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    assert _placed(backend) == []


async def test_set_config_does_not_move_windows_already_placed(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make({}, tmp_path)
    backend._spawn_window(_window())
    await reducer.start()

    reducer.set_config(validate(_FIREFOX_LEFT_HALF))

    assert _placed(backend) == []


async def test_set_config_keeps_the_active_layout_by_name(tmp_path: Path) -> None:
    """The layout object is re-read from the new config, so an edited
    entry takes effect under the same active layout."""
    _, reducer, _ = await _make(_TWO_CODE_WINDOWS_LAYOUT, tmp_path)
    await reducer.start()
    await reducer.activate_layout("coding")

    reducer.set_config(validate(_TWO_CODE_WINDOWS_LAYOUT))

    assert reducer.active_layout is not None
    assert reducer.active_layout.name == "coding"
    assert reducer.active_layout is reducer.config.layouts["coding"]


async def test_set_config_drops_an_active_layout_that_was_deleted(
    tmp_path: Path,
) -> None:
    _, reducer, _ = await _make(_TWO_CODE_WINDOWS_LAYOUT, tmp_path)
    await reducer.start()
    await reducer.activate_layout("coding")

    reducer.set_config(validate({}))

    assert reducer.active_layout is None
    assert reducer._effective_layout is None


# ── PERC-0084: a desktop is passed only when the rule sets one ────────────
async def test_a_rule_without_a_desktop_leaves_the_window_on_its_own(
    tmp_path: Path,
) -> None:
    """docs/07 §Apply order step 2. Passing the window's own desktop on
    every call made a backend without can_set_desktop refuse every
    placement, a plain snap included."""
    backend, reducer, _ = await _make(_FIREFOX_LEFT_HALF, tmp_path)
    await reducer.start()
    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)

    geom_calls = [args for n, args in backend.commands.entries if n == "set_geometry"]
    assert [call[3] for call in geom_calls] == [None]


# ── PERC-0085: a title change does not pull a placed window back ──────────
_FIREFOX_AND_PRIVATE = {
    "rules": [
        {
            "match": {"app_id": "firefox", "title": ".*Private Browsing.*"},
            "apply": {"geometry": "right-half", "monitor": "DP-1"},
        },
        {
            "match": {"app_id": "firefox"},
            "apply": {"geometry": "left-half", "monitor": "DP-1"},
        },
    ]
}


async def test_a_title_change_does_not_re_apply_the_same_rule(tmp_path: Path) -> None:
    """docs/07 §Feedback-loop prevention: a dragged window stays where the
    user put it. A tab switch changes the title and fired the rule again."""
    backend, reducer, _ = await _make(_FIREFOX_AND_PRIVATE, tmp_path)
    await reducer.start()
    window = _window(title="Start Page — Mozilla Firefox")
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    reducer.handle_geometry_changed("w1", Geometry(700, 300, 800, 600), "DP-1", 0)
    backend.commands.clear()

    await reducer.handle_window_changed(replace(window, title="News — Mozilla Firefox"))

    assert _placed(backend) == []


async def test_a_title_change_that_matches_a_different_rule_applies_it(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make(_FIREFOX_AND_PRIVATE, tmp_path)
    await reducer.start()
    window = _window(title="Start Page — Mozilla Firefox")
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    backend.commands.clear()

    await reducer.handle_window_changed(
        replace(window, title="Private Browsing — Mozilla Firefox")
    )

    geom_calls = [args for n, args in backend.commands.entries if n == "set_geometry"]
    assert geom_calls == [("w1", Geometry(1280, 0, 1280, 1400), "DP-1", None)]


# ── PERC-0128: the source an apply pass used is remembered ─────────────────
_FIREFOX_LAYOUT = {
    "layouts": {
        "web": {
            "windows": [
                {"match": {"app_id": "firefox"}, "geometry": "left-half", "monitor": "DP-1"}
            ],
        }
    }
}


async def test_a_title_change_after_a_layout_pass_does_not_re_apply(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make(_FIREFOX_LAYOUT, tmp_path)
    window = _window()
    backend._spawn_window(window)
    await reducer.start()
    await reducer.activate_layout("web")
    reducer.handle_geometry_changed("w1", Geometry(700, 300, 800, 600), "DP-1", 0)
    backend.commands.clear()

    await reducer.handle_window_changed(replace(window, title="News — Mozilla Firefox"))

    assert _placed(backend) == []


async def test_a_layout_entry_loser_does_not_take_it_on_a_title_change(
    tmp_path: Path,
) -> None:
    """The loser of a contested entry got it on its next title change and
    landed on top of the winner."""
    backend, reducer, _ = await _make(_TWO_CODE_WINDOWS_LAYOUT, tmp_path)
    await reducer.start()
    a = _window("a", app_id="code")
    backend._spawn_window(a)
    backend._spawn_window(_window("b", app_id="code"))
    backend._set_active_window("b")
    await reducer.activate_layout("coding")
    backend.commands.clear()

    await reducer.handle_window_changed(replace(a, title="other.py — Code"))

    assert _placed(backend) == []


async def test_a_tab_switch_away_and_back_does_not_re_pull(tmp_path: Path) -> None:
    """A title-regex rule stopped matching, the remembered source was
    dropped, and switching back re-applied the rule."""
    backend, reducer, _ = await _make(_FIREFOX_AND_PRIVATE, tmp_path)
    await reducer.start()
    private = _window(title="Private Browsing — Mozilla Firefox")
    backend._spawn_window(private)
    await reducer.handle_window_opened(private)
    reducer.handle_geometry_changed("w1", Geometry(700, 300, 800, 600), "DP-1", 0)

    only_private = {"rules": _FIREFOX_AND_PRIVATE["rules"][:1]}
    reducer.set_config(validate(only_private))
    await reducer.handle_window_changed(replace(private, title="Start Page — Mozilla Firefox"))
    backend.commands.clear()
    await reducer.handle_window_changed(private)

    assert _placed(backend) == []


# ── PERC-0129: activating a layout moves only that layout's windows ────────
_RULE_AND_LAYOUT = {
    "rules": [
        {"match": {"app_id": "konsole"}, "apply": {"geometry": "right-half", "monitor": "DP-1"}}
    ],
    **_TWO_CODE_WINDOWS_LAYOUT,
}


async def test_activating_a_layout_moves_only_its_windows(tmp_path: Path) -> None:
    backend, reducer, store = await _make(_RULE_AND_LAYOUT, tmp_path)
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    await reducer.start()
    backend._spawn_window(_window("k", app_id="konsole"))
    backend._spawn_window(_window("f", app_id="firefox"))
    backend._spawn_window(_window("c", app_id="code"))
    backend.commands.clear()

    await reducer.activate_layout("coding")

    assert _placed(backend) == ["c"]


async def test_activating_none_moves_nothing(tmp_path: Path) -> None:
    backend, reducer, store = await _make(_RULE_AND_LAYOUT, tmp_path)
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    await reducer.start()
    backend._spawn_window(_window("k", app_id="konsole"))
    backend._spawn_window(_window("f", app_id="firefox"))
    await reducer.activate_layout("coding")
    backend.commands.clear()

    await reducer.activate_layout(None)

    assert _placed(backend) == []
    assert store.state.active_layout is None


# ── PERC-0130: one apply pass at a time ────────────────────────────────────
_LAPTOP_KEY = "DP-1:2560x1440@0,0"


async def test_a_pass_cancelled_by_a_monitor_change_is_finished(
    tmp_path: Path,
) -> None:
    import asyncio

    backend, reducer, _ = await _make(
        {
            "profiles": [{"name": "Laptop", "topology": _LAPTOP_KEY, "default_layout": "coding"}],
            **_TWO_CODE_WINDOWS_LAYOUT,
        },
        tmp_path,
    )
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    gate = asyncio.Event()
    real_list = backend.list_windows

    async def _held_list() -> list[WindowInfo]:
        await gate.wait()
        return await real_list()

    backend.list_windows = _held_list  # type: ignore[method-assign]
    await reducer.handle_output_removed("HDMI-1")
    first = reducer._topology_task
    assert first is not None
    await asyncio.sleep(0.01)  # into the pass, waiting on list_windows
    # Another event for the same topology cancels the pass mid-way.
    await reducer.handle_output_removed("HDMI-1")
    gate.set()
    await asyncio.sleep(0.05)
    assert first.cancelled()

    assert _placed(backend) == ["c"]


async def test_two_passes_do_not_overlap(tmp_path: Path) -> None:
    import asyncio

    backend, reducer, _ = await _make(_TWO_CODE_WINDOWS_LAYOUT, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    gate = asyncio.Event()
    calls = 0
    real_list = backend.list_windows

    async def _held_list() -> list[WindowInfo]:
        nonlocal calls
        calls += 1
        if calls == 1:
            await gate.wait()
        return await real_list()

    backend.list_windows = _held_list  # type: ignore[method-assign]
    first = asyncio.create_task(reducer.reapply())
    await asyncio.sleep(0.01)
    second = asyncio.create_task(reducer.reapply())
    await asyncio.sleep(0.01)

    assert calls == 1
    gate.set()
    await asyncio.gather(first, second)
    assert calls == 2


async def test_a_window_closed_during_a_pass_is_forgotten(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(_FIREFOX_LEFT_HALF, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("a"))
    backend._spawn_window(_window("b", app_id="code"))
    real_set = backend.set_geometry

    async def _closing_set(wid: str, *args: Any, **kwargs: Any) -> None:
        await real_set(wid, *args, **kwargs)
        if wid == "a":
            backend._fire_close("b")
            reducer.handle_window_closed("b")

    backend.set_geometry = _closing_set  # type: ignore[method-assign]
    await reducer.reapply()

    assert "b" not in reducer._windows


# ── PERC-0131: Perch's echo expectation expires ────────────────────────────
async def test_a_set_that_sends_no_echo_does_not_swallow_a_later_move(
    tmp_path: Path,
) -> None:
    """Placing a window where it already is sends no geometry_changed, so
    the armed expectation dropped the user's later move back to that spot."""
    backend, reducer, store = await _make(
        {"rules": [{"match": {"app_id": "firefox"}, "apply": {"geometry": "maximize"}}]},
        tmp_path,
    )
    await reducer.start()
    window = _window()
    backend._spawn_window(window)
    await reducer.handle_window_opened(window)
    placed = Geometry(0, 0, 2560, 1400)
    assert store.state.windows["app:firefox"].geometry == placed
    # No echo arrives (the window was already there); the user moves it
    # away, then back to the placed rectangle.
    reducer.handle_geometry_changed("w1", Geometry(300, 300, 800, 600), "DP-1", 0)
    reducer.handle_geometry_changed("w1", placed, "DP-1", 0)

    assert store.state.windows["app:firefox"].geometry == placed


# ── PERC-0132: shutdown waits for the pending state write ─────────────────
async def test_stop_settles_the_pending_state_write(tmp_path: Path) -> None:
    _, reducer, store = await _make({}, tmp_path)
    await reducer.start()
    store.record_window("app:a", Geometry(0, 0, 100, 100), "DP-1", 0)
    store.debounce_seconds = 60.0
    store.mark_dirty()
    task = store._flush_task

    await reducer.stop()

    assert task is not None and task.done()
    assert (tmp_path / "state.json").exists()


# ── PERC-0134: the active profile and layout are saved promptly ────────────
async def test_set_config_saves_a_dropped_layout_promptly(tmp_path: Path) -> None:
    import json

    # Wait for the writes themselves: a fixed sleep fails on a slow disk.
    async def _saved() -> None:
        while store._flush_task is not None:
            await store._flush_task

    _, reducer, store = await _make(_TWO_CODE_WINDOWS_LAYOUT, tmp_path)
    store.debounce_seconds = 0.0
    await reducer.start()
    await reducer.activate_layout("coding")
    await _saved()
    assert json.loads((tmp_path / "state.json").read_text())["active_layout"] == "coding"

    reducer.set_config(validate({}))
    assert store._flush_task is not None
    await _saved()

    assert json.loads((tmp_path / "state.json").read_text())["active_layout"] is None


# ── PERC-0155: an apply pass is linear in open windows ─────────────────────
async def test_an_apply_pass_computes_each_identity_a_bounded_number_of_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from perch.core.identity import compute_identity

    backend, reducer, store = await _make({}, tmp_path)
    await reducer.start()
    count = 200
    for i in range(count):
        backend._spawn_window(_window(f"w{i}", app_id=f"app{i}"))
        store.record_window(f"app:app{i}", Geometry(i, i, 400, 300), "DP-1", 0)
    calls = 0

    def _counting(info: WindowInfo) -> str:
        nonlocal calls
        calls += 1
        return compute_identity(info)

    monkeypatch.setattr("perch.core.reducer.compute_identity", _counting)
    await reducer.reapply()

    assert len(_placed(backend)) == count
    assert calls <= 6 * count


# ── Rules trace and dry run (PERC-0043) ────────────────────────────────────
async def test_every_evaluation_is_traced_and_listeners_hear_it(
    tmp_path: Path,
) -> None:
    from perch.core.engine import ApplyActionDecision, Ignore

    _, reducer, _ = await _make(
        {
            "rules": [
                {
                    "name": "FF",
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "maximize"},
                }
            ]
        },
        tmp_path,
    )
    heard: list[object] = []
    reducer.trace_listeners.append(heard.append)

    await reducer.handle_window_opened(_window("w1"))
    await reducer.handle_window_opened(_window("w2", app_id="konsole"))

    assert len(reducer.trace) == 2
    assert list(reducer.trace) == heard
    first, second = reducer.trace
    assert first.identity == "app:firefox"
    assert first.title == "Mozilla Firefox"
    assert isinstance(first.decision, ApplyActionDecision)
    assert first.decision.source == "rule:FF"
    assert not first.dry_run
    assert first.when.tzinfo is not None
    assert isinstance(second.decision, Ignore)


async def test_the_trace_keeps_the_last_fifty(tmp_path: Path) -> None:
    _, reducer, _ = await _make({}, tmp_path)
    for i in range(60):
        await reducer.handle_window_opened(_window(f"w{i}", app_id=f"app{i}"))
    assert len(reducer.trace) == 50
    assert reducer.trace[0].identity == "app:app10"


async def test_dry_run_traces_a_rule_but_does_not_apply_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    backend, reducer, _ = await _make(
        {
            "rules": [
                {
                    "name": "FF",
                    "match": {"app_id": "firefox"},
                    "apply": {"geometry": "maximize", "maximized": False},
                }
            ]
        },
        tmp_path,
    )
    await reducer.start()
    reducer.dry_run = True
    window = _window()
    backend._spawn_window(window)
    backend.commands.clear()

    with caplog.at_level("INFO", logger="perch.core.reducer"):
        await reducer.handle_window_opened(window)

    assert backend.commands.entries == []
    assert reducer.trace[-1].dry_run
    assert "would apply" in caplog.text

    # Nothing was placed, so after dry run the same rule still applies on
    # the window's next change.
    reducer.dry_run = False
    await reducer.handle_window_changed(replace(window, title="New tab"))
    assert "set_geometry" in backend.commands.names()


async def test_dry_run_leaves_layouts_and_last_seen_working(
    tmp_path: Path,
) -> None:
    backend, reducer, store = await _make(
        {
            "layouts": {
                "coding": {
                    "windows": [
                        {"match": {"app_id": "code"}, "geometry": "left-half"}
                    ],
                }
            }
        },
        tmp_path,
    )
    await reducer.start()
    await reducer.activate_layout("coding")
    store.record_window("app:firefox", Geometry(500, 300, 1200, 800), "DP-1", 0)
    reducer.dry_run = True
    backend.commands.clear()

    code = _window("w1", app_id="code")
    firefox = _window("w2")
    backend._spawn_window(code)
    backend._spawn_window(firefox)
    await reducer.handle_window_opened(code)
    await reducer.handle_window_opened(firefox)

    moved = [
        args[0] for name, args in backend.commands.entries if name == "set_geometry"
    ]
    assert moved == ["w1", "w2"]
    assert not any(entry.dry_run for entry in reducer.trace)


# ── Managed windows for the tray (PERC-0043) ──────────────────────────────
async def test_managed_windows_skip_excluded_ones_and_report_changes(
    tmp_path: Path,
) -> None:
    _, reducer, _ = await _make(
        {"exclusions": {"patterns": [{"app_id": "plasmashell"}]}}, tmp_path
    )
    calls: list[int] = []
    reducer.on_windows_changed = lambda r: calls.append(len(r.managed_windows()))

    await reducer.handle_window_opened(_window("w1"))
    await reducer.handle_window_opened(_window("w2", app_id="plasmashell"))
    await reducer.handle_window_opened(
        _window("w3", app_id="panel", type_=WindowType.DOCK)
    )
    assert [w.id for w in reducer.managed_windows()] == ["w1"]

    # A title change is news; a re-evaluation with nothing new is not.
    before = len(calls)
    await reducer.handle_window_changed(_window("w1"))
    assert len(calls) == before
    await reducer.handle_window_changed(_window("w1", title="Other"))
    assert len(calls) == before + 1

    reducer.handle_window_closed("w1")
    assert reducer.managed_windows() == ()
    assert calls[-1] == 0


async def test_a_repeat_left_alone_is_not_flagged_as_dry_run(tmp_path: Path) -> None:
    """Review C6: nothing would have been applied, so dry run held nothing."""
    _, reducer, _ = await _make(
        {
            "rules": [
                {"name": "FF", "match": {"app_id": "firefox"}, "apply": {"maximized": True}}
            ]
        },
        tmp_path,
    )
    window = _window()
    await reducer.handle_window_opened(window)
    reducer.dry_run = True
    await reducer.handle_window_changed(replace(window, title="Other tab"))
    assert not reducer.trace[-1].dry_run


async def test_pause_wins_over_dry_run_in_the_trace(tmp_path: Path) -> None:
    _, reducer, _ = await _make(
        {
            "rules": [
                {"name": "FF", "match": {"app_id": "firefox"}, "apply": {"maximized": True}}
            ]
        },
        tmp_path,
    )
    reducer.dry_run = True
    reducer.paused = True
    await reducer.handle_window_opened(_window())
    entry = reducer.trace[-1]
    assert entry.paused
    assert not entry.dry_run


# ── PERC-0110: Revert layout ───────────────────────────────────────────────
_CODE_LAYOUTS = {
    "layouts": {
        "coding": {
            "windows": [
                {"match": {"app_id": "code"}, "geometry": "left-half", "monitor": "DP-1"}
            ]
        },
        "review": {
            "windows": [
                {"match": {"app_id": "code"}, "geometry": "right-half", "monitor": "DP-1"}
            ]
        },
        "unmax": {
            "windows": [
                {
                    "match": {"app_id": "code"},
                    "geometry": "left-half",
                    "monitor": "DP-1",
                    "maximized": False,
                }
            ]
        },
    }
}


def _geometry_calls(backend: MockBackend) -> list[tuple[Any, ...]]:
    return [args for name, args in backend.commands.entries if name == "set_geometry"]


async def test_revert_puts_moved_windows_back_and_switches_the_layout_off(
    tmp_path: Path,
) -> None:
    backend, reducer, store = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    backend._spawn_window(_window("f", app_id="firefox"))
    offered_before = reducer.can_revert
    await reducer.activate_layout("coding")
    offered_after = reducer.can_revert
    assert (offered_before, offered_after) == (False, True)
    backend.commands.clear()

    await reducer.revert_layout()

    # Only the window the layout moved goes back; firefox was never touched.
    assert _geometry_calls(backend) == [("c", Geometry(100, 100, 800, 600), "DP-1", None)]
    assert reducer.active_layout is None
    assert store.state.active_layout is None
    assert not reducer.can_revert


async def test_revert_tells_the_tray(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    seen: list[bool] = []
    reducer.on_active_changed = lambda r: seen.append(r.can_revert)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    seen.clear()
    await reducer.activate_layout("coding")
    assert seen[-1] is True
    await reducer.revert_layout()
    assert seen[-1] is False


async def test_revert_is_still_offered_after_choosing_none(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    await reducer.activate_layout("coding")
    await reducer.activate_layout(None)
    assert reducer.can_revert
    backend.commands.clear()
    await reducer.revert_layout()
    assert _geometry_calls(backend) == [("c", Geometry(100, 100, 800, 600), "DP-1", None)]


async def test_a_new_layout_replaces_what_revert_restores(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    await reducer.activate_layout("coding")
    await reducer.activate_layout("review")
    backend.commands.clear()
    await reducer.revert_layout()
    # Back to where "coding" put it, not to before "coding".
    assert _geometry_calls(backend) == [("c", Geometry(0, 0, 1280, 1400), "DP-1", None)]


async def test_revert_restores_a_maximized_window(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(replace(_window("c", app_id="code"), state=WindowState.MAXIMIZED))
    await reducer.activate_layout("unmax")
    assert (await backend.get_window("c")).state is WindowState.NORMAL
    await reducer.revert_layout()
    assert (await backend.get_window("c")).state is WindowState.MAXIMIZED


async def test_revert_skips_a_window_closed_since(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    await reducer.activate_layout("coding")
    backend._fire_close("c")
    backend.commands.clear()
    await reducer.revert_layout()
    assert _geometry_calls(backend) == []
    assert reducer.active_layout is None


async def test_a_layout_chosen_while_paused_leaves_nothing_to_revert(
    tmp_path: Path,
) -> None:
    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    reducer.toggle_pause()
    await reducer.activate_layout("coding")
    assert not reducer.can_revert


# ── PERC-0109: Save current as new layout ──────────────────────────────────
async def test_capture_layout_covers_managed_main_windows_only(tmp_path: Path) -> None:
    backend, reducer, _ = await _make(
        {"exclusions": {"patterns": [{"app_id": "signal"}]}}, tmp_path
    )
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    backend._spawn_window(_window("s", app_id="signal"))
    backend._spawn_window(_window("d", app_id="kate", type_=WindowType.DIALOG))
    entries = await reducer.capture_layout()
    assert [e.match.app_id for e in entries] == ["code"]


async def test_a_window_the_layout_could_not_place_is_not_noted(
    tmp_path: Path,
) -> None:
    """Review: noted before the move, so a window skipped for an absent
    monitor would be put back over wherever the user moved it since."""
    backend, reducer, _ = await _make(
        {"layouts": {"away": {"windows": [
            {"match": {"app_id": "code"}, "geometry": "left-half", "monitor": "HDMI-9"}
        ]}}},
        tmp_path,
    )
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    await reducer.activate_layout("away")
    assert not reducer.can_revert


async def test_revert_waits_for_a_running_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: revert read the note before the activation pass had stored it."""
    import asyncio

    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    real_set = backend.set_geometry

    async def slow_set(*args: Any, **kwargs: Any) -> None:
        await asyncio.sleep(0.01)  # the activation is mid-move
        await real_set(*args, **kwargs)

    monkeypatch.setattr(backend, "set_geometry", slow_set)
    activation = asyncio.create_task(reducer.activate_layout("coding"))
    await asyncio.sleep(0)
    await reducer.revert_layout()
    await activation
    assert reducer.active_layout is None
    assert not reducer.can_revert
    assert (await backend.get_window("c")).geometry == Geometry(100, 100, 800, 600)


async def test_revert_keeps_its_note_when_the_window_list_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from perch.backend.base import BackendError

    backend, reducer, _ = await _make(_CODE_LAYOUTS, tmp_path)
    await reducer.start()
    backend._spawn_window(_window("c", app_id="code"))
    await reducer.activate_layout("coding")

    async def broken() -> list[WindowInfo]:
        raise BackendError("transport gone")

    monkeypatch.setattr(backend, "list_windows", broken)
    await reducer.revert_layout()
    assert reducer.can_revert
    assert reducer.active_layout is not None
