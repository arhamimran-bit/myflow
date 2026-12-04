# Changelog

## [1.1.0] - 2026-12-04

- **Live typing**: your words are now typed at your cursor while you're still holding Ctrl + Alt
  (NVIDIA GPUs). Let go and the last few words follow. Typed words are never rewritten or deleted.
- The on-screen pill is back to the clean light + voice bars, with no text in it.
- Much quieter start/stop sounds.
- Fixed: the speech model could fail to load after installing ("check your internet connection").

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
