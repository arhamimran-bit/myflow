"""Live typing: words appear at the cursor while the hotkey is still held.

Every fraction of a second the recent audio is transcribed and the new words are typed straight away.
If a later pass hears them differently, only the changed ending is backspaced and retyped. Once two
passes agree on older words they are *frozen*: never touched again, and their audio is dropped.
On release a last pass over the remaining audio fixes up the ending.
"""
from __future__ import annotations

import logging
import os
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
STEP_S = 0.35        # new audio needed before the next pass
MIN_TAIL_S = 0.5     # don't bother with less audio than this
KEEP_LOOSE = 2       # the last words stay correctable while you keep talking
PAUSE_S = 0.8        # ...unless you've been quiet this long
TRIM_AFTER_S = 4.0   # once a finished sentence is older than this window, drop its audio
MAX_TAIL_S = 10.0    # never let the window grow beyond this (if words are frozen)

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
    """Words of a hypothesis that come after the frozen ones."""
    fresh = [w for w in words if (w[0] + w[1]) / 2 > done_end - 0.05]
    # Word timings wobble between passes: drop a repeat of the last frozen words.
    if fresh and done and fresh[0][0] < done_end + 1.0:
        for n in range(min(5, len(done), len(fresh)), 0, -1):
            if [_norm(w) for w in done[-n:]] == [_norm(w[2]) for w in fresh[:n]]:
                return fresh[n:]
    return fresh


def keep_case(words: list[Word], earlier: str | None) -> list[Word]:
    """After the audio window is cut mid-sentence the model capitalizes its first word. Use the
    capitalization that word had before the cut."""
    if words and earlier and _norm(words[0][2]) == _norm(earlier) and earlier[:1].islower():
        a, b, w = words[0]
        return [(a, b, w[:1].lower() + w[1:])] + words[1:]
    return words


def render(words: list[str], remove_fillers: bool = True, final: bool = True, trailing_space: bool = True) -> str:
    """The exact text for these words. While not final, the last word gets no punctuation yet."""
    out = ""
    for word in words:
        word = word.strip()
        if not word or (remove_fillers and _FILLER.match(_norm(word))):
            continue
        if not out or out[-1] in ".?!":
            word = word[0].upper() + word[1:]
        if re.match(r"^i(?=$|[',.?!])", word):
            word = "I" + word[1:]
        out += (" " if out else "") + word
    if not final:
        return out.rstrip(".,?!;:- ")
    return out + " " if out and trailing_space else out


def edit_for(screen: str, wanted: str, can_delete: bool = True) -> tuple[int, str]:
    """(backspaces, text to type) that turns what's on screen into `wanted`."""
    same = len(os.path.commonprefix([screen, wanted]))
    if same < len(screen) and not can_delete:
        return 0, _append_only(screen, wanted)
    return len(screen) - same, wanted[same:]


def _append_only(screen: str, wanted: str) -> str:
    """What to add when deleting isn't safe. Matches by words, so a changed comma earlier in the text
    can't shift things and glue two words together."""
    have, want = screen.split(), wanted.split()
    if len(want) < len(have):
        return ""
    add = ""
    if have and not screen.endswith(" ") and want[len(have) - 1].startswith(have[-1]):
        add = want[len(have) - 1][len(have[-1]):]  # finish a half-typed word
    if want[len(have):]:
        add += ("" if not screen or screen.endswith(" ") else " ") + " ".join(want[len(have):])
    if wanted.endswith(" ") and not (screen + add).endswith(" "):
        add += " "
    return add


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
    def __init__(self, transcriber: "Transcriber", recorder: "Recorder", cfg: dict,
                 apply_edit: Callable[["LiveSession", int, str], bool]):
        """apply_edit(session, backspaces, text) edits at the cursor; False if it can't right now."""
        self.tr = transcriber
        self.rec = recorder
        self.remove_fillers = cfg.get("remove_fillers", True)
        self.trailing_space = cfg.get("add_trailing_space", True)
        self.apply_edit = apply_edit
        self.screen = ""               # what this session has typed so far
        self.can_delete = True         # turned off if the cursor may have moved
        self.window = None             # window we typed into
        self.frozen: list[str] = []
        self.frozen_end = 0.0
        self.offset = 0                # audio before this sample is no longer transcribed
        self.before = ""               # frozen text belonging to audio before `offset`
        self.prev: list[Word] = []
        self.first_after_cut: str | None = None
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
                self._stop.wait(0.03)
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

    def _hypothesis(self, audio: np.ndarray) -> list[Word]:
        off = self.offset / SR
        _segs, words = self.tr.detailed(audio[self.offset:], context=self.before, fast=True, words=True)
        found = new_words([(a + off, b + off, w) for a, b, w in words], self.frozen, self.frozen_end)
        return keep_case(found, self.first_after_cut)

    def _pass(self, audio: np.ndarray) -> None:
        if len(audio) - self.offset < MIN_TAIL_S * SR:
            return
        hyp = self._hypothesis(audio)
        self.passes += 1
        now = len(audio) / SR

        # Freeze older words that two passes agree on.
        prev = new_words(self.prev, self.frozen, self.frozen_end)
        agreed = common_prefix([w[2] for w in prev], [w[2] for w in hyp])
        if not (hyp and now - hyp[-1][1] >= PAUSE_S):
            agreed = min(agreed, len(hyp) - KEEP_LOOSE)
        if agreed > 0:
            self.frozen += [w[2] for w in hyp[:agreed]]
            self.frozen_end = hyp[agreed - 1][1]
            hyp = hyp[agreed:]
        self.prev = hyp

        wanted = render(self.frozen + [w[2] for w in hyp], self.remove_fillers, final=False)
        # A pass that momentarily hears less than before shouldn't erase text.
        if wanted and not self.screen.startswith(wanted) and not self._stop.is_set():
            self._show(wanted)
        self._trim(audio, hyp)

    def _show(self, wanted: str) -> None:
        back, text = edit_for(self.screen, wanted, self.can_delete)
        if (back or text) and self.apply_edit(self, back, text):
            self.screen = self.screen[:len(self.screen) - back] + text

    def _trim(self, audio: np.ndarray, pending: list[Word]) -> None:
        """Drop already-frozen audio from the window so passes stay quick during long dictation."""
        length = (len(audio) - self.offset) / SR
        if not self.frozen or self.frozen_end <= self.offset / SR:
            return
        sentence_done = self.frozen[-1][-1:] in ".?!"
        if not (length > MAX_TAIL_S or (sentence_done and length > TRIM_AFTER_S)):
            return
        nxt = pending[0][0] if pending else self.frozen_end + 0.2
        self.offset = _quietest_point(audio, self.frozen_end - 0.05, max(nxt, self.frozen_end + 0.06))
        self.before = " ".join(self.frozen)[-200:]
        self.first_after_cut = pending[0][2] if pending else None

    # ---- on release ----
    def finish(self, audio: np.ndarray) -> tuple[int, str, str]:
        """Stop, and return (backspaces, text, full_text) that completes the dictation."""
        self._stop.set()
        with self._busy:  # wait for a pass in progress
            pass
        rest: list[Word] = []
        if len(audio) - self.offset >= int(0.2 * SR):
            rest = self._hypothesis(audio)
        words = self.frozen + [w[2] for w in rest]
        if not rest:  # keep what was already shown rather than losing it
            words = self.frozen + [w[2] for w in new_words(self.prev, self.frozen, self.frozen_end)]
        full = render(words, self.remove_fillers, final=True, trailing_space=self.trailing_space)
        back, text = edit_for(self.screen, full, self.can_delete)
        log.info("Live session: %d passes, %d chars typed live; release: -%d +%d chars%s",
                 self.passes, len(self.screen), back, len(text),
                 "" if self.can_delete else " (append-only: click or window change)")
        return back, text, full

    def cancel(self) -> None:
        self._stop.set()
