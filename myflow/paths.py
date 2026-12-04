"""Where MyFlow keeps its files. Same place whether run from source or installed."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from myflow import APP_NAME

FROZEN = bool(getattr(sys, "frozen", False))  # True when running as the packaged MyFlow.exe


def _data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / APP_NAME


DATA_DIR = _data_dir()
CONFIG_PATH = DATA_DIR / "config.json"
LOG_PATH = DATA_DIR / "myflow.log"
MODELS_DIR = DATA_DIR / "models"
CUDA_DIR = DATA_DIR / "cuda"
SOUNDS_DIR = DATA_DIR / "sounds"

for _d in (DATA_DIR, MODELS_DIR, SOUNDS_DIR):
    _d.mkdir(parents=True, exist_ok=True)
