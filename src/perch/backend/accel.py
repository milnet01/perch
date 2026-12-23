"""The one reader for hotkey accelerator text, shared by every backend.

Perch stores an accelerator as Qt Portable Text (``"Meta+Left"``,
``"Ctrl++"``), the form :class:`~perch.ui.widgets.HotkeyEdit` emits. Qt's own
:class:`QKeySequence` parser reads it here, so the text means the same on every
transport. Each transport renders the parsed :class:`Accel` in its own form:

* KGlobalAccel — Qt's packed ``modifiers | key`` integer (:meth:`Accel.qt_combined`).
* The GlobalShortcuts portal — XDG Shortcuts text (:meth:`Accel.xdg_trigger`).
* X11 ``XGrabKey`` — an X keysym name (:meth:`Accel.keysym_name`).
* GNOME Shell — Mutter's accelerator text (:meth:`Accel.mutter_accelerator`).

Spec: ``docs/03-backend-interface.md`` §Hotkey accelerators.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence


class HotkeyParseError(ValueError):
    """The accelerator text is not one chord Perch can bind."""


CTRL = "Ctrl"
ALT = "Alt"
SHIFT = "Shift"
META = "Meta"

#: Modifier order for :meth:`Accel.xdg_trigger` and :meth:`Accel.mutter_accelerator`;
#: Qt orders the other forms itself.
MODIFIER_ORDER: tuple[str, ...] = (CTRL, ALT, SHIFT, META)

_QT_MODIFIERS: dict[str, Qt.KeyboardModifier] = {
    CTRL: Qt.KeyboardModifier.ControlModifier,
    ALT: Qt.KeyboardModifier.AltModifier,
    SHIFT: Qt.KeyboardModifier.ShiftModifier,
    META: Qt.KeyboardModifier.MetaModifier,
}

_XDG_MODIFIERS: dict[str, str] = {CTRL: "CTRL", ALT: "ALT", SHIFT: "SHIFT", META: "LOGO"}

_MUTTER_MODIFIERS: dict[str, str] = {
    CTRL: "Control", ALT: "Alt", SHIFT: "Shift", META: "Super"
}

#: "Super" and "Win" are not Qt names, but hand-written configs use them for
#: the key Qt calls Meta. Matched only as a whole modifier token.
_META_ALIASES = re.compile(r"(?i)(?:(?<=\+)|^)(?:super|win)(?=\+)")

#: Qt keys that are modifiers themselves; a chord needs a non-modifier key.
_MODIFIER_KEYS = frozenset(
    k.value
    for k in (
        Qt.Key.Key_Control,
        Qt.Key.Key_Alt,
        Qt.Key.Key_Shift,
        Qt.Key.Key_Meta,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_Super_L,
        Qt.Key.Key_Super_R,
        Qt.Key.Key_Hyper_L,
        Qt.Key.Key_Hyper_R,
    )
)

#: Qt's non-printing keys and their X keysym names, which are also the
#: xkbcommon names the XDG Shortcuts form uses.
_SPECIAL_KEYSYMS: dict[int, str] = {
    Qt.Key.Key_Escape.value: "Escape",
    Qt.Key.Key_Tab.value: "Tab",
    Qt.Key.Key_Backtab.value: "ISO_Left_Tab",
    Qt.Key.Key_Backspace.value: "BackSpace",
    Qt.Key.Key_Return.value: "Return",
    Qt.Key.Key_Enter.value: "KP_Enter",
    Qt.Key.Key_Insert.value: "Insert",
    Qt.Key.Key_Delete.value: "Delete",
    Qt.Key.Key_Pause.value: "Pause",
    Qt.Key.Key_Print.value: "Print",
    Qt.Key.Key_SysReq.value: "Sys_Req",
    Qt.Key.Key_Clear.value: "Clear",
    Qt.Key.Key_Home.value: "Home",
    Qt.Key.Key_End.value: "End",
    Qt.Key.Key_Left.value: "Left",
    Qt.Key.Key_Up.value: "Up",
    Qt.Key.Key_Right.value: "Right",
    Qt.Key.Key_Down.value: "Down",
    Qt.Key.Key_PageUp.value: "Prior",
    Qt.Key.Key_PageDown.value: "Next",
    Qt.Key.Key_CapsLock.value: "Caps_Lock",
    Qt.Key.Key_NumLock.value: "Num_Lock",
    Qt.Key.Key_ScrollLock.value: "Scroll_Lock",
    Qt.Key.Key_Menu.value: "Menu",
    Qt.Key.Key_Help.value: "Help",
    Qt.Key.Key_Space.value: "space",
    **{Qt.Key.Key_F1.value + n: f"F{n + 1}" for n in range(35)},
}

#: ASCII punctuation and its X keysym names.
_PUNCTUATION_KEYSYMS: dict[str, str] = {
    "!": "exclam", '"': "quotedbl", "#": "numbersign", "$": "dollar",
    "%": "percent", "&": "ampersand", "'": "apostrophe", "(": "parenleft",
    ")": "parenright", "*": "asterisk", "+": "plus", ",": "comma",
    "-": "minus", ".": "period", "/": "slash", ":": "colon",
    ";": "semicolon", "<": "less", "=": "equal", ">": "greater",
    "?": "question", "@": "at", "[": "bracketleft", "\\": "backslash",
    "]": "bracketright", "^": "asciicircum", "_": "underscore", "`": "grave",
    "{": "braceleft", "|": "bar", "}": "braceright", "~": "asciitilde",
}


@dataclass(frozen=True, slots=True)
class Accel:
    """One parsed chord: a set of modifiers and a single Qt key."""

    modifiers: frozenset[str]
    key: int  # a Qt.Key value

    def qt_combined(self) -> int:
        """Qt's packed ``modifiers | key`` integer, as KGlobalAccel takes it."""
        mods = 0
        for name in self.modifiers:
            mods |= _QT_MODIFIERS[name].value
        return mods | self.key

    def portable_text(self) -> str:
        """The canonical Portable Text form, in Qt's own modifier order (``"Ctrl++"``)."""
        return QKeySequence(self.qt_combined()).toString(
            QKeySequence.SequenceFormat.PortableText
        )

    def ordered_modifiers(self) -> list[str]:
        return [m for m in MODIFIER_ORDER if m in self.modifiers]

    def keysym_name(self) -> str:
        """The X keysym name of the key: ``"Left"``, ``"t"``, ``"plus"``, ``"F11"``.

        Letters come back lower case; a held Shift is a modifier, not a
        capital. Raises :class:`HotkeyParseError` for a key with no keysym
        Perch knows (non-ASCII characters, media keys).
        """
        special = _SPECIAL_KEYSYMS.get(self.key)
        if special is not None:
            return special
        if 0x21 <= self.key <= 0x7E:
            ch = chr(self.key)
            return ch.lower() if ch.isalnum() else _PUNCTUATION_KEYSYMS[ch]
        raise HotkeyParseError(f"no keysym is known for the key in {self.portable_text()!r}")

    def xdg_trigger(self) -> str:
        """XDG Shortcuts text for the portal: ``"CTRL+ALT+t"``, ``"LOGO+Left"``."""
        parts = [_XDG_MODIFIERS[m] for m in self.ordered_modifiers()]
        parts.append(self.keysym_name())
        return "+".join(parts)

    def mutter_accelerator(self) -> str:
        """GNOME's accelerator text: ``"<Control><Alt><Super>Left"``."""
        modifiers = "".join(f"<{_MUTTER_MODIFIERS[m]}>" for m in self.ordered_modifiers())
        return modifiers + self.keysym_name()


def parse_accel(text: str) -> Accel:
    """Read one Portable Text chord. Raises :class:`HotkeyParseError`."""
    if not text or not text.strip():
        raise HotkeyParseError("empty accelerator")
    normalised = _META_ALIASES.sub(META, text.strip())
    seq = QKeySequence.fromString(normalised, QKeySequence.SequenceFormat.PortableText)
    if seq.count() != 1:
        raise HotkeyParseError(f"{text!r} is not a single key chord")
    combo = seq[0]  # type: ignore[index]  # PySide6 stub lacks __getitem__
    key = combo.key().value
    if key == Qt.Key.Key_unknown.value:
        raise HotkeyParseError(f"unknown key or modifier in {text!r}")
    if key in _MODIFIER_KEYS:
        raise HotkeyParseError(f"{text!r} has no key besides its modifiers")
    qt_mods = combo.keyboardModifiers()
    if qt_mods & Qt.KeyboardModifier.KeypadModifier:
        raise HotkeyParseError(f"keypad keys are not supported: {text!r}")
    modifiers = frozenset(name for name, flag in _QT_MODIFIERS.items() if qt_mods & flag)
    return Accel(modifiers=modifiers, key=key)


__all__ = [
    "ALT",
    "CTRL",
    "META",
    "MODIFIER_ORDER",
    "SHIFT",
    "Accel",
    "HotkeyParseError",
    "parse_accel",
]
