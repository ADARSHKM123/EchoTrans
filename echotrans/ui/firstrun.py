"""First-run setup wizard: downloads models with progress, checks Ollama.

Shown when startup fails because models are missing (fresh install). The
download runs in a SUBPROCESS (`EchoTrans --setup-models` / `python -m
echotrans.main --setup-models`) so the parent process keeps its
HF_HUB_OFFLINE=1 guarantee — only the explicitly-launched child talks to
the network, exactly like the manual setup script.
"""
from __future__ import annotations

import subprocess
import sys

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from echotrans.config import Config

QSS = """
QDialog { background: #0d0d13; color: #e4e4ec; font-family: 'Segoe UI', sans-serif; }
QLabel#title { font-size: 17px; font-weight: 700; }
QLabel { font-size: 12.5px; color: #b9b9c8; }
QPlainTextEdit { background: #10101a; border: 1px solid #23232f; border-radius: 8px;
                 color: #9a9aae; font-family: Consolas; font-size: 11px; }
QPushButton { background: #1c1c28; border: 1px solid #2c2c3a; border-radius: 8px;
              padding: 9px 18px; color: #e4e4ec; font-size: 13px; }
QPushButton#accent { background: #6d5ef5; border: none; color: white; font-weight: 600; }
QPushButton:disabled { color: #55556a; }
"""


def _setup_cmd() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--setup-models"]
    return [sys.executable, "-m", "echotrans.main", "--setup-models"]


class _Downloader(QThread):
    line = Signal(str)
    done = Signal(int)

    def run(self):
        try:
            proc = subprocess.Popen(
                _setup_cmd(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for raw in proc.stdout:
                self.line.emit(raw.rstrip())
            self.done.emit(proc.wait())
        except Exception as exc:
            self.line.emit(f"ERROR: {exc}")
            self.done.emit(1)


class FirstRunDialog(QDialog):
    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.setWindowTitle("EchoTrans — one-time setup")
        self.setStyleSheet(QSS)
        self.setFixedSize(560, 430)
        self._ok = False

        v = QVBoxLayout(self)
        v.setSpacing(12)
        v.setContentsMargins(22, 20, 22, 18)
        title = QLabel("Welcome to EchoTrans 👋")
        title.setObjectName("title")
        v.addWidget(title)
        v.addWidget(QLabel(
            "The speech models aren't on this machine yet. EchoTrans will download\n"
            f"them once (Whisper '{cfg.stt.model}' + Silero VAD, a few hundred MB) —\n"
            "this is the ONLY time the app touches the internet. After this,\n"
            "everything runs fully offline.\n\n"
            "Also make sure Ollama is installed with the cleanup model pulled:\n"
            f"    winget install Ollama.Ollama   →   ollama pull {cfg.cleanup.model}"
        ))

        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(500)
        v.addWidget(self.log, 1)

        row = QHBoxLayout()
        self.btn_dl = QPushButton("Download models now")
        self.btn_dl.setObjectName("accent")
        self.btn_dl.clicked.connect(self._start)
        self.btn_quit = QPushButton("Quit")
        self.btn_quit.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self.btn_quit)
        row.addWidget(self.btn_dl)
        v.addLayout(row)

    def _start(self):
        self.btn_dl.setEnabled(False)
        self.btn_quit.setEnabled(False)
        self.log.appendPlainText("starting download…")
        self._worker = _Downloader(self)
        self._worker.line.connect(self.log.appendPlainText)
        self._worker.done.connect(self._finished)
        self._worker.start()

    def _finished(self, code: int):
        self.btn_quit.setEnabled(True)
        if code == 0:
            self._ok = True
            self.log.appendPlainText("\nAll models ready — starting EchoTrans…")
            self.accept()
        else:
            self.log.appendPlainText(
                f"\ndownload failed (exit {code}). Check your connection and retry.")
            self.btn_dl.setEnabled(True)


def run_first_run_dialog(cfg: Config) -> bool:
    """Returns True when models were downloaded and startup should retry."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    dlg = FirstRunDialog(cfg)
    dlg.exec()
    return dlg._ok
