"""Okienko z wynikiem transkrypcji: tekst (edytowalny) + Kopiuj + Zamknij.

Tekst trafia do schowka automatycznie zaraz po transkrypcji. Przycisk Kopiuj to zapas,
gdy coś w międzyczasie nadpisze schowek albo po ręcznej poprawce tekstu w okienku.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import tkinter as tk
from tkinter import ttk

from cts_i18n import t

log = logging.getLogger("cts.window")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
MONITOR_DEFAULTTONEAREST = 2


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


_user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
_user32.MonitorFromPoint.restype = wt.HMONITOR
_user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]
_user32.GetMonitorInfoW.restype = wt.BOOL
_user32.GetParent.argtypes = [wt.HWND]
_user32.GetParent.restype = wt.HWND
_user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long
_user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
_user32.SetWindowLongW.restype = ctypes.c_long
_user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wt.BOOL

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOWNOACTIVATE = 4


def _work_area_at(x: int, y: int, fallback):
    """Obszar roboczy monitora, na którym jest kursor (multi-monitor; Tk zna tylko monitor główny)."""
    try:
        hmon = _user32.MonitorFromPoint(wt.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if hmon and _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        log.debug("GetMonitorInfo nie powiodło się", exc_info=True)
    return fallback


def ask_audio_file(root: tk.Tk, title: str, filetypes: list) -> str | None:
    """Systemowe okno wyboru pliku. Program nie ma widocznego okna głównego, więc okno wyboru dostaje własnego,
    ukrytego rodzica „zawsze na wierzchu”: bez niego potrafi otworzyć się pod innymi oknami."""
    from tkinter import filedialog

    parent = tk.Toplevel(root)
    parent.withdraw()
    parent.attributes("-topmost", True)
    try:
        return filedialog.askopenfilename(parent=parent, title=title, filetypes=filetypes) or None
    finally:
        parent.destroy()


class LiveWindow:
    """Podgląd na żywo podczas nagrywania.

    Pokazuje tekst zatwierdzony (czarny) i niepewną końcówkę (szara). Okno nigdy nie zabiera fokusu:
    ma styl WS_EX_NOACTIVATE i jest pokazywane przez ShowWindow(SW_SHOWNOACTIVATE), więc kursor
    zostaje w aplikacji, w której użytkownik pisze. Nie ma przycisków — po puszczeniu klawisza
    zastępuje je zwykłe okienko wyniku (albo quick add).
    """

    def __init__(self, root: tk.Tk, cfg: dict):
        self.root = root
        live = cfg.get("live", {})
        self._w = int(live.get("window_width", 520))
        self._h = int(live.get("window_height", 170))
        self._anchor = str(live.get("anchor", "bottom_right"))
        self.win: tk.Toplevel | None = None
        self.text: tk.Text | None = None
        self.meta: ttk.Label | None = None
        self._visible = False

    def show(self, meta: str | None = None) -> None:
        if self.win is None or not self.win.winfo_exists():
            self._build()
        assert self.win and self.meta
        self.meta.configure(text=t("status.recording") if meta is None else meta)
        self.set_text("", "")
        if not self._visible:
            self._place()
            self.win.update_idletasks()
            hwnd = self._frame_hwnd()
            if hwnd:
                _user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            else:  # awaryjnie zwykłe pokazanie (może zabrać fokus)
                self.win.deiconify()
            self.win.attributes("-topmost", True)
            self._visible = True

    def set_text(self, committed: str, tail: str) -> None:
        if self.text is None:
            return
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if committed:
            self.text.insert("end", committed.rstrip() + (" " if tail else ""))
        if tail:
            self.text.insert("end", tail, ("tail",))
        if not committed and not tail:
            self.text.insert("end", "…", ("tail",))
        self.text.see("end")
        self.text.configure(state="disabled")

    def set_meta(self, meta: str) -> None:
        if self.meta is not None:
            self.meta.configure(text=meta)

    def hide(self, *_) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.withdraw()
        self._visible = False

    @property
    def visible(self) -> bool:
        return self._visible

    # --- wnętrze ---
    def _build(self) -> None:
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title(t("live.title"))
        win.attributes("-topmost", True)
        win.resizable(True, True)
        win.protocol("WM_DELETE_WINDOW", self.hide)
        frame = ttk.Frame(win, padding=6)
        frame.pack(fill="both", expand=True)
        self.meta = ttk.Label(frame, text="", foreground="#666666")
        self.meta.pack(anchor="w")
        self.text = tk.Text(frame, wrap="word", height=5, font=("Segoe UI", 11), padx=6, pady=6,
                            takefocus=0, cursor="arrow")
        self.text.tag_configure("tail", foreground="#8a8a8a")
        self.text.pack(fill="both", expand=True, pady=(4, 0))
        self.text.configure(state="disabled")
        win.geometry(f"{self._w}x{self._h}")
        win.update_idletasks()
        hwnd = self._frame_hwnd()
        if hwnd:
            ex = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        self.win = win

    def _frame_hwnd(self):
        try:
            hwnd = _user32.GetParent(self.win.winfo_id())  # ramka okna Tk (to ją aktywuje Windows)
            return hwnd or self.win.winfo_id()
        except Exception:
            log.debug("hwnd okna podglądu", exc_info=True)
            return None

    def _place(self) -> None:
        assert self.win
        px, py = self.root.winfo_pointerxy()
        fallback = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        left, top, right, bottom = _work_area_at(px, py, fallback)
        w, h = self._w, self._h
        if self._anchor == "cursor":
            x = min(max(px - w // 2, left), max(left, right - w))
            y = min(max(py + 24, top), max(top, bottom - h))
        else:  # bottom_right: prawy dolny róg monitora, na którym jest kursor
            x, y = max(left, right - w - 16), max(top, bottom - h - 16)
        self.win.geometry(f"{w}x{h}+{x}+{y}")


class ResultWindow:
    def __init__(self, root: tk.Tk, cfg: dict, copy_fn):
        self.root = root
        self.copy_fn = copy_fn
        self._w = int(cfg["ui"]["window_width"])
        self._h = int(cfg["ui"]["window_height"])
        self.win: tk.Toplevel | None = None
        self.text: tk.Text | None = None
        self.meta: ttk.Label | None = None
        self.copy_btn: ttk.Button | None = None
        self.alt_btn: ttk.Button | None = None
        self._main_text, self._alt_text, self._showing_alt = "", None, False
        self._tag: str | None = None  # czyje jest okno: tylko właściciel znacznika może je odświeżać (update)

    # --- API ---
    def show(self, text: str, meta: str = "", alt_text: str | None = None, tag: str | None = None) -> None:
        if self.win is None or not self.win.winfo_exists():
            self._build()
        assert self.win and self.text and self.meta
        self._main_text, self._alt_text, self._showing_alt = text, alt_text, False
        self._tag = tag
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.edit_reset()
        self.meta.configure(text=meta)
        if self.alt_btn is not None:
            if alt_text:
                self.alt_btn.configure(text=t("result.show_original"))
                self.alt_btn.pack(side="left", padx=(6, 0))
            else:
                self.alt_btn.pack_forget()
        if self.win.state() == "withdrawn":
            self._place()
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)
        try:
            self.win.focus_force()
            self.text.focus_set()
        except tk.TclError:
            pass

    def update(self, tag: str, text: str | None = None, meta: str | None = None) -> bool:
        """Odświeża treść bez zabierania fokusu i bez wyciągania okna na wierzch (postęp długiej pracy). Działa tylko,
        gdy okno nadal pokazuje to samo zadanie (ten sam znacznik) i jest widoczne: po zamknięciu przez użytkownika
        albo po pokazaniu w nim czegoś innego (wynik dyktowania) nic nie robi. Nowy tekst jest dopisywany na końcu,
        więc poprawki wpisane w trakcie zostają; widok przewija się tylko, gdy użytkownik był na końcu."""
        if (tag is None or self._tag != tag or self.win is None or not self.win.winfo_exists()
                or self.win.state() == "withdrawn" or self.text is None or self.meta is None):
            return False
        if text is not None and text != self._main_text:
            at_end = self.text.yview()[1] >= 0.999
            if text.startswith(self._main_text):
                self.text.insert("end", text[len(self._main_text):])
            else:
                self.text.delete("1.0", "end")
                self.text.insert("1.0", text)
            self._main_text = text
            if at_end:
                self.text.see("end")
        if meta is not None:
            self.meta.configure(text=meta)
        return True

    def hide(self, *_):
        if self.win is not None and self.win.winfo_exists():
            self._w, self._h = self.win.winfo_width(), self.win.winfo_height()
            self.win.withdraw()

    def current_text(self) -> str:
        if self.text is None:
            return ""
        return self.text.get("1.0", "end-1c").strip()

    def copy(self, *_):
        txt = self.current_text()
        if not txt or self.win is None:
            return
        self.copy_fn(txt)
        if self.copy_btn is not None:
            self.copy_btn.configure(text=t("result.copied"))
            self.win.after(1500, lambda: self.copy_btn.configure(text=t("result.copy")) if self.copy_btn else None)

    def copy_and_close(self, *_):
        txt = self.current_text()
        if txt:
            self.copy_fn(txt)
        self.hide()

    def toggle_alt(self, *_):
        """Przełącza między tekstem po korekcie AI a surowym wynikiem Whispera."""
        if self.text is None or not self._alt_text:
            return
        self._showing_alt = not self._showing_alt
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self._alt_text if self._showing_alt else self._main_text)
        if self.alt_btn is not None:
            self.alt_btn.configure(text=t("result.show_corrected") if self._showing_alt else t("result.show_original"))

    # --- wnętrze ---
    def _build(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("ClicktoSpeak")
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", self.hide)
        win.bind("<Escape>", self.hide)
        win.bind("<Control-Return>", self.copy_and_close)

        frame = ttk.Frame(win, padding=8)
        frame.pack(fill="both", expand=True)
        self.meta = ttk.Label(frame, text="", foreground="#666666")
        self.meta.pack(anchor="w")
        self.text = tk.Text(frame, wrap="word", height=8, font=("Segoe UI", 11), undo=True, padx=6, pady=6)
        self.text.pack(fill="both", expand=True, pady=(4, 8))
        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        self.copy_btn = ttk.Button(btns, text=t("result.copy"), command=self.copy)
        self.copy_btn.pack(side="left")
        ttk.Button(btns, text=t("result.copy_close"), command=self.copy_and_close).pack(side="left", padx=(6, 0))
        self.alt_btn = ttk.Button(btns, text=t("result.show_original"), command=self.toggle_alt)
        if self._alt_text:
            self.alt_btn.pack(side="left", padx=(6, 0))
        ttk.Button(btns, text=t("result.close"), command=self.hide).pack(side="right")
        ttk.Label(btns, text=t("result.hint"), foreground="#888888").pack(side="right", padx=8)
        win.geometry(f"{self._w}x{self._h}")
        win.withdraw()
        self.win = win

    def _place(self) -> None:
        assert self.win
        px, py = self.root.winfo_pointerxy()
        fallback = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        left, top, right, bottom = _work_area_at(px, py, fallback)
        w, h = self._w, self._h
        x = min(max(px - w // 2, left), max(left, right - w))
        y = min(max(py + 24, top), max(top, bottom - h))
        self.win.geometry(f"{w}x{h}+{x}+{y}")
