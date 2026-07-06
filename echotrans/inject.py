"""Text insertion at the cursor of whatever window is focused.

Default method (mirrors Handy's approach):
  save clipboard -> set transcript -> wait paste_delay_ms -> send Ctrl+V
  -> wait restore_delay_ms -> restore original clipboard.

Fallbacks: Shift+Insert for terminals, or full type-out for apps that block
paste. Per-app overrides are matched against the focused window's exe name
(Windows). We only ever *send keystrokes to* the focused window — we never
change focus.

Known limitation (documented in README): pyperclip is text-only, so if the
clipboard held an image/file it cannot be restored.
"""
from __future__ import annotations

import logging
import sys
import time

import pyperclip
from pynput.keyboard import Controller, Key

from echotrans.config import InjectCfg
from echotrans.hotkey import parse_combo

log = logging.getLogger(__name__)


def foreground_exe() -> str:
    """Lowercased exe name of the focused window ('' off-Windows / on failure)."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(4096)
            size = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        pass
    return ""


class Injector:
    def __init__(self, cfg: InjectCfg):
        self.cfg = cfg
        self.kb = Controller()
        self._paste_keys = parse_combo(cfg.paste_keystroke)

    def _send_keys(self, keys) -> None:
        keys = list(keys)
        modifiers = [k for k in keys if isinstance(k, Key)]
        others = [k for k in keys if not isinstance(k, Key)]
        for m in modifiers:
            self.kb.press(m)
        for k in others:
            self.kb.press(k)
            self.kb.release(k)
        for m in reversed(modifiers):
            self.kb.release(m)

    def _method_for_focused_app(self) -> str:
        exe = foreground_exe()
        if exe and exe in self.cfg.app_overrides:
            method = self.cfg.app_overrides[exe]
            log.debug("inject: override %s -> %s", exe, method)
            return method
        return self.cfg.method

    def inject(self, text: str) -> None:
        if not text:
            return
        method = self._method_for_focused_app()
        if method == "type":
            self.kb.type(text)
            return

        saved: str | None = None
        if self.cfg.restore_clipboard:
            try:
                saved = pyperclip.paste()  # text only — images/files are lost
            except Exception as exc:
                log.debug("inject: could not read old clipboard (%s)", exc)

        pyperclip.copy(text)
        time.sleep(self.cfg.paste_delay_ms / 1000)
        if method == "shift_insert":
            self._send_keys([Key.shift, Key.insert])
        else:
            self._send_keys(self._paste_keys)

        if self.cfg.restore_clipboard and saved is not None:
            # restore too early and the paste target reads the OLD clipboard
            time.sleep(self.cfg.restore_delay_ms / 1000)
            try:
                pyperclip.copy(saved)
            except Exception as exc:
                log.warning("inject: clipboard restore failed: %s", exc)
