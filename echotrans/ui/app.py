"""Qt bootstrap: overlay + dashboard + native tray, fed by the event bus."""
from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from echotrans.ui.dashboard import Dashboard
from echotrans.ui.events import EventBus
from echotrans.ui.overlay import OverlayPill

log = logging.getLogger(__name__)


def _tray_icon(color: str, disabled: bool = False) -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    p.setBrush(c)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(24, 8, 16, 28, 8, 8)
    pen = QPen(c, 4)
    p.setPen(pen)
    p.drawArc(16, 22, 32, 26, 180 * 16, 180 * 16)
    p.drawLine(32, 48, 32, 56)
    p.drawLine(22, 56, 42, 56)
    if disabled:
        p.setPen(QPen(QColor("#f85149"), 6))
        p.drawLine(10, 54, 54, 10)
    p.end()
    return QIcon(pm)


class UiShell:
    def __init__(self, core, bus: EventBus):
        self.core = core
        self.bus = bus
        self.qapp = QApplication.instance() or QApplication(sys.argv[:1])
        self.qapp.setQuitOnLastWindowClosed(False)
        self.qapp.setApplicationName("EchoTrans")

        self.dashboard = Dashboard(core)
        self.overlay = OverlayPill()
        self.overlay.clicked.connect(self.show_dashboard)
        if not core.cfg.ui.show_overlay:
            self.overlay.hide()

        self._icons = {
            "idle": _tray_icon("#8b8b9e"),
            "active": _tray_icon("#6d5ef5"),
            "recording": _tray_icon("#3fb950"),
            "disabled": _tray_icon("#8b8b9e", disabled=True),
        }
        self.tray = QSystemTrayIcon(self._icons["idle"])
        self.tray.setToolTip("EchoTrans — local dictation")
        menu = QMenu()
        act_open = QAction("Open dashboard", menu)
        act_open.triggered.connect(self.show_dashboard)
        self.act_enabled = QAction("Enabled", menu, checkable=True, checked=True)
        self.act_enabled.triggered.connect(lambda on: core.set_enabled(on))
        self.act_hf = QAction("Hands-free mode", menu, checkable=True)
        self.act_hf.triggered.connect(lambda _: core.request_toggle_handsfree())
        self.act_overlay = QAction("Show overlay pill", menu, checkable=True,
                                   checked=core.cfg.ui.show_overlay)
        self.act_overlay.triggered.connect(self._toggle_overlay)
        act_quit = QAction("Quit EchoTrans", menu)
        act_quit.triggered.connect(self._quit)
        for a in (act_open, self.act_enabled, self.act_hf, self.act_overlay):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: reason == QSystemTrayIcon.Trigger and self.show_dashboard())
        self.tray.show()

        self._pump = QTimer()
        self._pump.timeout.connect(self._drain)
        self._pump.start(33)

        if core.cfg.ui.open_dashboard_on_start:
            self.show_dashboard()

    # ----- actions -----

    def show_dashboard(self) -> None:
        self.dashboard.show()
        self.dashboard.raise_()
        self.dashboard.activateWindow()

    def _toggle_overlay(self, on: bool) -> None:
        self.core.cfg.ui.show_overlay = on
        self.overlay.setVisible(on)

    def _quit(self) -> None:
        self.core.quit()          # stops audio/hotkeys/pipeline
        self.tray.hide()
        self.qapp.quit()

    def notify(self, msg: str) -> None:
        self.tray.showMessage("EchoTrans", msg, QSystemTrayIcon.Information, 4000)

    # ----- bus dispatch -----

    def _drain(self) -> None:
        for ev in self.bus.drain():
            d = ev.data
            if ev.kind == "level":
                self.overlay.push_level(d["rms"])
            elif ev.kind == "state":
                state = d["state"]
                if state in ("inserted", "error"):
                    revert = ("handsfree" if self.core.handsfree
                              else "idle" if self.core.enabled else "disabled")
                    self.overlay.flash(state, d.get("detail", ""), revert,
                                       1600 if state == "error" else 900)
                else:
                    self.overlay.set_state(state, d.get("detail", ""))
                self.dashboard.on_state(state, d.get("detail", ""))
                if state in ("recording", "handsfree"):
                    self.tray.setIcon(self._icons["recording"])
                elif state == "disabled":
                    self.tray.setIcon(self._icons["disabled"])
                elif state in ("transcribing", "cleaning"):
                    self.tray.setIcon(self._icons["active"])
                else:
                    self.tray.setIcon(self._icons["idle"])
                self.act_enabled.setChecked(self.core.enabled)
                self.act_hf.setChecked(self.core.handsfree)
            elif ev.kind == "utterance":
                self.dashboard.on_utterance(d)
            elif ev.kind == "log":
                self.dashboard.on_log(d["level"], d["message"])
            elif ev.kind == "models":
                self.dashboard.on_models_changed()
                if d.get("notify"):
                    self.notify(d["notify"])
            elif ev.kind == "notify":
                self.notify(d["message"])

    def run(self) -> int:
        return self.qapp.exec()


def run_ui(core) -> int:
    """Blocks on the Qt event loop (call on the main thread)."""
    shell = UiShell(core, core.bus)
    core.ui_quit = shell.qapp.quit  # lets Ctrl+C / core.quit() end the loop
    log.info("ui: overlay + dashboard ready (tray icon in the notification area)")
    return shell.run()
