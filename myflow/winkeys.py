"""Keyboard state polling and synthetic input (Win32). No global hook, so typing never lags."""
from __future__ import annotations

import ctypes
import struct
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

ULONG_PTR = ctypes.c_size_t
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_CONTROL = 0x11
VK_V = 0x56
VK_DUMMY = 0xE8  # unassigned; tapping it stops a lone Alt release from opening app menus


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def send_keys(events: list[tuple[int, int, int]]) -> None:
    """events: list of (vk, scan, flags)."""
    arr = (INPUT * len(events))()
    for i, (vk, scan, flags) in enumerate(events):
        arr[i].type = INPUT_KEYBOARD
        arr[i].u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def tap_dummy_key() -> None:
    send_keys([(VK_DUMMY, 0, 0), (VK_DUMMY, 0, KEYEVENTF_KEYUP)])


def send_ctrl_v() -> None:
    send_keys([(VK_CONTROL, 0, 0), (VK_V, 0, 0), (VK_V, 0, KEYEVENTF_KEYUP), (VK_CONTROL, 0, KEYEVENTF_KEYUP)])


def type_unicode(text: str) -> None:
    raw = text.encode("utf-16-le")
    units = struct.unpack(f"<{len(raw) // 2}H", raw)
    events = []
    for u in units:
        events.append((0, u, KEYEVENTF_UNICODE))
        events.append((0, u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    for i in range(0, len(events), 200):
        send_keys(events[i:i + 200])
        time.sleep(0.005)


HOTKEY_VKS = {
    "ctrl": (0xA2, 0xA3), "left ctrl": (0xA2,), "right ctrl": (0xA3,),
    "alt": (0xA4, 0xA5), "left alt": (0xA4,), "right alt": (0xA5,),
    "shift": (0xA0, 0xA1), "left shift": (0xA0,), "right shift": (0xA1,),
    "win": (0x5B, 0x5C), "left win": (0x5B,), "right win": (0x5C,),
}
CTRL_VKS = (0xA2, 0xA3)
ALT_VKS = (0xA4, 0xA5)
ALL_MODIFIER_VKS = {0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C}
# Mouse buttons, IME/reserved codes and our dummy key never count as "another key".
NON_KEYS = {0x01, 0x02, 0x04, 0x05, 0x06, 0x07, 0x0A, 0x0B, 0x0E, 0x0F,
            0x15, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x1C, 0x1D, 0x1E, 0x1F, VK_DUMMY, 0xFF}


def parse_hotkey(spec) -> list[tuple[int, ...]]:
    """["ctrl", "alt"] -> [(LCTRL, RCTRL), (LALT, RALT)]. Every group must have one key down."""
    if not spec:
        raise ValueError("hotkey is empty")
    groups = []
    for part in spec:
        if isinstance(part, int):
            groups.append((part,))
        elif str(part).lower().strip() in HOTKEY_VKS:
            groups.append(HOTKEY_VKS[str(part).lower().strip()])
        else:
            raise ValueError(f"Unknown hotkey key: {part!r}. Use: {', '.join(HOTKEY_VKS)} or a VK code number.")
    return groups


def any_modifier_down() -> bool:
    return any(key_down(vk) for vk in ALL_MODIFIER_VKS)
