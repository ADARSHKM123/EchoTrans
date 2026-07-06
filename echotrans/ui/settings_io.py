"""Persist dashboard settings to settings.user.toml.

config.toml stays the hand-edited, commented file; the dashboard writes a
small overlay file next to it that wins on load. Deleting the file resets
everything to config.toml values.
"""
from __future__ import annotations

import logging
from pathlib import Path

from echotrans.config import Config

log = logging.getLogger(__name__)

USER_FILE = "settings.user.toml"


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_user_settings(cfg: Config) -> Path:
    """Write only the keys the dashboard can change."""
    sections: dict[str, dict] = {
        "hotkey": {
            "push_to_talk": cfg.hotkey.push_to_talk,
            "double_tap_toggle": cfg.hotkey.double_tap_toggle,
        },
        "inject": {
            "method": cfg.inject.method,
            "paste_delay_ms": cfg.inject.paste_delay_ms,
            "restore_delay_ms": cfg.inject.restore_delay_ms,
        },
        "cleanup": {
            "model": cfg.cleanup.model,
            "enabled": cfg.cleanup.enabled,
            "skip_below_words": cfg.cleanup.skip_below_words,
            "on_error": cfg.cleanup.on_error,
        },
        "stt": {
            "model": cfg.stt.model,
        },
        "ui": {
            "show_overlay": cfg.ui.show_overlay,
            "history_enabled": cfg.ui.history_enabled,
        },
    }
    lines = ["# Written by the EchoTrans dashboard. Overrides config.toml.",
             "# Delete this file to fall back to config.toml defaults.", ""]
    for section, kv in sections.items():
        lines.append(f"[{section}]")
        for k, v in kv.items():
            lines.append(f"{k} = {_toml_value(v)}")
        lines.append("")
    path = cfg.base_dir / USER_FILE
    path.write_text("\n".join(lines), encoding="utf-8")
    log.info("settings saved to %s", path)
    return path
