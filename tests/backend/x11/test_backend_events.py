"""X11Backend event handling, tested against a stand-in display.

Each test drives one handler the way the X server would and checks the
signals that come out. The live end-to-end versions are in
test_live_openbox.py.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from Xlib import X
from Xlib import error as xerror

from perch.backend.types import (
    Geometry,
    OutputInfo,
    WindowInfo,
    WindowState,
    WindowType,
)
from perch.backend.x11 import X11Backend
from perch.backend.x11 import backend as x11_backend
from perch.backend.x11 import outputs as x11_outputs
from perch.backend.x11.ewmh import AtomTable
from perch.backend.x11.geometry import monitor_for_geometry

ROOT_ID = 1
WID = 0x400001


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """X11Backend is a QObject; construction requires a QApplication."""


class _Atoms:
    """Duck-typed AtomTable: every name gets a stable small number."""

    def __init__(self) -> None:
        self._atoms: dict[str, int] = {}

    def __getitem__(self, name: str) -> int:
        return self._atoms.setdefault(name, 1000 + len(self._atoms))

    def names_for(self, atoms: Any) -> list[str]:
        by_value = {v: k for k, v in self._atoms.items()}
        return [by_value[a] for a in atoms if a in by_value]


def _info(**changes: Any) -> WindowInfo:
    base = WindowInfo(
        id=str(WID),
        app_id="xterm",
        wm_class="XTerm",
        title="xterm",
        pid=100,
        type=WindowType.NORMAL,
        state=WindowState.NORMAL,
        geometry=Geometry(100, 100, 800, 600),
        monitor="A",
        desktop=0,
    )
    return replace(base, **changes)


def _output(name: str, geom: Geometry) -> OutputInfo:
    return OutputInfo(
        name=name,
        geometry=geom,
        work_area=geom,
        scale=1.0,
        refresh_mhz=60000,
        is_primary=False,
        is_connected=True,
    )


def _backend(display: Any | None = None) -> tuple[X11Backend, Any, _Atoms]:
    """A started-looking backend holding one window, WID, in its caches."""
    b = X11Backend()
    d = display if display is not None else MagicMock()
    d.screen.return_value.root.id = ROOT_ID
    d.pending_events.return_value = 0
    atoms = _Atoms()
    b._d = d
    b._atoms = cast(AtomTable, atoms)
    b._connected = True
    win = MagicMock()
    win.id = WID
    b._windows[str(WID)] = win
    b._info_cache[str(WID)] = _info()
    b._outputs_cache["A"] = _output("A", Geometry(0, 0, 1920, 1080))
    return b, d, atoms


def _record(b: X11Backend) -> list[tuple[str, Any]]:
    seen: list[tuple[str, Any]] = []
    b.window_changed.connect(lambda info: seen.append(("changed", info)))
    b.geometry_changed.connect(
        lambda wid, g, m, desk: seen.append(("geometry", (wid, g, m, desk)))
    )
    b.window_closed.connect(lambda wid: seen.append(("closed", wid)))
    b.output_added.connect(lambda o: seen.append(("output_added", o.name)))
    return seen


def _property_event(window_id: int, atom: int) -> Any:
    return SimpleNamespace(
        type=X.PropertyNotify, window=SimpleNamespace(id=window_id), atom=atom
    )


# ── PERC-0206: desktop moves and post-maximise geometry ─────────────────────


def test_desktop_only_move_is_reported_as_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """docs/03: window_changed carries no geometry, so a desktop move sent
    only as window_changed was never recorded."""
    b, _d, atoms = _backend()
    seen = _record(b)
    monkeypatch.setattr(
        x11_backend, "read_window_info", lambda *_a: _info(desktop=2)
    )

    b._dispatch(_property_event(WID, atoms["_NET_WM_DESKTOP"]))

    assert ("geometry", (str(WID), Geometry(100, 100, 800, 600), "A", 2)) in seen


def test_maximise_state_change_also_reports_the_new_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A state notify that lands before the ConfigureNotify used to write the
    new geometry into the cache, so the ConfigureNotify then saw no change."""
    b, _d, atoms = _backend()
    seen = _record(b)
    maxed = _info(state=WindowState.MAXIMIZED, geometry=Geometry(0, 0, 1920, 1080))
    monkeypatch.setattr(x11_backend, "read_window_info", lambda *_a: maxed)

    b._dispatch(_property_event(WID, atoms["_NET_WM_STATE"]))

    kinds = [k for k, _ in seen]
    assert kinds == ["changed", "geometry"], "state first, then the geometry"
    assert seen[1][1][1] == Geometry(0, 0, 1920, 1080)


# ── PERC-0207: events python-xlib queued while waiting for a reply ──────────


def test_events_read_during_a_reply_wait_are_dispatched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """python-xlib appends events it reads during a round-trip to its own
    queue; the socket is then drained, so QSocketNotifier never fires."""
    b, d, _atoms = _backend()
    queued = [SimpleNamespace(type=X.MapNotify)]
    d.pending_events.side_effect = lambda: len(queued)
    d.next_event.side_effect = lambda: queued.pop(0)
    dispatched: list[Any] = []
    monkeypatch.setattr(b, "_dispatch", dispatched.append)

    asyncio.run(b.current_desktop())
    for _ in range(5):
        QCoreApplication.processEvents()

    assert len(dispatched) == 1


# ── PERC-0209: a server without RandR ───────────────────────────────────────


def test_without_randr_the_screen_is_one_output(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With no outputs every window carried monitor '' and set_geometry
    refused it, so restore stopped working."""

    class _Root:
        def __getattr__(self, name: str) -> Any:
            raise AttributeError(name)

    screen = SimpleNamespace(root=_Root(), width_in_pixels=1600, height_in_pixels=900)
    display = SimpleNamespace(screen=lambda: screen)

    with caplog.at_level(logging.WARNING, logger="perch.backend.x11.outputs"):
        got = x11_outputs.list_outputs(cast(Any, display))

    assert [(o.name, o.geometry, o.is_connected) for o in got] == [
        ("screen", Geometry(0, 0, 1600, 900), True)
    ]
    assert any("randr" in r.message.lower() for r in caplog.records)


# ── PERC-0211: state and connection edge cases ──────────────────────────────


def test_normal_deiconifies_a_window_both_maximised_and_minimised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    b, d, atoms = _backend()
    win = b._windows[str(WID)]
    win.get_full_property.return_value = SimpleNamespace(
        format=32,
        value=[
            atoms["_NET_WM_STATE_MAXIMIZED_HORZ"],
            atoms["_NET_WM_STATE_MAXIMIZED_VERT"],
            atoms["_NET_WM_STATE_HIDDEN"],
        ],
    )
    monkeypatch.setattr(
        x11_backend, "build_active_window_message", lambda *a, **k: "active-msg"
    )
    sent: list[Any] = []
    d.screen.return_value.root.send_event.side_effect = (
        lambda msg, **_kw: sent.append(msg)
    )

    asyncio.run(b.set_state(str(WID), WindowState.NORMAL))

    assert "active-msg" in sent


def test_connection_lost_mid_drain_tears_down() -> None:
    b, d, _atoms = _backend()
    d.pending_events.side_effect = xerror.ConnectionClosedError("server")
    reasons: list[str] = []
    b.backend_disconnected.connect(reasons.append)

    b._on_socket_readable(0)

    assert reasons, "backend_disconnected must still be emitted"
    d.close.assert_called_once()
    assert b._d is None


def test_a_missing_client_list_does_not_close_every_window() -> None:
    """A WM restarting deletes _NET_CLIENT_LIST for a moment; that is not
    every window closing."""
    b, d, _atoms = _backend()
    d.screen.return_value.root.get_full_property.return_value = None
    seen = _record(b)

    b._reconcile_client_list()

    assert ("closed", str(WID)) not in seen


def test_geometry_during_the_randr_debounce_uses_fresh_outputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """docs/03: output events come before window events naming the output."""
    b, d, _atoms = _backend()
    d.screen.return_value.root.get_full_property.return_value = None
    fresh = [
        _output("A", Geometry(0, 0, 1920, 1080)),
        _output("B", Geometry(1920, 0, 1920, 1080)),
    ]
    monkeypatch.setattr(x11_outputs, "list_outputs", lambda _d: list(fresh))
    monkeypatch.setattr(
        x11_backend, "list_outputs", lambda _d: list(fresh), raising=False
    )
    moved = Geometry(2000, 100, 800, 600)

    def _read(_d: Any, _a: Any, _w: Any, outputs: list[OutputInfo]) -> WindowInfo:
        return _info(geometry=moved, monitor=monitor_for_geometry(moved, outputs) or "")

    monkeypatch.setattr(x11_backend, "read_window_info", _read)
    monkeypatch.setattr(
        x11_backend, "read_frame_geometry", lambda *_a: moved, raising=False
    )
    timer = QTimer()
    timer.setSingleShot(True)
    timer.setInterval(60_000)
    timer.timeout.connect(b._on_randr_debounce_fired)
    timer.start()
    b._randr_debounce = timer
    seen = _record(b)

    b._dispatch(
        SimpleNamespace(type=X.ConfigureNotify, window=SimpleNamespace(id=WID))
    )

    assert seen[0] == ("output_added", "B")
    assert seen[-1] == ("geometry", (str(WID), moved, "B", 0))


def test_a_workarea_change_refreshes_the_outputs() -> None:
    """A panel appearing changes _NET_WORKAREA; outputs carry it as work_area."""
    b, _d, atoms = _backend()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.setInterval(60_000)
    b._randr_debounce = timer

    b._dispatch(_property_event(ROOT_ID, atoms["_NET_WORKAREA"]))

    assert timer.isActive()


# ── PERC-0208: the focused window ───────────────────────────────────────────


def test_get_active_window_reports_the_focused_window() -> None:
    from perch.backend.base import BackendUnsupported

    b, d, _atoms = _backend()
    d.screen.return_value.root.get_full_property.return_value = SimpleNamespace(
        format=32, value=[WID]
    )
    try:
        got = asyncio.run(b.get_active_window())
    except BackendUnsupported:
        got = None

    assert got == _info()


def test_get_active_window_is_none_without_focus() -> None:
    b, d, _atoms = _backend()
    d.screen.return_value.root.get_full_property.return_value = SimpleNamespace(
        format=32, value=[0]
    )

    assert asyncio.run(b.get_active_window()) is None


# ── PERC-0225: work done per event ──────────────────────────────────────────


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []

    def _read(*_a: Any) -> WindowInfo:
        calls.append(1)
        return _info()

    monkeypatch.setattr(x11_backend, "read_window_info", _read)
    return calls


def test_an_unrelated_property_change_reads_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_NET_WM_USER_TIME changes on every key press in some apps."""
    b, _d, atoms = _backend()
    calls = _count_reads(monkeypatch)

    b._dispatch(_property_event(WID, atoms["_NET_WM_USER_TIME"]))

    assert calls == []


def test_a_configure_reads_only_the_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    b, _d, _atoms = _backend()
    calls = _count_reads(monkeypatch)
    monkeypatch.setattr(
        x11_backend,
        "read_frame_geometry",
        lambda *_a: Geometry(10, 10, 800, 600),
        raising=False,
    )
    seen = _record(b)

    b._dispatch(
        SimpleNamespace(type=X.ConfigureNotify, window=SimpleNamespace(id=WID))
    )

    assert calls == []
    assert seen == [("geometry", (str(WID), Geometry(10, 10, 800, 600), "A", 0))]


def test_unmap_of_an_unknown_window_does_not_reconcile() -> None:
    """A reparenting WM's frames are root children too; their unmaps are
    not ours."""
    b, d, _atoms = _backend()
    root = d.screen.return_value.root

    b._dispatch(
        SimpleNamespace(type=X.UnmapNotify, window=SimpleNamespace(id=0x999))
    )

    root.get_full_property.assert_not_called()


def test_list_windows_after_start_is_served_from_the_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    b, _d, _atoms = _backend()
    b._primed = True
    calls = _count_reads(monkeypatch)

    got = asyncio.run(b.list_windows())

    assert got == [_info()]
    assert calls == []
