"""One-time model download:  python -m echotrans.setup_models

This is the ONLY part of EchoTrans that touches the internet. It fetches:
  1. Silero VAD v5 ONNX (~2 MB)   -> models/silero_vad.onnx
  2. The configured faster-whisper model (+ GPU model if CUDA is present)
     into models/ via huggingface_hub.

After this completes you can run EchoTrans with the network disabled forever;
runtime loads use local_files_only=True and HF_HUB_OFFLINE=1.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

# Explicitly allow network *in this script only*.
os.environ.pop("HF_HUB_OFFLINE", None)
os.environ.pop("TRANSFORMERS_OFFLINE", None)

from echotrans.config import load_config

SILERO_URL = (
    "https://raw.githubusercontent.com/snakers4/silero-vad/"
    "v5.1.2/src/silero_vad/data/silero_vad.onnx"
)


def fetch_silero(models_dir: Path, force: bool = False) -> None:
    dest = models_dir / "silero_vad.onnx"
    if dest.exists() and not force:
        print(f"[skip] {dest} already present")
        return
    print(f"[get ] Silero VAD v5 ONNX -> {dest}")
    tmp = dest.with_suffix(".onnx.part")
    urllib.request.urlretrieve(SILERO_URL, tmp)
    tmp.replace(dest)
    sha = hashlib.sha256(dest.read_bytes()).hexdigest()
    print(f"[ ok ] {dest.stat().st_size:,} bytes  sha256={sha[:16]}…")


def fetch_whisper(model_name: str, models_dir: Path) -> None:
    from faster_whisper.utils import download_model
    print(f"[get ] faster-whisper model {model_name!r} -> {models_dir}")
    download_model(model_name, cache_dir=str(models_dir))
    print(f"[ ok ] {model_name} cached")


def run(cfg, stt_model: str | None = None, force: bool = False) -> None:
    """Fetch everything the config needs. Raises on failure."""
    models_dir = cfg.resolve(cfg.stt.models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    fetch_silero(models_dir, force=force)

    if stt_model:
        fetch_whisper(stt_model, models_dir)
    else:
        fetch_whisper(cfg.stt.model, models_dir)
        try:
            from echotrans.stt import detect_cuda
            if cfg.stt.auto_gpu_upgrade and detect_cuda():
                fetch_whisper(cfg.stt.gpu_model, models_dir)
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Download EchoTrans models (one time).")
    parser.add_argument("--config", default=None)
    parser.add_argument("--stt-model", default=None,
                        help="override which Whisper model to fetch (e.g. tiny)")
    parser.add_argument("--force", action="store_true", help="re-download even if cached")
    args = parser.parse_args()

    cfg = load_config(args.config)
    run(cfg, stt_model=args.stt_model, force=args.force)

    print("\nDone. Also make sure the Ollama model is pulled:")
    print(f"    ollama pull {cfg.cleanup.model}")
    print("\nFrom now on EchoTrans needs no network. Verify with:")
    print("    python -m echotrans.main --check   (works with Wi-Fi off)")
    sys.exit(0)


if __name__ == "__main__":
    main()
