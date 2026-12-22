"""Pierwsze kroki bez Tk: dane okna „Jak używać” (komplet wierszy w EN i PL, nazwy klawiszy z konfiguracji), jedno
okno naraz i jednorazowa podpowiedź po pierwszym uruchomieniu (znacznik w state.json). Pliki wyłącznie w tmp_path."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from test_i18n import polish_ui_literals

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_help as H  # noqa: E402
import cts_i18n as I18N  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def cfg_with(**hotkey) -> dict:
    return C._merge(C.DEFAULTS, {"hotkey": hotkey})


def info_for(cfg: dict) -> dict:
    return H.help_info(C.hotkey_map(cfg), cfg["hotkey"]["tap_lock_seconds"], A.key_label)


# ----------------------------------------------------------------------------- dane okna


def test_default_window_has_seven_lines_in_both_languages(ui_lang):
    # domyślnie prawy Ctrl (język z menu) i klawisz menu (angielski): wiersz drugiego klawisza
    info = info_for(cfg_with())
    texts = H.all_texts(info)
    assert all(isinstance(x, str) and x.strip() for x in texts)
    assert not [x for x in texts if x.startswith("help.")]  # brak tekstu = sam klucz
    assert len(info["lines"]) == 7 and "ClicktoSpeak" in info["title"]
    key = A.key_label("right_ctrl")
    assert key in info["lines"][0] and key in info["lines"][1]  # przytrzymaj / stuknij: klawisz z konfiguracji
    assert info["lines"][1] == I18N.t("help.tap", hotkey=key, seconds="0,4" if ui_lang == "pl" else "0.4")
    assert info["lines"][2] == I18N.t("help.second_key", hotkey=A.key_label("menu"), lang=I18N.lang_name("en"))


def test_single_key_window_has_six_lines(ui_lang):
    assert len(info_for(cfg_with(key_en=""))["lines"]) == 6


def test_texts_en_and_pl():
    expected = {
        "en": [("Hold Right Ctrl and speak, then release it: the text is copied to the clipboard and shown in a small "
                "window (with Quick add it is pasted into the active window instead)."),
               "Tap Right Ctrl (shorter than 0.4 s) to speak without holding it; tap it again to finish.",
               "Change the keys in Settings… → Keys. Any key except Esc can be chosen; it stops working in other "
               "programs until you clear or change it there.",
               "Right-click the icon next to the clock for features and settings."],
        "pl": [("Przytrzymaj prawy Ctrl i mów, potem puść: tekst trafi do schowka i do małego okienka "
                "(gdy włączysz „Szybkie wklejanie”, od razu do aktywnego okna)."),
               "Stuknij prawy Ctrl (krócej niż 0,4 s), żeby mówić bez trzymania; drugie stuknięcie kończy.",
               "Klawisze zmienisz w Ustawienia… → Klawisze. Można wybrać każdy klawisz oprócz Esc; przestaje on "
               "działać w innych programach, dopóki go tam nie wyczyścisz albo nie zmienisz.",
               "Prawy przycisk na ikonie przy zegarze: funkcje i ustawienia."],
    }
    for lang, lines in expected.items():
        I18N.set_language(lang)
        assert info_for(cfg_with(key_en=""))["lines"][:4] == lines
        assert I18N.t("help.local").startswith(("Everything happens on this computer",
                                                "Wszystko dzieje się na tym komputerze"))


def test_hold_line_matches_default_delivery(ui_lang):
    # domyślnie (quick_add = false) tekst idzie do schowka i okienka wyniku; aktywne okno tylko z przełącznikiem
    # z menu, nazwanym tak jak w trayu (część przed nawiasem)
    assert C.DEFAULTS["ui"]["quick_add"] is False
    hold = I18N.t("help.hold", hotkey="X")
    assert ("clipboard" if ui_lang == "en" else "schowka") in hold
    switch = I18N.t("tray.quick_add").split(" (")[0]
    active = "active window" if ui_lang == "en" else "aktywnego okna"
    before, _, after = hold.partition("(")
    assert active not in before and switch in after and active in after


def test_key_names_and_threshold_come_from_config(ui_lang):
    info = info_for(cfg_with(key="left_shift", key_en="pause", tap_lock_seconds=0.6))
    lines = info["lines"]
    assert len(lines) == 7  # drugi klawisz: dodatkowy wiersz
    assert A.key_label("left_shift") in lines[0] and A.key_label("right_ctrl") not in " ".join(lines)
    assert ("0,6" if ui_lang == "pl" else "0.6") in lines[1]
    assert lines[2] == I18N.t("help.second_key", hotkey="Pause", lang=I18N.lang_name("en"))


def test_only_forced_language_keys(ui_lang):
    # bez klawisza głównego: pierwszy z wymuszonym językiem jest „główny”, drugi dostaje swój wiersz
    info = info_for(cfg_with(key="", key_pl="caps_lock", key_en="scroll_lock"))
    assert "Caps Lock" in info["lines"][0]
    assert info["lines"][2] == I18N.t("help.second_key", hotkey="Scroll Lock", lang=I18N.lang_name("en"))


def test_no_tap_line_when_tap_lock_disabled(ui_lang):
    info = info_for(cfg_with(tap_lock_seconds=0, key_en=""))
    key = A.key_label("right_ctrl")
    assert info["lines"] == [I18N.t("help.hold", hotkey=key), I18N.t("help.keys"), I18N.t("help.tray"),
                             I18N.t("help.icon_colors"), I18N.t("help.local")]
    assert H.first_run_tip(C.hotkey_map(cfg_with()), 0, A.key_label) == \
        I18N.t("help.tip_hold_only", name="ClicktoSpeak", hotkey=A.key_label("right_ctrl"))


def test_help_texts_go_through_i18n():
    src = (ROOT / "cts_help.py").read_text(encoding="utf-8")
    assert polish_ui_literals("cts_help.py", src) == []
    help_keys = [k for k in I18N.STRINGS["en"] if k.startswith("help.")]
    assert len(help_keys) >= 9
    assert all(I18N.STRINGS["en"][k] != I18N.STRINGS["pl"][k] for k in help_keys)


# ----------------------------------------------------------------------------- jedno okno naraz


def test_show_help_reuses_one_window(monkeypatch):
    built = []

    class FakeWindow:
        def __init__(self, root, info):
            self.root, self.info, self.shown = root, info, 0
            built.append(self)

        def show(self):
            self.shown += 1

    monkeypatch.setattr(H, "HelpWindow", FakeWindow)
    app = A.App.__new__(A.App)  # bez Tk i traya
    app.cfg = cfg_with(key="left_ctrl")
    app.root, app._help_window, app.hotkeys = object(), None, C.hotkey_map(app.cfg)
    app.show_help()
    app.show_help()
    assert len(built) == 1 and built[0].shown == 2 and built[0].root is app.root
    assert A.key_label("left_ctrl") in built[0].info()["lines"][0]  # dane z bieżących klawiszy


# ----------------------------------------------------------------------------- podpowiedź po pierwszym uruchomieniu


def test_tip_decision_from_saved_state(tmp_path):
    path = tmp_path / "state.json"
    assert H.read_saved_state(path) is None
    assert H.tip_already_shown(None) is False  # brak state.json: pierwsze uruchomienie
    path.write_text(json.dumps({"model": "large-v3"}), encoding="utf-8")
    assert H.tip_already_shown(H.read_saved_state(path)) is True  # stan z wcześniejszych uruchomień: bez podpowiedzi
    path.write_text(json.dumps({H.TIP_FLAG: False}), encoding="utf-8")
    assert H.tip_already_shown(H.read_saved_state(path)) is False  # zamknięty przed gotowością modelu: czeka dalej
    path.write_text(json.dumps({H.TIP_FLAG: True}), encoding="utf-8")
    assert H.tip_already_shown(H.read_saved_state(path)) is True
    path.write_text("{zepsuty", encoding="utf-8")
    assert H.tip_already_shown(H.read_saved_state(path)) is True  # nieczytelny plik: nie pokazujemy


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka
    a.cfg = cfg_with()
    a.hotkeys = C.hotkey_map(a.cfg)
    a.persist_state = True
    a.notified = []
    a._notify = a.notified.append
    return a


def test_tip_shows_once_and_is_remembered(app):
    app.state = {"model": "large-v3", H.TIP_FLAG: H.tip_already_shown(H.read_saved_state(C.STATE_PATH))}
    app._first_run_tip()
    app._first_run_tip()  # drugie „ready” (np. po przeładowaniu modelu): bez drugiego dymka
    assert app.notified == [I18N.t("help.tip", name="ClicktoSpeak", hotkey=A.key_label("right_ctrl"))]
    saved = json.loads(C.STATE_PATH.read_text(encoding="utf-8"))
    assert saved[H.TIP_FLAG] is True
    # następne uruchomienie: znacznik z pliku, podpowiedzi nie ma
    app.state = {H.TIP_FLAG: H.tip_already_shown(H.read_saved_state(C.STATE_PATH))}
    app.notified.clear()
    app._first_run_tip()
    assert app.notified == []


def test_tip_not_shown_for_existing_user(app):
    C.STATE_PATH.write_text(json.dumps({"model": "large-v3", "gpu_loaded": True}), encoding="utf-8")
    app.state = {H.TIP_FLAG: H.tip_already_shown(H.read_saved_state(C.STATE_PATH))}
    app._first_run_tip()
    assert app.notified == []


def test_tip_wording(ui_lang):
    tip = H.first_run_tip(C.hotkey_map(cfg_with()), 0.4, A.key_label)
    key = A.key_label("right_ctrl")
    expected = {"en": f"ClicktoSpeak is ready. Hold {key} and speak, or tap it to dictate hands-free.",
                "pl": f"ClicktoSpeak jest gotowy. Przytrzymaj {key} i mów albo stuknij go, żeby dyktować bez trzymania."}
    assert tip == expected[ui_lang]


def test_tip_is_shown_after_model_ready(app):
    events = []
    app.state = {"model": "large-v3", H.TIP_FLAG: False}
    app.worker = type("W", (), {"pid": 1, "state": "loading", "info": {}, "correction_loaded": False})()
    app._ready_pids, app._start_failures, app.icon = set(), 0, None
    app.idle = A.cts_idle.IdleUnloader(0, A.time.monotonic())
    app._notify_cpu = lambda msg: events.append("cpu")
    app._sync_correction = lambda: None
    app._flush_pending = lambda: events.append("flush")
    app._on_worker({"_pid": 1, "event": "ready", "device": "cuda", "model": "large-v3"})
    assert len(app.notified) == 1 and app.state[H.TIP_FLAG] is True and events == ["cpu", "flush"]
