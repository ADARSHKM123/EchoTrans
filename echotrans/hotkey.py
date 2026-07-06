"""Global hotkey listening on a pynput background thread.

Default: hold Ctrl+Win = push-to-talk; double-tap Ctrl+Win = toggle
hands-free mode. Combos are rebindable via [hotkey] in config.toml.
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from pynput import keyboard
from pynput.keyboard import Key, KeyCode

log = logging.getLogger(__name__)

_ALIASES = {
    "win": "cmd", "windows": "cmd", "super": "cmd", "meta": "cmd",
    "control": "ctrl", "option": "alt", "return": "enter", "escape": "esc",
}

# Collapse left/right variants to the generic key.
_CANON = {
    Key.ctrl_l: Key.ctrl, Key.ctrl_r: Key.ctrl,
    Key.shift_l: Key.shift, Key.shift_r: Key.shift,
    Key.alt_l: Key.alt, Key.alt_r: Key.alt, Key.alt_gr: Key.alt,
    Key.cmd_l: Key.cmd, Key.cmd_r: Key.cmd,
}


def parse_combo(spec: str) -> frozenset:
    """'ctrl+win' -> frozenset({Key.ctrl, Key.cmd}). Raises ValueError on junk."""
    keys = set()
    for token in spec.lower().split("+"):
        token = _ALIASES.get(token.strip(), token.strip())
        if not token:
            continue
        if len(token) == 1:
            keys.add(KeyCode.from_char(token))
        else:
            try:
                keys.add(getattr(Key, token))
            except AttributeError:
                raise ValueError(f"unknown key {token!r} in hotkey {spec!r}") from None
    if not keys:
        raise ValueError(f"empty hotkey spec {spec!r}")
    return frozenset(keys)


def _canonical(key) -> Key | KeyCode:
    key = _CANON.get(key, key)
    if isinstance(key, KeyCode) and key.char:
        c = key.char
        # Ctrl+letter arrives as a control character (\x01..\x1a); undo that
        # so combos like "ctrl+d" match.
        if "\x01" <= c <= "\x1a":
            c = chr(ord(c) + 96)
        return KeyCode.from_char(c.lower())
    return key


class HotkeyListener:
    """Fires callbacks from the pynput listener thread — keep them tiny
    (main.py just drops a command into a queue)."""

    def __init__(
        self,
        combo: str,
        on_ptt_start: Callable[[], None],
        on_ptt_stop: Callable[[], None],
        on_toggle: Callable[[], None] | None = None,
        double_tap_window_ms: int = 400,
    ):
        self.combo = parse_combo(combo)
        self.on_ptt_start = on_ptt_start
        self.on_ptt_stop = on_ptt_stop
        self.on_toggle = on_toggle
        self.double_tap_window = double_tap_window_ms / 1000
        self._pressed: set = set()
        self._active = False
        self._was_toggle = False
        self._last_activation = 0.0
        self._listener: keyboard.Listener | None = None

    def _on_press(self, key) -> None:
        k = _canonical(key)
        if k not in self.combo:
            return
        self._pressed.add(k)
        if self._active or not self.combo.issubset(self._pressed):
            return
        self._active = True
        now = time.monotonic()
        if self.on_toggle and (now - self._last_activation) <= self.double_tap_window:
            self._was_toggle = True
            self._last_activation = 0.0
            self.on_toggle()
        else:
            self._was_toggle = False
            self._last_activation = now
            self.on_ptt_start()

    def _on_release(self, key) -> None:
        k = _canonical(key)
        self._pressed.discard(k)
        if self._active and not self.combo.issubset(self._pressed):
            self._active = False
            if not self._was_toggle:
                self.on_ptt_stop()

    def start(self) -> None:
        self._listener = keyboard.Listener(
            on_press=self._on_press, on_release=self._on_release
        )
        self._listener.daemon = True
        self._listener.start()
        log.info("hotkey: listening (push-to-talk = hold, double-tap = hands-free)")

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()
            self._listener = None
