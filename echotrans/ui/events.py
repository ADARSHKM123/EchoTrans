"""Thread-safe event bus: pipeline threads -> Qt main loop.

Pipeline code calls bus.emit(...) from any thread; the Qt side drains the
queue on a ~30 ms timer. No Qt imports here — the core stays importable
headless.

Event kinds:
  state      {"state": idle|recording|handsfree|transcribing|cleaning|
                        inserted|disabled|error, "detail": str}
  level      {"rms": float}                     mic level while recording
  utterance  {row fields, see history.py}       one finished dictation
  log        {"level": int, "message": str}     formatted log line
  models     {"stt": str, "llm": str}           active model names changed
"""
from __future__ import annotations

import logging
import queue
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


class EventBus:
    def __init__(self, maxsize: int = 4096):
        self._q: queue.Queue[Event] = queue.Queue(maxsize=maxsize)

    def emit(self, kind: str, **data: Any) -> None:
        try:
            self._q.put_nowait(Event(kind, data))
        except queue.Full:  # UI stalled; drop rather than block audio threads
            pass

    def drain(self, max_events: int = 512) -> list[Event]:
        out: list[Event] = []
        for _ in range(max_events):
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                break
        return out


class BusLogHandler(logging.Handler):
    """Mirrors log records onto the bus so the dashboard Logs page sees them."""

    def __init__(self, bus: EventBus, level: int = logging.INFO):
        super().__init__(level)
        self.bus = bus
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                                            datefmt="%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bus.emit("log", level=record.levelno, message=self.format(record))
        except Exception:
            pass
