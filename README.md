<div align="center">

<img src="assets/icon.png" width="96" alt="MyFlow icon">

# MyFlow

**Hold Ctrl + Alt, speak, let go: your words are typed wherever your cursor is.**

Free, private voice dictation for Windows. Runs 100% on your own PC.

[**⬇ Download for Windows**](https://github.com/arhamimran-bit/myflow/releases/latest/download/MyFlow-Setup.exe)
&nbsp;·&nbsp; [All releases](https://github.com/arhamimran-bit/myflow/releases)

<img src="docs/pill.png" width="560" alt="MyFlow on-screen pill: listening and transcribing">

</div>

---

## Why MyFlow?

- **Works in every app**: browser, Word, VS Code, Slack, Discord, WhatsApp, email, anywhere you can type.
- **Types while you speak.** Words appear at your cursor as you talk and correct themselves. Let go and
  you're done.
- **Accurate**: NVIDIA's Parakeet speech model for English (Whisper for other languages), with
  punctuation and capitals. It types what you said, minus the "um"s.
- **Private**: your voice never leaves your computer. No account, no cloud, no API key.
- **Free**: no subscription, no limits. Open source (MIT).
- **No graphics card needed**: runs on an ordinary laptop CPU.

Curious how? Read **[how-it-works.md](how-it-works.md)**.

## Install (2 minutes)

1. Download **[MyFlow-Setup.exe](https://github.com/arhamimran-bit/myflow/releases/latest/download/MyFlow-Setup.exe)** and run it.
   No admin rights needed.
   > Windows may say *"Windows protected your PC"* because MyFlow isn't code-signed (signing costs money).
   > Click **More info → Run anyway**.
2. MyFlow starts in the system tray (bottom-right, maybe under the **^** arrow).
3. The **first start** downloads the speech model once (about 650 MB).
4. You'll get a "Ready" notification. That's it. Needs about 800 MB of free RAM while running.

Prefer not to install? Grab **MyFlow-Portable.zip** from the [releases page](https://github.com/arhamimran-bit/myflow/releases),
unzip it anywhere and run `MyFlow.exe`.

## How to use

1. Click into any text box.
2. **Hold Ctrl + Alt.** A pill appears at the bottom of your screen with a **green light**: you're live.
3. Speak naturally. The words are typed at your cursor as you talk.
4. **Let go.** The last words are finished off.

Tips:
- A very short tap does nothing, so accidental presses are ignored.
- Pressing any other key while holding Ctrl + Alt (like Ctrl+Alt+Del) cancels dictation, so your shortcuts still work.
- Text went to the wrong place? Right-click the tray icon → **Re-paste last dictation**, or press **Win + V**
  (Windows clipboard history).
- Want it to start with Windows? Right-click the tray icon → **Start with Windows**.

## Update

MyFlow checks GitHub once a day. When a new version is out, you get a notification and the tray menu shows
**Update available: vX.Y.Z - download**.

1. Click that menu item to open the release page and download **MyFlow-Setup.exe** (or get it from the [releases page](https://github.com/arhamimran-bit/myflow/releases)).
2. Run it. The installer closes MyFlow for you and installs over the old version.
3. Your settings and downloaded speech models are kept (they live in `%LOCALAPPDATA%\MyFlow`).

Portable version: download the new **MyFlow-Portable.zip** and replace the old folder.

## Uninstall

Windows **Settings → Apps → Installed apps → MyFlow → Uninstall**.
It stops MyFlow, removes it from startup, and asks whether to also delete the downloaded speech models and
settings (can be several GB). Choose **Yes** to remove everything.

Portable version: quit MyFlow from the tray, delete its folder, and delete `%LOCALAPPDATA%\MyFlow`.

## Settings

Right-click the tray icon → **Settings…** (opens `config.json` in Notepad). Save it, then tray → **Restart**.

| Setting | Default | What it does |
|---|---|---|
| `hotkey` | `["ctrl", "alt"]` | Keys to hold. Use `ctrl`, `alt`, `shift`, `win`, or `left …`/`right …` versions, e.g. `["right ctrl"]` or `["ctrl", "win"]` |
| `language` | `"en"` | Language you speak: `"en"`, `"es"`, `"de"`, `"hi"`, `"ur"`, … or `null` to auto-detect |
| `vocabulary` | `""` | Whisper only: names and words to spell right, e.g. `"Supabase, Next.js, Kubernetes"` |
| `custom_words` | `{}` | Your own words and how it misspells them, e.g. `{"Kubernetes": ["Cooper Netties"]}`. Only those exact spellings are replaced |
| `live_typing` | `true` | Type words while you're still holding the keys |
| `gpu_when_plugged_in` | `false` | NVIDIA only: run speech recognition on the graphics card while plugged in (3-6x faster, frees the CPU) and on the CPU on battery. Downloads ~4 GB once, then needs a restart |
| `model` | `"auto"` | `auto` = Parakeet for English, Whisper otherwise. Or a Whisper model: `small.en`, `medium.en`, `large-v3-turbo` (best on NVIDIA cards)… |
| `device` | `"auto"` | Whisper only: `auto`, `cuda` (NVIDIA GPU) or `cpu` |
| `beam_size` | `5` | Whisper only: higher = slightly more accurate but slower. `1` = fastest |
| `remove_fillers` | `true` | Remove "um", "uh", "hmm" |
| `add_trailing_space` | `true` | Add a space after each dictation so sentences chain |
| `insert_method` | `"paste"` | `paste` (fast; your clipboard is restored) or `type` (types each character; never touches the clipboard) |
| `restore_clipboard` | `true` | Put your previous clipboard back after pasting |
| `sounds` | `true` | Soft start/stop sounds |
| `show_overlay` | `true` | Show the on-screen pill |
| `min_hold_ms` | `200` | Ignore taps shorter than this |
| `max_record_seconds` | `300` | Stop automatically after this long |
| `input_device` | `null` | Part of a microphone's name (e.g. `"Headset"`), or `null` for the Windows default |
| `keep_mic_open` | `true` | Keeps the mic stream open so dictation starts instantly (Windows shows its mic icon). Audio is only used while you hold the hotkey, plus the 0.3 s just before it (kept in memory only). `false` = mic opens on demand (~0.3 s slower start) |
| `check_for_updates` | `true` | Tell you when a new version is out (checks GitHub once a day) |

## Privacy

- Speech recognition runs locally. Audio is processed in memory and never saved or uploaded.
- MyFlow only connects to the internet to: download the speech model (Hugging Face), download NVIDIA's
  GPU libraries (PyPI) if you use Whisper on an NVIDIA PC, and check GitHub for new versions. All one-way downloads,
  no personal data sent. You can turn off update checks in settings.

## Troubleshooting

| Problem | Fix |
|---|---|
| Nothing happens when I hold Ctrl + Alt | Hover the tray icon: is it still loading? Check tray → **Open log** |
| It doesn't type into one specific app | That app is probably running as Administrator. Windows blocks normal apps from typing into it. Run MyFlow as admin too, or paste with Win + V |
| Words come slowly on a laptop | Plug in the charger, or close heavy apps |
| Wrong microphone | Set `input_device` in settings, or change the default mic in Windows sound settings |
| It mishears a lot | Try Whisper: set `"model": "large-v3-turbo"` (NVIDIA card recommended) and use `vocabulary` for names |
| I use a keyboard layout with AltGr (German, Polish, …) | Right Alt acts as Ctrl + Alt there. Set `"hotkey": ["left ctrl", "left alt"]` |
| Want to reset everything | Quit MyFlow and delete `%LOCALAPPDATA%\MyFlow` |

## For developers

```powershell
git clone https://github.com/arhamimran-bit/myflow.git
cd myflow
powershell -ExecutionPolicy Bypass -File setup.ps1   # creates .venv, installs dependencies
.\debug.bat                                          # run with a live log (or start.bat to run in the background)
```

Requires Windows 10/11 and Python 3.12. Run tests with `.venv\Scripts\python -m pytest tests`.

How it works:

| File | Role |
|---|---|
| `myflow/app.py` | Hotkey loop (polls key state every 10 ms, no keyboard hook, so typing never lags), worker, tray |
| `myflow/live.py`, `rawkeys.py` | Live typing and correction; watches the physical keys through Raw Input |
| `myflow/parakeet.py` | Parakeet speech model (ONNX Runtime, CPU) |
| `myflow/stt.py` | Chooses and loads the model ([faster-whisper](https://github.com/SYSTRAN/faster-whisper) for Whisper), text cleanup |
| `myflow/gpu.py` | Downloads NVIDIA cuBLAS/cuDNN from PyPI on first run (keeps the installer small) |
| `myflow/overlay.py` | The on-screen pill (Pillow + per-pixel-alpha layered window; never takes focus) |
| `myflow/audio.py`, `clipboard.py`, `winkeys.py` | Microphone, clipboard save/restore, SendInput |
| `packaging/` | PyInstaller spec, Inno Setup installer, icon |

Releases are built by GitHub Actions: bump `__version__` in `myflow/__init__.py`, add a
`CHANGELOG.md` entry, and push a tag `vX.Y.Z`.

Contributions welcome. Open an issue first for big changes.

## Credits

[NVIDIA Parakeet TDT 0.6b v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) (CC-BY-4.0),
ONNX export by [istupakov](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx) ·
[onnx-asr](https://github.com/istupakov/onnx-asr) ·
[OpenAI Whisper](https://github.com/openai/whisper) ·
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) / [CTranslate2](https://github.com/OpenNMT/CTranslate2) ·
[Silero VAD](https://github.com/snakers4/silero-vad) · [pystray](https://github.com/moses-palmer/pystray)

MyFlow is an independent open-source project and is not affiliated with any commercial dictation product.

## License

[MIT](LICENSE)
