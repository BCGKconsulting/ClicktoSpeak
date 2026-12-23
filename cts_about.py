"""Okno „About / O programie” (Tk) i jego dane. Jedyne miejsce w programie, w którym widać autora i firmę; inne okna
i stopki zostają bez marki.

Dane okna (`about_info`) to czysty Python bez Tk, więc mają testy; `AboutWindow` to cienki widok w tym samym zestawie
widżetów (ttk) co panel ustawień. Program niczego nie wysyła: odnośnik tylko otwiera stronę w domyślnej przeglądarce.
"""
from __future__ import annotations

import logging
import webbrowser

from cts_i18n import t

log = logging.getLogger("cts.about")

# Jedyne źródło wersji programu (pyproject.toml jej nie ma: aplikacja instaluje się z requirements.lock.txt).
__version__ = "1.0.1"
APP_NAME = "ClicktoSpeak"
# Adres publicznego repozytorium (odnośnik w oknie „O programie”; zmiana tylko tutaj).
REPO_URL = "https://github.com/BCGKconsulting/ClicktoSpeak"
# „Powiadom mnie o nowościach”: sekcja zapisu na stronie programu. Adres trafia do wydanych kopii, więc zmiana
# działa dopiero od następnego wydania.
NOTIFY_URL = "https://bcgkconsulting.com/clicktospeak/#updates"

LINK_COLOR = "#1a56db"
MUTED_COLOR = "#666666"  # jak napisy pomocnicze panelu ustawień


def display_url(url: str) -> str:
    """Adres w oknie bez „https://”, jak w makiecie; klik otwiera pełny adres."""
    for prefix in ("https://", "http://"):
        if url.startswith(prefix):
            return url[len(prefix):]
    return url


def about_info() -> dict:
    """Komplet tekstów okna w języku interfejsu: nagłówek, opis, wiersze (etykieta, wartość) i odnośniki."""
    return {
        "title": t("about.title", name=APP_NAME),
        "name": APP_NAME,
        "version": t("about.version", version=__version__),
        "description": t("about.description"),
        "rows": [
            (t("about.license_label"), t("about.license")),
            (t("about.author_label"), t("about.author")),
        ],
        "author_note": t("about.author_note"),
        "repo": (t("about.repo_label"), display_url(REPO_URL)),
        "notify": t("about.notify"),
        "help": t("about.help"),
        "close": t("about.close"),
    }


def all_texts(info: dict) -> list[str]:
    """Wszystkie napisy okna jednym ciągiem (testy: czego w oknie nie może być)."""
    out = [info["title"], info["name"], info["version"], info["description"], info["author_note"],
           *info["repo"], info["notify"], info["help"], info["close"]]
    for label, value in info["rows"]:
        out += [label, value]
    return out


def open_url(url: str) -> bool:
    """Otwiera adres w domyślnej przeglądarce; żadnego zapytania z programu. False = przeglądarka nie ruszyła."""
    try:
        ok = bool(webbrowser.open(url, new=2))
    except Exception:
        log.exception("about: nie udało się otworzyć przeglądarki")
        return False
    if not ok:
        log.warning("about: przeglądarka nie otworzyła odnośnika")
    return ok


def open_repo() -> bool:
    return open_url(REPO_URL)


def open_notify() -> bool:
    return open_url(NOTIFY_URL)


class AboutWindow:
    """Okno niemodalne, jedno naraz: ponowne show() podnosi istniejące. Esc, ✕ i „Zamknij” chowają je.

    on_help: otwiera okno „Jak używać” (cts_help); bez niego odnośnika nie ma."""

    def __init__(self, root, on_help=None):
        self.root = root
        self.on_help = on_help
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

    def _link(self, parent, text: str, action):
        from tkinter import font as tkfont
        from tkinter import ttk

        f = tkfont.nametofont("TkDefaultFont").copy()
        f.configure(underline=True)
        label = ttk.Label(parent, text=text, foreground=LINK_COLOR, cursor="hand2", font=f, takefocus=True)
        label.bind("<Button-1>", lambda _e: action())
        label.bind("<Return>", lambda _e: action())  # odnośnik osiągalny z klawiatury (Tab + Enter)
        return label

    def _build(self) -> None:
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import ttk

        info = about_info()
        win = tk.Toplevel(self.root)
        win.title(info["title"])
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.hide)
        win.bind("<Escape>", self.hide)
        f = ttk.Frame(win, padding=16)
        f.pack(fill="both", expand=True)
        bold = tkfont.nametofont("TkDefaultFont").copy()
        bold.configure(size=bold.cget("size") + 4, weight="bold")
        ttk.Label(f, text=info["name"], font=bold).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(f, text=info["version"], foreground=MUTED_COLOR).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Label(f, text=info["description"], wraplength=380).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(12, 10))
        row = 3
        for label, value in info["rows"]:
            ttk.Label(f, text=label, foreground=MUTED_COLOR).grid(row=row, column=0, sticky="nw", padx=(0, 12), pady=2)
            ttk.Label(f, text=value).grid(row=row, column=1, sticky="w", pady=2)
            row += 1
        # pełna nazwa z licencji pod wierszem autora, drobniej (jak w makiecie)
        ttk.Label(f, text=info["author_note"], foreground=MUTED_COLOR).grid(row=row, column=1, sticky="w")
        row += 1
        ttk.Label(f, text=info["repo"][0], foreground=MUTED_COLOR).grid(
            row=row, column=0, sticky="nw", padx=(0, 12), pady=2)
        self._link(f, info["repo"][1], open_repo).grid(row=row, column=1, sticky="w", pady=2)
        row += 1
        if self.on_help is not None:  # pierwsze kroki: odnośnik do okna „Jak używać” nad odnośnikiem nowości
            self._link(f, info["help"], self.on_help).grid(row=row, column=0, columnspan=2, sticky="w", pady=(12, 0))
            row += 1
        self._link(f, info["notify"], open_notify).grid(row=row, column=0, columnspan=2, sticky="w",
                                                        pady=(4 if self.on_help is not None else 12, 0))
        row += 1
        close = ttk.Button(f, text=info["close"], command=self.hide)
        close.grid(row=row, column=1, sticky="e", pady=(16, 0))
        close.bind("<Return>", self.hide)
        f.columnconfigure(1, weight=1)
        win.withdraw()
        self.win = win
