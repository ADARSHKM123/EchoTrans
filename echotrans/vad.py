"""Silero VAD (v5 ONNX) via onnxruntime — no torch dependency.

Two uses:
  * trim_silence(): after a push-to-talk recording, cut leading/trailing
    silence and bail out if there was no speech at all.
  * StreamingSegmenter: in hands-free mode, split the live stream into
    utterances at pauses so Whisper gets short segments, not 30 s chunks.

The model file is fetched ONCE by `python -m echotrans.setup_models` into
models/silero_vad.onnx. Runtime never downloads anything.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
WINDOW = 512          # samples per VAD window (32 ms @ 16 kHz)
_CONTEXT = 64         # v5 keeps 64 samples of left-context between windows


class SileroVAD:
    def __init__(self, model_path: str | Path):
        import onnxruntime as ort  # deferred: keeps --check usable without it

        model_path = Path(model_path)
        if not model_path.exists():
            raise FileNotFoundError(
                f"Silero VAD model not found at {model_path}. "
                "Run:  python -m echotrans.setup_models"
            )
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 3
        self._sess = ort.InferenceSession(
            str(model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        input_names = {i.name for i in self._sess.get_inputs()}
        if "state" not in input_names:
            raise RuntimeError(
                "This looks like a Silero VAD v4 model (h/c inputs). EchoTrans "
                "needs v5 (single 'state' input). Re-run setup_models."
            )
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, _CONTEXT), dtype=np.float32)

    def prob(self, window: np.ndarray) -> float:
        """Speech probability for one float32 window of exactly 512 samples."""
        if window.shape[0] != WINDOW:
            padded = np.zeros(WINDOW, dtype=np.float32)
            padded[: window.shape[0]] = window
            window = padded
        x = np.concatenate([self._context, window[None, :]], axis=1).astype(np.float32)
        out, self._state = self._sess.run(
            ["output", "stateN"],
            {"input": x, "state": self._state, "sr": np.array(SAMPLE_RATE, dtype=np.int64)},
        )
        self._context = x[:, -_CONTEXT:]
        return float(out[0][0])


def trim_silence(
    vad: SileroVAD,
    audio: np.ndarray,
    threshold: float = 0.5,
    pad_ms: int = 150,
    min_speech_ms: int = 250,
) -> np.ndarray | None:
    """Return audio cropped to [first speech - pad, last speech + pad],
    or None if the clip contains no (or too little) speech."""
    vad.reset()
    n_windows = int(np.ceil(len(audio) / WINDOW))
    speech_idx = [
        i for i in range(n_windows)
        if vad.prob(audio[i * WINDOW : (i + 1) * WINDOW]) >= threshold
    ]
    vad.reset()
    if not speech_idx:
        return None
    if len(speech_idx) * WINDOW < min_speech_ms * SAMPLE_RATE // 1000:
        return None
    pad = pad_ms * SAMPLE_RATE // 1000
    start = max(0, speech_idx[0] * WINDOW - pad)
    end = min(len(audio), (speech_idx[-1] + 1) * WINDOW + pad)
    return audio[start:end]


class StreamingSegmenter:
    """Hands-free mode: feed() every live 512-sample block; emits complete
    utterances (as float32 arrays) to on_utterance from the same thread."""

    def __init__(
        self,
        vad: SileroVAD,
        on_utterance: Callable[[np.ndarray], None],
        threshold: float = 0.5,
        min_silence_ms: int = 600,
        min_speech_ms: int = 250,
        pad_ms: int = 150,
        max_utterance_s: int = 60,
    ):
        self.vad = vad
        self.on_utterance = on_utterance
        self.threshold = threshold
        self.exit_threshold = max(0.05, threshold - 0.15)  # hysteresis
        self.min_silence_blocks = max(1, min_silence_ms * SAMPLE_RATE // 1000 // WINDOW)
        self.min_speech_samples = min_speech_ms * SAMPLE_RATE // 1000
        self.pad_blocks = max(1, pad_ms * SAMPLE_RATE // 1000 // WINDOW)
        self.max_blocks = max_utterance_s * SAMPLE_RATE // WINDOW
        self._prepad: list[np.ndarray] = []
        self._speech: list[np.ndarray] = []
        self._silence_run = 0
        self._speech_blocks = 0
        vad.reset()

    def feed(self, block: np.ndarray) -> None:
        p = self.vad.prob(block)
        if not self._speech:
            self._prepad.append(block)
            if len(self._prepad) > self.pad_blocks:
                self._prepad.pop(0)
            if p >= self.threshold:
                self._speech = list(self._prepad)
                self._prepad = []
                self._silence_run = 0
                self._speech_blocks = 1
            return

        self._speech.append(block)
        if p >= self.threshold:
            self._speech_blocks += 1
        if p < self.exit_threshold:
            self._silence_run += 1
            if self._silence_run >= self.min_silence_blocks:
                self._emit(drop_trailing=self._silence_run - self.pad_blocks)
                return
        else:
            self._silence_run = 0
        if len(self._speech) >= self.max_blocks:
            log.warning("vad: utterance hit max length, force-splitting")
            self._emit(drop_trailing=0)

    def flush(self) -> None:
        """Emit whatever is buffered (called when hands-free is switched off)."""
        if self._speech:
            self._emit(drop_trailing=0)

    def _emit(self, drop_trailing: int) -> None:
        blocks = self._speech
        if drop_trailing > 0:
            blocks = blocks[:-drop_trailing]
        audio = np.concatenate(blocks) if blocks else np.zeros(0, dtype=np.float32)
        self._speech = []
        self._prepad = []
        self._silence_run = 0
        speech_samples = self._speech_blocks * WINDOW
        self._speech_blocks = 0
        if speech_samples < self.min_speech_samples:
            log.debug("vad: utterance too short (%d speech samples), dropped", speech_samples)
            return
        self.on_utterance(audio)
