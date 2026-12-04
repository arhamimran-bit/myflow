"""Live transcription while the hotkey is held.

Every ~0.5 s the not-yet-final audio ("tail") is transcribed again. Text that two consecutive passes
agree on, in segments that ended well before the newest audio, is *committed*: it is final and its
audio is never processed again. The rest is shown as tentative text. On release only the remaining
tail has to be transcribed, so the text appears almost immediately.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import TYPE_CHECKING

import numpy as np

from myflow import APP_NAME

if TYPE_CHECKING:
    from myflow.audio import Recorder
    from myflow.stt import Transcriber

log = logging.getLogger(APP_NAME)
SR = 16000
STEP_S = 0.35          # how often to refresh while speaking
MIN_TAIL_S = 0.6       # don't bother transcribing less than this
COMMIT_GAP_S = 1.0     # only commit segments that ended at least this long before the newest audio


def _norm(word: str) -> str:
    return re.sub(r"[^\w']", "", word.lower())


def _common_prefix(a: list[str], b: list[str]) -> int:
    n = 0
    for x, y in zip(a, b):
        if _norm(x) != _norm(y):
            break
        n += 1
    return n


def _quietest_point(audio: np.ndarray, start_s: float, end_s: float) -> int:
    """Sample index of the quietest 20 ms window between start_s and end_s (a safe place to cut)."""
    win = int(0.02 * SR)
    a = max(0, int(start_s * SR))
    b = min(len(audio), int(max(end_s, start_s + 0.05) * SR))
    if b - a < win * 2:
        return min(len(audio), max(win, int(end_s * SR)))
    frames = audio[a:b][: (b - a) // win * win].reshape(-1, win)
    i = int(np.argmin((frames * frames).mean(axis=1)))
    return a + i * win + win // 2


class LiveSession:
    def __init__(self, transcriber: "Transcriber", recorder: "Recorder"):
        self.tr = transcriber
        self.rec = recorder
        self.committed: list[str] = []   # final text pieces
        self.commit_samples = 0          # audio before this index is final
        self.tentative = ""
        self.prev_words: list[str] = []
        self.passes = 0
        self.covered_until = 0
        self.last_words: list[tuple[float, float, str]] = []
        self._stop = threading.Event()
        self._busy = threading.Lock()
        self._thread = threading.Thread(target=self._loop, name="live", daemon=True)
        self._thread.start()

    @property
    def committed_text(self) -> str:
        return " ".join(self.committed).strip()

    @property
    def display_text(self) -> str:
        return " ".join(p for p in (self.committed_text, self.tentative) if p).strip()

    def _loop(self) -> None:
        last_len = 0
        while not self._stop.is_set():
            audio = self.rec.snapshot()
            if len(audio) - last_len < STEP_S * SR:
                self._stop.wait(0.05)
                continue
            last_len = len(audio)
            with self._busy:
                if self._stop.is_set():
                    break
                try:
                    self._pass(audio)
                except Exception:
                    log.exception("Live transcription pass failed")
                    self._stop.wait(0.5)

    def _pass(self, audio: np.ndarray) -> None:
        tail = audio[self.commit_samples:]
        if len(tail) < MIN_TAIL_S * SR:
            return
        # Quick greedy pass: only for showing words on screen.
        segs, wts = self.tr.detailed(tail, context=self.committed_text, fast=True, words=True)
        self.passes += 1
        words = [w for _, _, w in wts] if wts else " ".join(t for _, _, t in segs).split()
        stable = _common_prefix(self.prev_words, words)
        tail_end = len(tail) / SR

        # Find the last finished sentence (word ending in . ? !) that two passes agree on and that
        # ended at least COMMIT_GAP_S ago. Never the very last word.
        used, boundary = 0, None
        if wts:
            for i in range(len(wts) - 1):
                if i + 1 > stable:
                    break
                if wts[i][2][-1:] in ".?!" and wts[i][1] < tail_end - COMMIT_GAP_S:
                    used = i + 1
                    boundary = (wts[i][1] - 0.05, max(wts[i + 1][0], wts[i][1] + 0.06))
        if boundary is not None:
            # Finished sentence(s): cut at the quietest moment of the pause and transcribe that audio
            # once more at full quality. Whole sentences keep their punctuation and capitals.
            cut = _quietest_point(tail, boundary[0], boundary[1])
            piece = self.tr.transcribe(tail[:cut], context=self.committed_text)
            if piece:
                self.committed.append(piece)
            self.commit_samples += cut
            words = words[used:]
            off = cut / SR
            wts = [(a - off, b - off, w) for a, b, w in wts[used:]]
        self.prev_words = words
        self.tentative = " ".join(words)
        self.last_words = wts              # word timings relative to commit_samples (for a fast finish)
        self.covered_until = len(audio)    # this pass heard all audio up to here

    def finish(self, audio: np.ndarray) -> str:
        """Stop live passes and return the final text for the full recording - as fast as possible."""
        self._stop.set()
        with self._busy:  # wait for a pass in progress
            pass
        tail = audio[self.commit_samples:]
        missing = (len(audio) - self.covered_until) / SR
        wts = self.last_words
        heard = (self.covered_until - self.commit_samples) / SR  # tail seconds the last live pass heard
        keep = [i for i, (a, b, w) in enumerate(wts[:-1]) if b < heard - 0.8]
        if self.passes and missing < 0.35:
            # The live preview already heard (almost) everything: use it, no waiting.
            final_tail, how = self.tentative, "live text"
        elif keep:
            # Keep the words the live preview is sure about; redo only the last second or so.
            k = keep[-1]
            prefix = " ".join(w for _, _, w in wts[:k + 1])
            cut = _quietest_point(tail, wts[k][1] - 0.05, max(wts[k + 1][0], wts[k][1] + 0.06))
            rest = self.tr.transcribe(tail[cut:], context=f"{self.committed_text} {prefix}", fast=True)
            final_tail, how = f"{prefix} {rest}".strip(), f"redo last {len(tail[cut:]) / SR:.1f}s"
        elif len(tail) >= int(0.2 * SR):
            final_tail, how = self.tr.transcribe(tail, context=self.committed_text, fast=True), "quick pass"
        else:
            final_tail, how = "", "nothing left"
        log.info("Live session: %d passes, %d committed, tail %.1fs, unheard %.2fs -> %s",
                 self.passes, len(self.committed), len(tail) / SR, missing, how)
        return " ".join(p for p in (self.committed_text, final_tail) if p).strip()

    def cancel(self) -> None:
        self._stop.set()
