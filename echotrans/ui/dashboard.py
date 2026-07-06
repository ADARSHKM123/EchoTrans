"""EchoTrans dashboard — dark, Wispr-Flow-style control center.

Pages: Home (status + stats) · History (transcripts) · Models (Whisper +
local Ollama models) · Logs (live) · Settings.

Everything here runs on the Qt main thread. Anything slow (model switches,
Ollama queries) is pushed to worker threads by the app core; results come
back as bus events.
"""
from __future__ import annotations

import datetime as _dt
import logging
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QFont, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QRadioButton, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QFileDialog,
)

log = logging.getLogger(__name__)

QSS = """
* { font-family: 'Segoe UI', 'Inter', sans-serif; }
QMainWindow, QWidget { background: #0d0d13; color: #e4e4ec; }
QListWidget#sidebar {
    background: #0a0a0f; border: none; padding-top: 10px; outline: none;
    min-width: 168px; max-width: 168px; font-size: 13px;
}
QListWidget#sidebar::item { padding: 11px 18px; border-radius: 8px; margin: 2px 10px; }
QListWidget#sidebar::item:selected { background: #1d1b2e; color: #b9aff9; }
QListWidget#sidebar::item:hover:!selected { background: #14141c; }
QLabel#pageTitle { font-size: 19px; font-weight: 600; padding: 2px 0 8px 0; }
QLabel#statValue { font-size: 25px; font-weight: 700; color: #b9aff9; }
QLabel#statLabel { font-size: 11px; color: #8b8b9e; }
QLabel#stateBig { font-size: 15px; font-weight: 600; }
QFrame#card, QGroupBox {
    background: #12121a; border: 1px solid #23232f; border-radius: 12px;
}
QGroupBox { margin-top: 12px; padding: 18px 12px 12px 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; top: 2px; color: #9b8ef7; }
QPushButton {
    background: #1c1c28; border: 1px solid #2c2c3a; border-radius: 8px;
    padding: 7px 14px; font-size: 12px;
}
QPushButton:hover { background: #242434; border-color: #6d5ef5; }
QPushButton:checked { background: #2a2350; border-color: #6d5ef5; color: #c9c1fb; }
QPushButton#accent { background: #6d5ef5; border: none; color: white; font-weight: 600; }
QPushButton#accent:hover { background: #7d70f6; }
QPushButton#danger:hover { background: #3a1c22; border-color: #f85149; color: #f88; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background: #14141d; border: 1px solid #2c2c3a; border-radius: 8px;
    padding: 6px 9px; selection-background-color: #6d5ef5;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #6d5ef5; }
QTableWidget {
    background: #10101a; border: 1px solid #23232f; border-radius: 10px;
    gridline-color: #1c1c26; font-size: 12px;
}
QTableWidget::item { padding: 5px; }
QTableWidget::item:selected { background: #2a2350; }
QHeaderView::section {
    background: #14141d; border: none; border-bottom: 1px solid #2c2c3a;
    padding: 7px; font-size: 11px; color: #8b8b9e;
}
QCheckBox, QRadioButton { spacing: 8px; font-size: 12px; }
QCheckBox::indicator, QRadioButton::indicator { width: 15px; height: 15px; }
QScrollBar:vertical { background: transparent; width: 9px; }
QScrollBar::handle:vertical { background: #2c2c3a; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""

STATE_LABELS = {
    "idle": ("● Ready", "#3fb950"),
    "recording": ("● Recording", "#f85149"),
    "handsfree": ("∞ Hands-free listening", "#6d5ef5"),
    "transcribing": ("… Transcribing", "#6d5ef5"),
    "cleaning": ("… Polishing with LLM", "#6d5ef5"),
    "inserted": ("✓ Inserted", "#3fb950"),
    "disabled": ("⏻ Disabled", "#8b8b9e"),
    "error": ("! Error", "#f85149"),
}


def _card(title: str) -> tuple[QFrame, QLabel]:
    box = QFrame()
    box.setObjectName("card")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(16, 14, 16, 14)
    value = QLabel("—")
    value.setObjectName("statValue")
    label = QLabel(title)
    label.setObjectName("statLabel")
    lay.addWidget(value)
    lay.addWidget(label)
    return box, value


class Dashboard(QMainWindow):
    """`core` is the EchoTransApp; the dashboard reads its state and calls its
    public toggle/switch methods (all of which are thread-safe / async)."""

    def __init__(self, core):
        super().__init__()
        self.core = core
        self.setWindowTitle("EchoTrans")
        self.resize(1020, 660)
        self.setStyleSheet(QSS)

        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        for name in ("Home", "History", "Models", "Logs", "Settings"):
            QListWidgetItem(name, self.sidebar)
        self.sidebar.setCurrentRow(0)

        self.stack = QStackedWidget()
        self.page_home = self._build_home()
        self.page_history = self._build_history()
        self.page_models = self._build_models()
        self.page_logs = self._build_logs()
        self.page_settings = self._build_settings()
        for w in (self.page_home, self.page_history, self.page_models,
                  self.page_logs, self.page_settings):
            wrap = QWidget()
            wl = QVBoxLayout(wrap)
            wl.setContentsMargins(22, 18, 22, 18)
            wl.addWidget(w)
            self.stack.addWidget(wrap)

        self.sidebar.currentRowChanged.connect(self._on_page_change)
        lay.addWidget(self.sidebar)
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        self._stats_timer = QTimer(self)
        self._stats_timer.timeout.connect(self.refresh_stats)
        self._stats_timer.start(4000)
        self.refresh_stats()

    # ---------------- Home ----------------

    def _build_home(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(14)

        title = QLabel("EchoTrans")
        title.setObjectName("pageTitle")
        v.addWidget(title)

        status_card = QFrame()
        status_card.setObjectName("card")
        sc = QHBoxLayout(status_card)
        sc.setContentsMargins(18, 16, 18, 16)
        self.lbl_state = QLabel("● Ready")
        self.lbl_state.setObjectName("stateBig")
        self.lbl_hint = QLabel(f"hold {self.core.cfg.hotkey.push_to_talk} to dictate")
        self.lbl_hint.setStyleSheet("color:#8b8b9e; font-size:12px;")
        sc.addWidget(self.lbl_state)
        sc.addStretch(1)
        sc.addWidget(self.lbl_hint)
        v.addWidget(status_card)

        row = QHBoxLayout()
        self.btn_enabled = QPushButton("Enabled")
        self.btn_enabled.setCheckable(True)
        self.btn_enabled.setChecked(True)
        self.btn_enabled.clicked.connect(lambda on: self.core.set_enabled(on))
        self.btn_handsfree = QPushButton("Hands-free")
        self.btn_handsfree.setCheckable(True)
        self.btn_handsfree.clicked.connect(lambda _: self.core.request_toggle_handsfree())
        self.btn_cleanup = QPushButton("LLM cleanup")
        self.btn_cleanup.setCheckable(True)
        self.btn_cleanup.setChecked(self.core.cfg.cleanup.enabled)
        self.btn_cleanup.clicked.connect(lambda _: self.core.toggle_cleanup())
        for b in (self.btn_enabled, self.btn_handsfree, self.btn_cleanup):
            row.addWidget(b)
        row.addStretch(1)
        self.lbl_models = QLabel("")
        self.lbl_models.setStyleSheet("color:#8b8b9e; font-size:12px;")
        row.addWidget(self.lbl_models)
        v.addLayout(row)

        grid = QGridLayout()
        grid.setSpacing(12)
        self._stat_cards = {}
        for i, (key, label) in enumerate([
            ("words", "words dictated"),
            ("utterances", "utterances"),
            ("wpm", "average WPM"),
            ("today_words", "words today"),
            ("avg_stt_ms", "avg transcribe (ms)"),
            ("avg_llm_ms", "avg cleanup (ms)"),
        ]):
            box, value = _card(label)
            self._stat_cards[key] = value
            grid.addWidget(box, i // 3, i % 3)
        v.addLayout(grid)

        self.lbl_last = QLabel("Nothing dictated yet — hold the hotkey and speak.")
        self.lbl_last.setWordWrap(True)
        self.lbl_last.setStyleSheet(
            "background:#12121a; border:1px solid #23232f; border-radius:12px;"
            "padding:14px; color:#c9c9d6; font-size:13px;")
        v.addWidget(self.lbl_last)
        v.addStretch(1)
        return page

    # ---------------- History ----------------

    def _build_history(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)
        title = QLabel("History")
        title.setObjectName("pageTitle")
        v.addWidget(title)

        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search transcripts…")
        self.search.textChanged.connect(lambda _: self.refresh_history())
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self.refresh_history)
        btn_export = QPushButton("Export .txt")
        btn_export.clicked.connect(self._export_history)
        btn_clear = QPushButton("Clear all")
        btn_clear.setObjectName("danger")
        btn_clear.clicked.connect(self._clear_history)
        bar.addWidget(self.search, 1)
        for b in (btn_refresh, btn_export, btn_clear):
            bar.addWidget(b)
        v.addLayout(bar)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Time", "Text", "Audio s", "STT ms", "LLM ms", "App"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setContextMenuPolicy(Qt.ActionsContextMenu)
        act_copy = QAction("Copy text", self.table)
        act_copy.triggered.connect(self._copy_selected)
        act_raw = QAction("Copy raw (pre-cleanup)", self.table)
        act_raw.triggered.connect(lambda: self._copy_selected(raw=True))
        act_del = QAction("Delete entry", self.table)
        act_del.triggered.connect(self._delete_selected)
        for a in (act_copy, act_raw, act_del):
            self.table.addAction(a)
        v.addWidget(self.table, 1)

        note = QLabel("History is stored only on this machine "
                      "(echotrans_history.db). Disable it in Settings.")
        note.setStyleSheet("color:#6a6a7c; font-size:11px;")
        v.addWidget(note)
        return page

    # ---------------- Models ----------------

    def _build_models(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)
        title = QLabel("Models")
        title.setObjectName("pageTitle")
        v.addWidget(title)

        gb_stt = QGroupBox("Speech-to-text — faster-whisper (in-process, offline)")
        sv = QVBoxLayout(gb_stt)
        self.lbl_stt_current = QLabel("")
        self.lbl_stt_current.setStyleSheet("color:#8b8b9e; font-size:12px;")
        sv.addWidget(self.lbl_stt_current)
        self._stt_group = QButtonGroup(self)
        row = QHBoxLayout()
        for name in self.core.cfg.stt.model_choices:
            rb = QRadioButton(name)
            rb.setChecked(name == self.core.stt_model_name)
            rb.toggled.connect(
                lambda on, n=name: on and self._switch_stt(n))
            self._stt_group.addButton(rb)
            row.addWidget(rb)
        row.addStretch(1)
        sv.addLayout(row)
        v.addWidget(gb_stt)

        gb_llm = QGroupBox("Cleanup LLM — local Ollama models on this machine")
        lv = QVBoxLayout(gb_llm)
        bar = QHBoxLayout()
        self.lbl_ollama = QLabel("checking…")
        self.lbl_ollama.setStyleSheet("color:#8b8b9e; font-size:12px;")
        btn_re = QPushButton("Refresh")
        btn_re.clicked.connect(self.refresh_ollama_models)
        btn_use = QPushButton("Use selected model")
        btn_use.setObjectName("accent")
        btn_use.clicked.connect(self._use_selected_llm)
        bar.addWidget(self.lbl_ollama, 1)
        bar.addWidget(btn_re)
        bar.addWidget(btn_use)
        lv.addLayout(bar)

        self.tbl_llm = QTableWidget(0, 5)
        self.tbl_llm.setHorizontalHeaderLabels(
            ["Model", "Size (GB)", "Params", "Quant", "Modified"])
        self.tbl_llm.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl_llm.verticalHeader().setVisible(False)
        self.tbl_llm.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_llm.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_llm.itemDoubleClicked.connect(lambda _: self._use_selected_llm())
        lv.addWidget(self.tbl_llm, 1)

        hint = QLabel("Add more models with  `ollama pull <name>`  — they appear here on refresh. "
                      "Double-click a row to switch.")
        hint.setStyleSheet("color:#6a6a7c; font-size:11px;")
        lv.addWidget(hint)
        v.addWidget(gb_llm, 1)
        return page

    # ---------------- Logs ----------------

    def _build_logs(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)
        title = QLabel("Logs")
        title.setObjectName("pageTitle")
        v.addWidget(title)

        bar = QHBoxLayout()
        self.log_level = QComboBox()
        self.log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self.log_level.setCurrentText("INFO")
        self.chk_pause = QCheckBox("Pause")
        btn_clear = QPushButton("Clear")
        btn_clear.clicked.connect(lambda: self.log_view.clear())
        bar.addWidget(QLabel("Show ≥"))
        bar.addWidget(self.log_level)
        bar.addWidget(self.chk_pause)
        bar.addStretch(1)
        bar.addWidget(btn_clear)
        v.addLayout(bar)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(4000)
        mono = QFont("Consolas")
        mono.setPointSize(9)
        self.log_view.setFont(mono)
        v.addWidget(self.log_view, 1)
        return page

    # ---------------- Settings ----------------

    def _build_settings(self) -> QWidget:
        cfg = self.core.cfg
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)
        title = QLabel("Settings")
        title.setObjectName("pageTitle")
        v.addWidget(title)

        gb_hot = QGroupBox("Hotkey")
        f1 = QGridLayout(gb_hot)
        self.ed_hotkey = QLineEdit(cfg.hotkey.push_to_talk)
        self.chk_double = QCheckBox("Double-tap toggles hands-free")
        self.chk_double.setChecked(cfg.hotkey.double_tap_toggle)
        f1.addWidget(QLabel("Push-to-talk combo"), 0, 0)
        f1.addWidget(self.ed_hotkey, 0, 1)
        f1.addWidget(self.chk_double, 1, 0, 1, 2)
        v.addWidget(gb_hot)

        gb_ins = QGroupBox("Text insertion")
        f2 = QGridLayout(gb_ins)
        self.cb_method = QComboBox()
        self.cb_method.addItems(["paste", "shift_insert", "type"])
        self.cb_method.setCurrentText(cfg.inject.method)
        self.sp_delay = QSpinBox()
        self.sp_delay.setRange(0, 2000)
        self.sp_delay.setValue(cfg.inject.paste_delay_ms)
        self.sp_restore = QSpinBox()
        self.sp_restore.setRange(0, 5000)
        self.sp_restore.setValue(cfg.inject.restore_delay_ms)
        f2.addWidget(QLabel("Method"), 0, 0)
        f2.addWidget(self.cb_method, 0, 1)
        f2.addWidget(QLabel("Paste delay (ms)"), 1, 0)
        f2.addWidget(self.sp_delay, 1, 1)
        f2.addWidget(QLabel("Clipboard restore delay (ms)"), 2, 0)
        f2.addWidget(self.sp_restore, 2, 1)
        v.addWidget(gb_ins)

        gb_clean = QGroupBox("Cleanup")
        f3 = QGridLayout(gb_clean)
        self.sp_skip = QSpinBox()
        self.sp_skip.setRange(0, 50)
        self.sp_skip.setValue(cfg.cleanup.skip_below_words)
        self.cb_onerr = QComboBox()
        self.cb_onerr.addItems(["fail", "raw"])
        self.cb_onerr.setCurrentText(cfg.cleanup.on_error)
        f3.addWidget(QLabel("Skip LLM below (words)"), 0, 0)
        f3.addWidget(self.sp_skip, 0, 1)
        f3.addWidget(QLabel("If Ollama fails mid-session"), 1, 0)
        f3.addWidget(self.cb_onerr, 1, 1)
        v.addWidget(gb_clean)

        gb_ui = QGroupBox("Interface & privacy")
        f4 = QGridLayout(gb_ui)
        self.chk_overlay = QCheckBox("Show bottom-center overlay pill")
        self.chk_overlay.setChecked(cfg.ui.show_overlay)
        self.chk_history = QCheckBox("Save dictation history locally (SQLite)")
        self.chk_history.setChecked(cfg.ui.history_enabled)
        f4.addWidget(self.chk_overlay, 0, 0)
        f4.addWidget(self.chk_history, 1, 0)
        v.addWidget(gb_ui)

        rowb = QHBoxLayout()
        self.lbl_saved = QLabel("")
        self.lbl_saved.setStyleSheet("color:#3fb950; font-size:12px;")
        btn_save = QPushButton("Save && apply")
        btn_save.setObjectName("accent")
        btn_save.clicked.connect(self._save_settings)
        rowb.addWidget(self.lbl_saved, 1)
        rowb.addWidget(btn_save)
        v.addLayout(rowb)
        v.addStretch(1)

        note = QLabel("Saved to settings.user.toml (overrides config.toml). "
                      "STT device/VAD changes still need a restart.")
        note.setStyleSheet("color:#6a6a7c; font-size:11px;")
        v.addWidget(note)
        return page

    # ---------------- event handlers / refresh ----------------

    def _on_page_change(self, row: int) -> None:
        self.stack.setCurrentIndex(row)
        if row == 1:
            self.refresh_history()
        elif row == 2:
            self.refresh_ollama_models()

    def on_state(self, state: str, detail: str = "") -> None:
        label, color = STATE_LABELS.get(state, ("?", "#8b8b9e"))
        if state == "error" and detail:
            label = f"! {detail}"
        self.lbl_state.setText(label)
        self.lbl_state.setStyleSheet(f"color:{color}; font-size:15px; font-weight:600;")
        self.btn_handsfree.setChecked(self.core.handsfree)
        self.btn_enabled.setChecked(self.core.enabled)
        self.btn_cleanup.setChecked(self.core.cfg.cleanup.enabled)
        if state in ("inserted", "error"):
            QTimer.singleShot(1600, lambda: self.on_state(
                "handsfree" if self.core.handsfree
                else "idle" if self.core.enabled else "disabled"))

    def on_utterance(self, data: dict) -> None:
        self.lbl_last.setText(f"“{data['cleaned']}”")
        self.refresh_stats()
        if self.stack.currentIndex() == 1:
            self.refresh_history()

    def on_models_changed(self) -> None:
        self.lbl_models.setText(
            f"whisper: {self.core.stt_model_name}   ·   "
            f"llm: {self.core.cfg.cleanup.model if self.core.cfg.cleanup.enabled else 'off'}")
        self.lbl_stt_current.setText(
            f"Active: {self.core.stt_model_name}  ({self.core.stt_device_desc})")

    def on_log(self, levelno: int, message: str) -> None:
        if self.chk_pause.isChecked():
            return
        want = getattr(logging, self.log_level.currentText())
        if levelno >= want:
            self.log_view.appendPlainText(message)

    def refresh_stats(self) -> None:
        h = self.core.history
        if not h:
            for v in self._stat_cards.values():
                v.setText("off")
            return
        try:
            s = h.stats()
        except Exception:
            return
        self._stat_cards["words"].setText(f"{s['words']:,}")
        self._stat_cards["utterances"].setText(f"{s['utterances']:,}")
        self._stat_cards["wpm"].setText(f"{s['wpm']:.0f}" if s["wpm"] else "—")
        self._stat_cards["today_words"].setText(f"{s['today_words']:,}")
        self._stat_cards["avg_stt_ms"].setText(f"{s['avg_stt_ms']:.0f}" if s["avg_stt_ms"] else "—")
        self._stat_cards["avg_llm_ms"].setText(f"{s['avg_llm_ms']:.0f}" if s["avg_llm_ms"] else "—")
        self.on_models_changed()

    def refresh_history(self) -> None:
        h = self.core.history
        self.table.setRowCount(0)
        if not h:
            return
        rows = h.recent(500, self.search.text().strip())
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            ts = _dt.datetime.fromtimestamp(r["ts"]).strftime("%b %d  %H:%M:%S")
            vals = [ts, r["cleaned"], f"{r['duration']:.1f}",
                    f"{r['stt_ms']:.0f}",
                    f"{r['llm_ms']:.0f}" if r["llm_used"] else "—",
                    r["app"]]
            for c, val in enumerate(vals):
                item = QTableWidgetItem(str(val))
                if c == 0:
                    item.setData(Qt.UserRole, (r["id"], r["raw"], r["cleaned"]))
                self.table.setItem(i, c, item)

    def _selected_meta(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        return self.table.item(row, 0).data(Qt.UserRole)

    def _copy_selected(self, raw: bool = False) -> None:
        meta = self._selected_meta()
        if meta:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(meta[1] if raw else meta[2])

    def _delete_selected(self) -> None:
        meta = self._selected_meta()
        if meta and self.core.history:
            self.core.history.delete(meta[0])
            self.refresh_history()

    def _clear_history(self) -> None:
        if not self.core.history:
            return
        if QMessageBox.question(self, "Clear history",
                                "Delete ALL locally stored transcripts?") == QMessageBox.Yes:
            self.core.history.clear()
            self.refresh_history()
            self.refresh_stats()

    def _export_history(self) -> None:
        if not self.core.history:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export history", "echotrans-history.txt",
                                              "Text files (*.txt)")
        if not path:
            return
        rows = self.core.history.recent(100000)
        with open(path, "w", encoding="utf-8") as fh:
            for r in reversed(rows):
                ts = _dt.datetime.fromtimestamp(r["ts"]).isoformat(sep=" ", timespec="seconds")
                fh.write(f"[{ts}] {r['cleaned']}\n")

    def _switch_stt(self, name: str) -> None:
        if name != self.core.stt_model_name:
            self.core.switch_stt_model(name)

    def refresh_ollama_models(self) -> None:
        self.tbl_llm.setRowCount(0)
        cleaner = self.core.cleaner
        if cleaner is None:
            self.lbl_ollama.setText("LLM cleanup is disabled — enable it on Home.")
            return
        try:
            models = cleaner.list_models()
            ver = cleaner.server_version()
        except Exception as exc:
            self.lbl_ollama.setText(f"Ollama unreachable: {exc}")
            return
        active = self.core.cfg.cleanup.model
        self.lbl_ollama.setText(
            f"Ollama {ver} @ {self.core.cfg.cleanup.url} — {len(models)} local model(s), "
            f"active: {active}")
        self.tbl_llm.setRowCount(len(models))
        for i, m in enumerate(models):
            name = m["name"]
            vals = [name, f"{m['size_gb']:.1f}", m["parameters"], m["quant"], m["modified"]]
            for c, val in enumerate(vals):
                item = QTableWidgetItem(str(val))
                if name in (active, f"{active}:latest"):
                    f = item.font()
                    f.setBold(True)
                    item.setFont(f)
                    if c == 0:
                        item.setText(f"▶ {name}")
                self.tbl_llm.setItem(i, c, item)

    def _use_selected_llm(self) -> None:
        row = self.tbl_llm.currentRow()
        if row < 0:
            return
        name = self.tbl_llm.item(row, 0).text().lstrip("▶ ").strip()
        self.core.switch_llm_model(name)
        self.lbl_ollama.setText(f"switching to {name} …")

    def _save_settings(self) -> None:
        from echotrans.hotkey import parse_combo
        from echotrans.ui.settings_io import save_user_settings
        cfg = self.core.cfg
        spec = self.ed_hotkey.text().strip()
        try:
            parse_combo(spec)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid hotkey", str(exc))
            return

        cfg.hotkey.push_to_talk = spec
        cfg.hotkey.double_tap_toggle = self.chk_double.isChecked()
        cfg.inject.method = self.cb_method.currentText()
        cfg.inject.paste_delay_ms = self.sp_delay.value()
        cfg.inject.restore_delay_ms = self.sp_restore.value()
        cfg.cleanup.skip_below_words = self.sp_skip.value()
        cfg.cleanup.on_error = self.cb_onerr.currentText()
        cfg.ui.show_overlay = self.chk_overlay.isChecked()
        cfg.ui.history_enabled = self.chk_history.isChecked()

        save_user_settings(cfg)
        self.core.apply_runtime_settings()
        self.lbl_hint.setText(f"hold {spec} to dictate")
        self.lbl_saved.setText("Saved ✓")
        QTimer.singleShot(2500, lambda: self.lbl_saved.setText(""))

    def closeEvent(self, event) -> None:
        # closing the window hides it; EchoTrans lives in the tray
        event.ignore()
        self.hide()
