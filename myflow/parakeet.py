"""NVIDIA Parakeet TDT (English), run on the CPU with ONNX Runtime.

Much lighter than Whisper large: no graphics card needed, and the time taken grows with the length of
the audio, so short live passes are quick. Model: nvidia/parakeet-tdt-0.6b-v2 (CC-BY-4.0), ONNX export
by istupakov.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

from myflow.paths import MODELS_DIR

NAME = "parakeet-tdt-0.6b-v2"
REPO = "istupakov/parakeet-tdt-0.6b-v2-onnx"
FILES = ["config.json", "vocab.txt", "encoder-model.int8.onnx", "decoder_joint-model.int8.onnx"]
MODEL_DIR = MODELS_DIR / "parakeet-v2-int8"
_COMPLETE = MODEL_DIR / ".complete"
SR = 16000
CHUNK_S = 28.0  # longer recordings are split at pauses to keep memory flat

Segment = tuple[float, float, str]


def is_cached() -> bool:
    return _COMPLETE.is_file() and all((MODEL_DIR / f).is_file() for f in FILES)


def download() -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(REPO, local_dir=str(MODEL_DIR), allow_patterns=FILES)
    _COMPLETE.write_text("ok")


def tokens_to_words(tokens: list[str], times: list[float]) -> list[Segment]:
    """Join model tokens (a leading space starts a new word) into (start, end, word)."""
    words: list[list] = []
    for tok, t in zip(tokens, times):
        if not words or tok.startswith(" "):
            words.append([t, t + 0.08, tok.strip()])
        else:
            words[-1][1] = t + 0.08
            words[-1][2] += tok
    return [(a, b, w) for a, b, w in words if w]


def _split_point(audio: np.ndarray) -> int:
    """Quietest moment between CHUNK_S-8s and CHUNK_S."""
    a, b, win = int((CHUNK_S - 8) * SR), int(CHUNK_S * SR), int(0.1 * SR)
    frames = audio[a:b][: (b - a) // win * win].reshape(-1, win)
    return a + int(np.argmin((frames * frames).mean(axis=1))) * win + win // 2


class Parakeet:
    def __init__(self, path: Path = MODEL_DIR, gpu: bool = False):
        import onnx_asr
        import onnxruntime as rt

        options = rt.SessionOptions()
        options.intra_op_num_threads = max(2, min(6, (os.cpu_count() or 4) // 2))
        # Without this, idle threads busy-wait: several times more CPU use (and fan noise).
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        # Don't keep scratch memory from the longest dictation forever: 100-250 MB less, same speed.
        options.enable_cpu_mem_arena = False
        options.log_severity_level = 3  # no harmless warnings on the console
        if gpu:  # full-precision model: the int8 one mostly falls back to the CPU on graphics cards
            from myflow import gpu_ort

            model = onnx_asr.load_model(f"nemo-{NAME}", str(gpu_ort.FP32_DIR), sess_options=options,
                                        providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
            if model.asr._encoder.get_providers()[0] != "CUDAExecutionProvider":
                raise RuntimeError("the graphics card could not be used")
        else:
            model = onnx_asr.load_model(f"nemo-{NAME}", str(path), quantization="int8", sess_options=options,
                                        providers=["CPUExecutionProvider"])
        self.gpu = gpu
        self.model = model.with_timestamps()

    def _recognize(self, audio: np.ndarray) -> list[Segment]:
        # A little silence at the end helps the model finish the last word.
        padded = np.concatenate([audio, np.zeros(int(0.4 * SR), np.float32)])
        r = self.model.recognize(padded, sample_rate=SR)
        return tokens_to_words(r.tokens or [], r.timestamps or [])

    def words(self, audio: np.ndarray) -> list[Segment]:
        out: list[Segment] = []
        start = 0
        while len(audio) - start > CHUNK_S * SR:
            cut = _split_point(audio[start:])
            out += [(a + start / SR, b + start / SR, w) for a, b, w in self._recognize(audio[start:start + cut])]
            start += cut
        if len(audio) - start > 0:
            out += [(a + start / SR, b + start / SR, w) for a, b, w in self._recognize(audio[start:])]
        return out
