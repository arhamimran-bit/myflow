"""Settings (config.json) and logging."""
from __future__ import annotations

import json
import logging
import sys
from logging.handlers import RotatingFileHandler

from myflow import APP_NAME
from myflow.paths import CONFIG_PATH, LOG_PATH

log = logging.getLogger(APP_NAME)

DEFAULT_CONFIG: dict = {
    "hotkey": ["ctrl", "alt"],
    "model": "auto",
    "device": "auto",
    "language": "en",
    "beam_size": 5,
    "live_typing": True,
    # Apps that mistake text typed while Ctrl + Alt is held for shortcuts (Windows 11 Notepad opened
    # tabs and zoomed). In these, words are typed when you let go instead.
    "type_on_release_apps": ["notepad.exe"],
    "vocabulary": "",
    # Your own words and the ways the speech model misspells them, e.g. {"Dietera": ["Ditra", "Diterra"]}
    "custom_words": {},
    # NVIDIA only: run speech recognition on the graphics card while plugged in (faster, frees the CPU),
    # on the CPU on battery. Downloads ~4 GB once.
    "gpu_when_plugged_in": False,
    "remove_fillers": True,
    "add_trailing_space": True,
    "insert_method": "paste",
    "restore_clipboard": True,
    "sounds": True,
    "show_overlay": True,
    "min_hold_ms": 150,
    "max_record_seconds": 300,
    "input_device": None,
    "keep_mic_open": True,
    "check_for_updates": True,
}


def setup_logging() -> None:
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if sys.stderr is not None and hasattr(sys.stderr, "isatty") and sys.stderr.isatty():
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        log.addHandler(sh)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            cfg.update({k: v for k, v in user.items() if k in DEFAULT_CONFIG})
            missing = {k: v for k, v in DEFAULT_CONFIG.items() if k not in user}
            if missing:  # add settings introduced by newer versions, keep the user's values
                user.update(missing)
                CONFIG_PATH.write_text(json.dumps(user, indent=2), encoding="utf-8")
        except Exception as e:  # a typo in config.json should never stop the app
            log.error("config.json is invalid (%s) - using defaults", e)
    else:
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
    return cfg
