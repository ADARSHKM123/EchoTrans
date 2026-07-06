"""Stage 2: LLM cleanup via LOCAL Ollama only.

Privacy contract:
  * The configured URL must resolve to localhost/127.0.0.1/::1 — anything
    else raises at startup. There is no cloud fallback of any kind.
  * Uses stdlib urllib (no third-party HTTP lib, easy to audit).
  * keep_alive=-1 keeps the model resident so per-utterance latency is
    just inference, not model load.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from echotrans.config import CleanupCfg

log = logging.getLogger(__name__)

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Few-shot pairs sent before the real transcript. Small models treat a bare
# user message as something to ANSWER; the question/request examples teach
# them to return cleaned text instead of a reply. Each user turn also repeats
# the task (_USER_TEMPLATE) — a 3B model needs the reminder every time.
_FEW_SHOT = [
    ("um so i was thinking uh maybe we could you know push the deadline",
     "I was thinking maybe we could push the deadline."),
    ("what time is the meeting tomorrow",
     "What time is the meeting tomorrow?"),
    ("can you send me the uh quarterly report please",
     "Can you send me the quarterly report, please?"),
]

_USER_TEMPLATE = (
    "Clean up this dictation transcript. Output only the cleaned text, "
    "never an answer or a reply.\n\nTranscript: {text}"
)


class CleanupUnavailable(RuntimeError):
    pass


class OllamaCleaner:
    def __init__(self, cfg: CleanupCfg):
        self.cfg = cfg
        host = urlparse(cfg.url).hostname
        if host not in _LOCAL_HOSTS:
            raise ValueError(
                f"[cleanup].url host is {host!r} — EchoTrans only talks to "
                f"localhost. Refusing to start."
            )
        self.base = cfg.url.rstrip("/")

    def _post(self, path: str, payload: dict, timeout: float) -> dict:
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def check(self) -> None:
        """Hard-fail probe: Ollama reachable AND the model is pulled."""
        try:
            with urllib.request.urlopen(self.base + "/api/tags", timeout=3) as resp:
                tags = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError) as exc:
            raise CleanupUnavailable(
                f"Ollama is not reachable at {self.base}. Start it (`ollama serve` "
                f"or the desktop app) or set [cleanup].enabled = false. ({exc})"
            ) from exc
        names = {m.get("name", "") for m in tags.get("models", [])}
        want = self.cfg.model
        if want not in names and f"{want}:latest" not in names:
            raise CleanupUnavailable(
                f"Ollama is running but model {want!r} is not pulled. "
                f"Run:  ollama pull {want}"
            )

    def list_models(self) -> list[dict]:
        """All models present in the local Ollama store (name, size, family...).
        Raises CleanupUnavailable if the server is down."""
        try:
            with urllib.request.urlopen(self.base + "/api/tags", timeout=3) as resp:
                tags = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError) as exc:
            raise CleanupUnavailable(f"Ollama is not reachable at {self.base} ({exc})") from exc
        out = []
        for m in tags.get("models", []):
            details = m.get("details") or {}
            out.append({
                "name": m.get("name", ""),
                "size_gb": round((m.get("size") or 0) / 1e9, 2),
                "family": details.get("family", ""),
                "parameters": details.get("parameter_size", ""),
                "quant": details.get("quantization_level", ""),
                "modified": (m.get("modified_at") or "")[:10],
            })
        return sorted(out, key=lambda d: d["name"])

    def server_version(self) -> str:
        try:
            with urllib.request.urlopen(self.base + "/api/version", timeout=2) as resp:
                return json.loads(resp.read().decode("utf-8")).get("version", "?")
        except (urllib.error.URLError, OSError):
            return ""

    def warm_up(self) -> None:
        """Empty-prompt generate = documented Ollama idiom to load a model
        into memory; keep_alive=-1 pins it there."""
        t0 = time.perf_counter()
        self._post(
            "/api/generate",
            {"model": self.cfg.model, "keep_alive": self.cfg.keep_alive},
            timeout=max(self.cfg.timeout_s, 120),  # first load can be slow
        )
        log.info("cleanup: %s resident in %.1fs (keep_alive=%s)",
                 self.cfg.model, time.perf_counter() - t0, self.cfg.keep_alive)

    def should_skip(self, text: str) -> bool:
        n = self.cfg.skip_below_words
        return n > 0 and len(text.split()) < n

    def clean(self, text: str) -> str:
        messages = [{"role": "system", "content": self.cfg.system_prompt}]
        for raw, cleaned in _FEW_SHOT:
            messages.append({"role": "user", "content": _USER_TEMPLATE.format(text=raw)})
            messages.append({"role": "assistant", "content": cleaned})
        messages.append({"role": "user", "content": _USER_TEMPLATE.format(text=text)})
        payload = {
            "model": self.cfg.model,
            "stream": False,
            "keep_alive": self.cfg.keep_alive,
            "options": {"temperature": self.cfg.temperature},
            "messages": messages,
        }
        try:
            resp = self._post("/api/chat", payload, timeout=self.cfg.timeout_s)
        except (urllib.error.URLError, OSError) as exc:
            raise CleanupUnavailable(f"Ollama request failed: {exc}") from exc
        out = (resp.get("message") or {}).get("content", "").strip()
        # Small models occasionally wrap output in quotes/fences; unwrap.
        if out.startswith("```") and out.endswith("```"):
            out = out.strip("`").strip()
        if len(out) > 2 and out[0] == out[-1] == '"' and '"' not in text:
            out = out[1:-1]
        # Cleanup only ever removes fillers, so output must not outgrow the
        # input. If it did, the model answered/embellished — keep the raw text.
        if len(out) > len(text) + 40:
            log.warning("cleanup: output grew %d -> %d chars (model replied "
                        "instead of cleaning?) — using raw transcript",
                        len(text), len(out))
            return text
        return out if out else text
