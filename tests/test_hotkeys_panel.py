"""Zakładka „Klawisze” panelu ustawień bez Tk: KeysModel (przypisanie, wyczyszczenie, duplikat, niedostępny Esc, pusty
główny, ostrzeżenia: klawisz do pisania, modyfikator, AltGr), nazwy klawiszy w EN i PL, przechwycenie z okna Tk (keysym/keycode),
przepięcie w działającym programie (atrapa hooka), trwałość w state.json, wartości domyślne i zasada „konfiguracja
użytkownika wygrywa”. Pliki wyłącznie w tmp_path."""
from __future__ import annotations

import ctypes
import json
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_i18n as I18N  # noqa: E402
import cts_settings as S  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "APP_DIR", tmp_path)
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(C, "EXAMPLE_PATH", tmp_path / "config.example.toml")
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    cfg = C._merge(C.DEFAULTS, {})
    state = C.load_state(cfg)
    return SimpleNamespace(cfg=cfg, state=state, dir=tmp_path, keys=S.KeysModel(cfg, state))


# ----------------------------------------------------------------------------- wartości domyślne


def test_defaults_right_ctrl_and_menu_key():
    hk = C.DEFAULTS["hotkey"]
    assert (hk["key"], hk["key_pl"], hk["key_en"]) == ("right_ctrl", "", "menu")
    ex = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
    assert {f: ex["hotkey"][f] for f in C.HOTKEY_FIELDS} == {f: hk[f] for f in C.HOTKEY_FIELDS}
    assert C.hotkey_map(C._merge(C.DEFAULTS, {})) == {0xA3: (None, "right_ctrl"), 0x5D: ("en", "menu")}


def test_user_config_always_wins_over_defaults(env):
    # config.toml z wcześniejszego wzorca (key_en = "") i inny klawisz główny: nowe wartości domyślne niczego nie zmieniają
    (env.dir / "config.toml").write_text('[hotkey]\nkey = "scroll_lock"\nkey_en = ""\n', encoding="utf-8")
    cfg = C.load_config()
    state = C.load_state(cfg)
    assert state["hotkeys"] is None  # brak wyboru z panelu: liczy się config.toml
    assert C.hotkey_names(cfg, state) == {"key": "scroll_lock", "key_pl": "", "key_en": ""}
    assert list(C.hotkey_map(cfg, C.hotkey_names(cfg, state))) == [0x91]


def test_saved_panel_choice_survives_restart_and_bad_one_falls_back(env, caplog):
    env.state["hotkeys"] = {"key": "f13", "key_pl": "", "key_en": "menu"}
    C.save_state(env.state)
    assert C.load_state(env.cfg)["hotkeys"] == {"key": "f13", "key_pl": "", "key_en": "menu"}
    # swobodny wybór: litera i spacja z panelu też przetrwają ponowne uruchomienie
    env.state["hotkeys"] = {"key": "0x41", "key_pl": "0x20", "key_en": ""}
    C.save_state(env.state)
    assert C.load_state(env.cfg)["hotkeys"] == {"key": "0x41", "key_pl": "0x20", "key_en": ""}
    for bad in ({"key": "", "key_en": "menu"}, {"key": "f13", "key_en": "f13"}, {"key": "0x1B"}, "f13",
                {"key": "spacja"}):
        (env.dir / "state.json").write_text(json.dumps({"hotkeys": bad}), encoding="utf-8")
        with caplog.at_level("WARNING", logger="cts.config"):
            assert C.load_state(env.cfg)["hotkeys"] is None  # zepsuty wpis: klawisze z config.toml, bez błędu startu


# ----------------------------------------------------------------------------- model zakładki


def test_rows_show_readable_names_in_english_and_polish(env):
    expected = {
        "en": [("key", "Main key (language from the menu)", "Right Ctrl", False),
               ("key_pl", "Polish key", "(none)", True),
               ("key_en", "English key", "Menu key", True)],
        "pl": [("key", "Klawisz główny (język według menu)", "prawy Ctrl", False),
               ("key_pl", "Klawisz polski", "(brak)", True),
               ("key_en", "Klawisz angielski", "klawisz menu", True)],
    }
    for lang, rows in expected.items():
        I18N.set_language(lang)
        assert env.keys.rows() == rows


def test_key_names_en_pl_and_codes():
    I18N.set_language("en")
    assert [I18N.key_label(n, C.VK_CODES) for n in ("right_alt", "left_alt", "f13", "0x91", "0xE8", "pause")] == \
        ["Right Alt", "Left Alt", "F13", "Scroll Lock", "key 0xE8", "Pause"]
    I18N.set_language("pl")
    assert [I18N.key_label(n, C.VK_CODES) for n in ("right_alt", "0xA3", "0xe8", "")] == \
        ["prawy Alt", "prawy Ctrl", "klawisz 0xE8", "(brak)"]
    assert A.key_label("0x5d") == "klawisz menu"  # okno „Jak używać” i tray używają tej samej funkcji


# Zwykłe klawisze zapisywane w config.toml jako "0xNN": po jednym przykładzie z każdej grupy.
PLAIN_KEYS = ["0x20", "0x0D", "0x09", "0x08", "0x41", "0x5A", "0x30", "0x37", "0x60", "0x69", "0x70", "0x7B",
              "0x25", "0x26", "0x27", "0x28", "0x2D", "0x2E", "0x24", "0x23", "0x21", "0x22",
              "0xBB", "0xBC", "0xBD", "0xBE", "0xBA", "0xDE", "0xE8"]
PLAIN_LABELS = {
    "en": ["Space", "Enter", "Tab", "Backspace", "A", "Z", "0", "7", "Num 0", "Num 9", "F1", "F12",
           "Left arrow", "Up arrow", "Right arrow", "Down arrow", "Insert", "Delete", "Home", "End", "Page Up",
           "Page Down", "+ (plus)", ", (comma)", "- (minus)", ". (period)", "OEM key 0xBA", "OEM key 0xDE",
           "key 0xE8"],
    "pl": ["spacja", "Enter", "Tab", "Backspace", "A", "Z", "0", "7", "Num 0", "Num 9", "F1", "F12",
           "strzałka w lewo", "strzałka w górę", "strzałka w prawo", "strzałka w dół", "Insert", "Delete", "Home",
           "End", "Page Up", "Page Down", "+ (plus)", ", (przecinek)", "- (minus)", ". (kropka)",
           "klawisz OEM 0xBA", "klawisz OEM 0xDE", "klawisz 0xE8"],
}


@pytest.mark.parametrize("lang", ["en", "pl"])
def test_plain_key_names_en_pl(lang):
    I18N.set_language(lang)
    assert [I18N.key_label(n, C.VK_CODES) for n in PLAIN_KEYS] == PLAIN_LABELS[lang]
    assert [A.key_label(n.lower()) for n in PLAIN_KEYS] == PLAIN_LABELS[lang]  # tray, „Jak używać”, log
    assert I18N.key_label("0x20") == PLAIN_LABELS[lang][0]  # także bez słownika nazw z konfiguracji


def test_plain_key_keeps_its_config_name_and_shows_readable_label(env):
    # w config.toml / state.json zostaje "0x20"; czytelna nazwa tylko do wyświetlenia (panel, tray, okno pomocy)
    assert S.key_from_event("space", 0x20) == "0x20"
    res = env.keys.propose("key_pl", "0x20")
    assert res.ok and res.names["key_pl"] == "0x20"
    env.state["hotkeys"] = res.names
    I18N.set_language("en")
    assert env.keys.rows()[1][2] == "Space"
    I18N.set_language("pl")
    assert env.keys.rows()[1][2] == "spacja"


def test_assign_and_clear(env):
    res = env.keys.propose("key_pl", "f13")
    assert res.ok and res.warning is None
    assert res.names == {"key": "right_ctrl", "key_pl": "f13", "key_en": "menu"}
    cleared = env.keys.propose("key_en", "")
    assert cleared.ok and cleared.names == {"key": "right_ctrl", "key_pl": "", "key_en": ""}


def test_empty_main_key_is_rejected(env, ui_lang):
    res = env.keys.propose("key", "")
    assert not res.ok and res.names is None
    assert res.error == {"en": "the main key cannot be empty", "pl": "klawisz główny nie może być pusty"}[ui_lang]


def test_duplicate_is_rejected(env, ui_lang):
    res = env.keys.propose("key_pl", "menu")
    assert not res.ok
    assert res.error == {"en": "Menu key is already assigned to: English key",
                         "pl": "klawisz menu jest już przypisany: Klawisz angielski"}[ui_lang]
    assert not env.keys.propose("key_pl", "0x5D").ok  # ten sam kod zapisany inaczej to też duplikat


@pytest.mark.parametrize("name", ["0x41", "0x5A", "0x30", "0x39", "0x60", "0x20", "0x0D", "0x08", "0x09", "0x25",
                                  "0x26", "0x27", "0x28"])
def test_keys_needed_for_typing_are_allowed_with_a_warning(env, name, ui_lang):
    res = env.keys.propose("key_pl", name)
    assert res.ok and res.names["key_pl"] == name.lower()
    assert res.warning == {
        "en": "This key will stop working in other programs until you clear or change it here.",
        "pl": "Ten klawisz przestanie działać w innych programach, dopóki go tu nie wyczyścisz albo nie "
              "zmienisz."}[ui_lang]


def test_escape_stays_unavailable_with_a_reason(env, ui_lang):
    res = env.keys.propose("key", "0x1B")
    assert not res.ok and res.names is None
    assert res.error == I18N.t("settings.key_err_escape", name=I18N.key_label("0x1b", C.VK_CODES))
    assert {"en": "closes this window", "pl": "zamyka to okno"}[ui_lang] in res.error


def test_right_alt_is_allowed_with_an_altgr_warning(env, ui_lang):
    res = env.keys.propose("key_pl", "right_alt")
    assert res.ok and res.names["key_pl"] == "right_alt"
    assert res.warning == I18N.t("settings.key_warn_altgr", name=I18N.t("key.right_alt"))
    assert "AltGr" in res.warning
    assert env.keys.propose("key_pl", "left_alt").warning ==         I18N.t("settings.key_warn_modifier", name=I18N.t("key.left_alt"))


def test_modifier_is_allowed_with_a_warning(env, ui_lang):
    res = env.keys.propose("key_pl", "left_shift")
    assert res.ok and res.names["key_pl"] == "left_shift"
    assert res.warning == I18N.t("settings.key_warn_modifier", name=I18N.t("key.left_shift"))
    assert env.keys.propose("key_pl", "f14").warning is None


def test_unknown_key_and_language_outside_allowed(env):
    assert not env.keys.propose("key", "spacja").ok
    assert not env.keys.propose("key", "0x1FF").ok
    # osobna konfiguracja: _merge z pustym nadpisaniem dzieli zagnieżdżone słowniki z DEFAULTS
    cfg = C._merge(C.DEFAULTS, {"language": {"allowed": ["pl"]}, "hotkey": {"key_en": ""}})
    keys = S.KeysModel(cfg, {"hotkeys": None})
    assert not keys.propose("key_en", "f15").ok
    assert keys.propose("key_pl", "f15").ok


def test_change_is_refused_only_while_recording(ui_lang):
    assert S.KeysModel.can_change(False) == (True, "")
    ok, why = S.KeysModel.can_change(True)
    assert ok is False and why == I18N.t("settings.key_lock_recording")


# ----------------------------------------------------------------------------- przechwycenie naciśnięcia (Tk)


def test_key_from_tk_event_distinguishes_left_and_right():
    assert S.key_from_event("Control_R", 17) == "right_ctrl"
    assert S.key_from_event("Control_L", 17) == "left_ctrl"
    assert S.key_from_event("Shift_R", 16) == "right_shift"
    assert S.key_from_event("Alt_R", 18) == "right_alt"
    assert S.key_from_event("Alt_L", 18) == "left_alt"
    assert S.key_from_event("App", 93) == "menu"
    assert S.key_from_event("F13", 0x7C) == "f13"
    assert S.key_from_event("Scroll_Lock", 0x91) == "scroll_lock"
    assert S.key_from_event("??", 0xE8) == "0xE8"  # dowolny kod Virtual-Key
    assert S.key_from_event("a", 0x41) == "0x41"  # litera: dozwolona, walidacja doda ostrzeżenie
    assert S.key_from_event("Control", 17) is None  # ogólny Ctrl bez strony: czekamy na następne naciśnięcie
    assert S.key_from_event("", 0) is None


# ----------------------------------------------------------------------------- przepięcie w działającym programie


class FakeHook:
    def __init__(self, vks):
        self.vks = set(vks)
        self.calls = []

    def set_keys(self, vks):
        self.vks = set(vks)
        self.calls.append(sorted(self.vks))


class FakeHelp:
    def __init__(self):
        self.refreshed = 0

    def refresh(self):
        self.refreshed += 1


@pytest.fixture
def app(env):
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg, a.state, a.persist_state, a.icon = env.cfg, env.state, True, None
    a.recording = False
    a.hotkeys = C.hotkey_map(a.cfg, C.hotkey_names(a.cfg, a.state))
    a.hook = FakeHook(a.hotkeys)
    a._help_window = None
    a.env = env
    return a


def test_new_key_goes_to_listener_and_old_one_stops(app):
    assert app.hook.vks == {0xA3, 0x5D}
    names = app.env.keys.propose("key", "f13").names
    assert app.set_hotkeys(names) == (True, "")
    assert app.hook.vks == {0x7C, 0x5D}  # prawy Ctrl już nie jest połykany, F13 tak
    assert app.hotkeys[0x7C] == (None, "f13") and 0xA3 not in app.hotkeys
    saved = json.loads((app.env.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["hotkeys"] == {"key": "f13", "key_pl": "", "key_en": "menu"}
    # trwałość: po ponownym uruchomieniu ten sam wybór
    state = C.load_state(app.cfg)
    assert C.hotkey_map(app.cfg, C.hotkey_names(app.cfg, state)) == app.hotkeys


def test_tray_line_help_and_tip_follow_the_change(app, ui_lang):
    app._help_window = FakeHelp()
    app.set_hotkeys(app.env.keys.propose("key_en", "").names)
    app.set_hotkeys(app.env.keys.propose("key", "pause").names)
    assert app._help_window.refreshed == 2  # okno „Jak używać” buduje się od nowa
    assert app._keys_line() == I18N.t(
        "tray.keys", keys="Pause → " + I18N.t("tray.key_menu_language", lang=I18N.lang_name("auto")))
    assert "Pause" in app.help_info()["lines"][0]
    app.notified = []
    app._notify = app.notified.append
    app.state[A.cts_help.TIP_FLAG] = False
    app._first_run_tip()
    assert "Pause" in app.notified[0]  # podpowiedź powitalna z bieżącego klawisza


def test_change_refused_while_recording(app, ui_lang):
    app.recording = True
    ok, why = app.set_hotkeys({"key": "f13", "key_pl": "", "key_en": "menu"})
    assert ok is False and why == I18N.t("settings.key_lock_recording")
    assert app.hook.calls == [] and app.state["hotkeys"] is None and 0xA3 in app.hotkeys


def test_invalid_set_is_refused_without_touching_the_hook(app):
    ok, _ = app.set_hotkeys({"key": "f13", "key_pl": "f13"})
    assert ok is False and app.hook.calls == [] and app.state["hotkeys"] is None


def test_capture_suspends_the_hook_and_restores_current_keys(app):
    app.suspend_hotkeys(True)
    assert app.hook.vks == set()  # okno przechwycenia dostaje każdy klawisz, nic nie zaczyna nagrania
    app.suspend_hotkeys(False)
    assert app.hook.vks == {0xA3, 0x5D}


def test_tray_menu_signature_changes_with_keys(app):
    sigs = []

    class Icon:
        icon = title = None

        def update_menu(self):
            sigs.append(app._menu_sig)

    app.icon, app._last_icon_state, app._menu_sig, app._pulse_on = Icon(), "ready", None, False
    app.worker = SimpleNamespace(state="ready", info={"model": "large-v3", "device": "cuda"})
    app.mediapause = SimpleNamespace(available=lambda: False)
    app.inflight, app.pending, app._chunk_stop, app.history, app.locked = 0, [], None, [], False
    app._refresh_icon()
    app._refresh_icon()
    assert len(sigs) == 1
    app.set_hotkeys(app.env.keys.propose("key", "f20").names)  # set_hotkeys sam odświeża ikonę i menu
    assert len(sigs) == 2


# ----------------------------------------------------------------------------- prawdziwy hook (bez instalacji w systemie)


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes.WinDLL i hook klawiatury istnieją tylko na Windows")
def test_push_to_talk_hook_set_keys_rebinds_without_restart(monkeypatch):
    import cts_hotkey as H

    passed = []
    monkeypatch.setattr(H.user32, "CallNextHookEx", lambda *a: passed.append(a) or 0)
    pressed = []
    hook = H.PushToTalkHook([0xA3], pressed.append, lambda vk: None)

    def event(vk, msg=H.WM_KEYDOWN):
        kb = H.KBDLLHOOKSTRUCT(vkCode=vk, scanCode=0, flags=0, time=0, dwExtraInfo=None)
        return hook._callback(H.HC_ACTION, msg, ctypes.addressof(kb))

    assert event(0xA3) == 1 and pressed == [0xA3]  # połknięty
    hook.set_keys([0x7C])
    assert hook._down == set()  # wciśnięty stary klawisz zapomniany: jego puszczenie idzie już do systemu
    assert event(0xA3, H.WM_KEYUP) == 0 and len(passed) == 1  # stary klawisz przechodzi dalej
    assert event(0x7C) == 1 and pressed == [0xA3, 0x7C]  # nowy działa od razu
