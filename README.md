# Whisper Flow

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://python.org)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6.svg)](https://microsoft.com/windows)
[![Engine: faster-whisper](https://img.shields.io/badge/Engine-faster--whisper%20(CTranslate2)-orange.svg)](https://github.com/SYSTRAN/faster-whisper)
[![Cloud Engine: Groq](https://img.shields.io/badge/Cloud%20Engine-Groq%20API%20(Optional)-purple.svg)](https://groq.com)

A minimal, Wispr Flow–inspired voice dictation utility for Windows featuring a bottom-center dark obsidian waveform pill that stays completely hidden until triggered, remappable mouse/keyboard triggers with Win32 input suppression, bilingual **Hinglish (Hindi + English)** transcription, universal spoken symbols & custom regex rules, and instant paste into any app.

---

## Highlights

- **Ultra-Minimal Floating Pill (`96×30px`)**: Completely hidden when idle (never pops up on text boxes). Appears centered at the bottom of your active monitor only while recording/transcribing/pasting, with live waveform bars, hover-only cancel `×`, and global `Esc`-to-cancel.
- **Universal Mouse & Keyboard Triggers + Input Suppression**:
  - Bind **Mouse Button 3 (Middle)**, **Mouse 4 (Back)**, **Mouse 5 (Forward)**, any single key, or any modifier+key combo in 1 click inside Preferences.
  - Supports **Wispr Hybrid** (hold to talk / double-tap to lock hands-free), **Hold-to-Talk**, and **Toggle** modes.
  - Automatically suppresses the bound mouse/keyboard button while active so Middle Click never triggers browser auto-scroll and Side Buttons never trigger Browser Back/Forward.
- **Two Clean Speech Styles**:
  - **Professional**: Clean capitalization, punctuation, and structured prose.
  - **Casual**: Strictly lowercase conversational chat with zero trailing full stops or formal commas — even across long paragraphs — while preserving acronyms, URLs, numbers, and dictated symbols.
  - Optional **App-Aware Auto-Switch** (Casual in Discord/Slack/WhatsApp, Professional in Docs/Email/IDEs).
- **True Bilingual Hinglish**:
  - Uses Groq **`whisper-large-v3`** with bilingual verbatim priming + Stage 2 LLM Romanizer (with automatic 429 fallback and offline `FastDevanagariRomanizer` fallback) so Hindi speech becomes natural Romanized Hinglish instead of being translated into English.
- **Spoken Symbols & Custom Regex Pattern Engine**:
  - Balanced smart spoken symbols (`open/close parenthesis`, `in parentheses ...`, `asterisk`/`asterix`, `brackets`, `braces`, `quotes`, `colon`, `hashtag`, `at sign`, `new line`, `new paragraph`) plus deep verbal filler, stutter loop, and retraction cutting (`no wait`, `nahi wait`, `scratch that`).
  - Editable **Custom Regex Rules** and a **Live Regex Sandbox** built directly into Preferences.
- **Instant Preferences (<40ms)**:
  - Open Preferences via **System Tray left-click**, **`Ctrl + Alt + ,`**, or re-launching the Desktop shortcut. Asynchronous PortAudio pre-warming eliminates cold-open lag.

---

## Transcription & Privacy Modes

1. **Groq Cloud Mode (Recommended / 0% CPU & GPU)**:
   - Stage 1: Groq `whisper-large-v3` (Hinglish) or `whisper-large-v3-turbo` (English-only).
   - Stage 2: Groq LLM Romanizer & Stylist (`qwen/qwen3.8-27b` with automatic fallback to `openai/gpt-oss-20b` / `openai/gpt-oss-120b`).
   - Audio and text leave your machine only when Groq Cloud mode is active with an API key configured in Preferences.

2. **Local CPU Mode (100% Offline)**:
   - Uses `faster-whisper` (`int8`, CTranslate2) + instant CPU `FastDevanagariRomanizer` + deterministic pattern/style engine.
   - Zero cloud calls; zero data leaves your machine.

---

## Build the Standalone `.exe` (No Command Prompt)

1. Download or clone the repository.
2. Double-click **`Build_WhisperFlow.bat`**.
3. The standalone executable is built into `WhisperFlow_App\WhisperFlow.exe`, with Desktop, Start Menu (Windows Search), and App Paths shortcuts created automatically.

---

## Run from Source (Developers)

```bash
git clone https://github.com/Morpheus-233/whisper-flow.git
cd whisper-flow
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

### Run Tests

```bash
pytest
```

---

## Configuration & Storage

When running the standalone executable, user preferences and logs are stored in `%APPDATA%\WhisperFlow\`:
- `config.json` — Triggers, engine mode, language mode, API key, microphone selection, and symbol/cleanup toggles.
- `voice_profile.json` — Active style (`professional` / `casual`), custom vocabulary, phonetic replacements, and custom regex rules.
- `logs\app.log` — Diagnostic logs with automatic API key redaction.

---

## Project Structure

```text
whisper-flow/
├── assets/                      # App icons
├── data/                        # Acoustic calibration sentences
├── tests/                       # Unit and integration test suite
├── ui/
│   ├── floating_widget.py       # Minimal bottom-center obsidian waveform pill
│   ├── settings_dialog.py       # 4-tab Preferences modal + Live Regex Sandbox
│   ├── theme_helper.py          # Windows DWM dark title bar styling
│   └── voice_training_dialog.py # Acoustic calibration wizard
├── app.py                       # Entry point, tray icon, single-instance IPC, pipeline
├── audio_engine.py              # Sounddevice recording + async PortAudio caching
├── calibration_engine.py        # Acoustic & phonetic calibration helpers
├── config.py                    # Configuration loader & %APPDATA% persistence
├── input_trigger.py             # Global Win32 mouse/keyboard hooks, suppression & Hybrid/Hold/Toggle
├── paster.py                    # Instant focus-preserving clipboard paste
├── pattern_engine.py            # Universal spoken symbols, deep cleanup & custom regex engine
├── style_engine.py              # Professional/Casual styling & Hinglish Romanizer
├── text_cleaner.py              # Speech cleaning & Casual formatter
├── voice_profile.py             # Personal dictionary, phonetic memory & regex rules
├── whisper_engine.py            # Groq Cloud & local faster-whisper Stage 1 engine
├── Build_WhisperFlow.bat        # One-click standalone builder
├── build_gui.py                 # Standalone build GUI/CLI
├── create_desktop_shortcut.py   # Desktop, Start Menu & App Paths registration
├── WhisperFlow.spec             # PyInstaller specification
└── requirements.txt
```

---

## License

This project is licensed under the [MIT License](LICENSE).
