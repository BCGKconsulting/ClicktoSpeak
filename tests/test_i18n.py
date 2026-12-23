"""Warstwa tłumaczeń interfejsu (cts_i18n): słowniki en/pl, t(), wybór języka przy starcie i brak polskich tekstów
interfejsu poza słownikiem `pl` w modułach interfejsu."""
from __future__ import annotations

import ast
import json
import re
import string
from pathlib import Path

import pytest

import cts_i18n as I18N
import cts_settings_window as SW

ROOT = Path(__file__).resolve().parents[1]
# Moduły procesu głównego z tekstami dla użytkownika (zakres paczki ui-en).
UI_MODULES = ["clicktospeak.py", "cts_window.py", "cts_settings_window.py", "cts_settings.py", "cts_live.py",
              "cts_idle.py", "cts_hotkey.py", "cts_paste.py", "cts_micguard.py"]
POLISH = re.compile(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


# ----------------------------------------------------------------------------- słowniki


def test_both_dictionaries_have_the_same_keys_and_fields():
    en, pl = I18N.STRINGS["en"], I18N.STRINGS["pl"]
    assert set(en) == set(pl), sorted(set(en) ^ set(pl))
    for key in en:
        assert _fields(en[key]) == _fields(pl[key]), key


def test_english_dictionary_has_no_polish_letters():
    assert [k for k, v in I18N.STRINGS["en"].items() if POLISH.search(v)] == []


def _used_keys() -> set[str]:
    pattern = re.compile(r"""\bt\(\s*["']([a-z_]+\.[a-z0-9_]+)["']""")
    keys: set[str] = set()
    for name in UI_MODULES:
        keys |= set(pattern.findall((ROOT / name).read_text(encoding="utf-8")))
    return keys


def test_every_key_used_in_code_exists_in_english():
    used = _used_keys()
    assert len(used) > 100  # wyszukiwanie naprawdę coś znajduje
    assert sorted(k for k in used if not I18N.has(k)) == []
    # klucze składane w kodzie: t(f"status.{stan}"), t(f"settings.path_{klucz}"), podpisy panelu, nazwy klawiszy
    dynamic = [f"status.{s}" for s in ("loading", "off", "error")]
    dynamic += [f"settings.path_{k}" for k in ("app_dir", "config", "logs", "vocabulary")]
    dynamic += list(SW.TOGGLE_LABELS.values()) + list(SW.NUMBER_LABELS.values())
    dynamic += [f"key.{k}" for k in ("right_ctrl", "left_ctrl", "right_shift", "left_shift", "menu")]
    assert [k for k in dynamic if not I18N.has(k)] == []


# ----------------------------------------------------------------------------- t()


def test_formatting_with_fields():
    I18N.set_language("en")
    assert I18N.t("idle.after", minutes=20) == "After 20 min"
    assert I18N.t("result.meta", lang="Polish", prob=0.97, audio=3.25, secs=0.5, model="m", device="cuda") == \
        "Polish (97%) · audio 3.2 s · transcription 0.50 s · m @ cuda"
    I18N.set_language("pl")
    assert I18N.t("vocab.saved_reload", n=3) == "zapisano 3 nazw · przeładowanie modelu"
    assert I18N.t("notify.exited", code=1).startswith("Proces modelu zakończył się (kod 1).")


def test_missing_key_never_raises(monkeypatch):
    assert I18N.t("no.such_key") == "no.such_key"
    assert I18N.t("no.such_key", n=1) == "no.such_key"
    monkeypatch.delitem(I18N.STRINGS["pl"], "tray.quit")
    I18N.set_language("pl")
    assert I18N.t("tray.quit") == "Quit"  # brak w pl -> tekst en
    assert I18N.t("idle.after") == "Po {minutes} min"  # brak pól: szablon bez formatowania, bez wyjątku


def test_polish_keeps_previous_wording_of_key_texts():
    I18N.set_language("pl")
    assert I18N.t("tray.show_last") == "Pokaż ostatni tekst…"  # otwiera okno: wielokropek
    assert I18N.t("tray.settings") == "Ustawienia…"
    assert I18N.t("tray.quit") == "Zakończ"
    assert I18N.t("tray.unload_model") == "Zwolnij GPU (wyładuj model)"
    assert I18N.t("tray.lang_auto") == "Auto (wykrywanie PL/EN)"
    assert I18N.t("settings.title") == "ClicktoSpeak · Ustawienia"
    assert I18N.t("settings.tab_vocabulary") == "Słownik nazw"
    assert I18N.t("settings.mic_guard") == "Pilnowanie głośności mikrofonu (przywracaj każde obniżenie)"
    assert I18N.t("result.copy_close") == "Kopiuj i zamknij"
    assert I18N.lang_name("en") == "angielski"


def test_media_pause_labels_name_the_builtin_feature():
    expected = {"en": ("Pause media when the microphone is in use", "…also while dictating here"),
                "pl": ("Pauza multimediów, gdy mikrofon jest w użyciu", "…także podczas dyktowania tutaj")}
    for lang in I18N.SUPPORTED:
        I18N.set_language(lang)
        assert (I18N.t("tray.media_pause_mic"), I18N.t("tray.media_pause_dictation")) == expected[lang]
        assert not I18N.has("tray.media_pause")  # dawny podpis (zewnętrzne narzędzie) usunięty


def test_dictation_language_names():
    I18N.set_language("en")
    assert [I18N.lang_name(c) for c in ("pl", "en", "auto", "de", "fr")] == \
        ["Polish", "English", "auto (PL/EN)", "German", "fr"]
    assert SW.lang_label("auto") == "Auto (detect PL/EN)" and SW.lang_label("pl") == "Polish"


def test_auto_label_lists_languages_from_config(monkeypatch):
    monkeypatch.setattr(I18N, "_dictation_langs", ("pl", "en"))
    I18N.setup({"ui": {"language": "en"}, "language": {"allowed": ["pl", "en", "de"]}})
    assert I18N.t("tray.lang_auto") == "Auto (detect PL/EN/DE)"
    assert I18N.lang_name("auto") == "auto (PL/EN/DE)" and SW.lang_label("auto") == "Auto (detect PL/EN/DE)"
    assert SW.lang_label("de") == "German"
    I18N.set_language("pl")
    assert I18N.t("tray.lang_auto") == "Auto (wykrywanie PL/EN/DE)" and I18N.lang_name("de") == "niemiecki"
    # konfiguracja bez listy albo z listą zepsutą nie czyści podpisu: zostaje poprzednia lista
    for broken in ({}, {"language": {"allowed": []}}, {"language": {"allowed": "de"}}):
        I18N.setup({"ui": {"language": "en"}, **broken})
        assert I18N.t("tray.lang_auto") == "Auto (detect PL/EN/DE)"


# ----------------------------------------------------------------------------- wybór języka


def test_default_language_is_english():
    assert I18N.language_from({"ui": {}}) == "en"
    assert I18N.language_from({}) == "en"


def test_unknown_language_falls_back_to_english_with_one_warning(caplog):
    with caplog.at_level("WARNING", logger="cts.i18n"):
        assert I18N.setup({"ui": {"language": "de"}}) == "en"
    assert I18N.get_language() == "en"
    assert len([r for r in caplog.records if r.name == "cts.i18n"]) == 1


def test_config_and_saved_panel_choice(tmp_path):
    assert I18N.setup({"ui": {"language": "PL"}}) == "pl" and I18N.t("tray.quit") == "Zakończ"
    state = tmp_path / "state.json"
    assert I18N.saved_language(state) is None  # brak pliku
    state.write_text(json.dumps({"ui_language": "en"}), encoding="utf-8")
    assert I18N.language_from({"ui": {"language": "pl"}}, I18N.saved_language(state)) == "en"  # panel wygrywa
    state.write_text(json.dumps({"ui_language": "xx"}), encoding="utf-8")
    assert I18N.saved_language(state) is None  # zła wartość w state.json: liczy się config
    state.write_text("{zepsuty", encoding="utf-8")
    assert I18N.saved_language(state) is None


# ----------------------------------------------------------------------------- brak polskich tekstów w kodzie UI

# Literały z polskimi literami, które trafiają wyłącznie do logu (logi zostają po polsku w tej paczce):
# powody przerwania sesji kawałków (cts_live loguje je w ChunkSession.fail), wyjątek wewnętrzny łapany i logowany,
# zrzut stanu do logs\worker-hang.log.
LOG_ONLY_CALLS = {"_chunks_abort", "_stop_worker", "abort", "fail", "RuntimeError", "write"}
LOG_ONLY_LITERALS = {
    ("cts_live.py", "brak zamkniętych kawałków z mową"),  # powód planu „full”, logowany przez App
}


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def _is_log_call(node: ast.Call) -> bool:
    f = node.func
    return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("log", "logging")


def polish_ui_literals(name: str, source: str) -> list[str]:
    """Literały z polskimi literami poza docstringami, wywołaniami logu i LOG_ONLY_*; komentarze AST pomija sam."""
    tree = ast.parse(source)
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                skip.add(id(body[0].value))
        if isinstance(node, ast.Call) and (_is_log_call(node) or _call_name(node) in LOG_ONLY_CALLS):
            skip.update(id(n) for n in ast.walk(node))
    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
                and POLISH.search(node.value) and (name, node.value) not in LOG_ONLY_LITERALS):
            found.append(f"{name}:{node.lineno}: {node.value!r}")
    return found


@pytest.mark.parametrize("name", UI_MODULES)
def test_no_polish_user_text_outside_pl_dictionary(name):
    assert polish_ui_literals(name, (ROOT / name).read_text(encoding="utf-8")) == []


def test_polish_literal_check_catches_widget_text():
    # kontrola samego sprawdzenia: tekst w widżecie i w menu jest wykryty, log i docstring nie
    src = ('"""Moduł."""\nimport logging\nlog = logging.getLogger("x")\n'
           'def f(ttk, Item):\n    """Opis funkcji z ą."""\n    log.info("zapisano słownik")\n'
           '    ttk.Label(text="Zakończ")\n    Item(f"Język: {1}", None)\n')
    found = polish_ui_literals("x.py", src)
    assert len(found) == 2 and "Zakończ" in found[0] + found[1] and "Język" in found[0] + found[1]
