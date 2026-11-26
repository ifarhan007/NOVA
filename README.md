# NOVA — Local Intelligence

A fully local AI assistant that controls your Windows PC by **voice**, **hand gestures** and **text**, with a futuristic HUD interface. Everything runs on your machine: no cloud, no API keys.

## Requirements

* Windows 10 or 11, 6 GB RAM or more (8 GB+ recommended), a microphone. A webcam is optional (for gestures).
* [Ollama](https://ollama.com) for the AI brain (`qwen3:1.7b`, about 1.4 GB).

## Install and start

```powershell
git clone <this repository> NOVA
cd NOVA
powershell -ExecutionPolicy Bypass -File setup.ps1
```

`setup.ps1` creates the Python environment and downloads the offline models (about 1.5 GB: the speech recogniser, natural voices, Whisper, the hand tracker and the brain). Then double-click **`NOVA.bat`**. On a new PC, `NOVA.bat` runs the setup by itself.

Your own data (settings, memories, journal, learned skills) lives in `data\` and is never uploaded: it is excluded by `.gitignore`.

## Voice

* **Hearing:** Vosk listens all the time for "Nova". When you stop talking, **Whisper** re-reads the recording for accurate text. You can choose Accurate, Faster or Basic under Config → Hearing.
* **Speaking:** **Piper** neural voices (Alan, British; Amy, American) with the Windows voices as a fallback. Each sentence is spoken while the next one is being written.

## Sees your screen, finds your files, works from your phone

* **Screen reading:** "what does this error say?", "read this", "summarise this page". NOVA reads the window you were using with the OCR built into Windows (offline), even when NOVA is in front of it, then answers from the real text.
* **Instant file search:** "where is my resume?", "find the photos I took this week", "open the project report pdf". NOVA keeps a small index of file *names* (never contents) for your user folders and other drives. It's built at idle priority, refreshed every 2 hours, and answers in about 20 ms.
* **Phone remote:** Config → Phone remote → on. On your phone (same Wi-Fi), open the address NOVA shows and enter the PIN. You can type commands, see replies, approve or decline risky actions, and use quick buttons for volume, media and lock. It's off by default, answers only devices on your home network, needs a PIN, and locks out a device after 5 wrong PINs. "New PIN" signs out all phones. Traffic is plain HTTP inside your home network, so only use it on networks you trust.

## Light on resources

On a 6 GB PC, NOVA's locked memory is about 2.3 GB, mostly the AI model. The model's weights are file-backed, so Windows can reclaim them instantly. The voice unloads after 3 quiet minutes. The window hands its memory back when minimized, and pauses decorative animations while you're in another app. To see per-part numbers, run `tests\ram_report.py` and `tests\cpu_report.py`.

## Talking to NOVA

| How | What to do |
|---|---|
| Voice | Say **"Nova, open Chrome"**, or say "Nova", pause, then give the command |
| Mic button / `Ctrl+Space` | Listen for the next sentence without the wake word |
| Text | Type in the bar at the bottom and press Enter |
| Gesture | ✋ hold an open palm to wake NOVA (needs a webcam) |
| Stop talking | ■ button or `Esc` |

## What it can do (about 50 tools)

* **Apps**: open or close any installed app, focus/minimise/maximise/close windows, switch windows, show desktop
* **Audio/display**: volume, mute, brightness, media play/pause/next/previous
* **Files**: open, list, search, create files and folders, copy, move, delete (to the Recycle Bin), empty the Recycle Bin, clean temp files
* **Web**: Google search, YouTube, open any site
* **System**: CPU/RAM/disk/battery status, processes, lock, sleep, restart, shut down (and cancel), Windows Settings pages
* **Input**: type text, press shortcuts, click, scroll, clipboard, screenshots (saved to `Pictures\NOVA`)
* **Timers & reminders**: spoken and shown as a pop-up
* **Anything else**: runs a PowerShell command (always asks first)

**Safety:** deleting, moving files, ending processes, power actions and raw commands ask for confirmation first. Answer with **yes/no** (spoken or typed) or the dialog buttons. You can turn this off in Settings.

## Example commands

```
open spotify and set volume to 40
search best gaming laptops 2026
play lofi beats on youtube
remind me to drink water in 20 minutes
what's using my memory?           (AI answers using tools)
create a folder called Projects on the desktop
close chrome
take a screenshot
shut down the pc                  (asks first; "cancel shutdown" within 10 s)
```

## Gestures (webcam)

Turn on with the ✋ button.

| Gesture | Action |
|---|---|
| ☝ Point (index finger) | Move the cursor |
| 🤏 Pinch thumb + index | Click (pinch twice for a double-click) |
| ✌ Two fingers up, move up/down | Scroll |
| ✋ Hold open palm ~1 s | Wake NOVA (listen) |
| ✋ Swipe palm left/right | Previous/next window |
| ✊ Hold fist ~1 s | Play/pause media |
| 👍 / 👎 Hold | Volume up / down |

## How it works

```
 voice (Vosk wake word → Whisper) ─┐
 gestures (MediaPipe) ─────────────┼─► core ─► instant command parser ──► tools (actions.py) ─► Windows
 text (UI) ────────────────────────┘     │                                   ▲
                                         └─► local LLM (Qwen3 via Ollama) ── tool calls┘
 replies ─► UI (pywebview HUD) + speech (Piper neural voice, Windows SAPI fallback)
```

* `nova/intents.py`: an instant pattern parser for common commands (responds in milliseconds, no AI needed)
* `nova/brain.py`: the local LLM with an agent loop. **Built-in** engine (GGUF via llama.cpp, GPU via Vulkan) or **Ollama**
* `nova/actions.py`: every PC-control tool
* `nova/voice.py`: offline speech recognition plus text-to-speech
* `nova/gestures.py`: webcam hand tracking
* `ui/`: the HUD (HTML/CSS/JS in a native window via WebView2)

## What makes it smart (v2)

* **Brain:** Qwen3 1.7B (via Ollama). On a 10-task benchmark (`tests\brain_bench.py`) it scores 7/10, versus 3/10 for the original Qwen2.5 1.5B, which often *pretended* to act.
* **Knows when to use tools:** facts → `lookup` (Wikipedia/DuckDuckGo), math → `calculate` (exact), `weather`, long-term `remember`/`forget`/`memories`, and `screen_context` (your active window and selected text).
* **Deep reasoning:** "why / explain / solve / plan / compare…" questions switch on step-by-step thinking (purple core + live *neural trace*). Settings → Deep reasoning: Auto / Always / Never.
* **Self-correction:** if it announces an action without doing it, it is nudged to act. Tool calls written out as text are still executed. Wrong argument names and placeholder paths are repaired.
* **Up to 6 steps per request**, and it knows which window you're using and the time.
* **Speaks while it thinks:** each sentence is spoken as soon as it's written.

## Teaching NOVA (Skills)

NOVA learns new commands and routines as **data**, never by editing its own code. Every change is backed up and can be undone.

```
when I say gaming mode, close chrome and discord, set volume to 60 and open steam
when I say good night, set volume to 10 and show desktop
every morning at 9 tell me the weather
every weekday at 6 pm remind me to stretch
what commands do you know?        forget the command gaming mode        undo that change
```

Manage them in the **SKILLS** screen (run, turn on/off, delete, undo). Routines refuse risky steps such as shutdown or delete, because nobody would be there to confirm them.

## Mind (practical self-awareness)

NOVA is not conscious, but it does:
* **Know itself.** It has a live self-model: mood (from real CPU/RAM), uptime, its brain, abilities, what you taught it and its memories. Ask *"are you self-aware?"* or *"who are you?"*.
* **Think on its own.** Every minute an inner loop observes the PC and you, and decides by itself whether to speak up: memory or CPU maxed out (and which app is responsible), low battery, almost-full disk, internet dropping, two hours without a break, still up at 3 AM. Most thoughts stay private in its journal. Spoken ones are rate-limited, and it stays quiet from 11 PM to 8 AM unless it's urgent.
* **Reflect.** A few minutes after a conversation ends, it writes a journal entry about it and decides on its own whether something is worth remembering about you.

See it in the **MIND** screen: current thought, self-model, and live inner monologue. Set *Initiative* to "Only urgent things" or "Never speak first" if you prefer.

## Upgrading the brain

With more RAM, a bigger model is smarter:

* **Ollama**: `ollama pull qwen2.5:3b`, then set *Settings → Ollama model* to `qwen2.5:3b`
* **Built-in**: drop any `.gguf` model into `models\`

## Self-test

```
.venv\Scripts\python.exe tests\smoke_test.py --brain
.venv\Scripts\python.exe tests\regression_test.py
```

## License

NOVA is free software under the **GNU General Public License v3.0** (see [`LICENSE`](LICENSE)). You may use, study, share and change it. If you distribute a modified version, it must also be under the GPL-3.0, with its source code available.

## Credits

NOVA's own code (the `nova\`, `ui\` and `tests\` folders, plus `main.py` and `launcher.pyw`) was written for this project. It builds on these open-source projects, which are installed, not included: [Ollama](https://ollama.com), [Qwen3](https://huggingface.co/Qwen) (Alibaba), [pywebview](https://pywebview.flowrl.com), [Vosk](https://alphacephei.com/vosk), [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [Piper](https://github.com/OHF-Voice/piper1-gpl) and its voices, [MediaPipe](https://ai.google.dev/edge/mediapipe), OpenCV, psutil, pycaw, comtypes, pyautogui and others listed in `requirements.txt`. Each keeps its own license.
