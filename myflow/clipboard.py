"""Clipboard helpers. Snapshot/restore is best effort: text, rich text, HTML and images (DIB) survive."""
from __future__ import annotations

import time

import win32clipboard

# GDI handle formats can't be copied as bytes (bitmap, metafile, palette, owner-display, ...).
# CF_BITMAP images are still kept, because Windows also offers them as CF_DIB bytes.
_SKIP_FORMATS = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}
_MAX_BYTES = 64_000_000


def _open(tries: int = 25) -> bool:
    for _ in range(tries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(0.02)
    return False


def snapshot() -> list[tuple[int, object]] | None:
    if not _open():
        return None
    saved: list[tuple[int, object]] = []
    try:
        fmt, total = 0, 0
        while True:
            fmt = win32clipboard.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if fmt in _SKIP_FORMATS:
                continue
            try:
                data = win32clipboard.GetClipboardData(fmt)
            except Exception:
                continue
            if isinstance(data, (bytes, str)):
                total += len(data)
                if total > _MAX_BYTES:
                    break
                saved.append((fmt, data))
    finally:
        win32clipboard.CloseClipboard()
    return saved


def set_text(text: str) -> int:
    """Put text on the clipboard; returns the clipboard sequence number after the change."""
    if not _open():
        raise RuntimeError("Clipboard is busy")
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    return win32clipboard.GetClipboardSequenceNumber()


def sequence_number() -> int:
    return win32clipboard.GetClipboardSequenceNumber()


def restore(saved: list[tuple[int, object]]) -> None:
    if not _open():
        return
    try:
        win32clipboard.EmptyClipboard()
        for fmt, data in saved:
            try:
                if isinstance(data, str):
                    win32clipboard.SetClipboardText(data, fmt)
                else:
                    win32clipboard.SetClipboardData(fmt, data)
            except Exception:
                pass
    finally:
        win32clipboard.CloseClipboard()
