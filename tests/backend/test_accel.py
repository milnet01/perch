"""The shared accelerator reader (perch.backend.accel, PERC-0233).

One reader serves KGlobalAccel, the GlobalShortcuts portal and X11, so a
chord means the same on every transport.
"""

from __future__ import annotations

import pytest

from perch.backend.accel import ALT, CTRL, META, SHIFT, HotkeyParseError, parse_accel


def test_modifiers_are_read_in_any_case_and_order() -> None:
    a = parse_accel("shift+CTRL+F12")
    assert a.modifiers == frozenset({CTRL, SHIFT})
    assert a == parse_accel("Ctrl+Shift+F12")


@pytest.mark.parametrize("text", ["Super+X", "Win+X", "super+x"])
def test_super_and_win_mean_meta(text: str) -> None:
    assert parse_accel(text) == parse_accel("Meta+X")


@pytest.mark.parametrize("text", ["Ctrl++", "+", "Ctrl+Shift++"])
def test_the_plus_key_is_a_key(text: str) -> None:
    assert parse_accel(text).keysym_name() == "plus"


@pytest.mark.parametrize(
    "text", ["", "   ", "Ctrl", "Ctrl+", "Hyper+A", "Ctrl+A, B", "Num+Enter", "Meta+Super_L"]
)
def test_what_is_not_one_bindable_chord_is_refused(text: str) -> None:
    with pytest.raises(HotkeyParseError):
        parse_accel(text)


@pytest.mark.parametrize(
    ("text", "combined"),
    [
        ("Ctrl+Alt+F12", 0x04000000 | 0x08000000 | 0x0100003B),
        ("Meta+Q", 0x10000000 | 0x51),
        ("Meta+Left", 0x10000000 | 0x01000012),
        ("Ctrl+Esc", 0x04000000 | 0x01000000),
    ],
)
def test_kglobalaccel_gets_qts_packed_integer(text: str, combined: int) -> None:
    assert parse_accel(text).qt_combined() == combined


@pytest.mark.parametrize(
    ("text", "trigger"),
    [
        ("Ctrl+Shift+Q", "CTRL+SHIFT+q"),
        ("Meta+Space", "LOGO+space"),
        ("Ctrl+Left", "CTRL+Left"),
        ("Ctrl++", "CTRL+plus"),
        ("Alt+Meta+Shift+Ctrl+F1", "CTRL+ALT+SHIFT+LOGO+F1"),
    ],
)
def test_the_portal_gets_xdg_shortcuts_text(text: str, trigger: str) -> None:
    assert parse_accel(text).xdg_trigger() == trigger


@pytest.mark.parametrize(
    ("text", "accelerator"),
    [
        ("Meta+Ctrl+Alt+Left", "<Control><Alt><Super>Left"),
        ("Shift+F11", "<Shift>F11"),
        ("Ctrl++", "<Control>plus"),
        ("Meta+C", "<Super>c"),
    ],
)
def test_gnome_gets_mutters_accelerator_text(text: str, accelerator: str) -> None:
    assert parse_accel(text).mutter_accelerator() == accelerator


def test_a_key_with_no_known_keysym_is_refused_for_keysym_transports() -> None:
    accel = parse_accel("Ctrl+é")
    assert accel.qt_combined()  # KGlobalAccel can still take it
    with pytest.raises(HotkeyParseError):
        accel.keysym_name()
    with pytest.raises(HotkeyParseError):
        accel.mutter_accelerator()


def test_portable_text_round_trips() -> None:
    for text in ("Ctrl+Alt+Q", "Meta+Left", "Ctrl++", "Shift+F11"):
        assert parse_accel(text).portable_text() == text
    assert {ALT, META} <= parse_accel("Alt+Meta+A").modifiers
