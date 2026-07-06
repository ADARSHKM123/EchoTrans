"""Bottom-center overlay pill — the always-visible state HUD (Wispr-Flow style).

States:
  idle         small dim pill with mic glyph + "Ctrl+Win" hint
  recording    expanded pill, live waveform bars from real mic levels
  handsfree    like recording, with an infinity glyph
  transcribing / cleaning   pulsing dots + stage label
  inserted     green check flash, then back to idle
  disabled     crossed-out mic, extra dim
  error        brief red flash with message

The window never takes focus (WS_EX_NOACTIVATE) — dictation lands in the
app the user is actually using. Click opens the dashboard.
"""
from __future__ import annotations

import sys
from collections import deque

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

ACCENT = QColor(0x6D, 0x5E, 0xF5)
GREEN = QColor(0x3F, 0xB9, 0x50)
RED = QColor(0xF8, 0x51, 0x49)
BG = QColor(14, 14, 20, 232)
BORDER = QColor(255, 255, 255, 26)
TEXT = QColor(226, 226, 235)
DIM = QColor(150, 150, 165)

IDLE_SIZE = (150, 34)
ACTIVE_SIZE = (300, 56)
MARGIN_BOTTOM = 22


class OverlayPill(QWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__(
            None,
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool,
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("EchoTrans HUD")
        self.setCursor(Qt.PointingHandCursor)

        self.state = "idle"
        self.detail = ""
        self._revert = "idle"
        self.levels: deque[float] = deque([0.0] * 48, maxlen=48)
        self._phase = 0          # animation tick for dots / pulse
        self._flash_timer = QTimer(self, singleShot=True)
        self._flash_timer.timeout.connect(lambda: self.set_state(self._revert))
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._tick)
        self._anim.start(33)

        self._apply_size()
        self.show()
        self._no_activate()

    # ----- window plumbing -----

    def _no_activate(self) -> None:
        """WS_EX_NOACTIVATE: clicking the pill must not defocus the target app.
        (We re-focus nothing; the click only opens the dashboard.)"""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            hwnd = int(self.winId())
            cur = ctypes.windll.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, cur | WS_EX_NOACTIVATE)
        except Exception:
            pass

    def _apply_size(self) -> None:
        w, h = ACTIVE_SIZE if self.state in (
            "recording", "handsfree", "transcribing", "cleaning") else IDLE_SIZE
        self.resize(w, h)
        screen = self.screen() or self.window().screen()
        geo = screen.availableGeometry()
        self.move(geo.center().x() - w // 2, geo.bottom() - h - MARGIN_BOTTOM)

    # ----- public API (called from the bus dispatcher on the Qt thread) -----

    def set_state(self, state: str, detail: str = "") -> None:
        """Persistent states: idle / recording / handsfree / transcribing /
        cleaning / disabled."""
        self._flash_timer.stop()
        self.state = state
        self.detail = detail
        self._apply_size()
        self.update()

    def flash(self, state: str, detail: str = "", revert: str = "idle",
              ms: int = 900) -> None:
        """Transient states (inserted / error) that fall back to `revert`."""
        self.state = state
        self.detail = detail
        self._revert = revert
        self._flash_timer.start(ms)
        self._apply_size()
        self.update()

    def push_level(self, rms: float) -> None:
        # perceptual-ish scaling; speech rms is ~0.01..0.2
        self.levels.append(min(1.0, rms * 9.0))
        if self.state in ("recording", "handsfree"):
            self.update()

    # ----- painting -----

    def _tick(self) -> None:
        self._phase += 1
        if self.state in ("transcribing", "cleaning", "idle", "disabled"):
            self.update()

    def mousePressEvent(self, event) -> None:
        self.clicked.emit()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(1, 1, -1, -1)
        radius = r.height() / 2

        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)
        p.fillPath(path, BG)
        p.setPen(QPen(BORDER, 1))
        p.drawPath(path)

        if self.state in ("recording", "handsfree"):
            self._paint_glow(p, r, radius, ACCENT)
            self._paint_bars(p, r)
            self._paint_tag(p, r, "∞" if self.state == "handsfree" else "●",
                            ACCENT if self.state == "handsfree" else RED)
        elif self.state in ("transcribing", "cleaning"):
            self._paint_glow(p, r, radius, ACCENT)
            label = "Transcribing" if self.state == "transcribing" else "Polishing"
            self._paint_dots_label(p, r, label)
        elif self.state == "inserted":
            self._paint_center_text(p, r, "✓ Inserted", GREEN, bold=True)
        elif self.state == "error":
            self._paint_center_text(p, r, self.detail or "Error", RED, bold=True)
        elif self.state == "disabled":
            self._paint_center_text(p, r, "⏻ EchoTrans off", DIM)
        else:  # idle
            pulse = 120 + int(30 * abs(((self._phase % 90) / 45.0) - 1.0))
            mic = QColor(ACCENT)
            mic.setAlpha(pulse + 60)
            self._paint_center_text(p, r, "🎙  Ctrl+Win", QColor(DIM), mic_dot=mic)
        p.end()

    def _paint_glow(self, p: QPainter, r, radius, color: QColor) -> None:
        glow = QColor(color)
        glow.setAlpha(46)
        p.setPen(QPen(glow, 3))
        path = QPainterPath()
        path.addRoundedRect(r.adjusted(-1, -1, 1, 1), radius + 1, radius + 1)
        p.drawPath(path)

    def _paint_bars(self, p: QPainter, r) -> None:
        area = r.adjusted(46, 10, -16, -10)
        n = len(self.levels)
        bar_w = 3.0
        gap = (area.width() - n * bar_w) / max(1, n - 1)
        mid = area.center().y()
        p.setPen(Qt.NoPen)
        for i, lv in enumerate(self.levels):
            h = max(2.0, lv * area.height())
            x = area.left() + i * (bar_w + gap)
            c = QColor(ACCENT)
            c.setAlpha(90 + int(165 * lv))
            p.setBrush(c)
            p.drawRoundedRect(int(x), int(mid - h / 2), int(bar_w), int(h), 1.5, 1.5)

    def _paint_tag(self, p: QPainter, r, glyph: str, color: QColor) -> None:
        p.setPen(color)
        f = QFont(self.font())
        f.setPointSize(11)
        f.setBold(True)
        p.setFont(f)
        p.drawText(r.adjusted(18, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, glyph)

    def _paint_dots_label(self, p: QPainter, r, label: str) -> None:
        f = QFont(self.font())
        f.setPointSize(10)
        p.setFont(f)
        p.setPen(TEXT)
        p.drawText(r, Qt.AlignCenter, label)
        # three walking dots to the right of the label
        w = p.fontMetrics().horizontalAdvance(label)
        base_x = r.center().x() + w / 2 + 10
        for i in range(3):
            on = (self._phase // 8) % 3 == i
            c = QColor(ACCENT)
            c.setAlpha(255 if on else 80)
            p.setBrush(c)
            p.setPen(Qt.NoPen)
            p.drawEllipse(int(base_x + i * 10), r.center().y() - 2, 5, 5)

    def _paint_center_text(self, p: QPainter, r, text: str, color: QColor,
                           bold: bool = False, mic_dot: QColor | None = None) -> None:
        f = QFont(self.font())
        f.setPointSize(9)
        f.setBold(bold)
        p.setFont(f)
        p.setPen(color)
        p.drawText(r, Qt.AlignCenter, text)
        if mic_dot is not None:
            p.setBrush(mic_dot)
            p.setPen(Qt.NoPen)
            p.drawEllipse(r.left() + 12, r.center().y() - 3, 6, 6)
