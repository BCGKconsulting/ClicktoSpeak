"""Panel „Ustawienia…” — logika bez Tk (czysty Python, testowalna w pytest); widok to cts_settings_window.py.

Ustawienia zmieniało się dotąd na trzy sposoby: przełączniki w trayu (state.json), ręczna edycja config.toml i ręczna
edycja vocabulary.txt. Panel zbiera najczęstsze w jednym oknie. Jedno źródło stanu: `App.state` — panel go nie
kopiuje na stałe, tylko czyta przy każdym otwarciu i zmienia przez te same metody App co tray (lista akcji z
`SettingsModel.actions`), więc tray i panel zawsze pokazują to samo.

Zakładka „Klawisze”: klawisze dyktowania zmieniane od razu (bez przycisku „Zapisz”), przez App.set_hotkeys —
`KeysModel` waliduje wybór i podaje nowy komplet nazw; zapis w state.json („hotkeys”) jak inne ustawienia panelu.

Słownik nazw jest prywatny: ani ten moduł, ani okno nie logują jego treści — w logu tylko liczba nazw.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import cts_config as C
import cts_i18n as I18N
from cts_i18n import t

log = logging.getLogger("cts.settings")

# Zmierzone: faster-whisper trzyma ostatnie ~223 tokeny podpowiedzi, a słownik idzie PRZED wzorcem stylu;
# przy kilkudziesięciu nazwach słownik zjada miejsce, wzorzec się skraca i wraca brak interpunkcji.
VOCAB_WARN_NAMES = 60

# Ustawienia z zakładki „Ogólne”: klucz w state -> metoda App, która je zmienia (ta sama co w trayu).
# Przełączniki (bool) zmienia metoda toggle_* (bez argumentu), wybory — set_* z nową wartością.
TOGGLES = {
    "quick_add": "toggle_quick_add",
    "live_preview": "toggle_live",
    "media_pause_mic": "toggle_media_pause_mic",
    "media_pause_dictation": "toggle_media_pause_dictation",
    "media_pause_other": "toggle_media_pause_other",
    "media_pause_fade": "toggle_media_pause_fade",  # tylko w panelu (bez pozycji w menu traya)
    "correction": "toggle_correction",
    "mic_guard": "toggle_mic_guard",
}
CHOICES = {
    "language_mode": "set_language",
    "model": "set_model",
    # język interfejsu: zapis do state.json, działa po ponownym uruchomieniu programu (cts_i18n)
    "ui_language": "set_ui_language",
}
# Liczby z pola w oknie: klucz -> (metoda App, najmniejsza, największa). Pole Tk oddaje tekst, więc model go parsuje.
NUMBERS = {
    "mic_guard_level": ("set_mic_guard_level", 0, 100),
}
# Wymagają przeładowania modelu (kilka–kilkanaście sekund bez dyktowania); reszta działa od razu.
NEEDS_RELOAD = {"model", "vocabulary"}


# Tk na Windows: keysym rozróżnia lewy/prawy modyfikator, a keycode (kod Virtual-Key) dla obu daje kod ogólny
# (Shift 0x10, Ctrl 0x11, Alt 0x12). Bez tej mapy prawy Ctrl z okna przechwycenia byłby nie do odróżnienia od lewego.
KEYSYM_NAMES = {
    "control_r": "right_ctrl", "control_l": "left_ctrl",
    "shift_r": "right_shift", "shift_l": "left_shift",
    "alt_r": "right_alt", "alt_l": "left_alt",
    "app": "menu", "menu": "menu",
    "caps_lock": "caps_lock", "scroll_lock": "scroll_lock", "pause": "pause", "print": "print_screen",
    "insert": "insert",
}
GENERIC_MODIFIER_VKS = {0x10, 0x11, 0x12}
ESCAPE_VK = 0x1B


def key_from_event(keysym: str, keycode: int) -> str | None:
    """Nazwa klawisza z naciśnięcia w oknie przechwycenia (Tk: event.keysym, event.keycode = kod Virtual-Key na Windows).

    Nazwa z cts_config.VK_CODES, gdy klawisz ją ma, w przeciwnym razie kod "0xNN". None = nie da się rozpoznać
    (np. ogólny Ctrl bez strony)."""
    sym = str(keysym or "").lower()
    if sym in KEYSYM_NAMES:
        return KEYSYM_NAMES[sym]
    if sym[:1] == "f" and sym[1:].isdigit() and 13 <= int(sym[1:]) <= 24:
        return sym
    try:
        vk = int(keycode)
    except (TypeError, ValueError):
        return None
    if not 0 < vk < 0xFF or vk in GENERIC_MODIFIER_VKS:
        return None
    known = next((name for name, code in C.VK_CODES.items() if code == vk), None)
    return known or f"0x{vk:02X}"


@dataclass(frozen=True)
class KeyResult:
    """Wynik próby zmiany klawisza: nowy komplet nazw albo błąd; ostrzeżenie nie blokuje zmiany."""
    names: dict | None
    error: str | None = None
    warning: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


class KeysModel:
    """Zakładka „Klawisze”: bieżące klawisze (z panelu albo z config.toml), walidacja zmiany, czytelne nazwy."""

    def __init__(self, cfg: dict, state: dict):
        self.cfg = cfg
        self.state = state  # ten sam słownik co App.state

    def names(self) -> dict:
        return C.hotkey_names(self.cfg, self.state)

    @staticmethod
    def field_label(field: str) -> str:
        return t(f"settings.key_{field}")

    @staticmethod
    def label(name: str) -> str:
        return I18N.key_label(name, C.VK_CODES)

    def rows(self) -> list[tuple[str, str, str, bool]]:
        """[(pole, podpis, nazwa klawisza do wyświetlenia, czy można wyczyścić)] — w kolejności wierszy okna."""
        names = self.names()
        return [(f, self.field_label(f), self.label(names[f]), f != "key") for f in C.HOTKEY_FIELDS]

    def propose(self, field: str, name: str) -> KeyResult:
        """Nowy komplet po przypisaniu `name` (pusty = wyczyszczenie) do pola `field`, z walidacją."""
        if field not in C.HOTKEY_FIELDS:
            return KeyResult(None, t("settings.err_unknown", keys=field))
        name = str(name or "").strip().lower()
        names = {**self.names(), field: name}
        if not name:
            if field == "key":
                return KeyResult(None, t("settings.key_err_empty"))
            return KeyResult(names)
        try:
            vk = C._vk(name)
        except ValueError:
            return KeyResult(None, t("settings.key_err_unknown", name=name))
        label = self.label(name)
        if vk in C.BLOCKED_VKS:
            return KeyResult(None, t("settings.key_err_escape", name=label))
        for other, other_name in names.items():
            if other == field or not other_name:
                continue
            try:
                same = C._vk(other_name) == vk
            except ValueError:
                same = False
            if same:
                return KeyResult(None, t("settings.key_err_duplicate", name=label, other=self.field_label(other)))
        lang = C.HOTKEY_LANGS[field]
        if lang is not None and lang not in self.cfg["language"]["allowed"]:
            return KeyResult(None, t("settings.key_err_language", field=self.field_label(field), lang=lang))
        return KeyResult(names, warning=self.warning(vk, label))

    @staticmethod
    def warning(vk: int, label: str) -> str | None:
        """Jedno zdanie ostrzeżenia przy wyborze (bez dodatkowego potwierdzania): AltGr, klawisz do pisania, modyfikator."""
        if vk == C.ALTGR_VK:
            return t("settings.key_warn_altgr", name=label)
        if vk in C.TYPING_VKS:
            return t("settings.key_warn_typing")
        if vk in C.MODIFIER_VKS:
            return t("settings.key_warn_modifier", name=label)
        return None

    @staticmethod
    def can_change(recording: bool) -> tuple[bool, str]:
        """Zmiana w trakcie nagrywania jest odrzucana: przepięcie zdjęłoby klawisz, który trzyma nagranie, i jego
        puszczenie już by do programu nie dotarło (nagranie nie skończyłoby się samo). Przepisywanie nie przeszkadza."""
        if recording:
            return False, t("settings.key_lock_recording")
        return True, ""


@dataclass(frozen=True)
class Change:
    key: str
    old: object
    new: object
    names_changed: bool = True  # słownik: False = zmieniły się tylko komentarze/kolejność pustych linii

    @property
    def reload(self) -> bool:
        return self.key in NEEDS_RELOAD and self.names_changed


class SettingsModel:
    def __init__(self, cfg: dict, state: dict):
        self.cfg = cfg
        self.state = state  # ten sam słownik co App.state — nie kopia

    # --- zakładka „Ogólne” ---
    def general(self) -> dict:
        """Bieżące wartości z `state` (przy każdym otwarciu okna od nowa, więc zmiany z traya są widoczne)."""
        keys = list(CHOICES) + list(TOGGLES) + list(NUMBERS)
        out = {k: (bool(self.state.get(k)) if k in TOGGLES else self.state.get(k)) for k in keys}
        out["ui_language"] = out["ui_language"] or I18N.get_language()  # brak w state = język bieżącego uruchomienia
        return out

    @staticmethod
    def parse_number(key: str, value) -> int | None:
        """Liczba z pola okna (tekst albo int) w zakresie z NUMBERS; None = niepoprawna (pusta, ułamek, poza zakresem)."""
        _, lo, hi = NUMBERS[key]
        if isinstance(value, bool):
            return None
        try:
            n = int(str(value).strip())
        except ValueError:
            return None
        return n if lo <= n <= hi else None

    def options(self) -> dict:
        return {
            "language_mode": ["auto", *self.cfg["language"]["allowed"]],
            "model": list(self.cfg["model"]["repos"]),
            "ui_language": list(I18N.SUPPORTED),
        }

    def validate(self, values: dict) -> list[str]:
        """Błędy do pokazania w oknie (puste = można zapisać)."""
        errors = []
        opts = self.options()
        if values.get("language_mode") not in opts["language_mode"]:
            errors.append(t("settings.err_language", value=repr(values.get("language_mode")),
                            allowed=", ".join(opts["language_mode"])))
        if values.get("model") not in opts["model"]:
            errors.append(t("settings.err_model", value=repr(values.get("model")), available=", ".join(opts["model"])))
        if "ui_language" in values and values["ui_language"] not in opts["ui_language"]:
            errors.append(t("settings.err_ui_language", value=repr(values["ui_language"]),
                            allowed=", ".join(opts["ui_language"])))
        for key, (_, lo, hi) in NUMBERS.items():
            if key in values and self.parse_number(key, values[key]) is None:
                errors.append(t("settings.err_level", lo=lo, hi=hi, value=repr(values[key])))
        unknown = set(values) - set(CHOICES) - set(TOGGLES) - set(NUMBERS)
        if unknown:
            errors.append(t("settings.err_unknown", keys=", ".join(sorted(unknown))))
        return errors

    def diff(self, values: dict, baseline: dict | None = None) -> list[Change]:
        """Zmiany zrobione w panelu. baseline = migawka z chwili otwarcia okna: liczy się tylko to, co użytkownik
        zmienił w panelu — inaczej zapis samego języka cofnąłby model przełączony w trayu przy otwartym oknie."""
        current = self.general()
        base = current if baseline is None else baseline
        out = []
        for k in list(CHOICES) + list(TOGGLES) + list(NUMBERS):
            if k not in values:
                continue
            if k in NUMBERS:
                new = self.parse_number(k, values[k])
                if new is None:  # validate pokazuje błąd; niepoprawna liczba nie jest zmianą
                    continue
            else:
                new = bool(values[k]) if k in TOGGLES else values[k]
            if new != base.get(k) and new != current[k]:
                out.append(Change(k, current[k], new))
        return out

    @staticmethod
    def next_baseline(baseline: dict, changes: list[Change]) -> dict:
        """Migawka po udanym zapisie: tylko wysłane klucze przyjmują nową wartość. Gdyby migawką stał się cały bieżący
        stan, model przełączony w trayu (a w oknie nadal stary) przy następnym zapisie wyglądałby na zmianę z panelu
        i zostałby cofnięty."""
        return {**baseline, **{c.key: c.new for c in changes if c.key in baseline}}

    def actions(self, changes: list[Change]) -> list[tuple[str, tuple]]:
        """Co App ma wywołać: [(nazwa_metody, argumenty)]. Model na końcu, bo jego przeładowanie trwa najdłużej.
        Idempotentnie względem bieżącego stanu: przełącznik, który już ma nową wartość (np. zmieniony w trayu po
        policzeniu zmian), nie jest przełączany drugi raz — toggle_* odwróciłby go z powrotem."""
        out = []
        for ch in sorted(changes, key=lambda c: c.reload):
            if ch.key in TOGGLES:
                if bool(self.state.get(ch.key)) != bool(ch.new):
                    out.append((TOGGLES[ch.key], ()))
            elif ch.key in CHOICES:
                if self.state.get(ch.key) != ch.new:
                    out.append((CHOICES[ch.key], (ch.new,)))
            elif ch.key in NUMBERS:
                if self.state.get(ch.key) != ch.new:
                    out.append((NUMBERS[ch.key][0], (ch.new,)))
            elif ch.key == "vocabulary" and ch.reload:
                out.append(("reload_model", ()))
        return out

    @staticmethod
    def split(changes: list[Change]) -> tuple[list[Change], list[Change]]:
        """(działają od razu, wymagają przeładowania modelu) — do podpisu w oknie przed zapisem."""
        return [c for c in changes if not c.reload], [c for c in changes if c.reload]

    @staticmethod
    def can_save(recording: bool, busy: bool = False) -> tuple[bool, str]:
        """W trakcie nagrywania i przepisywania nic nie zmieniamy: przeładowanie modelu (model, słownik) zatrzymuje
        proces modelu, a wysłane nagranie bez wyniku przepadłoby (inflight zerowany przy stop)."""
        if recording:
            return False, t("settings.lock_recording")
        if busy:
            return False, t("settings.lock_busy")
        return True, ""

    # --- zakładka „Słownik nazw” ---
    def vocabulary_path(self) -> Path | None:
        return C.vocabulary_path(self.cfg)

    def read_vocabulary(self) -> str:
        """Cała treść pliku, z komentarzami (panel edytuje plik, nie listę nazw). Brak pliku = pusty tekst."""
        path = self.vocabulary_path()
        if path is None or not path.exists():
            return ""
        return path.read_text(encoding="utf-8-sig")

    @staticmethod
    def vocabulary_summary(text: str) -> tuple[int, str | None]:
        """(liczba nazw, ostrzeżenie albo None) — dokładnie tak, jak policzy je proces modelu."""
        n = len(C.parse_vocabulary(text))
        warn = None
        if n > VOCAB_WARN_NAMES:
            warn = t("settings.vocab_warn", n=n, limit=VOCAB_WARN_NAMES)
        return n, warn

    def save_vocabulary(self, text: str) -> Change | None:
        """Zapis UTF-8 (bez BOM, końce linii jak w pliku dotąd: Windows), zmiana = przeładowanie modelu.
        None = bez zmian (nic nie zapisano, model nie jest przeładowywany)."""
        path = self.vocabulary_path()
        if path is None:
            raise ValueError(t("settings.vocab_disabled"))
        old = self.read_vocabulary()
        new = text.replace("\r\n", "\n").lstrip("\ufeff")
        if new and not new.endswith("\n"):
            new += "\n"
        if new == old.replace("\r\n", "\n"):
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        # Zapis atomowy: przerwany zapis (pełny dysk, zamknięcie Windows) nie może zostawić połowy słownika.
        tmp = path.with_name(path.name + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
                f.write(new)
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)  # nieudany zapis nie zostawia obok słownika pliku .tmp
            raise
        old_names, new_names = C.parse_vocabulary(old), C.parse_vocabulary(new)
        log.info("słownik nazw zapisany z panelu: %d nazw", len(new_names))  # bez treści
        return Change("vocabulary", len(old_names), len(new_names), names_changed=old_names != new_names)

    # --- zakładka „Zaawansowane” ---
    def paths(self) -> dict:
        """Klucz = stały identyfikator; okno pokazuje podpis z cts_i18n ("settings.path_<klucz>")."""
        return {
            "app_dir": C.APP_DIR,
            "config": C.CONFIG_PATH,
            "logs": C.LOG_DIR,
            "vocabulary": self.vocabulary_path(),
        }

    def config_to_open(self) -> Path | None:
        """config.toml do otwarcia w edytorze. Gdy go nie ma (program działa wtedy na config.example.toml), None —
        wzorca z repo nie otwieramy do edycji, okno podpowiada scripts\\install.ps1, który tworzy config.toml."""
        return C.CONFIG_PATH if C.CONFIG_PATH.exists() else None
