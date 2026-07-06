"""`python -m echotrans.main --check` — offline diagnostics for every stage.

Runs with HF_HUB_OFFLINE=1 (set by main.py), so a PASS here proves each
stage works without the network. Exit code 0 = all critical stages pass.
"""
from __future__ import annotations

import sys

import numpy as np

from echotrans.config import Config

_OK = "  PASS  "
_BAD = "  FAIL  "
_WARN = "  WARN  "


def run_checks(cfg: Config) -> int:
    failed = False
    print(f"EchoTrans diagnostics (python {sys.version.split()[0]}, {sys.platform})\n")

    # 1. audio
    try:
        import sounddevice as sd
        from echotrans.audio import _resolve_device
        dev = _resolve_device(cfg.audio.device)
        info = sd.query_devices(dev, kind="input")
        print(f"{_OK}audio     input device: {info['name']!r}")
    except Exception as exc:
        print(f"{_BAD}audio     {exc}")
        failed = True

    # 2. VAD
    try:
        from echotrans.vad import WINDOW, SileroVAD
        vad = SileroVAD(cfg.resolve(cfg.vad.model_path))
        rng = np.random.default_rng(0)
        p_noise = vad.prob(rng.normal(0, 0.01, WINDOW).astype(np.float32))
        print(f"{_OK}vad       silero v5 ONNX loaded, noise prob={p_noise:.3f}")
    except Exception as exc:
        print(f"{_BAD}vad       {exc}")
        failed = True

    # 3. STT (loads from local cache ONLY)
    try:
        from echotrans.stt import Transcriber, detect_cuda, pick_model_and_device
        name, device, compute = pick_model_and_device(cfg)
        print(f"{_OK}cuda      detected={detect_cuda()} -> model {name!r} on {device} ({compute})")
        t = Transcriber(cfg)
        t.transcribe(np.zeros(8000, dtype=np.float32))
        print(f"{_OK}stt       {t.model_name!r} loaded from local cache and ran")
    except Exception as exc:
        print(f"{_BAD}stt       {exc}")
        failed = True

    # 4. Ollama cleanup
    if cfg.cleanup.enabled:
        try:
            from echotrans.cleanup import OllamaCleaner
            cleaner = OllamaCleaner(cfg.cleanup)
            cleaner.check()
            out = cleaner.clean("um so this is uh a test of the cleanup stage you know")
            print(f"{_OK}cleanup   {cfg.cleanup.model} @ {cfg.cleanup.url} -> {out!r}")
        except Exception as exc:
            print(f"{_BAD}cleanup   {exc}")
            failed = True
    else:
        print(f"{_WARN}cleanup   disabled in config — raw Whisper output will be inserted")

    # 5. clipboard round-trip
    try:
        import pyperclip
        saved = None
        try:
            saved = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy("echotrans-selftest")
        ok = pyperclip.paste() == "echotrans-selftest"
        if saved is not None:
            pyperclip.copy(saved)
        print(f"{_OK}clipboard round-trip ok" if ok else f"{_BAD}clipboard round-trip mismatch")
        failed = failed or not ok
    except Exception as exc:
        print(f"{_BAD}clipboard {exc}")
        failed = True

    # 6. hotkey spec parses
    try:
        from echotrans.hotkey import parse_combo
        parse_combo(cfg.hotkey.push_to_talk)
        print(f"{_OK}hotkey    {cfg.hotkey.push_to_talk!r} parses")
    except Exception as exc:
        print(f"{_BAD}hotkey    {exc}")
        failed = True

    print("\n" + ("SOME CHECKS FAILED" if failed else
                  "all checks passed — this ran with HF_HUB_OFFLINE=1 (no network except localhost Ollama)"))
    return 1 if failed else 0
