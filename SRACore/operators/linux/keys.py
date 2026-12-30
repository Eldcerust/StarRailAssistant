# SPDX-License-Identifier: GPL-3.0-only
# Adapted from krusli/ok-nte (Kenneth, Eldcerust), d279584, 2026-12-30.
"""Translate the key names used by tasks into keysyms and evdev codes."""

from __future__ import annotations

QWERTY_SCAN_CODES = {
    key: scan
    for start, row in (
        (0x02, "1234567890"),
        (0x10, "qwertyuiop"),
        (0x1E, "asdfghjkl"),
        (0x2C, "zxcvbnm"),
    )
    for scan, key in enumerate(row, start)
}

# name -> (X keysym name, evdev key code)
_NAMED_KEYS = {
    "esc": ("Escape", 1),
    "escape": ("Escape", 1),
    "backspace": ("BackSpace", 14),
    "tab": ("Tab", 15),
    "enter": ("Return", 28),
    "return": ("Return", 28),
    "ctrl": ("Control_L", 29),
    "control": ("Control_L", 29),
    "lctrl": ("Control_L", 29),
    "lcontrol": ("Control_L", 29),
    "ctrl_l": ("Control_L", 29),
    "shift": ("Shift_L", 42),
    "lshift": ("Shift_L", 42),
    "shift_l": ("Shift_L", 42),
    "rshift": ("Shift_R", 54),
    "shift_r": ("Shift_R", 54),
    "alt": ("Alt_L", 56),
    "lalt": ("Alt_L", 56),
    "alt_l": ("Alt_L", 56),
    "space": ("space", 57),
    "capslock": ("Caps_Lock", 58),
    "caps_lock": ("Caps_Lock", 58),
    "numlock": ("Num_Lock", 69),
    "num_lock": ("Num_Lock", 69),
    "scrolllock": ("Scroll_Lock", 70),
    "scroll_lock": ("Scroll_Lock", 70),
    "rctrl": ("Control_R", 97),
    "rcontrol": ("Control_R", 97),
    "ctrl_r": ("Control_R", 97),
    "printscreen": ("Print", 99),
    "print_screen": ("Print", 99),
    "ralt": ("Alt_R", 100),
    "alt_r": ("Alt_R", 100),
    "home": ("Home", 102),
    "up": ("Up", 103),
    "pageup": ("Prior", 104),
    "page_up": ("Prior", 104),
    "left": ("Left", 105),
    "right": ("Right", 106),
    "end": ("End", 107),
    "down": ("Down", 108),
    "pagedown": ("Next", 109),
    "page_down": ("Next", 109),
    "insert": ("Insert", 110),
    "delete": ("Delete", 111),
    "win": ("Super_L", 125),
    "windows": ("Super_L", 125),
    "command": ("Super_L", 125),
    "cmd": ("Super_L", 125),
    "cmd_l": ("Super_L", 125),
    "meta": ("Super_L", 125),
    "cmd_r": ("Super_R", 126),
    **{f"f{i}": (f"F{i}", 58 + i) for i in range(1, 11)},
    "f11": ("F11", 87),
    "f12": ("F12", 88),
}
for _index, _code in enumerate((82, 79, 80, 81, 75, 76, 77, 71, 72, 73)):
    _NAMED_KEYS[f"num{_index}"] = _NAMED_KEYS[f"numpad{_index}"] = (f"KP_{_index}", _code)

_PUNCTUATION = {
    "-": ("minus", 12),
    "=": ("equal", 13),
    "[": ("bracketleft", 26),
    "]": ("bracketright", 27),
    ";": ("semicolon", 39),
    "'": ("apostrophe", 40),
    "`": ("grave", 41),
    "\\": ("backslash", 43),
    ",": ("comma", 51),
    ".": ("period", 52),
    "/": ("slash", 53),
    " ": ("space", 57),
}

# X core keycodes are evdev codes shifted by 8.
X_KEYCODE_OFFSET = 8


def lookup(key) -> tuple[str, int]:
    """Return ``(keysym name, US QWERTY evdev code)``; either may be empty/zero."""
    text = str(key)
    folded = text.lower()
    if folded in _NAMED_KEYS:
        return _NAMED_KEYS[folded]
    if text in _PUNCTUATION:
        return _PUNCTUATION[text]
    if len(folded) == 1:
        # Set 1 scan codes of the main block equal the evdev codes.
        return folded, QWERTY_SCAN_CODES.get(folded, 0)
    return "", 0
