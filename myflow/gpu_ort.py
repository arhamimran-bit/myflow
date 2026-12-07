"""GPU mode for Parakeet: run speech recognition on the NVIDIA graphics card while the PC is plugged in.

Opt-in (`gpu_when_plugged_in`, off by default). The installer only contains the CPU build of ONNX
Runtime, so the GPU build and NVIDIA's CUDA libraries (~1.4 GB) plus the full-precision model (~2.5 GB;
the compact int8 model runs badly on GPUs) are downloaded once, into %LOCALAPPDATA%\\MyFlow.

The GPU build must be imported instead of the bundled CPU one, before anything imports onnxruntime:
`activate()` puts an import finder first in line for the `onnxruntime` package. If anything about it
fails, it removes itself and MyFlow keeps using the CPU exactly as before.
"""
from __future__ import annotations

import ctypes
import hashlib
import importlib.abc
import importlib.machinery
import json
import logging
import os
import re
import shutil
import sys
import urllib.request
import zipfile
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from myflow import APP_NAME, gpu
from myflow.paths import DATA_DIR, MODELS_DIR

log = logging.getLogger(APP_NAME)

ORT_VERSION = "1.32.0"  # must match the bundled onnxruntime (requirements.txt)
CUDA_PACKAGES = [  # CUDA 13 + cuDNN 9, as onnxruntime-gpu 1.32 needs
    ("nvidia-cublas", "13.10.0.20"),
    ("nvidia-cuda-runtime", "13.5.37"),
    ("nvidia-cudnn-cu13", "9.29.0.40"),
]
GPU_DIR = DATA_DIR / "gpu"
BIN_DIR = GPU_DIR / "bin"
_MARKER = GPU_DIR / "installed.json"
FP32_REPO = "istupakov/parakeet-tdt-0.6b-v2-onnx"
FP32_DIR = MODELS_DIR / "parakeet-v2-fp32"
FP32_FILES = ["config.json", "vocab.txt", "encoder-model.onnx", "encoder-model.onnx.data", "decoder_joint-model.onnx"]

active = False  # the GPU build of onnxruntime is the one in use


def wanted(cfg: dict) -> bool:
    return bool(cfg.get("gpu_when_plugged_in")) and sys.platform == "win32" and gpu.nvidia_gpu_present()


def _marker_ok() -> bool:
    try:
        info = json.loads(_MARKER.read_text())
    except Exception:
        return False
    return info == {"onnxruntime-gpu": ORT_VERSION, **dict(CUDA_PACKAGES)}


def installed() -> bool:
    model_ok = (FP32_DIR / ".complete").is_file() and all((FP32_DIR / f).is_file() for f in FP32_FILES)
    return model_ok and _marker_ok() and (GPU_DIR / "onnxruntime" / "__init__.py").is_file()


class _GpuOrtFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "onnxruntime":
            return importlib.machinery.PathFinder.find_spec(name, [str(GPU_DIR)])
        if name.startswith("onnxruntime."):
            return importlib.machinery.PathFinder.find_spec(name, path)
        return None


_finder = _GpuOrtFinder()


def activate() -> bool:
    """Use the downloaded GPU build of onnxruntime. Must run before onnxruntime is first imported."""
    global active
    if active:
        return True
    if "onnxruntime" in sys.modules or not installed():
        return False
    try:
        os.add_dll_directory(str(BIN_DIR))
    except (OSError, AttributeError):
        pass
    os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")
    sys.meta_path.insert(0, _finder)
    try:
        import onnxruntime

        ok = Path(onnxruntime.__file__).resolve().is_relative_to(GPU_DIR.resolve()) \
            and "CUDAExecutionProvider" in onnxruntime.get_available_providers()
    except Exception:
        log.exception("GPU build of onnxruntime failed to load")
        ok = False
    if not ok:
        sys.meta_path.remove(_finder)
        for mod in [m for m in sys.modules if m == "onnxruntime" or m.startswith("onnxruntime.")]:
            del sys.modules[mod]
        log.warning("GPU mode unavailable - using the CPU")
        return False
    active = True
    log.info("GPU build of onnxruntime loaded")
    return True


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


def plugged_in() -> bool:
    """True on mains power (or a desktop without a battery). Unknown counts as not plugged in."""
    s = _SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return False
    return s.ACLineStatus == 1


def release() -> None:
    """Give the graphics card back so it can power down (on battery). Only call once no GPU model is
    left: it resets the card's state for this process. The next GPU model sets it up again."""
    try:
        ctypes.WinDLL(str(BIN_DIR / "cudart64_13.dll")).cudaDeviceReset()
        log.info("Released the graphics card")
    except Exception:
        log.exception("Could not release the graphics card")


# ---- one-time download ----
def _wheel_info(name: str, version: str) -> dict:
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}-gpu-setup"})
    with urllib.request.urlopen(req, timeout=30) as r:
        files = json.load(r)["urls"]
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    for f in files:
        fn = f["filename"]
        if fn.endswith("win_amd64.whl") and (f"-{tag}-" in fn or "-py3-none-" in fn):
            return f
    raise RuntimeError(f"No Windows wheel for {name} {version}")


def _fetch(info: dict, dest: Path, progress: Callable[[int], None]) -> None:
    sha = hashlib.sha256()
    req = urllib.request.Request(info["url"], headers={"User-Agent": f"{APP_NAME}-gpu-setup"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
            sha.update(chunk)
            progress(len(chunk))
    if sha.hexdigest() != info["digests"]["sha256"]:
        raise RuntimeError(f"Checksum mismatch for {info['filename']}")


def download(status: Callable[[str], None] = lambda s: None) -> None:
    """Download the GPU build of onnxruntime, the CUDA libraries and the full-precision model."""
    if not (FP32_DIR / ".complete").is_file():
        from huggingface_hub import snapshot_download

        status("Downloading GPU model (one time, 2.5 GB)...")
        snapshot_download(FP32_REPO, local_dir=str(FP32_DIR), allow_patterns=FP32_FILES)
        (FP32_DIR / ".complete").write_text("ok")
    if _marker_ok() and (GPU_DIR / "onnxruntime" / "__init__.py").is_file():
        return
    wheels = [("onnxruntime-gpu", ORT_VERSION)] + CUDA_PACKAGES
    infos = [(n, v, _wheel_info(n, v)) for n, v in wheels]
    total, done = sum(i["size"] for *_, i in infos), [0, -1]

    def progress(n: int) -> None:
        done[0] += n
        pct = int(done[0] * 100 / total)
        if pct != done[1]:
            done[1] = pct
            status(f"Downloading GPU files (one time): {pct}% of {total / 1e9:.1f} GB")

    staging = DATA_DIR / "gpu.partial"
    shutil.rmtree(staging, ignore_errors=True)
    (staging / "bin").mkdir(parents=True)
    dll = re.compile(r"^nvidia/.+/bin/(?:x86_64/)?([^/]+\.dll)$", re.I)
    try:
        for name, version, info in infos:
            wheel = staging / info["filename"]
            _fetch(info, wheel, progress)
            with zipfile.ZipFile(wheel) as z:
                for member in z.namelist():
                    if name == "onnxruntime-gpu":
                        if member.startswith("onnxruntime/") and not member.endswith("/") \
                                and "tensorrt" not in member.lower():
                            z.extract(member, staging)
                    elif m := dll.match(member):
                        with z.open(member) as src, open(staging / "bin" / m.group(1), "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
            wheel.unlink()
            log.info("Installed %s %s for GPU mode", name, version)
        (staging / _MARKER.name).write_text(json.dumps({"onnxruntime-gpu": ORT_VERSION, **dict(CUDA_PACKAGES)}))
        shutil.rmtree(GPU_DIR, ignore_errors=True)
        staging.rename(GPU_DIR)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
