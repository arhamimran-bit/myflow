"""Speech-to-text with faster-whisper, plus text cleanup."""
from __future__ import annotations

import gc
import logging
import os
import re
import threading
import time
import weakref
from pathlib import Path
from typing import Callable

import numpy as np

from myflow import APP_NAME
from myflow import gpu, gpu_ort, parakeet
from myflow.paths import MODELS_DIR
from myflow.words import WordFixer

log = logging.getLogger(APP_NAME)

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

GPU_DEFAULT_MODEL = "large-v3-turbo"
CPU_DEFAULT_MODEL = "small"
SAMPLE_RATE = 16000
_COMPLETE = ".complete"  # marker written after a model finished downloading

_FILLERS = re.compile(r"(?i)(?<![\w'])(?:u+m+|u+h+|e+r+m+|u+h+m+|h+m+|mm+)(?![\w'])[,.]?\s*")


def tidy(text: str, remove_fillers: bool = True) -> str:
    """Remove fillers (um, uh...), fix spacing and capitalize sentence starts."""
    text = text.strip()
    if remove_fillers:
        text = _FILLERS.sub("", text)
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r"([.!?])[,;:]+", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    text = re.sub(r"^[,.;:]\s*", "", text)
    text = re.sub(r"([.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
    text = re.sub(r"\bi\b(?=[\s,.!?']|$)", "I", text)
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return text


def clean_text(text: str, cfg: dict) -> str:
    text = tidy(text, cfg.get("remove_fillers", True))
    if text and cfg.get("add_trailing_space", True):
        text += " "
    return text


def _model_dir(name: str) -> Path:
    return MODELS_DIR / name.replace("/", "--").replace("\\", "--").replace(":", "")


def _model_cached(name: str) -> bool:
    if os.path.isdir(name):
        return True
    return (_model_dir(name) / _COMPLETE).is_file() and (_model_dir(name) / "model.bin").is_file()


def _model_path(name: str) -> str:
    """Folder holding the model, downloading it first if needed.

    Files are stored as plain files (not the Hugging Face cache's symlinks): Windows can refuse to
    follow symlinks, e.g. in a process started by an installer, which made the model unloadable.
    """
    from faster_whisper.utils import download_model

    if os.path.isdir(name):
        return name
    target = _model_dir(name)
    if not _model_cached(name):
        download_model(name, output_dir=str(target))
        (target / _COMPLETE).write_text("ok")
    return str(target)


class Transcriber:
    """Loads the best model this PC can run.

    With an NVIDIA GPU on first run, it starts on the CPU right away (small download) while the GPU
    libraries and the big model download in the background, then switches to the GPU.
    """

    def __init__(self, cfg: dict, on_status: Callable[[str], None] = lambda s: None,
                 notify: Callable[[str], None] = lambda s: None):
        self.cfg = cfg
        self.on_status = on_status
        self.notify = notify
        self.lock = threading.Lock()
        self.model = None
        self.ready = threading.Event()
        self.error: str | None = None
        self.description = "starting"
        self.on_gpu = False
        self.engine = "whisper"
        self.fixer = WordFixer(cfg.get("custom_words"))
        self.gpu_failed = False  # GPU mode broke once: stay on the CPU until restart
        self._switch = threading.Lock()  # one Parakeet model load at a time

    @property
    def live_capable(self) -> bool:
        """Fast enough to type while you speak."""
        return self.engine == "parakeet" or self.on_gpu

    def _wants_parakeet(self) -> bool:
        name = self.cfg.get("model") or "auto"
        return name == "parakeet" or (name == "auto" and self.cfg.get("language") == "en")

    def _try_parakeet(self) -> bool:
        try:
            t0 = time.time()
            if not parakeet.is_cached():
                self._status("Downloading speech model (one time, about 650 MB)...")
                parakeet.download()
            self._status("Loading speech model...")
            model = self._load_parakeet(gpu_ort.active and gpu_ort.plugged_in())
        except Exception:
            log.exception("Could not load Parakeet - falling back to Whisper")
            return False
        self.model, self.engine, self.error = model, "parakeet", None
        self.ready.set()
        self._status(self._parakeet_status(model))
        log.info("Model ready: %s (%.1fs)", self.description, time.time() - t0)
        if gpu_ort.active:
            threading.Thread(target=self._power_loop, name="power", daemon=True).start()
        return True

    @staticmethod
    def _parakeet_status(model) -> str:
        return "Parakeet on GPU (plugged in)" if model.gpu else "Parakeet on CPU"

    def _load_parakeet(self, use_gpu: bool):
        """Load and warm up Parakeet on the graphics card or the CPU. GPU problems fall back to the CPU."""
        with self._switch:
            if use_gpu and not self.gpu_failed:
                try:
                    model = parakeet.Parakeet(gpu=True)
                    model.words(np.zeros(SAMPLE_RATE, dtype=np.float32))
                    return model
                except Exception:
                    log.exception("Could not use the graphics card - staying on the CPU")
                    self.gpu_failed = True
            model = parakeet.Parakeet()
            model.words(np.zeros(SAMPLE_RATE, dtype=np.float32))  # warm-up
            return model

    def _power_loop(self) -> None:
        """GPU mode: graphics card while plugged in, CPU on battery. Switches in the background; the
        current model keeps working until the new one is ready."""
        last, steady = None, 0
        while not self.gpu_failed:
            time.sleep(3)
            want = gpu_ort.plugged_in()
            steady = steady + 1 if want == last else 0
            last = want
            if steady < 1 or want == getattr(self.model, "gpu", False):
                continue  # wait until the power state has been the same for two checks
            try:
                t0 = time.time()
                new = self._load_parakeet(want)
            except Exception:
                log.exception("Switching the speech model failed")
                continue
            with self.lock:
                old, self.model = self.model, new
            self._status(self._parakeet_status(new))
            log.info("Switched to %s (%.1fs)", self.description, time.time() - t0)
            if getattr(old, "gpu", False) and not new.gpu:
                gone = weakref.ref(old)
                del old
                for _ in range(100):  # wait until a transcription still using it has finished
                    gc.collect()
                    if gone() is None:
                        gpu_ort.release()  # lets the graphics card power down on battery
                        break
                    time.sleep(0.3)
            else:
                del old

    def _gpu_download(self) -> None:
        try:
            gpu_ort.download(lambda msg: self._status(f"Parakeet on CPU ({msg})"))
            log.info("GPU mode files ready; used after the next restart")
            self.notify("GPU mode is ready. Restart MyFlow (tray menu > Restart) to use it.")
        except Exception:
            log.exception("GPU mode download failed")
        self._status(self._parakeet_status(self.model))

    def _status(self, msg: str) -> None:
        self.description = msg
        self.on_status(msg)

    def _model_names(self) -> tuple[str, str]:
        name = self.cfg.get("model") or "auto"
        en = (self.cfg.get("language") or "") == "en"
        cpu_default = CPU_DEFAULT_MODEL + (".en" if en else "")
        return (GPU_DEFAULT_MODEL if name == "auto" else name), (cpu_default if name == "auto" else name)

    def _try(self, device: str, name: str) -> bool:
        from faster_whisper import WhisperModel

        ctype = "float16" if device == "cuda" else "int8"
        try:
            t0 = time.time()
            cached = _model_cached(name)
            if cached:
                self._status(f"Loading speech model '{name}'...")
            else:
                self._status(f"Downloading speech model '{name}' (one time)...")
            model = WhisperModel(_model_path(name), device=device, compute_type=ctype,
                                 cpu_threads=max(1, (os.cpu_count() or 4) // 2))
            segs, _ = model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), beam_size=1,
                                       language=self.cfg.get("language") or None, vad_filter=False)
            list(segs)  # warm-up so the first real dictation is fast
        except Exception as e:
            log.warning("Could not load %s on %s: %s", name, device, e)
            return False
        with self.lock:
            self.model = model
        self.on_gpu = device == "cuda"
        self.error = None
        self.ready.set()
        self._status(f"{name} on {'GPU' if self.on_gpu else 'CPU'}")
        log.info("Model ready: %s (%.1fs)", self.description, time.time() - t0)
        return True

    def load(self) -> None:
        if self._wants_parakeet():
            gpu_mode = gpu_ort.wanted(self.cfg)
            if gpu_mode and gpu_ort.installed():
                gpu_ort.activate()  # before anything imports onnxruntime
            if self._try_parakeet():
                if gpu_mode and not gpu_ort.installed():
                    threading.Thread(target=self._gpu_download, name="gpu-download", daemon=True).start()
                return
        if (self.cfg.get("model") or "auto") == "parakeet":
            self.cfg = dict(self.cfg, model="auto")
        gpu.register_dll_dirs()
        device = self.cfg.get("device") or "auto"
        gpu_name, cpu_name = self._model_names()
        want_gpu = device in ("auto", "cuda") and gpu.nvidia_gpu_present()

        if want_gpu and gpu.cuda_libs_available() and _model_cached(gpu_name):
            if self._try("cuda", gpu_name):
                return
        if not want_gpu:
            if device == "cuda":
                log.warning("device=cuda but no NVIDIA GPU found - using CPU")
            if not self._try("cpu", cpu_name):
                self._fail()
            return

        # NVIDIA GPU, but something still has to be downloaded: be usable on CPU in the meantime.
        if device == "auto":
            self._try("cpu", cpu_name)
        try:
            if not gpu.cuda_libs_available():
                gpu.download_cuda_libs(self._status_keep_ready)
                gpu.register_dll_dirs()
            if self._try("cuda", gpu_name):
                self.notify(f"GPU mode on - now using {gpu_name}. Dictation is faster and more accurate.")
                return
        except Exception as e:
            log.exception("GPU setup failed")
            self.notify(f"GPU setup failed ({e}). Using CPU instead.")
        if self.model is None and not self._try("cpu", cpu_name):
            self._fail()
        elif self.model is not None:
            self._status(f"{cpu_name} on CPU")

    def _status_keep_ready(self, msg: str) -> None:
        # While downloading, keep showing that the CPU model works.
        if self.model is not None:
            msg = f"CPU mode ({msg})"
        self._status(msg)

    def _fail(self) -> None:
        have_model = parakeet.is_cached() or any(MODELS_DIR.glob(f"*/{_COMPLETE}"))
        self.error = ("Could not load the speech model. Restart MyFlow; details are in the log." if have_model
                      else "Could not download the speech model. Internet is needed once, for the first start.")
        self._status("failed to load")
        self.ready.set()

    def _prompt(self, context: str = "") -> str | None:
        """Custom vocabulary + the end of what was already said (helps continuity)."""
        parts = [self.cfg.get("vocabulary") or "", context[-200:]]
        prompt = " ".join(p.strip() for p in parts if p and p.strip())
        return prompt or None

    def detailed(self, audio: np.ndarray, context: str = "", fast: bool = False, words: bool = False):
        """Returns (segments, words): [(start_s, end_s, text)], and [(start_s, end_s, word)] if words=True.
        fast=True uses greedy decoding (live preview)."""
        self.ready.wait()
        with self.lock:
            model = self.model
        if model is None:
            raise RuntimeError(self.error or "speech model not loaded")
        if self.engine == "parakeet":
            try:
                raw = model.words(audio)
            except Exception:
                if not getattr(model, "gpu", False):
                    raise
                log.exception("The graphics card failed - switching to the CPU")
                self.gpu_failed = True
                model = self._load_parakeet(False)
                with self.lock:
                    self.model = model
                self._status(self._parakeet_status(model))
                raw = model.words(audio)
            found = [(a, b, self.fixer.fix_word(w)) for a, b, w in raw]
            text = " ".join(w for _, _, w in found)
            return ([(found[0][0], found[-1][1], text)] if found else []), found
        segs, _info = model.transcribe(
            audio,
            language=self.cfg.get("language") or None,
            beam_size=1 if fast else int(self.cfg.get("beam_size") or 5),
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,
            initial_prompt=self._prompt(context),
            word_timestamps=words,
            # live passes: never re-decode at higher temperatures, which can multiply the time taken
            **({"temperature": 0.0} if fast else {}),
        )
        out_segs, out_words = [], []
        for s in segs:
            if s.text.strip():
                out_segs.append((s.start, s.end, self.fixer.fix_text(s.text.strip())))
                for w in (s.words or []):
                    if w.word.strip():
                        out_words.append((w.start, w.end, self.fixer.fix_word(w.word.strip())))
        return out_segs, out_words

    def segments(self, audio: np.ndarray, context: str = "", fast: bool = False) -> list[tuple[float, float, str]]:
        """Transcribe and return (start_s, end_s, text) segments."""
        return self.detailed(audio, context, fast)[0]

    def transcribe(self, audio: np.ndarray, context: str = "", fast: bool = False) -> str:
        return " ".join(t for _, _, t in self.segments(audio, context, fast)).strip()
