"""NVIDIA GPU support.

faster-whisper (CTranslate2) needs NVIDIA's cuBLAS and cuDNN libraries to use the GPU. They are big
(~1.3 GB), so instead of bundling them in the installer, MyFlow downloads the official NVIDIA wheels
from PyPI the first time it runs on a PC with an NVIDIA GPU, and keeps only the DLLs.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import site
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from myflow import APP_NAME
from myflow.paths import CUDA_DIR, DATA_DIR

log = logging.getLogger(APP_NAME)

# Versions known to work with ctranslate2 4.x (CUDA 12 + cuDNN 9).
CUDA_PACKAGES = [
    ("nvidia-cublas-cu12", "12.9.2.10"),
    ("nvidia-cudnn-cu12", "9.29.0.40"),
    ("nvidia-cuda-nvrtc-cu12", "12.9.86"),
]
REQUIRED_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll")
_MARKER = CUDA_DIR / "installed.json"
_registered: set[str] = set()


def nvidia_gpu_present() -> bool:
    if sys.platform != "win32":
        return False
    try:
        ctypes.WinDLL("nvcuda.dll")  # installed by the NVIDIA display driver
        return True
    except OSError:
        return False


def _pip_cuda_dirs() -> list[Path]:
    """CUDA DLLs from pip-installed nvidia-* wheels (developer setups)."""
    out = []
    try:
        roots = site.getsitepackages()
    except Exception:
        roots = []
    for root in roots:
        nv = Path(root) / "nvidia"
        if nv.is_dir():
            out += [p for p in nv.glob("*/bin") if p.is_dir()]
    return out


def _dll_dirs() -> list[Path]:
    dirs = _pip_cuda_dirs()
    if _MARKER.exists():
        dirs.append(CUDA_DIR)
    return dirs


def cuda_libs_available() -> bool:
    present = {p.name.lower() for d in _dll_dirs() for p in d.glob("*.dll")}
    return all(name.lower() in present for name in REQUIRED_DLLS)


def register_dll_dirs() -> None:
    """Make the CUDA DLLs findable. Safe to call repeatedly (e.g. right after a download)."""
    for d in _dll_dirs():
        s = str(d)
        if s in _registered:
            continue
        _registered.add(s)
        try:
            os.add_dll_directory(s)
        except (OSError, AttributeError):
            pass
        os.environ["PATH"] = s + os.pathsep + os.environ.get("PATH", "")


def _wheel_info(name: str, version: str) -> dict:
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}-gpu-setup"})
    with urllib.request.urlopen(req, timeout=30) as r:
        meta = json.load(r)
    for f in meta["urls"]:
        if f["filename"].endswith("win_amd64.whl"):
            return f
    raise RuntimeError(f"No Windows wheel for {name} {version}")


def download_cuda_libs(progress: Callable[[str], None] = lambda s: None) -> None:
    """Download cuBLAS/cuDNN wheels from PyPI and extract their DLLs into CUDA_DIR."""
    infos = [(n, v, _wheel_info(n, v)) for n, v in CUDA_PACKAGES]
    total = sum(i["size"] for _, _, i in infos)
    done = 0
    staging = DATA_DIR / "cuda.partial"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    dll_pattern = re.compile(r"^nvidia/[^/]+/bin/([^/]+\.dll)$", re.I)
    try:
        for name, version, info in infos:
            wheel = staging / info["filename"]
            sha = hashlib.sha256()
            req = urllib.request.Request(info["url"], headers={"User-Agent": f"{APP_NAME}-gpu-setup"})
            last_pct = -1
            with urllib.request.urlopen(req, timeout=60) as r, open(wheel, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    sha.update(chunk)
                    done += len(chunk)
                    pct = int(done * 100 / total)
                    if pct != last_pct:
                        last_pct = pct
                        progress(f"Downloading GPU speed-up: {pct}% of {total / 1e9:.1f} GB")
            if sha.hexdigest() != info["digests"]["sha256"]:
                raise RuntimeError(f"Checksum mismatch for {info['filename']}")
            with zipfile.ZipFile(wheel) as z:
                for member in z.namelist():
                    m = dll_pattern.match(member)
                    if m:
                        with z.open(member) as src, open(staging / m.group(1), "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
            wheel.unlink()
            log.info("Installed GPU libraries from %s %s", name, version)
        (staging / _MARKER.name).write_text(json.dumps(dict(CUDA_PACKAGES), indent=2))
        shutil.rmtree(CUDA_DIR, ignore_errors=True)
        staging.rename(CUDA_DIR)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
