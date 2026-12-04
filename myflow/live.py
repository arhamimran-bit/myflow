"""Live typing: words are typed at the cursor while the hotkey is still held.

Every ~0.35 s the recent audio is transcribed. A word is *committed* (typed) once two consecutive
passes agree on it and it isn't the still-changing last word. Typed words are never taken back, so
nothing in your document gets deleted. On release one quick pass supplies the remaining words.
"""
from __future__ import annotations

import logging
import re
import threading
from typing import TYPE_CHECKING, Callable

import numpy as np

from myflow import APP_NAME

if TYPE_CHECKING:
    from myflow.audio import Recorder
    from myflow.stt import Transcriber

log = logging.getLogger(APP_NAME)
SR = 16000
STEP_S = 0.3         # how often to transcribe while speaking
MIN_TAIL_S = 0.6     # don't bother with less audio than this
PAUSE_S = 0.8        # after this much quiet, the last word is considered finished
TRIM_AFTER_S = 5.0   # once a finished sentence is older than this window, drop its audio
MAX_TAIL_S = 10.0    # never let the window grow beyond this (if words were committed)

Word = tuple[float, float, str]  # start_s, end_s, text (times from the start of the recording)

_FILLER = re.compile(r"^(?:u+m+|u+h+|e+r+m+|u+h+m+|h+m+|mm+)$")


def _norm(word: str) -> str:
    return re.sub(r"[^\w']", "", word.lower())


def common_prefix(a: list[str], b: list[str]) -> int:
    n = 0
    for x, y in zip(a, b):
        if _norm(x) != _norm(y):
            break
        n += 1
    return n


def new_words(words: list[Word], done: list[str], done_end: float) -> list[Word]:
    """Words of a hypothesis that come after what has already been typed."""
    fresh = [w for w in words if (w[0] + w[1]) / 2 > done_end - 0.05]
    # Word timings wobble between passes: drop a repeat of the last typed words.
    if fresh and done and fresh[0][0] < done_end + 1.0:
        for n in range(min(5, len(done), len(fresh)), 0, -1):
            if [_norm(w) for w in done[-n:]] == [_norm(w[2]) for w in fresh[:n]]:
                return fresh[n:]
    return fresh


class WordFormatter:
    """Turns committed words into the exact text to type (spacing, capitals, no fillers)."""

    def __init__(self, remove_fillers: bool = True, trailing_space: bool = True):
        self.remove_fillers = remove_fillers
        self.trailing_space = trailing_space
        self.text = ""

    def add(self, words: list[str]) -> str:
        out = ""
        for word in words:
            word = word.strip()
            if not word or (self.remove_fillers and _FILLER.match(_norm(word))):
                continue
            so_far = self.text + out
            if not so_far or so_far.rstrip()[-1:] in ".?!":
                word = word[0].upper() + word[1:]
            if re.match(r"^i(?=$|[',.?!])", word):
                word = "I" + word[1:]
            out += (" " if so_far else "") + word
        self.text += out
        return out

    def end(self) -> str:
        return " " if self.text and self.trailing_space else ""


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
    def __init__(self, transcriber: "Transcriber", recorder: "Recorder", formatter: WordFormatter,
                 type_text: Callable[[str], bool]):
        """type_text(s) types s at the cursor; returns False if it can't right now."""
        self.tr = transcriber
        self.rec = recorder
        self.fmt = formatter
        self.type_text = type_text
        self.done: list[str] = []      # committed words
        self.done_end = 0.0            # end time of the last committed word
        self.offset = 0                # audio before this sample is no longer transcribed
        self.before = ""               # committed text belonging to audio before `offset`
        self.prev: list[Word] = []
        self.unsent = ""               # committed text that couldn't be typed yet
        self.passes = 0
        self._stop = threading.Event()
        self._busy = threading.Lock()
        threading.Thread(target=self._loop, name="live", daemon=True).start()

    # ---- while speaking ----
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

    def _hypothesis(self, audio: np.ndarray, fast: bool) -> list[Word]:
        off = self.offset / SR
        _segs, words = self.tr.detailed(audio[self.offset:], context=self.before, fast=fast, words=True)
        return new_words([(a + off, b + off, w) for a, b, w in words], self.done, self.done_end)

    def _pass(self, audio: np.ndarray) -> None:
        if len(audio) - self.offset < MIN_TAIL_S * SR:
            return
        hyp = self._hypothesis(audio, fast=True)
        self.passes += 1
        prev = new_words(self.prev, self.done, self.done_end)
        agreed = common_prefix([w[2] for w in prev], [w[2] for w in hyp])
        now = len(audio) / SR
        if agreed and agreed == len(hyp) and now - hyp[-1][1] < PAUSE_S:
            agreed -= 1  # the last word (and its punctuation) may still change
        while agreed and hyp[agreed - 1][1] > now - 0.3:
            agreed -= 1
        if agreed and not self._stop.is_set():
            self._commit(hyp[:agreed])
        self.prev = hyp[agreed:]
        self._trim(audio, hyp[agreed:])

    def _commit(self, words: list[Word]) -> None:
        self.done += [w[2] for w in words]
        self.done_end = words[-1][1]
        self.unsent += self.fmt.add([w[2] for w in words])
        if self.unsent and self.type_text(self.unsent):
            self.unsent = ""

    def _trim(self, audio: np.ndarray, pending: list[Word]) -> None:
        """Drop already-typed audio from the window so passes stay fast during long dictation."""
        length = (len(audio) - self.offset) / SR
        if not self.done or self.done_end <= self.offset / SR:
            return
        sentence_done = self.done[-1][-1:] in ".?!"
        if not (length > MAX_TAIL_S or (sentence_done and length > TRIM_AFTER_S)):
            return
        nxt = pending[0][0] if pending else self.done_end + 0.2
        self.offset = _quietest_point(audio, self.done_end - 0.05, max(nxt, self.done_end + 0.06))
        self.before = " ".join(self.done)[-200:]

    # ---- on release ----
    def finish(self, audio: np.ndarray) -> str:
        """Stop and return the text that still has to be typed (including the trailing space)."""
        self._stop.set()
        with self._busy:  # wait for a pass in progress
            pass
        rest: list[Word] = []
        if len(audio) - self.offset >= int(0.2 * SR):
            rest = self._hypothesis(audio, fast=True)  # speed matters most here
        text = self.unsent + self.fmt.add([w[2] for w in rest])
        self.unsent = ""
        log.info("Live session: %d passes, %d words typed live, %d at release",
                 self.passes, len(self.done), len(rest))
        return text + self.fmt.end()

    @property
    def full_text(self) -> str:
        return self.fmt.text + self.fmt.end()

    def cancel(self) -> None:
        self._stop.set()
