"""Schowek Windows przez ctypes: tekst plus flagi prywatności.

Oprócz zwykłego tekstu (CF_UNICODETEXT) ustawiamy formaty, którymi Windows daje się poinstruować,
żeby wpisu NIE zapisywać w historii schowka (Win+V) i NIE synchronizować go do chmury
(Ustawienia > System > Schowek). Bez tego transkrypcja mogłaby wylądować w historii na dysku albo
na serwerach Microsoft, jeśli użytkownik ma te opcje włączone. Formaty są udokumentowane przez
Microsoft w "Clipboard Formats" (ExcludeClipboardContentFromMonitorProcessing,
CanIncludeInClipboardHistory, CanUploadToCloudClipboard).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import time

log = logging.getLogger("cts.clipboard")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
PRIVACY_FORMATS = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "CanIncludeInClipboardHistory",
    "CanUploadToCloudClipboard",
)

user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.CloseClipboard.restype = wt.BOOL
user32.EmptyClipboard.restype = wt.BOOL
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
user32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wt.UINT
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = wt.LPVOID
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalUnlock.restype = wt.BOOL
kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
kernel32.GlobalFree.restype = wt.HGLOBAL


def _alloc(data: bytes):
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        raise ctypes.WinError(ctypes.get_last_error())
    p = kernel32.GlobalLock(h)
    if not p:
        kernel32.GlobalFree(h)
        raise ctypes.WinError(ctypes.get_last_error())
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    return h


def _put(fmt: int, data: bytes) -> None:
    h = _alloc(data)
    if not user32.SetClipboardData(fmt, h):  # po sukcesie pamięć należy do systemu
        err = ctypes.get_last_error()
        kernel32.GlobalFree(h)
        raise ctypes.WinError(err)


def set_text(text: str, allow_history: bool = False) -> None:
    """Wstawia tekst do schowka. allow_history=False dodaje flagi 'bez historii, bez chmury'."""
    for _ in range(20):  # inny proces może chwilowo trzymać schowek
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        raise OSError("OpenClipboard nie powiodło się (schowek zajęty przez inny program)")
    try:
        if not user32.EmptyClipboard():
            raise ctypes.WinError(ctypes.get_last_error())
        _put(CF_UNICODETEXT, text.encode("utf-16-le") + b"\x00\x00")
        if not allow_history:
            zero = (0).to_bytes(4, "little")
            for name in PRIVACY_FORMATS:
                fmt = user32.RegisterClipboardFormatW(name)
                if not fmt:
                    log.debug("RegisterClipboardFormat(%s) nie powiodło się", name)
                    continue
                try:
                    _put(fmt, zero)
                except OSError as e:
                    log.debug("flaga schowka %s: %s", name, e)
    finally:
        user32.CloseClipboard()
