"""Pierwsze kroki: okno „How to use / Jak używać” (Tk) i jednorazowa podpowiedź po pierwszym uruchomieniu.

Osobny moduł zamiast dopisywania do cts_about: okno About ma jedno zadanie (wersja, licencja, autor) i własne testy
marki, a tu treść zależy od konfiguracji klawiszy. Dane okna (`help_info`) i decyzja „pokazać podpowiedź?”
(`tip_already_shown`, `should_show_first_run_tip`) to czysty Python bez Tk, więc mają testy; `HelpWindow` to cienki
widok w tym samym stylu (ttk, niemodalne, jedno naraz, Esc zamyka) co okno About.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import cts_i18n as I18N
from cts_i18n import t

log = logging.getLogger("cts.help")

APP_NAME = "ClicktoSpeak"
# Znacznik w state.json: podpowiedź po pierwszym uruchomieniu już się pokazała (albo użytkownik zna program).
TIP_FLAG = "first_run_tip_shown"


# ----------------------------------------------------------------------------- dane okna


def _seconds(value) -> str:
    """Próg stuknięcia w zapisie języka interfejsu (0.4 / 0,4)."""
    text = f"{float(value):g}"
    return text.replace(".", ",") if I18N.get_language() == "pl" else text


def _primary_and_extra(hotkeys: dict) -> tuple[str, list[tuple[str, str]]]:
    """(nazwa klawisza głównego, [(nazwa, język)] klawiszy z wymuszonym językiem poza głównym).

    Główny = klawisz bez wymuszonego języka ([hotkey] key); gdy go nie ustawiono, pierwszy z listy."""
    entries = list(hotkeys.values())
    primary = next(((lang, name) for lang, name in entries if lang is None), entries[0])
    extra = [(name, lang) for lang, name in entries if (lang, name) != primary and lang is not None]
    return primary[1], extra


def help_info(hotkeys: dict, tap_seconds, key_label=str) -> dict:
    """Komplet tekstów okna w języku interfejsu.

    hotkeys: {vk: (wymuszony język albo None, nazwa z konfiguracji)} jak cts_config.hotkey_map; tap_seconds:
    [hotkey] tap_lock_seconds; key_label: nazwa klawisza do wyświetlenia (clicktospeak.key_label)."""
    name, extra = _primary_and_extra(hotkeys)
    key = key_label(name)
    lines = [t("help.hold", hotkey=key)]
    if float(tap_seconds or 0) > 0:  # tap_lock_seconds = 0 wyłącza nagrywanie bez trzymania
        lines.append(t("help.tap", hotkey=key, seconds=_seconds(tap_seconds)))
    for other, lang in extra:
        lines.append(t("help.second_key", hotkey=key_label(other), lang=I18N.lang_name(lang)))
    lines += [t("help.keys"), t("help.tray"), t("help.icon_colors"), t("help.local")]
    return {"title": t("help.title", name=APP_NAME), "name": APP_NAME, "lines": lines, "close": t("help.close")}


def all_texts(info: dict) -> list[str]:
    return [info["title"], info["name"], *info["lines"], info["close"]]


def first_run_tip(hotkeys: dict, tap_seconds, key_label=str) -> str:
    """Treść powiadomienia po pierwszym uruchomieniu (klawisz główny z konfiguracji)."""
    key = key_label(_primary_and_extra(hotkeys)[0])
    if float(tap_seconds or 0) > 0:
        return t("help.tip", name=APP_NAME, hotkey=key)
    return t("help.tip_hold_only", name=APP_NAME, hotkey=key)


# ----------------------------------------------------------------------------- podpowiedź: raz


def read_saved_state(state_path) -> dict | None:
    """Zawartość state.json sprzed startu: None = pliku nie ma (pierwsze uruchomienie), {} = plik nieczytelny."""
    path = Path(state_path)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def tip_already_shown(saved: dict | None) -> bool:
    """Czy podpowiedź ma się już nie pokazywać.

    - brak state.json: pierwsze uruchomienie, podpowiedź czeka (False);
    - state.json ze znacznikiem: jego wartość (znacznik False = program zamknięto, zanim model był gotowy);
    - state.json bez znacznika: plik zapisały wcześniejsze uruchomienia sprzed tej funkcji (program zapisuje stan
      przy każdym zamknięciu), więc użytkownik zna program i podpowiedzi nie dostaje (True). Tak samo przy
      pliku nieczytelnym: lepiej nie pokazać niż pokazywać przy każdym starcie."""
    if saved is None:
        return False
    if TIP_FLAG in saved:
        return bool(saved[TIP_FLAG])
    return True


def should_show_first_run_tip(state: dict) -> bool:
    """Podpowiedź po gotowości modelu: tylko gdy znacznik jest jawnie False (brak klucza = nie pokazujemy)."""
    return state.get(TIP_FLAG, True) is False


# ----------------------------------------------------------------------------- okno (Tk)


class HelpWindow:
    """Okno niemodalne, jedno naraz: ponowne show() podnosi istniejące. Esc, ✕ i „Zamknij” chowają je.

    info: funkcja zwracająca help_info (wołana przy budowie okna, czyli z bieżącą konfiguracją klawiszy; po zmianie
    klawiszy w panelu `refresh()` buduje okno od nowa)."""

    def __init__(self, root, info):
        self.root = root
        self.info = info
        self.win = None

    def show(self) -> None:
        import tkinter as tk

        if self.win is None or not self.win.winfo_exists():
            self._build()
        assert self.win
        self.win.deiconify()
        self.win.lift()
        try:
            self.win.focus_force()
        except tk.TclError:
            pass

    def hide(self, *_) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.withdraw()

    def refresh(self) -> None:
        """Nowe klawisze z panelu: okno budowane od nowa z bieżącymi danymi (widoczne zostaje widoczne)."""
        if self.win is None or not self.win.winfo_exists():
            self.win = None  # zbuduje się przy następnym show() z bieżącymi klawiszami
            return
        visible = self.win.state() == "normal"
        self.win.destroy()
        self.win = None
        if visible:
            self.show()

    def _build(self) -> None:
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import ttk

        info = self.info()
        win = tk.Toplevel(self.root)
        win.title(info["title"])
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.hide)
        win.bind("<Escape>", self.hide)
        f = ttk.Frame(win, padding=16)
        f.pack(fill="both", expand=True)
        bold = tkfont.nametofont("TkDefaultFont").copy()
        bold.configure(size=bold.cget("size") + 4, weight="bold")
        ttk.Label(f, text=info["title"], font=bold).grid(row=0, column=0, sticky="w", pady=(0, 10))
        row = 1
        for line in info["lines"]:
            ttk.Label(f, text="•  " + line, wraplength=420, justify="left").grid(row=row, column=0, sticky="w", pady=2)
            row += 1
        close = ttk.Button(f, text=info["close"], command=self.hide)
        close.grid(row=row, column=0, sticky="e", pady=(16, 0))
        close.bind("<Return>", self.hide)
        f.columnconfigure(0, weight=1)
        win.withdraw()
        self.win = win
