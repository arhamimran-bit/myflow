"""MyFlow app: hotkey loop, transcription worker, tray icon."""
from __future__ import annotations

import ctypes
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

from myflow import APP_NAME, GITHUB_REPO, __version__
from myflow.config import load_config, setup_logging
from myflow.paths import CONFIG_PATH, FROZEN, LOG_PATH

log = logging.getLogger(APP_NAME)

# Tray icon: black circle + white mic; a small dot shows the state.
STATE_DOTS = {
    "loading": None, "idle": None, "recording": (52, 230, 120), "transcribing": (255, 255, 255),
    "paused": None, "error": (235, 60, 60),
}


def make_icon(state: str):
    from PIL import Image, ImageDraw

    s = 64
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((1, 1, s - 1, s - 1), fill=(12, 12, 14), outline=(255, 255, 255, 90), width=2)
    mic = (255, 255, 255) if state not in ("loading", "paused") else (120, 120, 125)
    d.rounded_rectangle((24, 11, 40, 37), radius=8, fill=mic)      # head
    d.arc((17, 21, 47, 45), start=0, end=180, fill=mic, width=4)   # cradle
    d.line((32, 45, 32, 52), fill=mic, width=4)                    # stem
    d.line((24, 52, 40, 52), fill=mic, width=4)                    # base
    dot = STATE_DOTS.get(state)
    if dot:
        d.ellipse((44, 4, 60, 20), fill=dot, outline=(12, 12, 14), width=2)
    return img


# --------------------------------------------------------------------------- #
# Start with Windows (HKCU Run key - same value the installer uses)
# --------------------------------------------------------------------------- #
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command() -> list[str]:
    if FROZEN:
        return [sys.executable]
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pyw if pyw.exists() else sys.executable), str(Path(__file__).resolve().parent.parent / "run.py")]


def startup_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_startup(enabled: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(launch_command()))
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


# --------------------------------------------------------------------------- #
class App:
    IDLE, RECORDING, BLOCKED = "idle", "recording", "blocked"

    def __init__(self, cfg: dict):
        from myflow import winkeys
        from myflow.audio import Recorder, Sounds
        from myflow.stt import Transcriber

        self.cfg = cfg
        self.k = winkeys
        try:
            self.groups = winkeys.parse_hotkey(cfg["hotkey"])
        except ValueError as e:
            log.error("%s - using Ctrl + Alt", e)
            cfg["hotkey"] = ["ctrl", "alt"]
            self.groups = winkeys.parse_hotkey(cfg["hotkey"])
        self.hotkey_vks = {vk for g in self.groups for vk in g}
        self.uses_alt = any(vk in winkeys.ALT_VKS for vk in self.hotkey_vks)
        self.other_vks = [vk for vk in range(1, 255) if vk not in winkeys.NON_KEYS
                          and vk not in winkeys.ALL_MODIFIER_VKS and vk not in self.hotkey_vks]
        self.sounds = Sounds(cfg["sounds"])
        self.recorder = Recorder(cfg)
        self.transcriber = Transcriber(cfg, on_status=self._on_model_status, notify=self.notify)
        self._ready_notified = False
        self.jobs: queue.Queue = queue.Queue()
        self.worker_busy = False
        self.pending = 0        # dictations released but not yet fully typed
        self.live = None        # LiveSession while recording
        self.typed_live = False  # we injected modifier presses during this recording
        self.input_lock = threading.Lock()  # held while we inject keys, so the hotkey loop isn't fooled
        self.physical = None    # real keyboard state, needed for typing while the hotkey is held
        if cfg.get("live_typing", True):
            from myflow.rawkeys import PhysicalKeys

            self.physical = PhysicalKeys()
        self.phase = self.IDLE
        self.state = "loading"  # what the user sees: loading/idle/recording/transcribing/paused/error
        self.paused = False
        self.running = True
        self.icon = None
        self.last_text = ""
        self.message: tuple[str, str, float] | None = None  # (kind, text, until)
        self.update_url: str | None = None
        self.update_version: str | None = None

    # ---- state shown in tray + overlay ----
    def hotkey_label(self) -> str:
        return " + ".join(str(k).title() for k in self.cfg["hotkey"])

    def set_state(self, state: str) -> None:
        if state in ("idle", "loading"):
            if self.paused:
                state = "paused"
            elif self.transcriber.error:
                state = "error"
            elif not self.transcriber.ready.is_set():
                state = "loading"
            else:
                state = "idle"
        self.state = state
        if self.icon is not None:
            try:
                self.icon.icon = make_icon(state)
                self.icon.title = f"{APP_NAME} - {self.status_text()}"[:127]
            except Exception:
                pass

    def status_text(self) -> str:
        return {
            "loading": self.transcriber.description,
            "idle": f"Ready - hold {self.hotkey_label()} ({self.transcriber.description})",
            "recording": "Listening...",
            "transcribing": "Transcribing...",
            "paused": "Paused",
            "error": self.transcriber.error or "Error",
        }.get(self.state, self.state)

    def show_message(self, text: str, kind: str = "info", seconds: float = 1.6) -> None:
        self.message = (kind, text, time.monotonic() + seconds)

    def current_message(self) -> tuple[str, str] | None:
        m = self.message
        if m and time.monotonic() < m[2]:
            return m[0], m[1]
        return None

    def notify(self, msg: str) -> None:
        log.info("Notification: %s", msg)
        if self.icon is not None:
            try:
                self.icon.notify(msg, APP_NAME)
            except Exception:
                pass

    # ---- live typing ----
    def release_only(self, window=None) -> bool:
        """True if the window's app must only get text once every modifier key is up."""
        apps = {str(a).lower() for a in self.cfg.get("type_on_release_apps") or []}
        if not apps:
            return False
        try:
            return self.k.window_process_name(self.k.foreground_window() if window is None else window) in apps
        except Exception:
            return False

    def _start_live(self) -> None:
        self.live = None
        if not self.cfg.get("live_typing", True) or not self.transcriber.live_capable:
            return  # too slow on this PC: type everything on release
        if self.release_only():
            return  # this app would see the typing as shortcuts: type on release
        if self.physical is None or not self.physical.all_held(self.groups):
            return  # can't see the real keys (on-screen/remote keyboard): type on release
        try:
            from myflow.live import LiveSession

            self.live = LiveSession(self.transcriber, self.recorder, self.cfg, self.type_live)
        except Exception:
            log.exception("Could not start live typing")

    def type_live(self, session, backspaces: int, text: str) -> bool:
        """Edit at the cursor while the hotkey is held. False if now isn't a good moment."""
        with self.input_lock:
            if session is not self.live or self.phase != self.RECORDING:
                return False  # released meanwhile: the final step types it
            if self.pending:
                return False  # the previous dictation must land first
            if not self.physical.all_held(self.groups):
                return False
            window = self.k.foreground_window()
            if self.release_only(window):
                return False  # switched to an app that only gets text on release
            if session.window is not None and window != session.window:
                session.can_delete = False  # never delete in a different window
                if backspaces:
                    return False
            session.window = window
            self._inject(backspaces, text)
        return True

    def _inject(self, backspaces: int, text: str) -> None:
        """Delete and type in one atomic input, even while modifier keys are held. Needs input_lock."""
        k = self.k
        down = k.modifiers_down()
        keep = {vk for vk in down if self.physical and self.physical.is_down(vk)}
        if down:
            self.typed_live = True
        k.send_keys(k.build_held_typing(text, down, keep, backspaces))
        if down:
            time.sleep(0.01)
            # Let go of anything the user released while we were typing, so no key stays stuck.
            k.release_keys([vk for vk in keep if not self.physical.is_down(vk)])

    def apply_final(self, backspaces: int, text: str) -> None:
        """Finish a live dictation. Works even if you're already holding the keys for the next one."""
        if not backspaces and not text:
            return
        can_see_keys = self.physical is not None and self.physical.available
        careful = self.release_only()
        deadline = time.monotonic() + 10
        while (careful or not can_see_keys) and self.k.any_modifier_down() and time.monotonic() < deadline:
            time.sleep(0.01)
        if careful and self.k.any_modifier_down():
            from myflow import clipboard

            clipboard.set_text(text)  # never type into it while keys are held
            self.show_message("Copied - press Ctrl+V to paste", "warn", 3)
            return
        with self.input_lock:
            self._inject(backspaces, text)

    def _submit(self, audio, session) -> None:
        self.pending += 1
        self.jobs.put((audio, session))

    def _take_live(self):
        session, self.live = self.live, None
        return session

    # ---- hotkey polling ----
    def hotkey_down(self) -> bool:
        with self.input_lock:
            if not all(any(self.k.key_down(vk) for vk in g) for g in self.groups):
                return False
            # While typing live we re-press the hotkey in software, so also ask the real keyboard.
            return self.live is None or self.physical.all_held(self.groups)

    def any_hotkey_key_down(self) -> bool:
        return any(self.k.key_down(vk) for vk in self.hotkey_vks)

    def other_keys_down(self) -> set[int]:
        with self.input_lock:  # don't see the Backspace we're typing as the user's
            return {vk for vk in self.other_vks if self.k.key_down(vk)}

    def poll_loop(self) -> None:
        k = self.k
        min_hold = self.cfg["min_hold_ms"] / 1000
        max_rec = self.cfg["max_record_seconds"]
        started = 0.0
        confirmed = False
        warned_no_audio = False
        baseline: set[int] = set()
        last_dummy = 0.0
        while self.running:
            time.sleep(0.01)
            try:
                if self.paused:
                    if self.phase == self.RECORDING:
                        self.recorder.stop()
                        if self.live:
                            self._take_live().cancel()
                        self.phase = self.BLOCKED
                    continue

                if self.phase == self.IDLE:
                    if self.hotkey_down():
                        baseline = self.other_keys_down()  # ignore keys already held (or stuck)
                        started = time.monotonic()
                        confirmed = warned_no_audio = False
                        self.phase = self.RECORDING
                        try:
                            self.recorder.start()
                        except Exception as e:
                            log.exception("Microphone error")
                            self.notify(f"Can't open the microphone: {e}")
                            self.show_message("Microphone not available", "error", 2.5)
                            self.phase = self.BLOCKED
                    else:
                        self.recorder.maintain()
                    continue

                if self.phase == self.RECORDING:
                    held = time.monotonic() - started
                    if self.live and (k.key_down(0x01) or k.key_down(0x02)):
                        self.live.can_delete = False  # a click may have moved the cursor
                    extra = self.other_keys_down() - baseline
                    if extra:
                        # Ctrl+Alt+<something> is a normal shortcut, not dictation.
                        self.recorder.stop()
                        if self.live:
                            self._take_live().cancel()
                        if confirmed:
                            self.sounds.play("cancel")
                            log.info("Cancelled: another key was pressed (VK %s)",
                                     ", ".join(f"0x{v:02X}" for v in sorted(extra)))
                        self.phase = self.BLOCKED
                        if confirmed:
                            self._settle_state()
                    elif not self.hotkey_down():
                        if confirmed:
                            time.sleep(0.2)  # people let go a moment before the last word ends
                        audio = self.recorder.stop()
                        self.phase = self.BLOCKED
                        if confirmed:
                            self.sounds.play("stop")
                            self._submit(audio, self._take_live())
                            self.set_state("transcribing")
                    elif not confirmed and held >= min_hold and self.recorder.first_audio.is_set():
                        confirmed = True
                        self.sounds.play("start")
                        self._start_live()
                        self.set_state("recording")
                    elif not confirmed and held > 2.0 and not warned_no_audio:
                        warned_no_audio = True
                        self.show_message("Microphone isn't sending audio", "error", 2.5)
                    elif confirmed and held >= max_rec:
                        self.sounds.play("stop")
                        self._submit(self.recorder.stop(), self._take_live())
                        self.phase = self.BLOCKED
                        self.set_state("transcribing")

                # If Alt is held without Ctrl (Ctrl released first), tap an unassigned key so that
                # releasing Alt doesn't open the focused app's menu bar.
                if self.uses_alt and confirmed and self.phase != self.IDLE:
                    if any(k.key_down(v) for v in k.ALT_VKS) and not any(k.key_down(v) for v in k.CTRL_VKS):
                        if time.monotonic() - last_dummy > 0.05:
                            k.tap_dummy_key()
                            last_dummy = time.monotonic()

                if self.phase == self.BLOCKED and self.physical and self.physical.available:
                    # never leave a software-pressed modifier stuck after the real key is up
                    with self.input_lock:
                        stuck = [vk for vk in self.hotkey_vks if k.key_down(vk) and not self.physical.is_down(vk)]
                        if stuck and self.typed_live:
                            k.release_keys(stuck)

                if self.phase == self.BLOCKED and not self.any_hotkey_key_down():
                    self.typed_live = False
                    self.phase = self.IDLE
                    confirmed = False
            except Exception:
                log.exception("Error in hotkey loop")
                self.phase = self.BLOCKED
                time.sleep(0.2)

    # ---- transcription worker ----
    def worker_loop(self) -> None:
        from myflow.stt import SAMPLE_RATE, clean_text

        while self.running:
            try:
                audio, session = self.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            self.worker_busy = True
            try:
                if self.phase != self.RECORDING:
                    self.set_state("transcribing")
                dur = len(audio) / SAMPLE_RATE
                typed = bool(session and session.screen)
                if not typed and (dur < 0.25 or float(abs(audio).max(initial=0)) < 0.002):
                    log.info("Skipped: too short or silent (%.2fs)", dur)
                    if session:
                        session.cancel()
                    self.show_message("Didn't hear anything", "info")
                    continue
                t0 = time.monotonic()
                if session:
                    back, rest, full = session.finish(audio)
                    log.info("Transcribed %.1fs of audio; finished %.2fs after release", dur, time.monotonic() - t0)
                    if not full.strip():
                        self.show_message("Didn't catch that", "info")
                        continue
                    self.last_text = full
                    if session.window is not None and self.k.foreground_window() != session.window:
                        from myflow.live import edit_for

                        back, rest = edit_for(session.screen, full, can_delete=False)
                    self.apply_final(back, rest)
                    continue
                text = clean_text(self.transcriber.transcribe(audio), self.cfg)
                log.info("Transcribed %.1fs of audio in %.2fs (%d chars)", dur, time.monotonic() - t0, len(text))
                if not text.strip():
                    self.show_message("Didn't catch that", "info")
                    continue
                self.last_text = text
                if self.phase == self.RECORDING and self.physical and self.physical.available:
                    self.apply_final(0, text)  # you're already holding the keys for the next one
                else:
                    self.insert(text)
            except Exception as e:
                log.exception("Transcription failed")
                self.show_message("Something went wrong", "error", 2.5)
                self.notify(f"Transcription failed: {e}")
            finally:
                self.pending -= 1
                self.worker_busy = False
                if self.state != "recording":
                    self._settle_state()

    def _settle_state(self) -> None:
        """After recording/transcribing: show 'transcribing' if work is pending, else idle."""
        self.set_state("transcribing" if self.worker_busy or not self.jobs.empty() else "idle")

    def insert(self, text: str) -> None:
        from myflow import clipboard

        k = self.k
        # Wait until the user lets go of all modifiers, otherwise Ctrl+V becomes Ctrl+Alt+V.
        deadline = time.monotonic() + 10
        while k.any_modifier_down() and time.monotonic() < deadline:
            time.sleep(0.01)
        if k.any_modifier_down():
            clipboard.set_text(text)
            self.show_message("Copied - press Ctrl+V to paste", "warn", 3)
            return
        if self.cfg["insert_method"] == "type":
            k.type_unicode(text)
            return
        saved = clipboard.snapshot() if self.cfg["restore_clipboard"] else None
        seq = clipboard.set_text(text)
        time.sleep(0.03)
        k.send_ctrl_v()
        if saved is not None:
            time.sleep(0.45)  # let the target app read the clipboard before restoring
            if clipboard.sequence_number() == seq:
                clipboard.restore(saved)

    def paste_last(self) -> None:
        if self.last_text:
            threading.Thread(target=self.insert, args=(self.last_text,), daemon=True).start()

    # ---- updates ----
    def update_loop(self) -> None:
        from myflow import updates

        time.sleep(20)
        while self.running and self.cfg.get("check_for_updates", True) and GITHUB_REPO:
            try:
                info = updates.latest_release()
                if info and updates.is_newer(info[0]) and info[0] != self.update_version:
                    self.update_version, self.update_url = info
                    self.notify(f"MyFlow {info[0]} is available. Right-click the tray icon to download it.")
                    if self.icon is not None:
                        self.icon.update_menu()
            except Exception as e:
                log.info("Update check failed: %s", e)
            for _ in range(24 * 3600 // 5):
                if not self.running:
                    return
                time.sleep(5)

    # ---- tray ----
    def build_tray(self):
        import pystray
        from pystray import Menu, MenuItem as Item

        def toggle_pause(icon, item):
            self.paused = not self.paused
            self.set_state("idle")

        def toggle_startup(icon, item):
            try:
                set_startup(not startup_enabled())
            except Exception as e:
                self.notify(f"Couldn't change startup setting: {e}")

        def open_settings(icon, item):
            subprocess.Popen(["notepad.exe", str(CONFIG_PATH)])

        def open_log(icon, item):
            subprocess.Popen(["notepad.exe", str(LOG_PATH)])

        def open_url(url):
            return lambda icon, item: os.startfile(url)

        def restart(icon, item):
            subprocess.Popen(launch_command() + ["--restart"], creationflags=subprocess.DETACHED_PROCESS)
            self.quit()

        repo_url = f"https://github.com/{GITHUB_REPO}" if GITHUB_REPO else None
        menu = Menu(
            Item(lambda item: self.status_text()[:120], None, enabled=False),
            Item(lambda item: f"Update available: v{self.update_version} - download",
                 lambda icon, item: os.startfile(self.update_url) if self.update_url else None,
                 visible=lambda item: bool(self.update_url)),
            Menu.SEPARATOR,
            Item("Paused", toggle_pause, checked=lambda item: self.paused),
            Item("Start with Windows", toggle_startup, checked=lambda item: startup_enabled()),
            Item("Re-paste last dictation", lambda icon, item: self.paste_last(),
                 enabled=lambda item: bool(self.last_text)),
            Menu.SEPARATOR,
            Item("Settings...", open_settings),
            Item("Restart (apply settings)", restart),
            Item("Open log", open_log),
            Item(f"About MyFlow v{__version__}", open_url(repo_url), visible=bool(repo_url)),
            Menu.SEPARATOR,
            Item("Quit", lambda icon, item: self.quit()),
        )
        self.icon = pystray.Icon(APP_NAME, make_icon("loading"), f"{APP_NAME} - starting", menu)
        return self.icon

    def quit(self) -> None:
        self.running = False
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:
                pass

    # ---- main ----
    def _on_model_status(self, _msg: str) -> None:
        self.set_state(self.state)
        if self.transcriber.ready.is_set() and not self.transcriber.error and not self._ready_notified:
            self._ready_notified = True  # tell the user as soon as dictation works (even if GPU setup continues)
            self.notify(f"Ready. Hold {self.hotkey_label()}, speak, and let go.")

    def _load(self) -> None:
        self.transcriber.load()
        self.set_state("idle")
        if self.transcriber.error:
            self.notify(self.transcriber.error)
        else:
            self._on_model_status("")

    def run(self) -> None:
        for target in (self._load, self.poll_loop, self.worker_loop, self.update_loop):
            threading.Thread(target=target, daemon=True).start()
        self.build_tray().run_detached()
        if self.cfg["show_overlay"]:
            try:
                from myflow.overlay import Overlay

                Overlay(self).run()  # Tk main loop; returns when the app quits
            except Exception:
                log.exception("Overlay failed - continuing without it")
        while self.running:
            time.sleep(0.2)
        self.quit()


# --------------------------------------------------------------------------- #
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
MUTEX_NAME = "MyFlow-single-instance"  # the installer checks this name too
_mutex = None


def single_instance(wait_seconds: float = 0) -> bool:
    global _mutex
    deadline = time.monotonic() + wait_seconds
    while True:
        handle = _kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            _mutex = handle
            return True
        _kernel32.CloseHandle(handle)
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


def selftest(out_path: str) -> int:
    """Used by the release build to check that the packaged app has everything it needs."""
    lines, ok = [f"MyFlow {__version__}"], True
    try:  # GPU mode (opt-in, files downloaded later): only informational, never fails the test
        from myflow import gpu_ort

        if not gpu_ort.installed():
            gpu_line = "info GPU mode: not installed"
        elif gpu_ort.activate():  # must happen before onnxruntime is imported below
            import numpy as np

            from myflow import parakeet

            parakeet.Parakeet(gpu=True).words(np.zeros(16000, np.float32))
            gpu_line = "info GPU mode: works on the graphics card"
        else:
            gpu_line = "info GPU mode: installed but could not be loaded"
    except Exception as e:
        gpu_line = f"info GPU mode: {e!r}"
    checks = [
        ("numpy", "import numpy as m"), ("ctranslate2", "import ctranslate2 as m"),
        ("faster_whisper", "import faster_whisper as m"), ("onnxruntime", "import onnxruntime as m"),
        ("onnx_asr", "import onnx_asr as m"),
        ("sounddevice", "import sounddevice as m"), ("pystray", "import pystray as m"),
        ("PIL", "import PIL as m"), ("win32clipboard", "import win32clipboard as m"),
        ("tkinter", "import tkinter as m"), ("av", "import av as m"),
    ]
    for name, stmt in checks:
        try:
            ns: dict = {}
            exec(stmt, ns)
            lines.append(f"ok   {name} {getattr(ns['m'], '__version__', '')}")
        except Exception as e:
            ok = False
            lines.append(f"FAIL {name}: {e!r}")
    try:
        from importlib.resources import files

        data = [p.name for p in files("onnx_asr.preprocessors").joinpath("data").iterdir()]
        assert any(n.endswith(".onnx") or n.endswith(".npz") for n in data), data
        lines.append("ok   parakeet preprocessor files")
    except Exception as e:
        ok = False
        lines.append(f"FAIL parakeet preprocessor files: {e!r}")
    try:
        import numpy as np

        from myflow import parakeet

        if parakeet.is_cached():  # on a PC that has the model, really run it
            parakeet.Parakeet().words(np.zeros(16000, np.float32))
            lines.append("ok   parakeet model runs")
        else:
            lines.append("info parakeet model not downloaded - not run")
    except Exception as e:
        ok = False
        lines.append(f"FAIL parakeet model: {e!r}")
    try:
        from faster_whisper.vad import get_vad_model

        get_vad_model()
        lines.append("ok   silero VAD model")
    except Exception as e:
        ok = False
        lines.append(f"FAIL silero VAD: {e!r}")
    try:
        import ctranslate2

        lines.append(f"info CUDA devices: {ctranslate2.get_cuda_device_count()}")
    except Exception as e:
        lines.append(f"info CUDA check: {e!r}")
    lines.append(gpu_line)
    lines.append("PASS" if ok else "FAILED")
    Path(out_path).write_text("\n".join(lines), encoding="utf-8")
    return 0 if ok else 1


def install_crash_logging() -> None:
    """Write native crashes and uncaught exceptions (any thread) to the log folder."""
    import faulthandler

    from myflow.paths import DATA_DIR

    try:
        crash_file = open(DATA_DIR / "crash.log", "a", encoding="utf-8")
        faulthandler.enable(file=crash_file, all_threads=True)
    except Exception:
        pass

    def on_exception(exc_type, exc, tb):
        log.critical("Uncaught exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = on_exception
    threading.excepthook = lambda a: log.critical("Uncaught exception in thread %s", a.thread.name if a.thread else "?",
                                                  exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def main() -> None:
    # pythonw / windowed exe have no console; libraries that print must not crash.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        out = sys.argv[i + 1] if len(sys.argv) > i + 1 else "selftest.txt"
        sys.exit(selftest(out))

    setup_logging()
    install_crash_logging()
    if not single_instance(wait_seconds=10 if "--restart" in sys.argv else 0):
        log.info("Already running - exiting.")
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    cfg = load_config()
    log.info("Starting %s %s (%s) with hotkey %s", APP_NAME, __version__,
             "installed" if FROZEN else "from source", cfg["hotkey"])
    App(cfg).run()
    log.info("Quit")
    logging.shutdown()
    # Hard exit: unloading a CUDA model at interpreter shutdown can hang on Windows, which would leave
    # a hidden process holding the single-instance lock.
    os._exit(0)
