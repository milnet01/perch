"""Snap hotkeys reach the backend and come back as snaps (PERC-0218)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from perch.backend.mock import MockBackend
from perch.core.hotkeys import SnapHotkeys, callback_id
from perch.core.snaps import parse_snaps


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """MockBackend is a QObject."""


def _snaps(**hotkeys: str | None) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for name, key in hotkeys.items():
        entry: dict[str, Any] = {"geometry": {"x": "0%", "y": "0%", "w": "50%", "h": "100%"}}
        if key is not None:
            entry["hotkey"] = key
        raw[name.replace("_", "-")] = entry
    return parse_snaps(raw)


async def test_each_saved_hotkey_is_registered() -> None:
    backend = MockBackend()
    await backend.start()
    hotkeys = SnapHotkeys(backend, on_snap=lambda _name: None)
    failures = await hotkeys.sync(_snaps(left_half="Meta+Left", plain=None))
    assert failures == {}
    assert backend.hotkeys == {callback_id("left-half"): "Meta+Left"}


async def test_a_removed_or_changed_hotkey_is_unregistered() -> None:
    backend = MockBackend()
    await backend.start()
    hotkeys = SnapHotkeys(backend, on_snap=lambda _name: None)
    await hotkeys.sync(_snaps(a="Meta+A", b="Meta+B"))
    await hotkeys.sync(_snaps(a="Meta+Z", b=None))
    assert backend.hotkeys == {callback_id("a"): "Meta+Z"}


async def test_a_press_runs_that_snap() -> None:
    backend = MockBackend()
    await backend.start()
    snapped: list[str] = []
    hotkeys = SnapHotkeys(backend, on_snap=snapped.append)
    await hotkeys.sync(_snaps(left_half="Meta+Left"))
    backend._fire_hotkey(callback_id("left-half"))
    backend._fire_hotkey("someone-else")
    assert snapped == ["left-half"]


async def test_a_backend_without_hotkeys_registers_nothing() -> None:
    backend = MockBackend()
    backend.set_capabilities(replace(backend.capabilities, can_register_hotkeys=False))
    await backend.start()
    hotkeys = SnapHotkeys(backend, on_snap=lambda _name: None)
    failures = await hotkeys.sync(_snaps(left_half="Meta+Left"))
    assert set(failures) == {callback_id("left-half")}
    assert "register_hotkey" not in backend.commands.names()



async def test_a_built_in_snaps_hotkey_is_registered_too() -> None:
    backend = MockBackend()
    await backend.start()
    snapped: list[str] = []
    hotkeys = SnapHotkeys(backend, on_snap=snapped.append)
    await hotkeys.sync({}, builtin_hotkeys={"left-half": "Meta+Left"})
    assert backend.hotkeys == {callback_id("left-half"): "Meta+Left"}
    backend._fire_hotkey(callback_id("left-half"))
    assert snapped == ["left-half"]
