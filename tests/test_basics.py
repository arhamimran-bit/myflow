import numpy as np
import pytest

from myflow import updates
from myflow.config import DEFAULT_CONFIG
from myflow.live import _quietest_point, common_prefix, edit_for, keep_case, new_words, render
from myflow.parakeet import tokens_to_words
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


def test_render():
    words = ["um,", "hey,", "i'm", "here.", "uh", "it", "works."]
    assert render(words) == "Hey, I'm here. It works. "
    assert render(words, final=False) == "Hey, I'm here. It works"  # no punctuation on the last word yet
    assert render(["Um."]) == ""
    assert render(["ok"], trailing_space=False) == "ok".capitalize()


def test_edit_for_only_rewrites_the_changed_ending():
    assert edit_for("", "Hello") == (0, "Hello")
    assert edit_for("I want to be", "I want to build") == (1, "uild")
    assert edit_for("same", "same") == (0, "")
    # when deleting isn't safe, only add what comes after
    assert edit_for("I want to be", "I want to build it", can_delete=False) == (0, " it")
    assert edit_for("I want to bui", "I want to build it ", can_delete=False) == (0, "ld it ")
    # a comma that changed earlier must not glue words together
    assert edit_for("So, I mean, I mean", "So I mean, I mean we can", can_delete=False) == (0, " we can")
    assert keep_case([(0.0, 0.1, "Something"), (0.2, 0.3, "Else")], "something")[0][2] == "something"
    assert keep_case([(0.0, 0.1, "Monday")], "Monday")[0][2] == "Monday"


def test_tokens_to_words():
    got = tokens_to_words([" U", "m", ",", " he", "y", "."], [0.1, 0.2, 0.3, 0.8, 0.9, 1.0])
    assert [w for _, _, w in got] == ["Um,", "hey."]
    assert got[1][0] == 0.8


def test_new_words_skips_already_typed():
    hyp = [(0.0, 0.4, "Hello"), (0.5, 0.9, "there"), (1.0, 1.4, "friend")]
    assert new_words(hyp, ["Hello"], 0.4) == hyp[1:]
    # timing drifted so the typed word shows up after done_end again: still not repeated
    assert new_words(hyp, ["Hello", "there"], 0.6) == hyp[2:]


def test_held_typing_restores_only_physically_held_keys():
    ev = build_held_typing("a", [0xA2, 0xA4], keep={0xA2})
    mods = [(vk, bool(flags & KEYEVENTF_KEYUP)) for vk, _s, flags in ev if vk in (0xA2, 0xA4)]
    assert mods == [(0xA4, True), (0xA2, True), (0xA2, False)]  # Alt up, Ctrl up, Ctrl down again
    ev = build_held_typing("b", [], keep=set(), backspaces=2)
    assert sum(1 for vk, _s, flags in ev if vk == 0x08 and not flags & KEYEVENTF_KEYUP) == 2


def test_mic_reopened_only_when_devices_change(monkeypatch):
    from myflow import audio

    rec = object.__new__(audio.Recorder)
    rec.__dict__.update(cfg={"keep_mic_open": True}, recording=False, stream=object(), refresh_pending=True,
                        stopped_at=0.0, next_retry=0.0, next_check=0.0, signature=(1, 0))
    now = audio.time.monotonic()
    rec.last_callback = rec.opened_at = now  # stream is alive
    reopened = []
    monkeypatch.setattr(rec, "_close", lambda: None, raising=False)
    monkeypatch.setattr(rec, "_safe_open", lambda: reopened.append(1), raising=False)
    monkeypatch.setattr(audio, "device_signature", lambda: (1, 0))
    rec.maintain()
    assert not reopened  # a finished dictation alone no longer reopens the mic
    monkeypatch.setattr(audio, "device_signature", lambda: (2, 1))
    rec.next_check = 0.0
    rec.maintain()
    assert reopened and rec.signature == (2, 1)


def test_release_only_apps():
    from types import SimpleNamespace

    from myflow.app import App

    k = SimpleNamespace(foreground_window=lambda: 1, window_process_name=lambda w: {1: "notepad.exe", 2: "chrome.exe"}[w])
    fake = SimpleNamespace(cfg={"type_on_release_apps": ["Notepad.exe"]}, k=k)
    assert App.release_only(fake) is True
    assert App.release_only(fake, 2) is False
    fake.cfg = {"type_on_release_apps": []}
    assert App.release_only(fake) is False
    assert DEFAULT_CONFIG["type_on_release_apps"] == ["notepad.exe"]


def test_custom_words_only_exact_misspellings():
    from myflow.words import WordFixer

    f = WordFixer({"Dietera": ["Ditra", "Titra", "Diterra"]})
    assert f.fix_text("I built DITRA, and Ditra's site. titra? diterra.") == \
        "I built Dietera, and Dietera's site. Dietera? Dietera."
    assert f.fix_text("dietera") == "Dietera"
    same = "diet Diet dieter Dieters dietary data Data deter Tetra theater Detroit editor Akram Rahim Abraham Imran"
    assert f.fix_text(same) == same
    assert not WordFixer({}) and WordFixer({}).fix_text("Ditra") == "Ditra"  # public default: no change
    assert WordFixer(["MyFlow"]).fix_text("myflow rocks") == "MyFlow rocks"
    assert DEFAULT_CONFIG["custom_words"] == {}


def test_gpu_mode_is_opt_in(monkeypatch):
    from myflow import gpu_ort

    assert DEFAULT_CONFIG["gpu_when_plugged_in"] is False
    monkeypatch.setattr(gpu_ort.gpu, "nvidia_gpu_present", lambda: True)
    assert not gpu_ort.wanted(DEFAULT_CONFIG)  # public default: never downloads or uses the GPU build
    assert gpu_ort.wanted(dict(DEFAULT_CONFIG, gpu_when_plugged_in=True))
    import onnxruntime  # noqa: F401  (already imported: too late to switch, must refuse)

    assert gpu_ort.activate() is False or gpu_ort.active
    assert isinstance(gpu_ort.plugged_in(), bool)
