"""Globalny klawisz push-to-talk przez hook WH_KEYBOARD_LL (Win32, ctypes, bez zależności).

Hook widzi zdarzenia klawiatury, ale reaguje tylko na skonfigurowane klawisze i tylko je
połyka (dzięki temu Scroll Lock nie przełącza diody ani trybu w Excelu). Pozostałe
zdarzenia są natychmiast przekazywane dalej; nic nie jest buforowane ani zapisywane.
Klawisze można przepiąć w działającym hooku (`set_keys`, panel ustawień), bez zdejmowania go.

Zasada pary naciśnięcie–puszczenie: system musi zobaczyć albo oba zdarzenia klawisza, albo żadne. Hook połyka
puszczenie tylko po połkniętym naciśnięciu; puszczenie klawisza, którego naciśnięcie przeszło do systemu (np. w trakcie
przechwycenia w panelu, gdy lista była pusta), zawsze przechodzi dalej i nie rusza nagrywania. Dlatego klawisz dodany
do listy w chwili, gdy jest trzymany, „uzbraja się” dopiero po puszczeniu. Do systemu nic nie jest wstrzykiwane.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import threading

from cts_i18n import t

log = logging.getLogger("cts.hotkey")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
HC_ACTION = 0
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
WM_QUIT = 0x0012
LLKHF_INJECTED = 0x10

LRESULT = ctypes.c_ssize_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE


class PushToTalkHook:
    """Wywołuje on_press(vk) przy wciśnięciu i on_release(vk) przy puszczeniu któregoś z klawiszy.

    Callbacki muszą być szybkie (najlepiej: wrzucenie zdarzenia do kolejki), bo działają
    w wątku hooka, a Windows odłącza hooki, które zwlekają z odpowiedzią.
    """

    def __init__(self, vk_codes, on_press, on_release):
        if isinstance(vk_codes, int):
            vk_codes = [vk_codes]
        self.vks = {int(v) for v in vk_codes}
        self.on_press = on_press
        self.on_release = on_release
        self._proc = HOOKPROC(self._callback)  # referencja musi żyć tak długo jak hook
        self._hook = None
        self._thread: threading.Thread | None = None
        self._tid = 0
        # _down: klawisze z listy, których naciśnięcie połknęliśmy (ich puszczenie też połkniemy);
        # _passed: klawisze, których naciśnięcie przeszło do systemu (ich puszczenie też musi przejść).
        # Tylko kody klawiszy w pamięci, bez zapisu i bez logowania.
        self._down: set[int] = set()
        self._passed: set[int] = set()
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._error = 0

    def start(self) -> None:
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="cts-hook", daemon=True)
        self._thread.start()
        if not self._ready.wait(5.0) or not self._hook:
            # treść trafia do okna błędu w procesie głównym, więc idzie przez warstwę tłumaczeń
            raise OSError(self._error, t("error.hook_failed", code=self._error))
        log.info("hook klawiatury aktywny, vk=%s", ", ".join(f"0x{v:02X}" for v in sorted(self.vks)))

    def set_keys(self, vk_codes) -> None:
        """Przepięcie klawiszy bez restartu: od następnego zdarzenia hook reaguje (i połyka) tylko nowe kody.

        Klawisz zdjęty z listy w chwili, gdy jego naciśnięcie było połknięte, a puszczenie jeszcze nie przyszło: stan
        „wciśnięty” jest zerowany, a program dostaje on_release od razu (nagranie kończy się jak przy zwykłym puszczeniu).
        Fizyczne puszczenie przejdzie potem do systemu; system nie widział naciśnięcia, więc nic nie zostaje wciśnięte.
        Klawisz dodany do listy w trakcie trzymania (jego naciśnięcie przeszło do systemu) zaczyna działać po puszczeniu."""
        if isinstance(vk_codes, int):
            vk_codes = [vk_codes]
        new = frozenset(int(v) for v in vk_codes)
        with self._lock:
            dropped = sorted(self._down - new)
            self._down = self._down & new
            self.vks = set(new)
        for vk in dropped:
            self._fire(self.on_release, vk)
        log.info("klawisze hooka przepięte, vk=%s", ", ".join(f"0x{v:02X}" for v in sorted(new)) or "(brak)")

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(2.0)
        # Po zdjęciu hooka nic nie jest połykane: stan wewnętrzny zerujemy (bez on_release — zamknięcie programu
        # porzuca trwające nagranie w App.shutdown). Do systemu nic nie wstrzykujemy.
        with self._lock:
            self._down = set()
            self._passed = set()

    def _run(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        if not self._hook:
            self._error = ctypes.get_last_error()
            self._ready.set()
            return
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass  # hook LL nie potrzebuje Translate/DispatchMessage; pętla trzyma wątek przy życiu
        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None
        log.info("hook klawiatury zdjęty")

    def _callback(self, n_code, w_param, l_param):
        if n_code == HC_ACTION:
            kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = int(kb.vkCode)
            if not (kb.flags & LLKHF_INJECTED):
                fire = None
                with self._lock:
                    if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        if vk in self._down:
                            swallow = True  # autorepeat połkniętego klawisza
                        elif vk in self.vks and vk not in self._passed:
                            self._down.add(vk)
                            swallow, fire = True, self.on_press
                        else:
                            # klawisz spoza listy albo autorepeat klawisza, którego naciśnięcie już przeszło do
                            # systemu (dodany do listy w trakcie trzymania): przechodzi, nagrywania nie zaczyna
                            self._passed.add(vk)
                            swallow = False
                    elif w_param in (WM_KEYUP, WM_SYSKEYUP):
                        if vk in self._down:  # puszczenie połykamy tylko po połkniętym naciśnięciu
                            self._down.discard(vk)
                            swallow, fire = True, self.on_release
                        else:
                            self._passed.discard(vk)
                            swallow = False
                    else:
                        swallow = False
                if fire is not None:
                    self._fire(fire, vk)
                if swallow:
                    return 1  # połknij klawisz
        return user32.CallNextHookEx(self._hook, n_code, w_param, l_param)

    @staticmethod
    def _fire(cb, vk: int) -> None:
        try:
            cb(vk)
        except Exception:  # wyjątek w callbacku nie może zabić hooka
            log.exception("błąd w callbacku klawisza")
