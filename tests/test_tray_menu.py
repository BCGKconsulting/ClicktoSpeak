"""Menu ikony w trayu na atrapie pystray (bez prawdziwego traya): komplet pozycji, zasady nazw (przełącznik =
znacznik bez wielokropka, okno = wielokropek, wybór = podmenu), przełącznik pilnowania mikrofonu zgodny z panelem,
model faktycznie załadowany i dymek o pracy na CPU przy device = "auto". Pliki wyłącznie w tmp_path."""
from __future__ import annotations

import json
import sys
import types
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import FakeMediaPause

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_i18n as I18N  # noqa: E402
import cts_settings as S  # noqa: E402


class Item:
    def __init__(self, text, action=None, **kw):
        self.text, self.action, self.kw = text, action, kw

    def label(self) -> str:
        return self.text(self) if callable(self.text) else self.text

    def visible(self) -> bool:
        v = self.kw.get("visible", True)
        return v(self) if callable(v) else bool(v)

    def checked(self):
        c = self.kw.get("checked")
        return c(self) if callable(c) else c

    @property
    def submenu(self):
        return self.action if isinstance(self.action, Menu) else None


class Menu:
    SEPARATOR = object()

    def __init__(self, *items):
        self.items = items

    def entries(self) -> list:
        """Pozycje bez separatorów; podmenu budowane leniwie (historia) rozwijane jak w pystray."""
        out = []
        for i in self.items:
            if callable(i) and not isinstance(i, Item):
                out.extend(i())
            elif i is not Menu.SEPARATOR:
                out.append(i)
        return out


def walk(menu: Menu, depth: int = 0):
    for item in menu.entries():
        yield item, depth
        if item.submenu is not None:
            yield from walk(item.submenu, depth + 1)


def action_id(item: Item):
    """Atrapa `_ui` oddaje (funkcja, argumenty): pozycję rozpoznajemy po tym, co robi, nie po tekście."""
    if item.action is None or item.submenu is not None:
        return None
    fn, args = item.action
    return (getattr(fn, "__name__", repr(fn)), args)


# Wszystkie akcje menu sprzed porządków (nic nie może zniknąć): nazwa metody i argumenty.
WINDOW_ACTIONS = {"show_last", "show_settings", "show_about", "show_help", "startfile", "transcribe_file"}


def old_actions(app) -> set:
    out = {("show_last", ()), ("show_settings", ()), ("toggle_quick_add", ()), ("toggle_live", ()),
           ("toggle_media_pause_mic", ()), ("toggle_correction", ()), ("toggle_cloud", ()), ("toggle_gpu", ()),
           ("quit", ()), ("set_language", ("auto",)), ("recall", ("Zwykły tekst.",)),
           ("startfile", (str(C.APP_DIR),)), ("startfile", (str(C.LOG_DIR / "clicktospeak.log"),))}
    out |= {("set_language", (lang,)) for lang in app.cfg["language"]["allowed"]}
    out |= {("set_model", (k,)) for k in app.cfg["model"]["repos"]}
    out |= {("set_unload_minutes", (m,)) for m in A.cts_idle.menu_minutes(0)}
    return out


class FakeWorker:
    def __init__(self, state="ready", model="large-v3"):
        self.state, self.info, self.pid = state, {"device": "cuda", "model": model}, 1


class FakeGuardThread:
    def __init__(self):
        self.configs = []

    def configure(self, enabled=None, level=None):
        self.configs.append((enabled, level))


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "APP_DIR", tmp_path)
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(C, "LOG_DIR", tmp_path / "logs")
    fake = types.ModuleType("pystray")
    fake.Menu, fake.MenuItem = Menu, Item
    monkeypatch.setitem(sys.modules, "pystray", fake)
    def startfile(path):  # tylko Windows; nazwa jak oryginał, bo pozycje rozpoznajemy po nazwie funkcji
        return None

    monkeypatch.setattr(A.os, "startfile", startfile, raising=False)
    cfg = C._merge(C.DEFAULTS, {})
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg, a.state, a.persist_state, a.icon = cfg, C.load_state(cfg), True, None
    a.state.update(model="large-v3", language_mode="auto", unload_after_minutes=0)
    a.worker, a.micguard, a.hotkeys = FakeWorker(), FakeGuardThread(), {}
    a.mediapause = FakeMediaPause()
    a.recording, a.locked, a.inflight, a.pending, a._chunks, a._chunk_stop = False, False, 0, deque(), None, None
    a.history = deque(["Zwykły tekst."])
    a._ui = lambda fn, *args: (fn, args)
    a.notified = []
    a._notify = a.notified.append
    a.env = SimpleNamespace(dir=tmp_path)
    return a


def find(menu: Menu, name: str) -> Item:
    return next(item for item, _ in walk(menu) if (action_id(item) or ("",))[0] == name)


# ----------------------------------------------------------------------------- komplet i układ


def test_every_old_action_is_still_in_the_menu(app, ui_lang):
    new = {action_id(item) for item, _ in walk(app._build_menu())} - {None}
    assert old_actions(app) <= new
    assert ("toggle_mic_guard", ()) in new  # nowy przełącznik
    assert ("toggle_media_pause_dictation", ()) in new  # doprecyzowanie wbudowanej pauzy multimediów


def test_top_level_is_short_and_grouped(app, ui_lang):
    menu = app._build_menu()
    top = menu.entries()
    labels = [i.label() for i in top]
    # pozycje do kliknięcia; status i klawisze to opis. 9 od dodania „O programie…” (decyzja właściciela: About na
    # najwyższym poziomie, nie w podmenu „Narzędzia”); 10 od dodania „Transkrybuj plik” (osobna funkcja programu,
    # a nie narzędzie serwisowe, więc ma być widoczna od razu)
    assert len([i for i in top if i.action is not None]) <= 10
    assert labels[-1] == I18N.t("tray.quit") and menu.items[-2] is Menu.SEPARATOR
    features = next(i for i in top if i.label() == I18N.t("tray.features")).submenu
    tools = next(i for i in top if i.label() == I18N.t("tray.tools")).submenu
    assert {action_id(i)[0] for i in features.entries() if action_id(i)} == {
        "toggle_quick_add", "toggle_live", "toggle_correction", "toggle_cloud", "toggle_mic_guard", "toggle_media_pause_mic",
        "toggle_media_pause_dictation", "toggle_media_pause_other"}
    assert any(i.submenu is not None for i in features.entries())  # zwalnianie karty: wybór = podmenu
    assert {action_id(i)[0] for i in tools.entries() if action_id(i)} == {"toggle_gpu", "startfile", "show_help"}


def test_how_to_use_is_in_tools_not_top_level(app, ui_lang):
    menu = app._build_menu()
    tools = next(i for i in menu.entries() if i.label() == I18N.t("tray.tools")).submenu
    item = find(menu, "show_help")
    assert item in tools.entries() and item not in menu.entries()  # najwyższy poziom menu bez zmian
    assert item.label() == I18N.t("tray.how_to_use") and item.label().endswith("…")
    assert I18N.STRINGS["en"]["tray.how_to_use"] == "How to use…"
    assert I18N.STRINGS["pl"]["tray.how_to_use"] == "Jak używać…"


def test_about_is_right_above_quit_behind_separator(app, ui_lang):
    menu = app._build_menu()
    items = list(menu.items)
    about = items[-3]
    assert action_id(about) == ("show_about", ()) and about.label() == I18N.t("tray.about")
    assert about.label().endswith("…")  # otwiera okno
    assert items[-2] is Menu.SEPARATOR and items[-1].label() == I18N.t("tray.quit")
    assert action_id(items[-4]) == ("show_settings", ())  # tuż pod „Ustawienia…”, jak w makiecie
    assert about in menu.entries()  # najwyższy poziom, nie podmenu


def test_about_label_in_both_languages():
    assert I18N.STRINGS["en"]["tray.about"] == "About…"
    assert I18N.STRINGS["pl"]["tray.about"] == "O programie…"


# ----------------------------------------------------------------------------- zasady nazw


def test_naming_rules_switch_window_choice(app, ui_lang):
    for item, _ in walk(app._build_menu()):
        label = item.label()
        assert not label.startswith(("tray.", "idle.", "notify.")), label  # brak tekstu = sam klucz
        aid = action_id(item)
        if aid and aid[0] in WINDOW_ACTIONS:
            assert label.endswith("…"), f"okno bez wielokropka: {label}"
        elif item.kw.get("checked") is not None and not item.kw.get("radio"):
            assert not label.endswith("…"), f"przełącznik z wielokropkiem: {label}"
        if item.submenu is not None:
            assert not label.endswith("…"), f"podmenu z wielokropkiem: {label}"
        if item.kw.get("radio"):  # wybór jednej wartości: tylko wewnątrz podmenu
            assert item not in app._build_menu().entries()


def test_both_languages_have_all_texts():
    assert set(I18N.STRINGS["en"]) == set(I18N.STRINGS["pl"])
    for key in ("tray.features", "tray.tools", "tray.mic_guard", "tray.model_menu", "tray.model_loaded",
                "notify.cpu_auto"):
        assert I18N.STRINGS["en"][key] != I18N.STRINGS["pl"][key] or key == "tray.model_menu"


def test_same_feature_same_name_in_menu_and_panel(ui_lang):
    t = I18N.t
    assert t("settings.correction") == t("tray.correction")
    assert t("settings.mic_guard").startswith(t("tray.mic_guard", level=0).split(" (")[0])
    assert t("settings.language") == t("tray.language")


# ----------------------------------------------------------------------------- przełącznik mikrofonu


def test_mic_guard_switch_shows_level_and_toggles_like_panel(app, ui_lang):
    item = find(app._build_menu(), "toggle_mic_guard")
    assert item.checked() is False and "95%" in item.label() and not item.kw.get("radio")
    fn, args = item.action
    fn(*args)  # klik w menu (po przerzuceniu do wątku Tk)
    assert item.checked() is True and app.micguard.configs[-1] == (True, None)  # działa bez restartu
    assert json.loads((app.env.dir / "state.json").read_text(encoding="utf-8"))["mic_guard"] is True
    model = S.SettingsModel(app.cfg, app.state)
    assert model.general()["mic_guard"] is True  # panel otwarty po kliku pokazuje to samo
    assert app.apply_settings(model.diff({**model.general(), "mic_guard": False, "mic_guard_level": "80"}))
    item = find(app._build_menu(), "toggle_mic_guard")
    assert item.checked() is False and "80%" in item.label()  # zmiana z panelu widoczna w menu


def test_mic_guard_change_rebuilds_tray_menu(app):
    class Icon:
        updates = 0
        icon = title = None

        def update_menu(self):
            Icon.updates += 1

    app.icon, app._menu_sig, app._last_icon_state, app._pulse_on = Icon(), None, "ready", False
    app._icons = {"ready": None}
    app._refresh_icon()
    before = Icon.updates
    app.toggle_mic_guard()
    app.set_mic_guard_level(70)
    assert Icon.updates == before + 2  # znacznik i wartość w podpisie odświeżone od razu


# ----------------------------------------------------------------------------- model faktycznie załadowany


def test_recording_waiting_for_model_shows_loading_not_processing(app, ui_lang):
    app.worker.state = "loading"  # model wyładowany, nagranie uruchomiło wczytywanie
    app.pending.append(object())
    assert app._icon_state() == "loading" and app._status() == I18N.t("status.loading_pending")
    app.pending.clear()
    app.inflight = 1
    assert app._icon_state() == "loading" and app._status() == I18N.t("status.loading_pending")
    app.worker.state = "ready"  # model wczytany: teraz to naprawdę przetwarzanie
    assert app._icon_state() == "processing" and app._status() == I18N.t("status.processing")
    app.inflight = 0
    app.worker.state = "loading"  # samo wczytywanie bez nagrania: jak dotąd
    assert app._icon_state() == "loading" and app._status() == I18N.t("status.loading")


def test_menu_shows_model_actually_loaded(app, ui_lang):
    app.worker.info["model"] = "large-v3-turbo"  # proces modelu podmienił model na lżejszy (CPU)
    menu = app._build_menu()
    parent = next(i for i in menu.entries() if i.submenu is not None and "large-v3-turbo" in i.label())
    note = parent.submenu.entries()[0]
    assert note.visible() and "large-v3-turbo" in note.label() and note.kw.get("enabled") is False
    chosen = [i for i in parent.submenu.entries() if i.kw.get("radio") and i.checked()]
    assert [action_id(i) for i in chosen] == [("set_model", ("large-v3",))]  # wybór użytkownika bez zmian
    app.worker.info["model"] = "large-v3"
    assert not note.visible() and "large-v3" in parent.label()


# ----------------------------------------------------------------------------- dymek o pracy na CPU


def test_cpu_notice_once_for_auto(app, ui_lang):
    app.cfg["model"]["device"] = "auto"
    app._notify_cpu({"device": "cuda", "model": "large-v3"})
    assert app.notified == []
    app._notify_cpu({"device": "cpu", "model": "large-v3-turbo"})
    app._notify_cpu({"device": "cpu", "model": "large-v3-turbo"})  # ponowne załadowanie: bez drugiego dymka
    assert app.notified == [I18N.t("notify.cpu_auto", model="large-v3-turbo")]


def test_cpu_notice_explicit_cuda_and_cpu(app):
    app.cfg["model"]["device"] = "cuda"
    app._notify_cpu({"device": "cpu"})
    app._notify_cpu({"device": "cpu"})
    assert app.notified == [I18N.t("notify.cpu")] * 2  # jawne cuda: jak dotąd, przy każdym starcie na CPU
    app.notified.clear()
    app.cfg["model"]["device"] = "cpu"
    app._notify_cpu({"device": "cpu"})
    assert app.notified == []  # świadomy wybór CPU: bez dymka


def test_no_double_cpu_notice_after_fallback(app):
    app.cfg["model"]["device"] = "auto"
    app._cpu_notice_shown = False
    app.watch = A.cts_watchdog.Watchdog(45, 16000)
    app._on_worker({"_pid": app.worker.pid, "event": "fallback", "message": "brak CUDA"})
    app._notify_cpu({"device": "cpu", "model": "large-v3"})
    assert app.notified == [I18N.t("notify.fallback")]


# ----------------------------------------------------------------------------- plik audio


def test_file_menu_offers_auto_and_allowed_languages_then_only_cancel(app, ui_lang):
    menu = app._build_menu()
    sub = next(i for i in menu.entries() if i.label() == I18N.t("tray.file")).submenu
    starts = [i for i in sub.entries() if (action_id(i) or ("",))[0] == "transcribe_file"]
    assert [action_id(i)[1] for i in starts] == [("auto",)] + [(l,) for l in app.cfg["language"]["allowed"]]
    cancel = next(i for i in sub.entries() if (action_id(i) or ("",))[0] == "cancel_file")
    assert all(i.kw["enabled"](i) for i in starts) and not cancel.kw["enabled"](cancel)
    app._file_job = {"path": "a.wav", "language": "auto", "sent": True, "seconds": 0.0}
    assert not any(i.kw["enabled"](i) for i in starts) and cancel.kw["enabled"](cancel)
    assert app._status() == I18N.t("status.file") and app._icon_state() == "processing"
