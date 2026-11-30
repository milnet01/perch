"""Backend compliance suite.

Runs against every backend in :data:`BACKEND_CLASSES` (see ``conftest.py``).
Each test either exercises a guaranteed behaviour or skips itself when the
backend declares the relevant capability off — see
``docs/03-backend-interface.md`` §Capability negotiation and
``docs/06-backend-stubs.md`` §Minimum backend acceptance test.
"""

from __future__ import annotations

import pytest

from perch.backend import (
    BackendUnavailable,
    BackendUnsupported,
    Geometry,
    OutputInfo,
    UnknownOutput,
    UnknownWindow,
    WindowBackend,
    WindowInfo,
    WindowState,
    WindowType,
)
from perch.backend.mock import MockBackend


def _sample_window(wid: str = "w1", monitor: str = "DP-1") -> WindowInfo:
    return WindowInfo(
        id=wid,
        app_id="firefox",
        wm_class="firefox",
        title="Mozilla Firefox",
        pid=1234,
        type=WindowType.NORMAL,
        state=WindowState.NORMAL,
        geometry=Geometry(100, 100, 800, 600),
        monitor=monitor,
        desktop=0,
    )


# ── 1. start() / stop() lifecycle ──────────────────────────────────────────
async def test_start_stop_lifecycle(backend_cls: type[WindowBackend]) -> None:
    b = backend_cls()
    connected: list[bool] = []
    disconnected: list[str] = []
    b.backend_connected.connect(lambda: connected.append(True))
    b.backend_disconnected.connect(lambda reason: disconnected.append(reason))

    try:
        await b.start()
    except BackendUnavailable as exc:
        pytest.skip(f"{backend_cls.__name__}: transport missing on this host: {exc}")
    assert connected == [True]

    await b.stop()
    assert len(disconnected) == 1


# ── 2. list_windows() shape validation ─────────────────────────────────────
async def test_list_windows_returns_frozen_dataclasses(
    backend: WindowBackend,
) -> None:
    if isinstance(backend, MockBackend):
        backend._spawn_window(_sample_window())

    windows = await backend.list_windows()
    assert isinstance(windows, list)
    if isinstance(backend, MockBackend):
        # The seeded window comes back, so the loop below checks something.
        assert [w.id for w in windows] == ["w1"]
    elif not windows:
        # Xvfb runs no window manager, so nothing is managed; an empty loop
        # would pass without checking a single window.
        pytest.skip(f"{type(backend).__name__}: no managed windows to check")
    for w in windows:
        assert isinstance(w, WindowInfo)
        assert isinstance(w.geometry, Geometry)
        assert isinstance(w.type, WindowType)
        assert isinstance(w.state, WindowState)


# ── 3. list_outputs() shape validation ─────────────────────────────────────
async def test_list_outputs_returns_frozen_dataclasses(
    backend: WindowBackend,
) -> None:
    outputs = await backend.list_outputs()
    assert isinstance(outputs, list)
    assert len(outputs) >= 1
    for o in outputs:
        assert isinstance(o, OutputInfo)
        assert isinstance(o.geometry, Geometry)
        assert isinstance(o.work_area, Geometry)
        assert o.is_connected is True


# ── 4. Announced capabilities match actual behaviour ───────────────────────
# These tests seed a known window via ``MockBackend._spawn_window`` and then
# exercise the command. Real backends can't be seeded synthetically — the
# windows that exist are whatever the live compositor shows — so the
# capability-matches-behaviour check skips against them and relies on the
# per-backend live-integration suites (M5 ``kwin_wayland --virtual`` harness,
# future Sway/Hyprland/Mutter harnesses) for coverage. So these run on the
# mock alone, whose capabilities are all on; they carry no capability gate
# because none could ever fire.
async def test_set_position_matches_capability(backend: WindowBackend) -> None:
    if not isinstance(backend, MockBackend):
        pytest.skip("needs MockBackend's _spawn_window driver")
    backend._spawn_window(_sample_window())

    await backend.set_geometry("w1", Geometry(200, 300, 800, 600))
    w = await backend.get_window("w1")
    assert (w.geometry.x, w.geometry.y) == (200, 300)


async def test_set_state_matches_capability(backend: WindowBackend) -> None:
    if not isinstance(backend, MockBackend):
        pytest.skip("needs MockBackend's _spawn_window driver")
    backend._spawn_window(_sample_window())

    await backend.set_state("w1", WindowState.MINIMIZED)
    w = await backend.get_window("w1")
    assert w.state is WindowState.MINIMIZED


async def test_set_monitor_matches_capability(backend: WindowBackend) -> None:
    if not isinstance(backend, MockBackend):
        pytest.skip("needs MockBackend's _spawn_window driver")
    backend._spawn_window(_sample_window())

    await backend.set_geometry(
        "w1", Geometry(0, 0, 800, 600), monitor="HDMI-1"
    )
    w = await backend.get_window("w1")
    assert w.monitor == "HDMI-1"


# ── 5. Event ordering guarantees ───────────────────────────────────────────
async def test_window_opened_precedes_geometry_changed(
    backend: WindowBackend,
) -> None:
    if not isinstance(backend, MockBackend):
        pytest.skip("event-ordering driver is mock-specific")
    order: list[str] = []
    backend.window_opened.connect(lambda _info: order.append("opened"))
    backend.geometry_changed.connect(
        lambda _wid, _g, _m, _d: order.append("geometry_changed")
    )

    backend._spawn_window(_sample_window())
    await backend.set_geometry("w1", Geometry(10, 10, 100, 100))

    assert order[0] == "opened"
    assert "geometry_changed" in order[1:]


async def test_window_closed_is_terminal(backend: WindowBackend) -> None:
    if not isinstance(backend, MockBackend):
        pytest.skip("terminal-close driver is mock-specific")
    events: list[str] = []
    backend.window_closed.connect(lambda _wid: events.append("closed"))
    backend.geometry_changed.connect(
        lambda _wid, _g, _m, _d: events.append("geometry_changed")
    )
    backend.window_changed.connect(lambda _info: events.append("changed"))

    backend._spawn_window(_sample_window())
    await backend.close_window("w1")

    assert "closed" in events
    closed_at = events.index("closed")
    assert all(e not in events[closed_at + 1 :] for e in ("geometry_changed", "changed"))

    with pytest.raises(UnknownWindow):
        await backend.get_window("w1")


# ── 6. Error taxonomy ──────────────────────────────────────────────────────
async def test_unknown_window_raises(backend: WindowBackend) -> None:
    with pytest.raises(UnknownWindow):
        await backend.get_window("does-not-exist")


async def test_unknown_output_raises(backend: WindowBackend) -> None:
    if not isinstance(backend, MockBackend):
        pytest.skip("needs MockBackend's _spawn_window driver")
    backend._spawn_window(_sample_window())
    with pytest.raises(UnknownOutput):
        await backend.set_geometry(
            "w1", Geometry(0, 0, 100, 100), monitor="NONEXISTENT-99"
        )


async def test_unsupported_capability_raises(backend: WindowBackend) -> None:
    """Dropping ``can_set_desktop`` must surface as ``BackendUnsupported``."""
    if not isinstance(backend, MockBackend):
        pytest.skip("capability-flip driver is mock-specific")
    backend._spawn_window(_sample_window())
    caps = backend.capabilities
    from dataclasses import replace

    backend.set_capabilities(replace(caps, can_set_desktop=False))
    with pytest.raises(BackendUnsupported):
        await backend.set_geometry(
            "w1", Geometry(0, 0, 100, 100), desktop=1
        )


# ── Additional coverage: MAXIMIZED fallback contract ───────────────────────
async def test_set_state_maximized_may_raise_unsupported(
    backend: WindowBackend,
) -> None:
    """Mirrors the Sway/Hyprland compromise documented in docs/06.

    A backend declaring ``can_set_state = True`` is still allowed to refuse
    ``MAXIMIZED`` specifically by raising :class:`BackendUnsupported`. The
    rules engine's apply pipeline will substitute work-area geometry.
    """
    if not isinstance(backend, MockBackend):
        pytest.skip("fail-state injection is mock-specific")
    backend._spawn_window(_sample_window())
    backend._fail_state(WindowState.MAXIMIZED)
    with pytest.raises(BackendUnsupported):
        await backend.set_state("w1", WindowState.MAXIMIZED)


# ── The host matrix never reaches the user's desktop ──────────────────────
class _Available(MockBackend):
    @classmethod
    def is_available(cls) -> bool:
        return True


def test_kwin_never_joins_the_host_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a Plasma Wayland desktop the KWin probe is true, and the
    compliance suite then loaded Perch's script into the user's own KWin
    on every local test run, the push gate included."""
    from tests.backend import conftest

    monkeypatch.setattr(conftest, "on_private_display", lambda: True)
    got = conftest.host_backends(
        {"mock": MockBackend, "kwin": _Available, "x11": _Available}
    )
    assert sorted(got) == ["mock", "x11"]


def test_x11_joins_only_on_the_private_display(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The X11 probe is true whenever $DISPLAY is set, so without
    pytest-xvfb the suite ran X11 against the developer's own display."""
    from tests.backend import conftest

    monkeypatch.setenv("DISPLAY", ":4242")
    assert not conftest.on_private_display()
    got = conftest.host_backends({"mock": MockBackend, "x11": _Available})
    assert sorted(got) == ["mock"]
