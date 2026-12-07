# Changelog

## [1.3.0] - 2026-12-07

- **New, optional: GPU mode** (`gpu_when_plugged_in`, off by default). On PCs with an NVIDIA graphics
  card, MyFlow can run speech recognition on the card while the laptop is plugged in: 3-6x faster, and
  it stays fast while the CPU is busy (compiling, many apps). On battery it switches back to the CPU
  by itself and lets the graphics card power down. Downloads about 4 GB the first time.

## [1.2.0] - 2026-12-06

- **New: your own words.** If MyFlow keeps misspelling a name (an app, a person, a brand), list it
  with the misspellings in `custom_words`, e.g. `{"Dietera": ["Ditra", "Diterra"]}`. Only those exact
  spellings are replaced, so similar-sounding normal words are never changed. Off by default.
- Uses about 100-250 MB less memory after long dictations, at the same speed.

## [1.1.2] - 2026-12-05

- Fixed: in Windows 11 Notepad, live typing could be mistaken for shortcuts (new tabs opened, text
  zoomed). In Notepad your words are now typed the moment you let go of Ctrl + Alt. Other apps still
  type live. You can add more apps to `type_on_release_apps` in `config.json`.

## [1.1.1] - 2026-12-05

- Fixed: the first words of a dictation could be lost, and the start could feel slow, if you pressed
  Ctrl + Alt a couple of seconds after the previous dictation. MyFlow used to reopen the microphone
  after every dictation; now it only does that when a mic is plugged in or out or the default changes.
- Fixed: your settings were ignored if `config.json` had been saved as "UTF-8 with BOM" by an editor.

## [1.1.0] - 2026-12-04

- **New speech engine for English**: NVIDIA Parakeet on the CPU. Much faster and lighter, no graphics
  card needed, one 650 MB download. Whisper is still used for other languages.
- **Live typing**: words appear at your cursor while you're still holding Ctrl + Alt, and correct
  themselves as it hears more.
- Start your next dictation while the previous one is still finishing.
- Catches the split second before you press and after you let go, so words aren't clipped.
- The on-screen pill is the clean light + voice bars. Much quieter sounds.
- Fixed: the speech model could fail to load after installing.
- New: `how-it-works.md`, a short explanation of how it all works.

## [1.0.0] - 2026-12-04

First public release.

- Hold **Ctrl + Alt**, speak, release: your words are typed wherever your cursor is, in any app.
- **Live transcription**: on NVIDIA GPUs your words appear on screen as you speak, and the text is
  ready almost the moment you let go.
- 100% local and free: speech recognition runs on your own PC with OpenAI's Whisper
  (`large-v3-turbo` on NVIDIA GPUs, `small.en` on CPU). Nothing is uploaded.
- Minimal black & white on-screen pill with a green "mic is live" light.
- Normal shortcuts keep working: pressing another key while holding Ctrl + Alt (e.g. Ctrl+Alt+Del) cancels dictation.
- Your clipboard is restored after pasting.
- GPU libraries download automatically on first run; until then MyFlow works on the CPU.
- Tray menu: pause, start with Windows, re-paste last dictation, settings, update notifications.
