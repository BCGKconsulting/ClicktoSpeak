"""Okno „Ustawienia…” (Tk): zakładki Ogólne, Klawisze, Słownik nazw, Zaawansowane. Cienki widok na cts_settings.SettingsModel —
cała logika (walidacja, co się zmieniło, co wymaga przeładowania modelu) jest tam i ma testy; tutaj tylko kontrolki.

Okno otwiera wyłącznie klik w trayu, więc zabranie fokusu jest zamierzone. Gdy trwa nagrywanie albo przepisywanie,
przyciski zapisu są nieaktywne (zmiana modelu albo słownika przerwałaby przepisywanie); stan blokady jest odpytywany
przez cały czas, gdy okno jest widoczne, bo nagranie może się zacząć już po otwarciu okna.

Zakładka „Klawisze” działa bez przycisku „Zapisz”: „Zmień…” otwiera małe okno, które przechwytuje następne naciśnięcie
(Esc anuluje), a poprawny wybór od razu trafia do App (cts_settings.KeysModel waliduje, App.set_hotkeys przepina hook).
"""
from __future__ import annotations

import logging
import os
import tkinter as tk
from tkinter import ttk

import cts_config as C
import cts_i18n as I18N
import cts_settings as S
from cts_i18n import t

log = logging.getLogger("cts.settings")

LOCK_POLL_MS = 500  # odświeżanie blokady zapisu: PTT wciśnięty przy otwartym oknie blokuje przyciski w pół sekundy
# Podpisy jako klucze cts_i18n: tekst w języku interfejsu powstaje przy budowie okna.
TOGGLE_LABELS = {
    "quick_add": "tray.quick_add",
    "live_preview": "tray.live_preview",
    "media_pause_mic": "tray.media_pause_mic",
    "media_pause_dictation": "tray.media_pause_dictation",
    "media_pause_other": "tray.media_pause_other",
    "media_pause_fade": "settings.media_pause_fade",
    "correction": "settings.correction",
    "mic_guard": "settings.mic_guard",
}
NUMBER_LABELS = {"mic_guard_level": "settings.mic_guard_level"}
# Przełącznik zależny -> główny: „także podczas dyktowania” działa tylko przy włączonej pauzie multimediów (jak w trayu).
TOGGLE_REQUIRES = {"media_pause_dictation": "media_pause_mic"}


def lang_label(code: str) -> str:
    """Pozycja listy języków dyktowania: „Auto (…)” albo nazwa języka wielką literą (inne kody bez tłumaczenia)."""
    return t("tray.lang_auto") if code == "auto" else I18N.lang_name(code).capitalize()


class SettingsWindow:
    """apply_fn(changes) -> bool wykonuje zmiany w App (te same metody co tray); save_vocab_fn(text) -> (ok, komunikat)
    zapisuje słownik; lock_fn() -> (można zapisać, powód) mówi, czy trwa nagrywanie albo przepisywanie."""

    def __init__(self, root: tk.Tk, model, apply_fn, save_vocab_fn, lock_fn, keys=None, set_keys_fn=None,
                 suspend_keys_fn=None, key_lock_fn=None):
        # keys: cts_settings.KeysModel; set_keys_fn(nazwy) -> (ok, komunikat) przepina klawisze w App;
        # suspend_keys_fn(bool) zawiesza hook na czas przechwycenia; key_lock_fn() -> (można zmienić, powód)
        self.keys = keys
        self.set_keys_fn = set_keys_fn
        self.suspend_keys_fn = suspend_keys_fn or (lambda _on: None)
        self.key_lock_fn = key_lock_fn or (lambda: (True, ""))
        self._key_names: dict = {}
        self._key_buttons: list = []
        self._capture_win: tk.Toplevel | None = None
        self.root = root
        self.model = model
        self.apply_fn = apply_fn
        self.save_vocab_fn = save_vocab_fn
        self.lock_fn = lock_fn
        self.win: tk.Toplevel | None = None
        self.vars: dict = {}
        self._checks: dict = {}
        self.vocab: tk.Text | None = None
        self._baseline: dict = {}  # wartości z chwili otwarcia: zapis wysyła tylko to, co zmieniono w panelu
        self._poll_id = None

    def show(self) -> None:
        if self.win is None or not self.win.winfo_exists():
            self._build()
        assert self.win
        if self.win.state() != "normal":  # okno już widoczne: bez _load, żeby nie skasować niezapisanych zmian
            self._load()
        self.win.deiconify()
        self.win.lift()
        try:
            self.win.focus_force()
        except tk.TclError:
            pass

    def hide(self, *_) -> None:
        if self._poll_id is not None and self.win is not None:
            try:
                self.win.after_cancel(self._poll_id)
            except tk.TclError:
                pass
        self._poll_id = None
        if self.win is not None and self.win.winfo_exists():
            self.win.withdraw()

    # --- wnętrze ---
    def _build(self) -> None:
        win = tk.Toplevel(self.root)
        win.title(t("settings.title"))
        win.protocol("WM_DELETE_WINDOW", self.hide)
        win.bind("<Escape>", self.hide)
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        nb.add(self._build_general(nb), text=t("settings.tab_general"))
        if self.keys is not None:
            nb.add(self._build_keys(nb), text=t("settings.tab_keys"))
        nb.add(self._build_vocabulary(nb), text=t("settings.tab_vocabulary"))
        nb.add(self._build_advanced(nb), text=t("settings.tab_advanced"))
        # dwa osobne napisy: blokadę odświeża poll co 0,5 s, a komunikat akcji (np. „brak config.toml”) ma zostać
        self.lock_note = ttk.Label(win, text="", foreground="#666666")
        self.lock_note.pack(fill="x", padx=8)
        self.status = ttk.Label(win, text="", foreground="#666666")
        self.status.pack(fill="x", padx=8, pady=(0, 8))
        win.geometry("620x530")  # język interfejsu, informacja o restarcie i drugi przełącznik pauzy multimediów
        win.withdraw()
        self.win = win

    def _build_general(self, parent) -> ttk.Frame:
        f = ttk.Frame(parent, padding=10)
        opts = self.model.options()
        ttk.Label(f, text=t("settings.language")).grid(row=0, column=0, sticky="w")
        self.vars["language_mode"] = tk.StringVar()
        self._lang_box = ttk.Combobox(f, state="readonly", values=[lang_label(l) for l in opts["language_mode"]])
        self._lang_box.grid(row=0, column=1, sticky="we", pady=2)
        ttk.Label(f, text=t("settings.model")).grid(row=1, column=0, sticky="w")
        self.vars["model"] = tk.StringVar()
        ttk.Combobox(f, state="readonly", values=opts["model"], textvariable=self.vars["model"]).grid(
            row=1, column=1, sticky="we", pady=2)
        for i, (key, label) in enumerate(TOGGLE_LABELS.items(), start=2):
            self.vars[key] = tk.BooleanVar()
            self._checks[key] = ttk.Checkbutton(f, text=t(label), variable=self.vars[key])
            self._checks[key].grid(row=i, column=0, columnspan=2, sticky="w", pady=2)
        for main in set(TOGGLE_REQUIRES.values()):
            self.vars[main].trace_add("write", self._sync_dependent)
        for i, (key, label) in enumerate(NUMBER_LABELS.items(), start=2 + len(TOGGLE_LABELS)):
            ttk.Label(f, text=t(label)).grid(row=i, column=0, sticky="w")
            self.vars[key] = tk.StringVar()
            ttk.Spinbox(f, from_=0, to=100, increment=1, width=6, textvariable=self.vars[key]).grid(
                row=i, column=1, sticky="w", pady=2)
        # język interfejsu: nazwy języków zawsze w nich samych (English / Polski), zmiana po ponownym uruchomieniu
        row = 2 + len(TOGGLE_LABELS) + len(NUMBER_LABELS)
        ttk.Label(f, text=t("settings.ui_language")).grid(row=row, column=0, sticky="w")
        self._ui_lang_box = ttk.Combobox(f, state="readonly",
                                         values=[I18N.LANGUAGE_LABELS[code] for code in opts["ui_language"]])
        self._ui_lang_box.grid(row=row, column=1, sticky="w", pady=2)
        ttk.Label(f, text=t("settings.ui_language_note"), foreground="#666666").grid(
            row=row + 1, column=1, sticky="w")
        self.general_note = ttk.Label(f, text="", foreground="#666666", wraplength=560)
        # wiersze pod listą (nie stałe numery): przełącznik pauzy multimediów doszedł i przesunął resztę
        self.general_note.grid(row=row + 2, column=0, columnspan=2, sticky="w", pady=(10, 4))
        self.save_btn = ttk.Button(f, text=t("settings.save"), command=self._save_general)
        self.save_btn.grid(row=row + 3, column=1, sticky="e")
        f.columnconfigure(1, weight=1)
        return f

    def _build_keys(self, parent) -> ttk.Frame:
        f = ttk.Frame(parent, padding=10)
        ttk.Label(f, text=t("settings.keys_help"), foreground="#666666", wraplength=560).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        for i, (field, label, _name, clearable) in enumerate(self.keys.rows(), start=1):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", padx=(0, 8), pady=2)
            self._key_names[field] = ttk.Label(f, text="", width=18)
            self._key_names[field].grid(row=i, column=1, sticky="w", pady=2)
            btn = ttk.Button(f, text=t("settings.key_change"), command=lambda fl=field: self._capture_key(fl))
            btn.grid(row=i, column=2, sticky="e", padx=4, pady=2)
            self._key_buttons.append(btn)
            if clearable:
                clear = ttk.Button(f, text=t("settings.key_clear"), command=lambda fl=field: self._assign_key(fl, ""))
                clear.grid(row=i, column=3, sticky="e", pady=2)
                self._key_buttons.append(clear)
        self.keys_note = ttk.Label(f, text="", foreground="#666666", wraplength=560)
        self.keys_note.grid(row=len(C.HOTKEY_FIELDS) + 1, column=0, columnspan=4, sticky="w", pady=(10, 4))
        f.columnconfigure(1, weight=1)
        return f

    def _load_keys(self) -> None:
        if self.keys is None:
            return
        for field, _label, name, _clearable in self.keys.rows():
            self._key_names[field].configure(text=name)

    def _capture_key(self, field: str) -> None:
        """Małe okno „Naciśnij klawisz…”: następne naciśnięcie = nowy klawisz, Esc anuluje. Na ten czas hook niczego
        nie połyka, więc bieżący klawisz dyktowania też da się nacisnąć (np. żeby zamienić klawisze miejscami)."""
        ok, why = self.key_lock_fn()
        if not ok:
            self.keys_note.configure(text=why, foreground="#b00020")
            return
        if self._capture_win is not None:
            return
        win = tk.Toplevel(self.win)
        win.title(t("settings.key_press_title"))
        win.transient(self.win)
        win.resizable(False, False)
        ttk.Label(win, text=t("settings.key_press", field=self.keys.field_label(field)), padding=(16, 14, 16, 4)).pack()
        ttk.Label(win, text=t("settings.key_press_hint"), foreground="#666666", padding=(16, 0, 16, 14)).pack()
        self._capture_win = win
        self.suspend_keys_fn(True)

        def close(*_):
            if self._capture_win is None:
                return
            self._capture_win = None
            self.suspend_keys_fn(False)
            try:
                win.grab_release()
                win.destroy()
            except tk.TclError:
                pass

        def on_key(event):
            if event.keysym == "Escape" or event.keycode == S.ESCAPE_VK:
                close()
                return "break"
            name = S.key_from_event(event.keysym, event.keycode)
            if name is None:
                return "break"  # np. ogólny Ctrl bez strony: czekamy na następne naciśnięcie
            close()
            self._assign_key(field, name)
            return "break"

        def on_release(event):
            # PrtSc: Windows nie wysyła oknom jego naciśnięcia, tylko puszczenie
            if str(event.keysym).lower() == "print":
                return on_key(event)
            return "break"

        win.bind("<KeyPress>", on_key)
        win.bind("<KeyRelease>", on_release)
        win.protocol("WM_DELETE_WINDOW", close)
        win.update_idletasks()
        try:
            win.grab_set()
            win.focus_force()
        except tk.TclError:
            pass

    def _assign_key(self, field: str, name: str) -> None:
        res = self.keys.propose(field, name)
        label = self.keys.field_label(field)
        if not res.ok:
            self.keys_note.configure(text=res.error, foreground="#b00020")
            return
        if res.names == self.keys.names():
            self.keys_note.configure(text=t("settings.key_unchanged", field=label), foreground="#666666")
            return
        ok, why = self.set_keys_fn(res.names) if self.set_keys_fn else (False, t("settings.try_again"))
        if not ok:
            self.keys_note.configure(text=t("settings.not_saved", reason=why), foreground="#b00020")
            return
        text = (t("settings.key_saved", field=label, name=self.keys.label(name)) if name
                else t("settings.key_cleared", field=label))
        if res.warning:
            text += " · " + res.warning
        self.keys_note.configure(text=text, foreground="#666666")
        self._load_keys()

    def _build_vocabulary(self, parent) -> ttk.Frame:
        f = ttk.Frame(parent, padding=10)
        ttk.Label(f, text=t("settings.vocab_help"), foreground="#666666").pack(anchor="w")
        self.vocab = tk.Text(f, wrap="none", height=12, font=("Segoe UI", 10), undo=True)
        self.vocab.pack(fill="both", expand=True, pady=6)
        self.vocab.bind("<<Modified>>", self._vocab_changed)
        self.vocab_info = ttk.Label(f, text="", foreground="#666666", wraplength=560)
        self.vocab_info.pack(anchor="w")
        self.vocab_btn = ttk.Button(f, text=t("settings.vocab_save"), command=self._save_vocabulary)
        self.vocab_btn.pack(anchor="e", pady=(6, 0))
        return f

    def _build_advanced(self, parent) -> ttk.Frame:
        f = ttk.Frame(parent, padding=10)
        for i, (key, path) in enumerate(self.model.paths().items()):
            ttk.Label(f, text=t(f"settings.path_{key}")).grid(row=i, column=0, sticky="nw", padx=(0, 8), pady=2)
            ttk.Label(f, text=str(path) if path else t("settings.disabled"), wraplength=440).grid(
                row=i, column=1, sticky="w", pady=2)
        ttk.Label(f, text=t("settings.advanced_note"), foreground="#666666", wraplength=560).grid(
            row=10, column=0, columnspan=2, sticky="w", pady=(12, 4))
        ttk.Button(f, text=t("settings.open_config"), command=self._open_config).grid(row=11, column=1, sticky="e")
        return f

    def _load(self) -> None:
        """Wartości z `state` przy każdym otwarciu: tray i panel pokazują ten sam stan."""
        values = self.model.general()
        self._baseline = dict(values)
        opts = self.model.options()["language_mode"]
        self._lang_box.current(opts.index(values["language_mode"]) if values["language_mode"] in opts else 0)
        self.vars["model"].set(values["model"])
        for key in TOGGLE_LABELS:
            self.vars[key].set(values[key])
        for key in NUMBER_LABELS:
            self.vars[key].set(str(values[key]))
        ui_opts = self.model.options()["ui_language"]
        self._ui_lang_box.current(ui_opts.index(values["ui_language"]) if values["ui_language"] in ui_opts else 0)
        assert self.vocab
        self.vocab.delete("1.0", "end")
        self.vocab.insert("1.0", self.model.read_vocabulary())
        self.vocab.edit_modified(False)
        self._update_vocab_info()
        self._load_keys()
        self._update_buttons()

    def _sync_dependent(self, *_) -> None:
        for dep, main in TOGGLE_REQUIRES.items():
            self._checks[dep].state(["!disabled"] if self.vars[main].get() else ["disabled"])

    def _values(self) -> dict:
        opts = self.model.options()["language_mode"]
        out = {"language_mode": opts[max(0, self._lang_box.current())], "model": self.vars["model"].get()}
        out.update({key: self.vars[key].get() for key in TOGGLE_LABELS})
        out.update({key: self.vars[key].get() for key in NUMBER_LABELS})  # tekst; walidacja i parsowanie w modelu
        out["ui_language"] = self.model.options()["ui_language"][max(0, self._ui_lang_box.current())]
        return out

    def _update_buttons(self) -> None:
        """Jeden łańcuch `after` przez cały czas, gdy okno jest widoczne (zatrzymywany w hide)."""
        if self._poll_id is not None and self.win is not None:
            try:
                self.win.after_cancel(self._poll_id)
            except tk.TclError:
                pass
        ok, why = self.lock_fn()
        for btn in (self.save_btn, self.vocab_btn):
            btn.state(["!disabled"] if ok else ["disabled"])
        keys_ok = self.key_lock_fn()[0]  # klawisze blokuje tylko nagrywanie (przepisywanie im nie przeszkadza)
        for btn in self._key_buttons:
            btn.state(["!disabled"] if keys_ok else ["disabled"])
        self.lock_note.configure(text=why)
        self._poll_id = self.win.after(LOCK_POLL_MS, self._update_buttons) if self.win is not None else None

    def _save_general(self) -> None:
        values = self._values()
        errors = self.model.validate(values)
        if errors:
            self.general_note.configure(text="; ".join(errors))
            return
        changes = self.model.diff(values, self._baseline)
        now, reload = self.model.split(changes)
        if not changes:
            self.general_note.configure(text=t("settings.no_changes"))
            return
        if not self.apply_fn(changes):
            self.general_note.configure(text=t("settings.not_saved", reason=self.lock_fn()[1] or t("settings.try_again")))
            return
        self._baseline = self.model.next_baseline(self._baseline, changes)
        restart = any(c.key == "ui_language" for c in changes)
        self.general_note.configure(text=t("settings.saved") + (t("settings.saved_reload") if reload else "")
                                    + (t("settings.saved_restart") if restart else ""))

    def _vocab_changed(self, *_) -> None:
        if self.vocab is not None and self.vocab.edit_modified():
            self._update_vocab_info()
            self.vocab.edit_modified(False)

    def _update_vocab_info(self) -> None:
        assert self.vocab
        n, warn = self.model.vocabulary_summary(self.vocab.get("1.0", "end-1c"))
        self.vocab_info.configure(text=t("settings.vocab_count", n=n) + (t("settings.vocab_warning", warn=warn) if warn else ""),
                                  foreground="#b00020" if warn else "#666666")

    def _save_vocabulary(self) -> None:
        assert self.vocab
        ok, message = self.save_vocab_fn(self.vocab.get("1.0", "end-1c"))
        self.vocab_info.configure(text=message, foreground="#666666" if ok else "#b00020")

    def _open_config(self) -> None:
        path = self.model.config_to_open()
        if path is None:
            self.status.configure(text=t("settings.no_config"))
            return
        try:
            os.startfile(str(path))  # Windows: domyślny edytor dla .toml
        except OSError as e:
            self.status.configure(text=t("settings.editor_failed", error=e))
