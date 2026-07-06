"""Stage 1: speech-to-text with faster-whisper (CTranslate2).

Offline guarantees:
  * main.py sets HF_HUB_OFFLINE=1 before this module is imported.
  * WhisperModel is created with local_files_only=True, so a missing model is
    a hard error with a pointer to setup_models — never a silent download.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

import numpy as np

from echotrans.config import Config

log = logging.getLogger(__name__)

_dlls_added = False


def _add_nvidia_dll_dirs() -> None:
    """Make pip-installed cuBLAS/cuDNN visible to CTranslate2 on Windows
    (`pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`). No-op elsewhere."""
    global _dlls_added
    if _dlls_added or sys.platform != "win32":
        return
    _dlls_added = True
    for sp in sys.path:
        nvidia = Path(sp) / "nvidia"
        if nvidia.is_dir():
            for bin_dir in nvidia.glob("*/bin"):
                try:
                    os.add_dll_directory(str(bin_dir))
                except OSError:
                    pass
                # ctranslate2 delay-loads cuBLAS/cuDNN via the classic search
                # order, which ignores add_dll_directory — PATH is what counts
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def detect_cuda() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def pick_model_and_device(cfg: Config) -> tuple[str, str, str]:
    """Returns (model_name, device, compute_type) honoring auto_gpu_upgrade."""
    s = cfg.stt
    if s.device == "cuda" or (s.device == "auto" and detect_cuda()):
        device = "cuda"
        model = s.gpu_model if s.auto_gpu_upgrade else s.model
        # plain int8 is a CPU quantization; promote for GPU
        compute = "int8_float16" if s.compute_type == "int8" else s.compute_type
    else:
        device = "cpu"
        model = s.model
        compute = s.compute_type
    return model, device, compute


class Transcriber:
    def __init__(self, cfg: Config, model_name: str | None = None):
        _add_nvidia_dll_dirs()
        from faster_whisper import WhisperModel  # deferred import (heavy)

        self.cfg = cfg
        name, device, compute = pick_model_and_device(cfg)
        if model_name:  # explicit override (tray menu)
            name = model_name
        self.model_name = name
        self.device = device
        self.compute = compute
        models_dir = str(cfg.resolve(cfg.stt.models_dir))
        log.info("stt: loading %r on %s (%s) from %s", name, device, compute, models_dir)
        t0 = time.perf_counter()

        def _load(n, dev, comp):
            return WhisperModel(
                n,
                device=dev,
                compute_type=comp,
                download_root=models_dir,
                local_files_only=True,  # NEVER fetch at runtime
            )

        try:
            self.model = _load(name, device, compute)
            if device == "cuda":
                # missing cuBLAS/cuDNN only surfaces on first inference —
                # probe now so we can fall back instead of dying mid-dictation
                list(self.model.transcribe(np.zeros(1600, dtype=np.float32),
                                           beam_size=1)[0])
        except Exception as exc:
            if "snapshot" in str(exc) or "local" in str(exc):
                raise RuntimeError(
                    f"Whisper model {name!r} is not in the local cache ({models_dir}). "
                    f"Run:  python -m echotrans.setup_models\n(original error: {exc})"
                ) from exc
            if device == "cuda":
                # CUDA present but unusable (missing cuDNN/cuBLAS is common) —
                # degrade to the CPU model instead of dying.
                log.warning("stt: CUDA unusable (%s); falling back to %r on CPU "
                            "— install cuBLAS/cuDNN for GPU speed", exc, cfg.stt.model)
                name, device, compute = cfg.stt.model, "cpu", "int8"
                self.model_name = name
                self.device = device
                self.compute = compute
                self.model = _load(name, device, compute)
            else:
                raise
        log.info("stt: model ready in %.1fs", time.perf_counter() - t0)

    def warm_up(self) -> None:
        """First inference JIT-allocates buffers; do it on 0.5 s of silence now
        so the first real dictation doesn't pay for it."""
        t0 = time.perf_counter()
        self.transcribe(np.zeros(8000, dtype=np.float32))
        log.info("stt: warm-up done in %.2fs", time.perf_counter() - t0)

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _info = self.model.transcribe(
            audio,
            language=self.cfg.stt.language or None,
            beam_size=self.cfg.stt.beam_size,
            vad_filter=False,             # we already ran Silero ourselves
            condition_on_previous_text=False,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()
