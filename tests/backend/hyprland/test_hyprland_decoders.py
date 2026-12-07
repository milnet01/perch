"""Unit tests for the pure decoders in :mod:`perch.backend.hyprland.backend`."""

from __future__ import annotations

import pytest

from perch.backend.hyprland.backend import (
    HyprlandBackend,
    _decode_client,
    _decode_monitor,
    _parse_version,
)
from perch.backend.types import WindowState


def test_parse_version_handles_clean_tag() -> None:
    assert _parse_version("v0.40.0") == (0, 40, 0)
    assert _parse_version("0.41.2") == (0, 41, 2)


def test_parse_version_handles_dirty_tag() -> None:
    assert _parse_version("v0.41.2-4-g1234abc") == (0, 41, 2)


def test_parse_version_returns_none_for_garbage() -> None:
    assert _parse_version("unknown") is None
    assert _parse_version("") is None


def test_decode_client_normal_toplevel() -> None:
    entry = {
        "address": "0x55a001",
        "at": [120, 80],
        "size": [1024, 768],
        "class": "firefox",
        "initialClass": "Firefox",
        "title": "Mozilla Firefox",
        "pid": 12345,
        "monitor": "DP-1",
        "workspace": {"id": 3, "name": "3"},
        "fullscreen": False,
    }
    info = _decode_client(entry, {})
    assert info.id == "0x55a001"
    assert info.app_id == "firefox"
    assert info.wm_class == "firefox"
    assert info.title == "Mozilla Firefox"
    assert info.pid == 12345
    assert info.geometry.x == 120
    assert info.geometry.w == 1024
    assert info.state is WindowState.NORMAL
    assert info.desktop == 2
    assert info.monitor == "DP-1"


def test_decode_client_special_workspace_maps_to_minimised() -> None:
    entry = {
        "address": "0x55a002",
        "at": [0, 0],
        "size": [100, 100],
        "class": "app",
        "workspace": {"id": -99, "name": "special"},
    }
    info = _decode_client(entry, {})
    assert info.state is WindowState.MINIMIZED


def test_decode_client_special_workspace_without_an_id_is_minimised() -> None:
    """Hyprland 0.57 reports a special workspace with no id at all."""
    entry = {
        "address": "0x55a002", "at": [0, 0], "size": [100, 100], "class": "app",
        "workspace": {"address": "special:special", "type": "special", "name": "special:special"},
    }
    assert _decode_client(entry, {}).state is WindowState.MINIMIZED


def test_decode_client_maps_the_monitor_id_to_its_name() -> None:
    """Hyprland reports a client's monitor as a number (PERC-0215)."""
    entry = {"address": "0x1", "at": [0, 0], "size": [1, 1], "monitor": 1}
    assert _decode_client(entry, {0: "DP-1", 1: "HDMI-A-1"}).monitor == "HDMI-A-1"
    assert _decode_client(entry, {}).monitor == ""


def test_decode_client_fullscreen_levels() -> None:
    """1 is Hyprland's maximise, 2 fullscreen (PERC-0045)."""
    base = {"address": "0x1", "at": [0, 0], "size": [1, 1], "workspace": {"id": 1}}
    assert _decode_client({**base, "fullscreen": 1}, {}).state is WindowState.MAXIMIZED
    assert _decode_client({**base, "fullscreen": 2}, {}).state is WindowState.FULLSCREEN
    assert _decode_client({**base, "fullscreen": 0}, {}).state is WindowState.NORMAL


def test_decode_client_fullscreen_takes_priority_over_workspace_state() -> None:
    entry = {
        "address": "0x55a003",
        "at": [0, 0],
        "size": [100, 100],
        "class": "app",
        "workspace": {"id": 1, "name": "1"},
        "fullscreen": 2,
    }
    info = _decode_client(entry, {})
    assert info.state is WindowState.FULLSCREEN


def test_decode_client_pid_zero_becomes_none() -> None:
    entry = {
        "address": "0x55a004",
        "at": [0, 0],
        "size": [0, 0],
        "class": "app",
        "pid": 0,
        "workspace": {"id": 1, "name": "1"},
    }
    info = _decode_client(entry, {})
    assert info.pid is None


def test_decode_monitor_subtracts_reserved_margins_for_work_area() -> None:
    entry = {
        "name": "DP-1",
        "x": 0,
        "y": 0,
        "width": 2560,
        "height": 1440,
        "reserved": [10, 20, 30, 40],  # left, top, right, bottom
        "scale": 1.5,
        "refreshRate": 144.0,
        "focused": True,
    }
    out = _decode_monitor(entry, primary=True)
    assert out.geometry.w == 2560
    assert out.work_area.x == 10
    assert out.work_area.y == 20
    assert out.work_area.w == 2560 - 10 - 30
    assert out.work_area.h == 1440 - 20 - 40
    assert out.scale == 1.5
    assert out.refresh_mhz == 144000
    assert out.is_primary is True
    # Focus does not decide it: the focused monitor moves with the mouse.
    assert _decode_monitor(entry).is_primary is False


def test_decode_monitor_handles_missing_reserved() -> None:
    entry = {
        "name": "HDMI-1",
        "x": 2560,
        "y": 0,
        "width": 1920,
        "height": 1080,
    }
    out = _decode_monitor(entry)
    assert out.work_area == out.geometry


def test_is_available_requires_both_signature_and_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil

    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert HyprlandBackend.is_available() is False

    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "abc123")
    # hyprctl-on-PATH is flaky across CI runners — patch ``shutil.which``
    # globally; the backend imports it via ``import shutil`` so the patch
    # reaches the module-level lookup.
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/hyprctl")
    assert HyprlandBackend.is_available() is True

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert HyprlandBackend.is_available() is False


def test_capabilities_match_docs_06() -> None:
    caps = HyprlandBackend().capabilities
    assert caps.can_register_hotkeys is False  # Hyprland owns hotkeys
    assert caps.can_preplace_windows is False
    assert caps.can_set_position is True
    assert caps.can_set_desktop is True


# ── Batch 8: desktop moves and the focused window (PERC-0206, PERC-0208) ──


def _client(**changes: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "address": "0x55a001",
        "at": [120, 80],
        "size": [1024, 768],
        "class": "firefox",
        "title": "Mozilla Firefox",
        "pid": 12345,
        "monitor": "DP-1",
        "workspace": {"id": 1, "name": "1"},
    }
    entry.update(changes)
    return entry


def test_a_workspace_move_is_reported_as_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """docs/03: window_changed carries no geometry, so a workspace move sent
    only as window_changed was never recorded."""
    import asyncio

    b = HyprlandBackend()
    b._connected = True
    b._announced = {"0x55a001": _decode_client(_client(), {})}
    moved = _decode_client(_client(workspace={"id": 3, "name": "3"}), {})

    async def _list() -> list[object]:
        b._windows = {moved.id: moved}
        return [moved]

    monkeypatch.setattr(b, "list_windows", _list)
    desktops: list[int] = []
    b.geometry_changed.connect(lambda _w, _g, _m, desk: desktops.append(desk))

    asyncio.run(b._on_window_event())

    assert desktops == [2]


def test_get_active_window_decodes_hyprctl_activewindow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from perch.backend.base import BackendUnsupported

    b = HyprlandBackend()
    b._connected = True

    async def _json(query: str) -> object:
        return _client() if query == "activewindow" else {}

    monkeypatch.setattr(b, "_run_hyprctl_json", _json)
    try:
        got = asyncio.run(b.get_active_window())
    except BackendUnsupported:
        got = None

    assert got is not None and got.id == "0x55a001"


def test_get_active_window_is_none_when_nothing_is_focused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    b = HyprlandBackend()
    b._connected = True

    async def _json(_query: str) -> object:
        return {}

    monkeypatch.setattr(b, "_run_hyprctl_json", _json)

    assert asyncio.run(b.get_active_window()) is None
