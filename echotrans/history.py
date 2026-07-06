"""Local dictation history + stats (SQLite, 100% on-disk-local).

Privacy: this file lives next to config.toml, is never transmitted anywhere,
can be cleared from the dashboard, and the whole feature turns off with
[ui].history_enabled = false (then nothing is ever written).
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS utterances (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,          -- unix seconds
    raw       TEXT NOT NULL,          -- whisper output
    cleaned   TEXT NOT NULL,          -- inserted text (== raw if LLM skipped)
    duration  REAL NOT NULL,          -- seconds of audio
    stt_ms    REAL NOT NULL,
    llm_ms    REAL NOT NULL,          -- 0 when skipped
    total_ms  REAL NOT NULL,
    app       TEXT NOT NULL DEFAULT '',
    llm_used  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_utt_ts ON utterances(ts DESC);
"""


class History:
    def __init__(self, db_path: str | Path):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def add(self, raw: str, cleaned: str, duration: float, stt_ms: float,
            llm_ms: float, total_ms: float, app: str, llm_used: bool) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO utterances (ts, raw, cleaned, duration, stt_ms, "
                "llm_ms, total_ms, app, llm_used) VALUES (?,?,?,?,?,?,?,?,?)",
                (time.time(), raw, cleaned, duration, stt_ms, llm_ms,
                 total_ms, app, int(llm_used)),
            )
            self._conn.commit()

    def recent(self, limit: int = 500, search: str = "") -> list[sqlite3.Row]:
        with self._lock:
            self._conn.row_factory = sqlite3.Row
            if search:
                cur = self._conn.execute(
                    "SELECT * FROM utterances WHERE cleaned LIKE ? OR raw LIKE ? "
                    "ORDER BY ts DESC LIMIT ?",
                    (f"%{search}%", f"%{search}%", limit),
                )
            else:
                cur = self._conn.execute(
                    "SELECT * FROM utterances ORDER BY ts DESC LIMIT ?", (limit,))
            return cur.fetchall()

    def delete(self, row_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM utterances WHERE id = ?", (row_id,))
            self._conn.commit()

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM utterances")
            self._conn.commit()

    def stats(self) -> dict:
        with self._lock:
            self._conn.row_factory = sqlite3.Row
            total = self._conn.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(duration),0) dur, "
                "COALESCE(AVG(stt_ms),0) stt, "
                "COALESCE(AVG(CASE WHEN llm_used=1 THEN llm_ms END),0) llm "
                "FROM utterances").fetchone()
            words = self._conn.execute(
                "SELECT COALESCE(SUM(LENGTH(cleaned) - LENGTH(REPLACE(cleaned,' ',''))+1),0) w "
                "FROM utterances WHERE cleaned != ''").fetchone()
            day_ago = time.time() - 86400
            today = self._conn.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(LENGTH(cleaned) - "
                "LENGTH(REPLACE(cleaned,' ',''))+1),0) w FROM utterances "
                "WHERE ts > ? AND cleaned != ''", (day_ago,)).fetchone()
        total_words = int(words["w"])
        minutes = total["dur"] / 60 if total["dur"] else 0
        return {
            "utterances": int(total["n"]),
            "words": total_words,
            "audio_seconds": float(total["dur"]),
            "wpm": (total_words / minutes) if minutes > 0 else 0.0,
            "avg_stt_ms": float(total["stt"]),
            "avg_llm_ms": float(total["llm"]),
            "today_utterances": int(today["n"]),
            "today_words": int(today["w"]),
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
