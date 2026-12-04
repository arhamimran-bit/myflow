import numpy as np
import pytest

from myflow import updates
from myflow.config import DEFAULT_CONFIG
from myflow.live import WordFormatter, _quietest_point, common_prefix, new_words
from myflow.stt import clean_text, tidy
from myflow.winkeys import HOTKEY_VKS, KEYEVENTF_KEYUP, build_held_typing, parse_hotkey


@pytest.mark.parametrize("raw, expected", [
    ("um, so i think uh we should go.", "So I think we should go. "),
    ("  hello  world , ok", "Hello world, ok "),
    ("hmm.", ""),
    ("It works. um, hey there.", "It works. Hey there. "),
    ("I'm fine, umm thanks", "I'm fine, thanks "),
    ("The album is great", "The album is great "),  # 'um' inside a word must stay
])
def test_clean_text(raw, expected):
    assert clean_text(raw, DEFAULT_CONFIG) == expected


def test_clean_text_options():
    cfg = dict(DEFAULT_CONFIG, remove_fillers=False, add_trailing_space=False)
    assert clean_text("um yes", cfg) == "Um yes"
    assert tidy("") == ""


def test_parse_hotkey():
    assert parse_hotkey(["ctrl", "alt"]) == [HOTKEY_VKS["ctrl"], HOTKEY_VKS["alt"]]
    assert parse_hotkey(["Right Ctrl"]) == [HOTKEY_VKS["right ctrl"]]
    assert parse_hotkey([0x7B]) == [(0x7B,)]
    with pytest.raises(ValueError):
        parse_hotkey(["banana"])
    with pytest.raises(ValueError):
        parse_hotkey([])


def test_version_compare():
    assert updates.is_newer("1.0.1", "1.0.0")
    assert updates.is_newer("v2.0.0", "1.9.9")
    assert not updates.is_newer("1.0.0", "1.0.0")
    assert not updates.is_newer("0.9.0", "1.0.0")


def test_live_helpers():
    assert common_prefix("Hello, world how".split(), "hello world, now".split()) == 2
    sr = 16000
    audio = np.ones(sr * 2, dtype=np.float32)
    audio[int(1.2 * sr):int(1.3 * sr)] = 0.0  # a pause at 1.2-1.3 s
    cut = _quietest_point(audio, 1.0, 1.5)
    assert int(1.2 * sr) <= cut <= int(1.3 * sr)


def test_word_formatter_types_incrementally():
    f = WordFormatter()
    assert f.add(["um,", "hey,"]) == "Hey,"
    assert f.add(["i'm", "here."]) == " I'm here."
    assert f.add(["uh", "it", "works"]) == " It works"
    assert f.end() == " "
    assert f.text == "Hey, I'm here. It works"
    assert WordFormatter().end() == ""


def test_new_words_skips_already_typed():
    hyp = [(0.0, 0.4, "Hello"), (0.5, 0.9, "there"), (1.0, 1.4, "friend")]
    assert new_words(hyp, ["Hello"], 0.4) == hyp[1:]
    # timing drifted so the typed word shows up after done_end again: still not repeated
    assert new_words(hyp, ["Hello", "there"], 0.6) == hyp[2:]


def test_held_typing_restores_only_physically_held_keys():
    ev = build_held_typing("a", [0xA2, 0xA4], keep={0xA2})
    mods = [(vk, bool(flags & KEYEVENTF_KEYUP)) for vk, _s, flags in ev if vk in (0xA2, 0xA4)]
    assert mods == [(0xA4, True), (0xA2, True), (0xA2, False)]  # Alt up, Ctrl up, Ctrl down again
