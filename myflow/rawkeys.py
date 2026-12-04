"""Physical keyboard state via Raw Input.

Live typing has to lift Ctrl/Alt in software while the user keeps holding them, so GetAsyncKeyState
can no longer be trusted to say what the user's fingers are doing. Raw Input can: synthetic input
arrives with no device handle, real keys come with one. It only observes (it is not a hook), so it
can't slow down typing. Only modifier keys are tracked; nothing else is looked at or stored.
"""
from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes

from myflow import APP_NAME

log = logging.getLogger(APP_NAME)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
RID_INPUT = 0x10000003
RIDEV_INPUTSINK = 0x100
RIM_TYPEKEYBOARD = 1
RI_KEY_BREAK, RI_KEY_E0 = 1, 2
HWND_MESSAGE = wintypes.HWND(-3)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT), ("dwFlags", wintypes.DWORD),
                ("hwndTarget", wintypes.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD), ("hDevice", wintypes.HANDLE),
                ("wParam", wintypes.WPARAM)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wintypes.USHORT), ("Flags", wintypes.USHORT), ("Reserved", wintypes.USHORT),
                ("VKey", wintypes.USHORT), ("Message", wintypes.UINT), ("ExtraInformation", wintypes.ULONG)]


class RAWINPUT_KB(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("keyboard", RAWKEYBOARD), ("_pad", ctypes.c_ubyte * 16)]


user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
user32.RegisterRawInputDevices.restype = wintypes.BOOL
user32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                   ctypes.POINTER(wintypes.UINT), wintypes.UINT]
user32.GetRawInputData.restype = wintypes.UINT
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]


def modifier_vk(vkey: int, make_code: int, flags: int) -> int | None:
    """Raw Input reports generic modifier codes; turn them into left/right VKs. None = not a modifier."""
    right = bool(flags & RI_KEY_E0)
    if vkey == 0x11:
        return 0xA3 if right else 0xA2
    if vkey == 0x12:
        return 0xA5 if right else 0xA4
    if vkey == 0x10:
        return 0xA1 if make_code == 0x36 else 0xA0
    if vkey in (0x5B, 0x5C):
        return vkey
    return None


class PhysicalKeys:
    def __init__(self):
        self._down: set[int] = set()
        self.available = False
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), name="rawkeys", daemon=True).start()
        ready.wait(3)

    def is_down(self, vk: int) -> bool:
        return vk in self._down

    def all_held(self, groups: list[tuple[int, ...]]) -> bool:
        """True if every hotkey group has a key physically down."""
        return self.available and all(any(vk in self._down for vk in g) for g in groups)

    def _on_input(self, lparam) -> None:
        data = RAWINPUT_KB()
        size = wintypes.UINT(ctypes.sizeof(data))
        got = user32.GetRawInputData(wintypes.HANDLE(lparam), RID_INPUT, ctypes.byref(data), ctypes.byref(size),
                                     ctypes.sizeof(RAWINPUTHEADER))
        if got in (0, 0xFFFFFFFF) or data.header.dwType != RIM_TYPEKEYBOARD:
            return
        if not data.header.hDevice:  # synthetic input (including our own)
            return
        kb = data.keyboard
        vk = modifier_vk(kb.VKey, kb.MakeCode, kb.Flags)
        if vk is None:
            return
        if kb.Flags & RI_KEY_BREAK:
            self._down.discard(vk)
        else:
            self._down.add(vk)

    def _run(self, ready: threading.Event) -> None:
        try:
            def wndproc(hwnd, msg, wparam, lparam):
                if msg == WM_INPUT:
                    try:
                        self._on_input(lparam)
                    except Exception:
                        log.exception("Raw input error")
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc = WNDPROC(wndproc)  # keep a reference
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = hinst
            wc.lpszClassName = "MyFlowRawKeys"
            user32.RegisterClassW(ctypes.byref(wc))
            hwnd = user32.CreateWindowExW(0, wc.lpszClassName, None, 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
            dev = RAWINPUTDEVICE(0x01, 0x06, RIDEV_INPUTSINK, hwnd)  # generic desktop / keyboard
            if not hwnd or not user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev)):
                raise ctypes.WinError(ctypes.get_last_error())
            self.available = True
        except Exception:
            log.exception("Raw input unavailable - words will be typed when you let go")
            ready.set()
            return
        ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))
