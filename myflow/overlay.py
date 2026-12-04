"""The on-screen pill: minimal black + glowing white, with a green light while the mic is live.

On hotkey press a small circle expands into a pill with live voice bars; while transcribing it shrinks
to three pulsing dots; then it collapses back into a circle and fades out.

Drawn with Pillow and shown through a per-pixel-alpha layered window (UpdateLayeredWindow), so it is
anti-aliased, fades smoothly, never takes keyboard focus and lets mouse clicks pass through.
Tk is only used as the window host / event loop.
"""
from __future__ import annotations

import ctypes
import math
import time
from ctypes import wintypes
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

if TYPE_CHECKING:
    from myflow.app import App

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                       ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
                                       ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]

GWL_EXSTYLE = -20
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x08, 0x20, 0x80
WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x80000, 0x08000000
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 2

# ---- Look: minimal black pill, glowing white, green "mic is live" light (logical px at 100%) ----
PILL_H = 34
W_RECORDING = 118
W_WORKING = 70
W_MAX = 460
MARGIN = 22  # room for the glow / shadow around the pill
SS = 2  # supersampling for anti-aliasing
PILL_FILL = (10, 10, 12, 238)
WHITE = (255, 255, 255)
GREEN = (52, 230, 120)
FPS = 60
TEXT_X = 34  # where live text starts inside the pill


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("seguisb.ttf", "segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _approach(cur: float, target: float, rate: float) -> float:
    """Frame-rate friendly exponential ease toward target."""
    return cur + (target - cur) * rate


class Overlay:
    def __init__(self, app: "App"):
        import tkinter as tk

        self.app = app
        try:
            self.scale = user32.GetDpiForSystem() / 96.0
        except Exception:
            self.scale = 1.0
        self.w = int((W_MAX + 2 * MARGIN) * self.scale)
        self.h = int((PILL_H + 2 * MARGIN) * self.scale)

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.geometry(f"{self.w}x{self.h}+-32000+-32000")
        self.root.update_idletasks()
        self.hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        ex |= WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex)
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

        # Off-screen 32-bit bitmap that UpdateLayeredWindow copies from
        self.screen_dc = user32.GetDC(None)
        self.mem_dc = gdi32.CreateCompatibleDC(self.screen_dc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = self.w, -self.h  # top-down
        bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
        self.bits = ctypes.c_void_p()
        self.bitmap = gdi32.CreateDIBSection(self.mem_dc, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.mem_dc, self.bitmap)

        self.font = _font(int(13 * self.scale * SS))
        self.pos = (0, 0)
        self.t0 = time.monotonic()
        # animated values
        self.alpha = 0.0      # whole-window opacity
        self.width = PILL_H   # pill width in logical px (starts as a circle)
        self.content_a = 0.0  # opacity of what's inside the pill
        self.level = 0.0
        self.bars = [0.0] * 7
        self.kind, self.text = "", ""
        self.live = ("", "")  # (final, tentative) words shown while speaking
        self.visible = False

    # ---- helpers ----
    def _u(self, v: float) -> float:
        """logical px -> supersampled bitmap px"""
        return v * self.scale * SS

    def _live_width(self) -> float:
        final, tent = self.live
        full = " ".join(p for p in (final, tent) if p)
        if not full:
            return 0.0
        return self.font.getlength(full) / (self.scale * SS) + TEXT_X + 18

    def _target_width(self, kind: str, text: str) -> float:
        if kind in ("recording", "finalizing"):
            lw = self._live_width()
            if lw:
                return min(W_MAX, max(W_RECORDING, lw))
            return W_RECORDING if kind == "recording" else W_WORKING
        if kind in ("transcribing", "preparing"):
            return W_WORKING
        tw = self.font.getlength(text) / (self.scale * SS)
        return min(W_MAX, tw + 44)

    # ---- drawing ----
    def _render(self, t: float) -> Image.Image:
        u = self._u
        S = self.scale * SS
        # Only draw the area around the pill (cheaper), then centre it in the window.
        wc = int(math.ceil((self.width + 2 * MARGIN) * self.scale))
        wc += wc % 2
        W, H = wc * SS, self.h * SS
        pw, ph = u(self.width), u(PILL_H)
        x1 = (W - pw) / 2
        y1 = u(MARGIN)
        x2, y2 = x1 + pw, y1 + ph
        cy = (y1 + y2) / 2
        r = ph / 2

        # Glow + shadow are blurred at low resolution (cheap), then scaled up.
        lo = Image.new("RGBA", (W // 4, H // 4), (0, 0, 0, 0))
        dl = ImageDraw.Draw(lo)
        q = 0.25
        dl.rounded_rectangle((x1 * q, (y1 + u(2)) * q, x2 * q, (y2 + u(2)) * q), radius=r * q, fill=(0, 0, 0, 110))
        dl.rounded_rectangle((x1 * q - 1, y1 * q - 1, x2 * q + 1, y2 * q + 1), radius=r * q + 1,
                             outline=WHITE + (70,), width=2)
        lo = lo.filter(ImageFilter.GaussianBlur(S * 1.6))
        img = lo.resize((W, H), Image.BILINEAR)

        d = ImageDraw.Draw(img)
        d.rounded_rectangle((x1, y1, x2, y2), radius=r, fill=PILL_FILL,
                            outline=WHITE + (int(70 + 40 * self.alpha),), width=max(1, int(S * 0.8)))

        ca = self.content_a
        if ca > 0.01:
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            dc = ImageDraw.Draw(layer)
            has_live = any(self.live)
            if self.kind == "finalizing" and not has_live:
                self.kind = "transcribing"
            if self.kind in ("recording", "finalizing"):
                # green "mic is live" light (white once the mic is off and we're finishing up)
                gx = x1 + u(17)
                pulse = 0.5 + 0.5 * math.sin(t * (4.0 if self.kind == "recording" else 7.0))
                color = GREEN if self.kind == "recording" else WHITE
                gr = u(3.6)
                halo = u(6 + 2.5 * pulse)
                dc.ellipse((gx - halo, cy - halo, gx + halo, cy + halo), fill=color + (int(55 + 35 * pulse),))
                dc.ellipse((gx - gr, cy - gr, gx + gr, cy + gr), fill=color + (255,))
            if self.kind in ("recording", "finalizing") and has_live:
                self._draw_live_text(layer, x1 + u(TEXT_X), x2 - u(16), cy)
            elif self.kind == "recording":
                n = len(self.bars)  # glowing white voice bars
                bw, gap = u(2.6), u(4.0)
                total = n * bw + (n - 1) * gap
                bx = x1 + u(36) + (pw - u(36) - u(16) - total) / 2
                maxh = ph - u(14)
                for i, b in enumerate(self.bars):
                    h = max(bw, maxh * b)
                    x = bx + i * (bw + gap)
                    dc.rounded_rectangle((x, cy - h / 2, x + bw, cy + h / 2), radius=bw / 2, fill=WHITE + (255,))
            elif self.kind in ("transcribing", "preparing"):
                # three white dots in a soft wave
                for i in range(3):
                    ph_i = t * 6.0 - i * 0.7
                    k = 0.5 + 0.5 * math.sin(ph_i)
                    dr = u(2.6 + 0.9 * k)
                    dx = (x1 + x2) / 2 + (i - 1) * u(11)
                    dy = cy - u(2.5) * k
                    dc.ellipse((dx - dr, dy - dr, dx + dr, dy + dr), fill=WHITE + (int(110 + 145 * k),))
            else:
                dc.text(((x1 + x2) / 2, cy), self.text, font=self.font, fill=WHITE + (240,), anchor="mm")

            # white glow under the content
            glow = layer.resize((W // 4, H // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(S * 0.9))
            glow = glow.resize((W, H), Image.BILINEAR)
            if ca < 1:
                a = layer.getchannel("A").point(lambda v: int(v * ca))
                layer.putalpha(a)
                ga = glow.getchannel("A").point(lambda v: int(v * ca))
                glow.putalpha(ga)
            img = Image.alpha_composite(img, glow)
            img = Image.alpha_composite(img, glow)
            img = Image.alpha_composite(img, layer)
        small = img.resize((wc, self.h), Image.LANCZOS)
        full = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        full.paste(small, ((self.w - wc) // 2, 0))
        return full

    def _draw_live_text(self, layer: Image.Image, left: float, right: float, cy: float) -> None:
        """Final words in white, tentative words dimmer; if too long, show the end with a left fade."""
        final, tent = self.live
        avail = int(right - left)
        if avail <= 4:
            return
        f = self.font
        gap = f.getlength(" ")
        wf = f.getlength(final) if final else 0.0
        wt = f.getlength(tent) if tent else 0.0
        total = wf + wt + (gap if final and tent else 0.0)
        x = 0.0 if total <= avail else avail - total
        h = int(self._u(PILL_H))
        strip = Image.new("RGBA", (avail, h), (0, 0, 0, 0))
        ds = ImageDraw.Draw(strip)
        mid = h / 2
        if final:
            ds.text((x, mid), final, font=f, fill=WHITE + (250,), anchor="lm")
        if tent:
            ds.text((x + wf + (gap if final else 0), mid), tent, font=f, fill=WHITE + (150,), anchor="lm")
        if total > avail:  # fade out the beginning
            fade = int(self._u(26))
            ramp = Image.linear_gradient("L").rotate(90, expand=True).resize((fade, h))
            ramp = ramp.transpose(Image.FLIP_LEFT_RIGHT)
            alpha = strip.getchannel("A")
            alpha.paste(Image.composite(alpha.crop((0, 0, fade, h)), Image.new("L", (fade, h), 0), ramp), (0, 0))
            strip.putalpha(alpha)
        layer.alpha_composite(strip, (int(left), int(cy - mid)))

    def _present(self, img: Image.Image) -> None:
        a = np.asarray(img, dtype=np.uint16)
        alpha = a[..., 3]
        out = np.empty((self.h, self.w, 4), dtype=np.uint8)  # premultiplied BGRA
        out[..., 0] = a[..., 2] * alpha // 255
        out[..., 1] = a[..., 1] * alpha // 255
        out[..., 2] = a[..., 0] * alpha // 255
        out[..., 3] = alpha
        ctypes.memmove(self.bits, out.ctypes.data, out.nbytes)
        blend = BLENDFUNCTION(0, 0, max(0, min(255, int(self.alpha * 255))), 1)
        pt = wintypes.POINT(*self.pos)
        size = wintypes.SIZE(self.w, self.h)
        src = wintypes.POINT(0, 0)
        user32.UpdateLayeredWindow(self.hwnd, self.screen_dc, ctypes.byref(pt), ctypes.byref(size), self.mem_dc,
                                   ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA)

    def _place(self) -> None:
        """Bottom-center of the monitor you're working on."""
        mon = user32.MonitorFromWindow(user32.GetForegroundWindow(), 1)  # MONITOR_DEFAULTTOPRIMARY
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if mon and user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            r = info.rcWork
        else:
            r = wintypes.RECT(0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
        x = r.left + (r.right - r.left - self.w) // 2
        y = r.bottom - self.h - int(20 * self.scale)
        self.pos = (x, y)
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    # ---- animation ----
    def _wanted(self) -> tuple[str, str] | None:
        app = self.app
        self.live = app.live_text()
        if app.state == "recording":
            return "recording", ""
        if app.state == "transcribing":
            if any(self.live):
                return "finalizing", ""
            return ("transcribing" if app.transcriber.ready.is_set() else "preparing"), ""
        return app.current_message()

    def _frame(self) -> None:
        wanted = self._wanted()
        t = time.monotonic() - self.t0
        if wanted is not None:
            if not self.visible:  # appear: a small circle that expands into the pill
                self.visible = True
                self._place()
                self.width = PILL_H
                self.content_a = 0.0
            if (self.kind, self.text) != wanted:
                smooth = {self.kind, wanted[0]} == {"recording", "finalizing"}
                if self.kind and self.content_a > 0.2 and not smooth:
                    self.content_a = 0.2  # quick cross-fade between different states
                self.kind, self.text = wanted
            target_w = self._target_width(*wanted)
            self.alpha = _approach(self.alpha, 1.0, 0.25)
            self.width = _approach(self.width, target_w, 0.2)
            grown = (self.width - PILL_H) / max(1.0, target_w - PILL_H)
            self.content_a = _approach(self.content_a, 1.0 if grown > 0.55 else 0.0, 0.22)
        else:
            if not self.visible and self.alpha <= 0.0:
                return
            # disappear: content fades, pill shrinks back to a circle and fades out
            self.visible = False
            self.content_a = _approach(self.content_a, 0.0, 0.35)
            self.width = _approach(self.width, PILL_H, 0.2)
            self.alpha = _approach(self.alpha, 0.0, 0.16) if self.content_a < 0.3 else self.alpha
            if self.alpha < 0.02:
                self.alpha = 0.0
                self._present(Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0)))
                return

        if self.kind == "recording":
            raw = self.app.recorder.level
            target = min(1.0, math.sqrt(max(0.0, raw - 0.002)) * 4.2)
            self.level = _approach(self.level, target, 0.5 if target > self.level else 0.15)
            n = len(self.bars)
            for i in range(n):
                shape = 0.4 + 0.6 * math.sin(math.pi * (i + 0.5) / n)  # taller in the middle
                wobble = 0.6 + 0.4 * math.sin(t * 10 + i * 1.9)
                goal = 0.08 + 0.92 * self.level * shape * wobble
                self.bars[i] = _approach(self.bars[i], goal, 0.4)
        self._present(self._render(t))

    def _tick(self) -> None:
        if not self.app.running:
            self.root.destroy()
            return
        start = time.monotonic()
        try:
            self._frame()
        except Exception:
            pass
        # 60 fps while expanding/shrinking, 30 fps for the steady voice bars, idle polling otherwise.
        settled = self.visible and self.alpha > 0.98 and abs(self.width - self._target_width(self.kind, self.text)) < 0.5
        fps = 30 if settled else FPS
        busy = self.visible or self.alpha > 0
        delay = (1000 / fps - (time.monotonic() - start) * 1000) if busy else 40
        self.root.after(max(1, int(delay)), self._tick)

    def run(self) -> None:
        self.root.after(50, self._tick)
        self.root.mainloop()
