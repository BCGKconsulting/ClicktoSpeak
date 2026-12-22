"""Tryb quick add: wklejenie tekstu ze schowka do aktywnego okna przez Ctrl+V (SendInput, Win32).

Nic nie zgaduje, do jakiego pola trafia tekst: wysyła Ctrl+V do okna, które ma fokus, tak jakby
użytkownik sam nacisnął skrót. Tekst pozostaje też w schowku, więc nieudane wklejenie nic nie traci.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import time

log = logging.getLogger("cts.paste")

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_SHIFT, VK_MENU, VK_LCONTROL, VK_V = 0x10, 0x12, 0xA2, 0x56


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def _key(vk: int, up: bool = False) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, None)
    return inp


def foreground_is_foreign() -> bool:
    """True, gdy jakieś okno ma fokus i nie należy do tego procesu (czyli jest gdzie wkleić)."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value != os.getpid()


def _wait_modifiers_released(timeout: float = 1.0) -> None:
    """Gdy użytkownik trzyma Shift/Alt, poczekaj chwilę, żeby nie wyszło Ctrl+Shift+V."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (VK_SHIFT, VK_MENU)):
            return
        time.sleep(0.03)


def ctrl_v() -> None:
    _wait_modifiers_released()
    seq = [_key(VK_LCONTROL), _key(VK_V), _key(VK_V, True), _key(VK_LCONTROL, True)]
    arr = (INPUT * len(seq))(*seq)
    sent = user32.SendInput(len(seq), arr, ctypes.sizeof(INPUT))
    if sent != len(seq):
        raise ctypes.WinError(ctypes.get_last_error())


def paste_to_foreground(settle: float = 0.05) -> bool:
    """Wkleja zawartość schowka do aktywnego okna. False, gdy nie ma dokąd (brak okna albo nasze własne)."""
    if not foreground_is_foreign():
        return False
    time.sleep(settle)  # chwila na rozpropagowanie nowej zawartości schowka
    ctrl_v()
    return True
