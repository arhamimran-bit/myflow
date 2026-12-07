# How MyFlow works

**You hold Ctrl + Alt and talk. Your laptop turns the sound into text and types it. Nothing goes online.**

```
keys held ──> microphone ──> speech model ──> typing at your cursor
```

## 1. Noticing the keys
Every 10 milliseconds MyFlow asks Windows "are Ctrl and Alt down?" (`GetAsyncKeyState`). If you press
another key too, it assumes you meant a shortcut and stops.
*Why polling and not a "keyboard hook"?* A hook sits in the path of every keystroke and can make
typing lag.

## 2. Hearing you
The microphone gives **16,000 numbers per second** (samples), each the air pressure at that instant.
MyFlow keeps the mic open and remembers only the last 0.3 s, so your first word isn't cut off.
Audio is held in memory and never saved to disk.

## 3. Turning sound into words
This is **speech recognition**. MyFlow uses **Parakeet**, a free AI model from NVIDIA (English):

1. The sound is converted into a **spectrogram**: a picture of which pitches are loud at each moment.
2. An **encoder** (a neural network) reads that picture and summarizes what sounds it contains.
3. A **decoder** writes the text piece by piece ("tok", "ens"), with punctuation.

The model was trained on a huge amount of recorded speech. It is shrunk with **int8 quantization**
(numbers stored in 8 bits instead of 32), so it runs fast on an ordinary CPU, without a graphics card.
It runs through **ONNX Runtime**, an engine for running AI models.
(Other languages use OpenAI's **Whisper** instead.)

**Optional GPU mode** (`gpu_when_plugged_in`): while the laptop is plugged in, the same model runs on
an NVIDIA graphics card instead, in full 32-bit precision (int8 runs badly on graphics cards). A
graphics card does thousands of small calculations at once, so it's 3-6x faster, and the CPU stays free.
MyFlow checks the power cable every few seconds and swaps models in the background when it changes; on
battery it releases the card so it can switch off.

## 4. Typing while you talk
The model doesn't hear a "live stream". So about 3 times a second MyFlow transcribes the audio so far
and compares it with what it already typed:

```
typed:   I want to be
heard:   I want to build my
fix:     delete "e", type "uild my"
```

- Only the **changed ending** is backspaced and retyped.
- Once two passes agree on older words they are **frozen** and their audio is dropped, so long
  dictations stay just as fast.
- If you click somewhere or switch windows, it stops deleting, to protect your text.

Windows would read letters typed while Ctrl + Alt are down as shortcuts. So for each edit MyFlow
releases those keys in software, types, and presses them again, all in one instant. It watches your
real keyboard separately (**Raw Input**) to know when you actually let go.

## 5. Letting go
It records 0.2 s more, transcribes the last bit, fixes the ending, and removes "um" and "uh".

## What it costs your laptop
- **Not talking:** almost nothing (it only watches two keys). About 800 MB of RAM holds the model.
- **Talking:** a few CPU cores work while you speak, then rest.

## Where to look in the code
| File | Job |
|---|---|
| `myflow/app.py` | Keys, tray icon, putting it all together |
| `myflow/audio.py` | Microphone |
| `myflow/parakeet.py`, `stt.py` | Speech models |
| `myflow/live.py` | Typing while you talk |
| `myflow/winkeys.py`, `rawkeys.py` | Sending and reading keys |
| `myflow/overlay.py` | The on-screen pill |
