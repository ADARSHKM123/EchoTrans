"""EchoTrans orchestrator.

Threads:
  main thread          pystray event loop
  PortAudio callback   copies mic blocks into a queue (audio.py)
  audio worker         pre-roll ring buffer + recording state + hands-free VAD
  pipeline worker      VAD-trim -> Whisper -> Ollama cleanup -> inject
  pynput listener      global hotkey
  warm-up thread       one-shot: warms Whisper + pins the Ollama model

Offline guarantee: HF_HUB_OFFLINE is set below, BEFORE faster-whisper can be
imported, so huggingface_hub cannot open a socket even by accident. The only
permitted traffic is HTTP to localhost (Ollama), enforced in cleanup.py.
"""
from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import argparse
import ctypes
import logging
import queue
import sys
import threading
from collections import deque

import numpy as np

from echotrans import __version__
from echotrans.audio import AudioCapture, concat
from echotrans.cleanup import CleanupUnavailable, OllamaCleaner
from echotrans.config import Config, load_config
from echotrans.hotkey import HotkeyListener
from echotrans.inject import Injector

log = logging.getLogger("echotrans")


def setup_logging(cfg: Config) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if cfg.log.file:
        handlers.append(logging.FileHandler(cfg.resolve(cfg.log.file), encoding="utf-8"))
    logging.basicConfig(
        level=getattr(logging, cfg.log.level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=handlers,
    )


# Both must outlive main(): the mutex handle for the process lifetime, the
# handler callback so ctypes doesn't garbage-collect the trampoline.
_single_instance_mutex = None
_ctrl_handler_ref = None


def already_running() -> bool:
    """Windows: named mutex held for the process lifetime. A second instance
    would also answer the hotkey and double-paste every utterance."""
    if sys.platform != "win32":
        return False
    global _single_instance_mutex
    kernel32 = ctypes.windll.kernel32
    _single_instance_mutex = kernel32.CreateMutexW(None, False, "EchoTrans-single-instance")
    ERROR_ALREADY_EXISTS = 183
    return kernel32.GetLastError() == ERROR_ALREADY_EXISTS


def install_ctrl_handler(app: "EchoTransApp") -> None:
    """Windows: pystray blocks the main thread inside GetMessage, so Ctrl+C
    never surfaces as KeyboardInterrupt. Console ctrl handlers run on their
    own thread, so they can stop the tray loop from outside."""
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    global _ctrl_handler_ref
    HandlerRoutine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    def _handler(event):
        if event in (0, 1, 2):  # CTRL_C, CTRL_BREAK, CTRL_CLOSE
            app.quit()
            return True
        return False

    _ctrl_handler_ref = HandlerRoutine(_handler)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_ctrl_handler_ref, True)


def is_admin() -> bool:
    if sys.platform != "win32":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class EchoTransApp:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.enabled = True
        self.handsfree = False
        self._recording = False
        self._events: queue.Queue = queue.Queue()   # audio worker inbox
        self._jobs: queue.Queue = queue.Queue()     # utterances for pipeline
        self._stt_lock = threading.Lock()
        self._running = True

        self.injector = Injector(cfg.inject)
        self.cleaner = OllamaCleaner(cfg.cleanup) if cfg.cleanup.enabled else None
        self.audio = AudioCapture(cfg.audio)
        self.vad = None
        self.transcriber = None
        self.stt_model_name = ""
        self.stt_device_desc = ""
        self.tray = None       # pystray shell (headless mode only)
        self.bus = None        # EventBus (UI mode only)
        self.history = None    # local SQLite store (UI mode, optional)
        self.ui_quit = None    # callable that ends the Qt loop

        self.hotkeys = HotkeyListener(
            cfg.hotkey.push_to_talk,
            on_ptt_start=lambda: self._events.put(("ptt_start", None)),
            on_ptt_stop=lambda: self._events.put(("ptt_stop", None)),
            on_toggle=(lambda: self._events.put(("toggle_hf", None)))
            if cfg.hotkey.double_tap_toggle else None,
            double_tap_window_ms=cfg.hotkey.double_tap_window_ms,
        )

    # ---------- UI plumbing ----------

    def attach_ui(self) -> None:
        """Create the event bus + history store (called before start_components
        so component-load logs already land in the dashboard Logs page)."""
        from echotrans.ui.events import BusLogHandler, EventBus
        self.bus = EventBus()
        logging.getLogger().addHandler(BusLogHandler(self.bus, logging.DEBUG))
        self._open_history()

    def _open_history(self) -> None:
        if self.cfg.ui.history_enabled and self.history is None:
            from echotrans.history import History
            self.history = History(self.cfg.resolve(self.cfg.ui.history_file))

    def _emit(self, kind: str, **data) -> None:
        if self.bus:
            self.bus.emit(kind, **data)

    def _notify(self, message: str) -> None:
        if self.tray:
            self.tray.notify(message)
        else:
            self._emit("notify", message=message)

    # ---------- startup ----------

    def start_components(self) -> None:
        if self.cfg.vad.enabled:
            from echotrans.vad import SileroVAD
            self.vad = SileroVAD(self.cfg.resolve(self.cfg.vad.model_path))
            log.info("vad: silero-vad loaded")
        else:
            log.info("vad: disabled — plain hold-to-talk window, no hands-free mode")

        if self.cleaner:
            self.cleaner.check()  # hard fail if Ollama is down or model missing

        from echotrans.stt import Transcriber
        self.transcriber = Transcriber(self.cfg)
        self.stt_model_name = self.transcriber.model_name
        self.stt_device_desc = f"{self.transcriber.device}, {self.transcriber.compute}"
        self._emit("models")

        threading.Thread(target=self._warm_up, name="warmup", daemon=True).start()
        threading.Thread(target=self._audio_worker, name="audio-worker", daemon=True).start()
        threading.Thread(target=self._pipeline_worker, name="pipeline", daemon=True).start()
        self.audio.start()
        self.hotkeys.start()

        combo = self.cfg.hotkey.push_to_talk
        log.info("ready — hold %s to dictate%s", combo,
                 f", double-tap {combo} for hands-free" if self.cfg.hotkey.double_tap_toggle else "")
        if sys.platform == "win32" and not is_admin():
            log.info("note: not elevated — dictation into admin apps (elevated "
                     "terminals etc.) will not work; run EchoTrans as admin for that")

    def _warm_up(self) -> None:
        try:
            with self._stt_lock:
                self.transcriber.warm_up()
            if self.cleaner:
                self.cleaner.warm_up()
        except Exception as exc:
            log.error("warm-up failed: %s", exc)

    # ---------- audio worker: recording state machine ----------

    def _audio_worker(self) -> None:
        cfg = self.cfg
        block_ms = cfg.audio.block_size * 1000 // cfg.audio.sample_rate
        preroll: deque = deque(maxlen=max(1, cfg.audio.preroll_ms // block_ms))
        mode = "idle"      # idle | ptt | handsfree
        buf: list[np.ndarray] = []
        segmenter = None

        while self._running:
            kind, payload = self._events.get()

            if kind == "audio":
                if mode == "idle":
                    preroll.append(payload)
                elif mode == "ptt":
                    buf.append(payload)
                    if self.bus:
                        self.bus.emit("level", rms=float(np.sqrt(np.mean(payload ** 2))))
                elif mode == "handsfree":
                    segmenter.feed(payload)
                    if self.bus:
                        self.bus.emit("level", rms=float(np.sqrt(np.mean(payload ** 2))))

            elif kind == "ptt_start":
                if not self.enabled or mode != "idle":
                    continue
                buf = list(preroll)
                mode = "ptt"
                self._set_recording(True)

            elif kind == "ptt_stop":
                if mode != "ptt":
                    continue
                mode = "idle"
                self._set_recording(False)
                audio = concat(buf)
                buf = []
                if len(audio) >= cfg.audio.sample_rate // 4:  # ignore <250 ms taps
                    self._jobs.put((audio, "ptt"))

            elif kind == "toggle_hf":
                if mode == "handsfree":
                    segmenter.flush()
                    segmenter = None
                    mode = "idle"
                    self.handsfree = False
                    self._set_recording(False)
                    log.info("hands-free: OFF")
                elif self.enabled and mode == "idle":
                    if not self.vad:
                        log.warning("hands-free needs [vad].enabled = true — ignoring")
                        continue
                    from echotrans.vad import StreamingSegmenter
                    segmenter = StreamingSegmenter(
                        self.vad,
                        on_utterance=lambda a: self._jobs.put((a, "handsfree")),
                        threshold=cfg.vad.threshold,
                        min_silence_ms=cfg.vad.min_silence_ms,
                        min_speech_ms=cfg.vad.min_speech_ms,
                        pad_ms=cfg.vad.pad_ms,
                        max_utterance_s=cfg.vad.max_utterance_s,
                    )
                    mode = "handsfree"
                    self.handsfree = True
                    self._set_recording(True)
                    log.info("hands-free: ON (speak; pauses end each utterance)")

            elif kind == "disable":
                if mode == "handsfree" and segmenter:
                    segmenter.flush()
                    segmenter = None
                    self.handsfree = False
                if mode == "ptt":
                    buf = []
                mode = "idle"
                self._set_recording(False)

            elif kind == "stop":
                break

    # ---------- pipeline worker: STT -> cleanup -> inject ----------

    def _pipeline_worker(self) -> None:
        import time as _t

        from echotrans.vad import trim_silence

        while self._running:
            job = self._jobs.get()
            if job is None:
                break
            audio, source = job
            try:
                t0 = _t.perf_counter()
                if self.vad and source == "ptt":
                    audio = trim_silence(
                        self.vad, audio,
                        threshold=self.cfg.vad.threshold,
                        pad_ms=self.cfg.vad.pad_ms,
                        min_speech_ms=self.cfg.vad.min_speech_ms,
                    )
                    if audio is None:
                        log.debug("pipeline: no speech detected, dropped")
                        self._emit_ready_state()
                        continue

                self._emit("state", state="transcribing")
                with self._stt_lock:
                    text = self.transcriber.transcribe(audio)
                t_stt = _t.perf_counter()
                if not text:
                    log.debug("pipeline: empty transcript, dropped")
                    self._emit_ready_state()
                    continue

                cleaned = text
                used_llm = False
                if self.cleaner and self.cfg.cleanup.enabled and not self.cleaner.should_skip(text):
                    self._emit("state", state="cleaning")
                    try:
                        cleaned = self.cleaner.clean(text)
                        used_llm = True
                    except CleanupUnavailable as exc:
                        log.error("cleanup failed: %s", exc)
                        if self.cfg.cleanup.on_error == "fail":
                            self._notify("Cleanup failed — nothing inserted (Ollama down?)")
                            self._emit("state", state="error", detail="Cleanup failed")
                            continue
                        log.warning("cleanup: inserting RAW transcript (on_error = raw)")
                t_llm = _t.perf_counter()

                from echotrans.inject import foreground_exe
                target_app = foreground_exe()
                self.injector.inject(cleaned)
                t_done = _t.perf_counter()
                self._emit("state", state="inserted")
                log.info(
                    "dictated %.1fs audio -> %d chars (stt %.2fs, llm %s, inject %.2fs)",
                    len(audio) / self.cfg.audio.sample_rate, len(cleaned),
                    t_stt - t0,
                    f"{t_llm - t_stt:.2f}s" if used_llm else "skipped",
                    t_done - t_llm,
                )
                if self.cfg.log.log_text:
                    log.debug("text: %r", cleaned)

                row = dict(
                    raw=text, cleaned=cleaned,
                    duration=len(audio) / self.cfg.audio.sample_rate,
                    stt_ms=(t_stt - t0) * 1000,
                    llm_ms=(t_llm - t_stt) * 1000 if used_llm else 0.0,
                    total_ms=(t_done - t0) * 1000,
                    app=target_app, llm_used=used_llm,
                )
                if self.history and self.cfg.ui.history_enabled:
                    self.history.add(**row)
                self._emit("utterance", **row)
            except Exception:
                log.exception("pipeline error (utterance dropped)")
                self._emit("state", state="error", detail="Pipeline error (see logs)")

    # ---------- controls used by tray / dashboard / hotkeys ----------

    def _emit_ready_state(self) -> None:
        """The 'resting' state given current mode (used after transient states)."""
        if not self.enabled:
            self._emit("state", state="disabled")
        elif self.handsfree:
            self._emit("state", state="handsfree")
        else:
            self._emit("state", state="idle")

    def _set_recording(self, flag: bool) -> None:
        self._recording = flag
        if self.tray:
            if not self.enabled:
                self.tray.set_state("disabled")
            else:
                self.tray.set_state("recording" if flag or self.handsfree else "idle")
        if not self.enabled:
            self._emit("state", state="disabled")
        elif flag:
            self._emit("state",
                       state="handsfree" if self.handsfree else "recording")
        elif not self.handsfree:
            self._emit("state", state="idle")
        else:
            self._emit("state", state="handsfree")

    def set_enabled(self, flag: bool) -> None:
        self.enabled = flag
        if not flag:
            self._events.put(("disable", None))
        log.info("enabled: %s", flag)
        if self.tray:
            self.tray.set_state("idle" if flag else "disabled")

    def request_toggle_handsfree(self) -> None:
        self._events.put(("toggle_hf", None))

    def toggle_cleanup(self) -> None:
        if self.cleaner is None:
            try:
                self.cleaner = OllamaCleaner(self.cfg.cleanup)
                self.cleaner.check()
            except (ValueError, CleanupUnavailable) as exc:
                log.error("cannot enable cleanup: %s", exc)
                self._notify(str(exc))
                self.cleaner = None
                return
        self.cfg.cleanup.enabled = not self.cfg.cleanup.enabled
        log.info("LLM cleanup: %s", "on" if self.cfg.cleanup.enabled else "off")
        self._emit("models")

    def switch_stt_model(self, name: str) -> None:
        if name == self.stt_model_name:
            return

        def _load():
            from echotrans.stt import Transcriber
            log.info("switching Whisper model to %r ...", name)
            try:
                new = Transcriber(self.cfg, model_name=name)
                new.warm_up()
            except Exception as exc:
                log.error("model switch failed: %s", exc)
                self._notify(f"Model switch failed: {exc}")
                return
            with self._stt_lock:
                self.transcriber = new
                self.stt_model_name = new.model_name
                self.stt_device_desc = f"{new.device}, {new.compute}"
            self.cfg.stt.model = name
            self._notify(f"Whisper model: {name}")
            self._emit("models", notify=None)

        threading.Thread(target=_load, name="model-switch", daemon=True).start()

    def switch_llm_model(self, name: str) -> None:
        """Switch the Ollama cleanup model (dashboard Models page)."""
        if self.cleaner is None:
            self._notify("Enable LLM cleanup first")
            return
        if name == self.cfg.cleanup.model:
            return

        def _load():
            old = self.cfg.cleanup.model
            self.cfg.cleanup.model = name
            try:
                self.cleaner.check()
                log.info("cleanup: loading %r (this pins it in memory) ...", name)
                self.cleaner.warm_up()
            except CleanupUnavailable as exc:
                self.cfg.cleanup.model = old
                log.error("LLM switch failed: %s", exc)
                self._notify(f"LLM switch failed: {exc}")
                self._emit("models")
                return
            log.info("cleanup: now using %r", name)
            self._notify(f"Cleanup LLM: {name}")
            self._emit("models")

        threading.Thread(target=_load, name="llm-switch", daemon=True).start()

    def apply_runtime_settings(self) -> None:
        """Apply dashboard-editable settings live (called after save)."""
        # hotkey rebind: replace the listener wholesale
        try:
            new_listener = HotkeyListener(
                self.cfg.hotkey.push_to_talk,
                on_ptt_start=lambda: self._events.put(("ptt_start", None)),
                on_ptt_stop=lambda: self._events.put(("ptt_stop", None)),
                on_toggle=(lambda: self._events.put(("toggle_hf", None)))
                if self.cfg.hotkey.double_tap_toggle else None,
                double_tap_window_ms=self.cfg.hotkey.double_tap_window_ms,
            )
        except ValueError as exc:
            log.error("hotkey rebind failed: %s", exc)
            self._notify(f"Hotkey rebind failed: {exc}")
            return
        self.hotkeys.stop()
        self.hotkeys = new_listener
        self.hotkeys.start()

        if self.cfg.ui.history_enabled:
            self._open_history()
        log.info("settings applied (hotkey: %s, paste: %s)",
                 self.cfg.hotkey.push_to_talk, self.cfg.inject.method)

    def quit(self) -> None:
        log.info("shutting down")
        self._running = False
        self.hotkeys.stop()
        self.audio.stop()
        self._events.put(("stop", None))
        self._jobs.put(None)
        if self.history:
            self.history.close()
        if self.tray:
            self.tray.stop()
        if self.ui_quit:
            self.ui_quit()

    # ---------- run ----------

    def run(self, use_ui: bool = True) -> None:
        # feed mic blocks from the capture queue into the audio worker inbox
        def pump():
            while self._running:
                try:
                    block = self.audio.blocks.get(timeout=0.5)
                except queue.Empty:
                    continue
                self._events.put(("audio", block))

        threading.Thread(target=pump, name="audio-pump", daemon=True).start()

        if use_ui:
            from echotrans.ui.app import run_ui
            run_ui(self)  # blocks on the Qt loop until quit
        else:
            from echotrans.tray import Tray
            self.tray = Tray(self)
            self.tray.run()  # blocks until quit


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="echotrans", description="Fully local dictation.")
    parser.add_argument("--config", default=None, help="path to config.toml")
    parser.add_argument("--check", action="store_true",
                        help="run offline diagnostics for every pipeline stage and exit")
    parser.add_argument("--no-ui", action="store_true",
                        help="headless mode: pystray icon only, no overlay/dashboard")
    parser.add_argument("--setup-models", action="store_true",
                        help="download the STT/VAD models (the only online step) and exit")
    parser.add_argument("--version", action="version", version=f"EchoTrans {__version__}")
    args = parser.parse_args(argv)

    if args.setup_models:
        # runs in its own process (also spawned by the first-run wizard);
        # setup_models drops HF_HUB_OFFLINE before touching huggingface_hub
        from echotrans import setup_models
        setup_models.run(load_config(args.config))
        print("model setup complete")
        sys.exit(0)

    cfg = load_config(args.config)
    setup_logging(cfg)

    if args.check:
        from echotrans.check import run_checks
        sys.exit(run_checks(cfg))

    if already_running():
        log.critical("another EchoTrans instance is already running — exiting. "
                     "Quit it via its tray icon (or `taskkill`) first.")
        sys.exit(1)

    log.info("EchoTrans %s — 100%% local; only permitted traffic: %s",
             __version__, cfg.cleanup.url if cfg.cleanup.enabled else "none")

    use_ui = cfg.ui.enabled and not args.no_ui
    if use_ui:
        try:
            import PySide6  # noqa: F401
        except ImportError:
            log.warning("PySide6 not installed — falling back to headless tray "
                        "(pip install PySide6-Essentials for the full UI)")
            use_ui = False

    app = EchoTransApp(cfg)
    install_ctrl_handler(app)
    if use_ui:
        app.attach_ui()

    def _start_with_ui_recovery() -> bool:
        try:
            app.start_components()
            return True
        except (FileNotFoundError, RuntimeError) as exc:
            # fresh install: models missing -> offer the download wizard
            if use_ui and "setup_models" in str(exc):
                log.warning("models missing — opening first-run setup (%s)", exc)
                from echotrans.ui.firstrun import run_first_run_dialog
                if run_first_run_dialog(cfg):
                    app.start_components()  # second failure is fatal below
                    return True
                return False
            raise

    try:
        if not _start_with_ui_recovery():
            sys.exit(1)
    except CleanupUnavailable as exc:
        log.critical("%s", exc)
        if use_ui:  # a console log is easy to miss for an installed app
            from PySide6.QtWidgets import QApplication, QMessageBox
            _qa = QApplication.instance() or QApplication(sys.argv[:1])
            QMessageBox.critical(None, "EchoTrans — Ollama needed", str(exc))
        sys.exit(1)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        log.critical("%s", exc)
        sys.exit(1)

    try:
        app.run(use_ui=use_ui)
    except KeyboardInterrupt:
        app.quit()


if __name__ == "__main__":
    main()
