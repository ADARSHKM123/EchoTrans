"""Microphone capture: sounddevice callback stream -> queue of 512-sample blocks.

The PortAudio callback thread does nothing but copy the block into a queue;
all real work (pre-roll ring buffer, recording state, VAD) happens on the
consumer thread in main.py.
"""
from __future__ import annotations

import logging
import queue

import numpy as np
import sounddevice as sd

from echotrans.config import AudioCfg

log = logging.getLogger(__name__)


def _resolve_device(spec: str):
    """'' = default device; digits = index; anything else = name substring."""
    if not spec:
        return None
    if spec.strip().lstrip("-").isdigit():
        return int(spec)
    spec_l = spec.lower()
    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] > 0 and spec_l in dev["name"].lower():
            return idx
    raise ValueError(f"no input device matching {spec!r}")


class AudioCapture:
    """Continuously running input stream. Blocks land in .blocks as float32[512].

    The stream stays open while EchoTrans runs (opening it on demand costs
    ~100 ms of latency and clips the first word). Blocks are *discarded* by
    the consumer unless recording — audio never accumulates and never
    touches disk.
    """

    def __init__(self, cfg: AudioCfg):
        self.cfg = cfg
        self.blocks: queue.Queue = queue.Queue(maxsize=256)
        self._device = _resolve_device(cfg.device)
        self._stream: sd.InputStream | None = None
        self._overflows = 0

    def _callback(self, indata, frames, time_info, status):
        if status and status.input_overflow:
            self._overflows += 1
        try:
            # copy: sounddevice reuses the buffer
            self.blocks.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass  # consumer stalled; dropping is better than blocking PortAudio

    def start(self) -> None:
        self._stream = sd.InputStream(
            samplerate=self.cfg.sample_rate,
            blocksize=self.cfg.block_size,
            channels=1,
            dtype="float32",
            device=self._device,
            callback=self._callback,
        )
        self._stream.start()
        name = sd.query_devices(self._stream.device)["name"]
        log.info("audio: capturing from %r @ %d Hz", name, self.cfg.sample_rate)

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        if self._overflows:
            log.warning("audio: %d input overflows during session", self._overflows)


def concat(blocks: list[np.ndarray]) -> np.ndarray:
    if not blocks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(blocks).astype(np.float32, copy=False)
