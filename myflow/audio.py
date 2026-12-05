"""Microphone recording and the little start/stop sounds."""
from __future__ import annotations

import logging
import math
import struct
import threading
import time
import wave
from collections import deque
from pathlib import Path

import numpy as np
import sounddevice as sd

from myflow import APP_NAME
from myflow.paths import SOUNDS_DIR

log = logging.getLogger(APP_NAME)
SAMPLE_RATE = 16000


def device_signature():
    """Cheap fingerprint of the Windows microphones: how many there are, and which is the default.
    Changes when a mic is plugged in or out or the default is switched. None if unavailable."""
    try:
        import ctypes
        from ctypes import wintypes

        winmm = ctypes.windll.winmm
        winmm.waveInMessage.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
        dev, flags = wintypes.DWORD(), wintypes.DWORD()
        # DRVM_MAPPER_PREFERRED_GET on WAVE_MAPPER: the default recording device
        if winmm.waveInMessage(wintypes.HANDLE(0xFFFFFFFF), 0x2015, ctypes.byref(dev), ctypes.byref(flags)):
            return None
        return winmm.waveInGetNumDevs(), dev.value
    except Exception:
        return None


class Recorder:
    """Records from the microphone while the hotkey is held.

    With keep_mic_open (default) the input stream stays open so recording starts instantly (opening a
    Windows mic takes ~300 ms, which would cut off the first word). Audio is only kept while recording.
    All methods are called from the hotkey thread, except `level`, which the overlay reads.
    """

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.frames: list[np.ndarray] = []
        # The last ~0.3 s before the hotkey, so a first word spoken early isn't clipped. Never stored.
        self.preroll: deque[np.ndarray] = deque()
        self.preroll_len = 0
        self.recording = False
        self.level = 0.0  # RMS of the latest audio block, for the on-screen meter
        self.stream = None
        self.rate = SAMPLE_RATE
        self.first_audio = threading.Event()  # set once audio arrives after start()
        self.last_callback = 0.0
        self.opened_at = 0.0
        self.stopped_at = 0.0
        self.refresh_pending = False
        self.next_retry = 0.0
        self.signature = device_signature()
        self.next_check = 0.0
        if cfg["keep_mic_open"]:
            self._safe_open()

    def _device(self):
        want = self.cfg.get("input_device")
        if want in (None, ""):
            return None
        if isinstance(want, int):
            return want
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and str(want).lower() in d["name"].lower():
                return i
        log.warning("Input device %r not found - using the default microphone", want)
        return None

    def _callback(self, indata, frames, t, status):
        self.last_callback = time.monotonic()
        mono = indata[:, 0]
        if self.recording:
            self.level = float(np.sqrt(np.mean(mono * mono)))
            with self.lock:
                self.frames.append(mono.copy())
            self.first_audio.set()
        else:
            with self.lock:
                self.preroll.append(mono.copy())
                self.preroll_len += len(mono)
                while self.preroll and self.preroll_len - len(self.preroll[0]) >= 0.3 * self.rate:
                    self.preroll_len -= len(self.preroll.popleft())

    def _safe_open(self) -> bool:
        try:
            self._open()
            return True
        except Exception as e:
            log.warning("Could not open the microphone: %s", e)
            self.stream = None
            self.next_retry = time.monotonic() + 5
            return False

    def maintain(self) -> None:
        """Called often while idle: reopen the mic after sleep/unplug, and pick up a new default mic."""
        if not self.cfg["keep_mic_open"] or self.recording:
            return
        now = time.monotonic()
        dead = self.stream is None or (now - self.last_callback > 3 and now - self.opened_at > 3)
        refresh = False
        if self.signature is None:
            # Can't tell when mics change: re-scan shortly after each dictation (costs ~0.2 s).
            refresh = self.refresh_pending and now - self.stopped_at > 2
        elif now >= self.next_check:
            # Reopening the mic takes a moment in which a dictation would lose its first words,
            # so only do it when a mic was actually plugged in/out or the default changed.
            self.next_check = now + 1.0
            sig = device_signature()
            if sig is not None and sig != self.signature:
                log.info("Microphones changed - switching to the current default")
                refresh = True
        if (dead and now >= self.next_retry) or refresh:
            if dead and self.stream is not None:
                log.info("Microphone stream stopped delivering audio - reopening")
            self.refresh_pending = False
            self._close()
            try:  # re-scan devices so a newly plugged-in default mic is used
                sd._terminate()
                sd._initialize()
            except Exception:
                pass
            self.signature = device_signature()
            self._safe_open()

    def _open(self) -> None:
        dev = self._device()
        try:
            self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                         device=dev, callback=self._callback)
            self.rate = SAMPLE_RATE
        except Exception:
            rate = int(sd.query_devices(dev, "input")["default_samplerate"])
            self.stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32",
                                         device=dev, callback=self._callback)
            self.rate = rate
        self.stream.start()
        self.opened_at = time.monotonic()

    def _close(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    def start(self) -> None:
        with self.lock:
            self.frames = list(self.preroll)
            self.preroll.clear()
            self.preroll_len = 0
            self.first_audio.clear()
            self.recording = True
        if self.stream is None:
            self._open()

    def snapshot(self) -> np.ndarray:
        """Audio recorded so far (16 kHz), without stopping. Used for live transcription."""
        with self.lock:
            frames = list(self.frames)
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return self._to_16k(np.concatenate(frames))

    def _to_16k(self, audio: np.ndarray) -> np.ndarray:
        if self.rate == SAMPLE_RATE:
            return audio
        n = int(len(audio) * SAMPLE_RATE / self.rate)
        return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)

    def stop(self) -> np.ndarray:
        self.recording = False
        with self.lock:
            frames, self.frames = self.frames, []
        if self.cfg["keep_mic_open"]:
            self.refresh_pending = True  # re-check the default mic shortly, while idle
        else:
            self._close()
        self.stopped_at = time.monotonic()
        self.level = 0.0
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return self._to_16k(np.concatenate(frames))


def _write_tone(path: Path, freqs: list[float], dur: float = 0.06, vol: float = 0.16) -> None:
    sr = 44100
    frames = bytearray()
    for f in freqs:
        n = int(sr * dur)
        for i in range(n):
            env = min(1.0, i / (sr * 0.006), (n - i) / (sr * 0.025))
            frames += struct.pack("<h", int(32767 * vol * env * math.sin(2 * math.pi * f * i / sr)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(frames))


class Sounds:
    """Very quiet, short 'tick' sounds (a soft cue, not a beep)."""
    VERSION = "2"

    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.files = {n: SOUNDS_DIR / f"{n}-v{self.VERSION}.wav" for n in ("start", "stop", "cancel")}
        try:
            if not all(p.exists() for p in self.files.values()):
                _write_tone(self.files["start"], [880], dur=0.035, vol=0.035)
                _write_tone(self.files["stop"], [660], dur=0.035, vol=0.03)
                _write_tone(self.files["cancel"], [330], dur=0.04, vol=0.03)
        except Exception:
            log.exception("Could not create sound files")
            self.enabled = False

    def play(self, name: str) -> None:
        if not self.enabled:
            return
        import winsound

        try:
            winsound.PlaySound(str(self.files[name]),
                               winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception:
            pass
