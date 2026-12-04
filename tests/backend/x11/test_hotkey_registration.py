"""X11Backend hotkey registration against a live Xvfb + openbox (PERC-0210).

The grab round trip needs a real server; key presses are fed to
_on_key_press directly, as Xvfb does not route synthetic key events to a
passive grab reliably.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from Xlib import XK
from Xlib import X as _X

from perch.backend.base import BackendUnsupported
from perch.backend.x11 import X11Backend
from perch.backend.x11 import backend as x11_backend_module

pytestmark = pytest.mark.x11


@pytest.fixture(autouse=True)
def _qapp(qapp: object) -> None:
    """X11Backend is a QObject; it needs a QApplication."""


@pytest.fixture
async def backend(openbox_display: str) -> AsyncIterator[X11Backend]:
    b = X11Backend(display_name=openbox_display)
    await b.start()
    try:
        yield b
    finally:
        await b.stop()


class _Press:
    def __init__(self, detail: int, state: int, time: int) -> None:
        self.detail = detail
        self.state = state
        self.time = time


def _press(b: X11Backend, keysym: str, mods: int, time: int = 1) -> list[str]:
    fired: list[str] = []
    b.hotkey_fired.connect(fired.append)
    try:
        assert b._d is not None
        keycode = b._d.keysym_to_keycode(XK.string_to_keysym(keysym))
        b._on_key_press(_Press(int(keycode), mods, time))
    finally:
        b.hotkey_fired.disconnect(fired.append)
    return fired


async def test_a_bad_replacement_keeps_the_old_binding(backend: X11Backend) -> None:
    await backend.register_hotkey("Ctrl+Alt+F11", "cb")
    with pytest.raises(BackendUnsupported):
        await backend.register_hotkey("Ctrl+Alt+NoSuchKey", "cb")
    assert _press(backend, "F11", _X.ControlMask | _X.Mod1Mask) == ["cb"]


async def test_a_keysym_with_no_keycode_is_backend_unsupported(
    backend: X11Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """grab_hotkey raises HotkeyParseError when the layout has no keycode
    for the keysym; docs/03 §Errors allows only the backend error family."""
    from perch.backend.x11.hotkeys import HotkeyParseError

    def _no_keycode(*_a: Any, **_k: Any) -> int:
        raise HotkeyParseError("keysym 'F35' has no keycode on the current layout")

    monkeypatch.setattr(x11_backend_module, "grab_hotkey", _no_keycode)
    with pytest.raises(BackendUnsupported):
        await backend.register_hotkey("Ctrl+F35", "cb")


async def test_stop_forgets_every_binding(openbox_display: str) -> None:
    b = X11Backend(display_name=openbox_display)
    await b.start()
    await b.register_hotkey("Ctrl+Alt+F11", "cb")
    await b.stop()
    await b.start()
    try:
        assert _press(b, "F11", _X.ControlMask | _X.Mod1Mask) == []
    finally:
        await b.stop()
