"""Personal word list (`custom_words` in config.json): names the speech model doesn't know and keeps
spelling differently, e.g. {"Dietera": ["Ditra", "Diterra"]}.

Only the exact listed misspellings (any capitals) are replaced, plus the word itself written with
wrong capitals. Nothing is guessed, so ordinary words that sound alike (diet, dieter, data) and other
names are never touched. A word followed by 's keeps it ("Ditra's" -> "Dietera's").
"""
from __future__ import annotations

import re

_EDGE = re.compile(r"^([^\w']*)(.*?)([^\w']*)$")


class WordFixer:
    def __init__(self, spec):
        self.map: dict[str, str] = {}
        if isinstance(spec, list):  # just the words: fixes their capitals only
            spec = {w: [] for w in spec}
        if not isinstance(spec, dict):
            return
        for word, variants in spec.items():
            if not isinstance(word, str) or not word.strip():
                continue
            word = word.strip()
            for v in [word] + [v for v in (variants or []) if isinstance(v, str)]:
                if v.strip():
                    self.map[v.strip().lower()] = word

    def __bool__(self) -> bool:
        return bool(self.map)

    def fix_word(self, token: str) -> str:
        if not self.map:
            return token
        pre, core, post = _EDGE.match(token).groups()
        suffix = ""
        if core.lower().endswith(("'s", "’s")):
            core, suffix = core[:-2], core[-2:]
        found = self.map.get(core.lower())
        return f"{pre}{found}{suffix}{post}" if found else token

    def fix_text(self, text: str) -> str:
        if not self.map:
            return text
        return re.sub(r"\S+", lambda m: self.fix_word(m.group(0)), text)
