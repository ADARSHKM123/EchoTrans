# EchoTrans

Fully-local, 100% offline dictation for Windows — a privacy-first local
alternative to cloud dictation tools like Wispr Flow and Otter. Hold a
hotkey, speak, and clean text appears at your cursor.

**No audio, text, or telemetry ever leaves the machine.** The only network
traffic at runtime is HTTP to `localhost:11434` (your own Ollama), and
EchoTrans refuses to start if that URL points anywhere else.

![EchoTrans dashboard](website/assets/app-home.png)

<p align="center">
  <img src="website/assets/pill-recording.png" height="42" alt="recording">
  &nbsp;<img src="website/assets/pill-transcribing.png" height="42" alt="transcribing">
  &nbsp;<img src="website/assets/pill-inserted.png" height="42" alt="inserted">
  <br><em>The bottom-center status pill: recording → transcribing → inserted.</em>
</p>

## Install

Grab **EchoTrans-Setup.exe** from the latest GitHub Release (the installer is
not kept in git). First launch opens a one-time wizard that downloads the
speech models — the only moment the app ever touches the internet. You also
need [Ollama](https://ollama.com) with the cleanup model:
`winget install Ollama.Ollama` then `ollama pull llama3.2:3b`.

Prefer source? See [Setup](#setup-windows-11) below.

## The desktop app

- **Bottom-center status pill** (Wispr-Flow style): grey idle hint → live
  waveform while you speak → "Transcribing / Polishing" → green "✓ Inserted".
  Always on top, never steals focus. Click it to open the dashboard.
- **Dashboard** (tray icon or pill click): live status + lifetime stats
  (words, WPM, per-stage latency), searchable **History** of every dictation
  (local SQLite, exportable, one-click wipe), **Models** page that lists every
  Whisper size and every Ollama model on your machine with one-click
  switching, live **Logs**, and **Settings** (hotkey, paste method, overlay,
  history on/off) saved to `settings.user.toml`.
- `--no-ui` runs the original headless tray-only mode.
- **Website**: `website/` contains the landing page (open `index.html` or
  serve the folder); the installer lands in `website/dist/`.

## Architecture

Two-stage pipeline, mirroring Wispr Flow's real design (local ASR → local LLM
rewrite — it is *not* "Whisper with extra steps"):

```
mic (sounddevice, 16 kHz mono)
 └─> Silero VAD v5 (ONNX, onnxruntime — no torch)
      └─> faster-whisper (CTranslate2, int8)          [stage 1: what you said]
           └─> Ollama llama3.2:3b, keep_alive=-1      [stage 2: punctuation,
                └─> clipboard paste at cursor           filler removal, cleanup]
```

| Module | Job |
|---|---|
| `echotrans/audio.py` | mic capture, 512-sample blocks into a queue, pre-roll ring buffer |
| `echotrans/vad.py` | Silero VAD: trim PTT clips, segment hands-free speech at pauses |
| `echotrans/stt.py` | faster-whisper; CPU=`small`, auto-upgrades to `distil-large-v3` on CUDA |
| `echotrans/cleanup.py` | Ollama chat call, localhost-only, hard-fails — never any cloud |
| `echotrans/inject.py` | clipboard save → paste → restore; Shift+Insert & type-out fallbacks |
| `echotrans/hotkey.py` | pynput global listener: hold Ctrl+Win = talk, double-tap = hands-free |
| `echotrans/tray.py` | pystray icon: enable/disable, hands-free, cleanup, model picker, quit |
| `echotrans/main.py` | orchestration, threading, `--check` diagnostics |

## Setup (Windows 11)

Requires **Python 3.11+** (3.12 recommended — some wheels lag on 3.14) and
[Ollama](https://ollama.com) installed locally.

```powershell
cd EchoTrans
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# one-time downloads (the ONLY step that uses the internet)
python -m echotrans.setup_models          # Silero VAD + Whisper model(s)
ollama pull llama3.2:3b                   # the cleanup LLM

# verify every stage
python -m echotrans.main --check

# run
python -m echotrans.main
```

PortAudio ships inside the `sounddevice` wheel on Windows and macOS. On Linux
you'd need `sudo apt install libportaudio2` (and an input group/permission for
global hotkeys).

## Usage

- **Hold `Ctrl+Win`**, speak, release → text is transcribed, cleaned, and
  pasted into whatever window has focus (focus is never stolen).
- **Double-tap `Ctrl+Win`** → hands-free mode: VAD splits your speech into
  utterances at pauses and inserts each one; double-tap again to stop.
- Tray icon: grey = idle, green = recording, crossed = disabled. Menu lets you
  toggle EchoTrans, hands-free, LLM cleanup, pick the Whisper model, and quit.

Everything is configurable in [`config.toml`](config.toml): hotkeys, STT
model, Ollama model, cleanup on/off + skip-threshold for short utterances,
paste method/delay, per-app paste overrides, logging.

## Proving it's offline

1. Run `python -m echotrans.setup_models` and `ollama pull llama3.2:3b` once.
2. Turn on **airplane mode** (or disable your network adapter).
3. `python -m echotrans.main --check` → everything still passes; dictation
   still works. Localhost traffic to Ollama does not use the network adapter.

Belt-and-suspenders guarantees baked into the code:

- `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1` are set before faster-whisper
  is even imported, and models load with `local_files_only=True` — a missing
  model is a loud error, never a silent download.
- `cleanup.py` validates that the Ollama host is `localhost`/`127.0.0.1`/`::1`
  and raises otherwise. There is no cloud fallback code path at all.
- The LLM stage uses stdlib `urllib` only — grep the source: `requests`,
  websockets, or any SDK never appear.
- Optional firewall proof: `New-NetFirewallRule -DisplayName "EchoTrans block" -Direction Outbound -Program "<path>\.venv\Scripts\python.exe" -Action Block`
  — dictation keeps working because loopback isn't routed through the adapter.

## Latency notes

- Whisper stays loaded for the whole session and is warmed at startup.
- Ollama is warmed at startup with `keep_alive: -1`, so the model stays
  resident in RAM/VRAM — per-utterance cost is inference only.
- Hands-free mode transcribes each utterance as soon as you pause; nothing
  waits for 30-second chunks.
- `[cleanup].skip_below_words = 4` skips the LLM entirely for very short
  utterances ("yes", "sounds good") for snappier inserts.
- CPU `small` is a good accuracy/speed default; with an NVIDIA GPU EchoTrans
  auto-switches to `distil-large-v3`. That needs cuBLAS + cuDNN 9 — easiest
  install is `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` in the venv;
  EchoTrans finds those DLLs automatically. If CUDA is present but broken,
  EchoTrans logs a warning and falls back to the CPU model instead of dying.

## Windows gotchas & known limitations

- **Elevated apps**: Windows blocks synthetic input from a non-elevated
  process into an admin window. To dictate into an elevated terminal/editor,
  run EchoTrans **as administrator**. EchoTrans logs a note at startup when
  it is not elevated; it will not silently fail elsewhere.
- **Clipboard restore is text-only**: `pyperclip` can save/restore text, but
  if your clipboard held an image or files, that content is lost after a
  paste-injection. Use `[inject].method = "type"` if that matters to you.
- **Clipboard history**: if Windows clipboard history (`Win+V`) is on, your
  dictated text will appear in it (that's the OS, still local). Disable
  clipboard history if you dictate sensitive text.
- **Terminals**: some consoles ignore `Ctrl+V`; map them to Shift+Insert in
  `[inject.app_overrides]` (example in config.toml), or use `"type"`.
- **Hotkey = Ctrl+Win**: releasing slowly then pressing other keys is fine —
  injection happens after STT (~a second), by which point the keys are up.
  If you rebind, prefer modifier-only combos; they can't collide with typing.
- **Privacy of logs**: transcript text is only logged when `log_text = true`
  AND level is `DEBUG`. Default logs contain timings and lengths only.

## Packaging

```powershell
# 1) one-dir bundle -> dist\EchoTrans\
.venv\Scripts\pyinstaller --noconfirm -n EchoTrans -w -i packaging\echotrans.ico `
  --collect-all faster_whisper --collect-all pystray `
  --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 `
  --exclude-module nvidia --exclude-module torch --add-data "config.toml;." run.py

# 2) installer -> website\dist\EchoTrans-Setup.exe
iscc packaging\EchoTrans.iss
```

Models are NOT bundled: on first launch the app shows a one-time setup wizard
that downloads them (the only online step), then never touches the network
again. Installed builds keep config/models/history in `%LOCALAPPDATA%\EchoTrans`
(user-writable; kept on uninstall because it may contain dictation history).
Ollama itself is a separate install (`winget install Ollama.Ollama`) — the
wizard and error dialogs point users at it. Unsigned exes may trip SmartScreen;
"More info → Run anyway", or sign the binary for distribution.

## Releasing

`website/dist/EchoTrans-Setup.exe` (built by `iscc packaging/EchoTrans.iss`)
is ~82 MB and deliberately not committed. To ship: attach it to a GitHub
Release and point the landing page's download button (`#dl-btn` in
`website/index.html`) at the release URL.

## License

MIT — see [LICENSE](LICENSE).

Asset notes: the dashboard screenshots contain fabricated demo data only; the
three hero videos in `website/assets/` were AI-generated for this project;
the "logo strip" on the landing page uses plain text app names, no
third-party brand assets.

## Credits / prior art

- [RealtimeSTT](https://github.com/KoljaB/RealtimeSTT) — the reference for the
  capture → VAD → faster-whisper loop. EchoTrans reimplements a smaller
  version of it (~200 lines) to avoid its torch dependency and webrtcvad
  pin; if you outgrow this loop (streaming partials, wake words), switching
  the front-end to RealtimeSTT is a clean swap.
- [Handy](https://github.com/cjpais/handy) — reference for
  clipboard-paste-with-restore injection.
- [Silero VAD](https://github.com/snakers4/silero-vad), MIT-licensed ONNX model.
- Ollama has no STT endpoint (open feature request), which is why Whisper
  runs in-process here and only cleanup goes through Ollama.
