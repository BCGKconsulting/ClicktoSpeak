"""Podpięcie wbudowanej pauzy multimediów (cts_mediapause) w App na atrapie modułu: przełączniki w trayu i w panelu
wołają configure bez restartu, nagranie woła dictation_started/stopped, restart procesu modelu aktualizuje własne PID,
brak pakietów wyłącza pozycje menu, zamknięcie woła stop(). Bez Tk, traya, wątku, COM i WinRT; pliki w tmp_path."""
from __future__ import annotations

import json
import os
import sys
import types
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fakes import FakeMediaPause

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_i18n as I18N  # noqa: E402
import cts_mediapause as MP  # noqa: E402
import cts_settings as S  # noqa: E402


class Item:
    def __init__(self, text, action=None, **kw):
        self.text, self.action, self.kw = text, action, kw

    def label(self) -> str:
        return self.text(self) if callable(self.text) else self.text

    def flag(self, name: str, default=True):
        v = self.kw.get(name, default)
        return v(self) if callable(v) else v


class Menu:
    SEPARATOR = object()

    def __init__(self, *items):
        self.items = items


def walk(menu):
    for item in menu.items:
        if isinstance(item, Item):
            yield item
            if isinstance(item.action, Menu):
                yield from walk(item.action)


def find(menu, name: str) -> Item:
    return next(i for i in walk(menu) if isinstance(i.action, tuple) and i.action[0].__name__ == name)


class FakeWorker:
    """start() = nowy proces modelu z nowym PID (jak restart po zawieszeniu albo „Załaduj model”)."""

    def __init__(self):
        self.state, self.info, self.pid, self.next_pid = "off", {"device": "cuda"}, None, 4100

    def start(self, key, correction_on_start=False):
        self.next_pid += 1
        self.pid, self.state = self.next_pid, "loading"

    def stop(self, graceful=True):
        self.state = "off"


class Recorder:
    def __init__(self):
        self.started = 0

    def start(self):
        self.started += 1

    def stop(self):
        return np.zeros(int(0.1 * 16000), dtype=np.float32)  # za krótkie: bez wysyłki do procesu modelu


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "APP_DIR", tmp_path)
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    fake = types.ModuleType("pystray")
    fake.Menu, fake.MenuItem = Menu, Item
    monkeypatch.setitem(sys.modules, "pystray", fake)
    monkeypatch.setattr(A.os, "startfile", lambda path: None, raising=False)  # tylko Windows
    cfg = C._merge(C.DEFAULTS, {})
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg, a.state, a.persist_state, a.icon = cfg, C.load_state(cfg), True, None
    a.state.update(model="large-v3", language_mode="auto")
    a.worker, a.mediapause, a.hotkeys, a.history = FakeWorker(), FakeMediaPause(), {}, deque()
    a.micguard = SimpleNamespace(configure=lambda **kw: None, stop=lambda: None)
    a.recording, a.locked, a.inflight, a.pending, a._chunks, a._chunk_stop = False, False, 0, deque(), None, None
    a._ui = lambda fn, *args: (fn, args)
    a._start_failures, a._ready_pids, a._fatal_pids = 0, set(), set()
    a.window = SimpleNamespace(show=lambda *x, **k: None)
    a.dir = tmp_path
    return a


def click(item: Item) -> None:
    fn, args = item.action
    fn(*args)  # akcja menu po przerzuceniu do wątku Tk


# ----------------------------------------------------------------------------- ustawienia: tray i panel


def test_tray_switches_call_configure_without_restart(app, ui_lang):
    main = find(app._build_menu(), "toggle_media_pause_mic")
    dictation = find(app._build_menu(), "toggle_media_pause_dictation")
    assert main.label() == I18N.t("tray.media_pause_mic") and main.flag("checked") is False
    assert dictation.flag("checked") is True and dictation.flag("enabled") is False  # główny wyłączony
    click(main)
    assert app.mediapause.calls[-1] == ("configure", True, True)
    assert main.flag("checked") is True and dictation.flag("enabled") is True
    click(dictation)
    assert app.mediapause.calls[-1] == ("configure", True, False)
    click(main)
    assert app.mediapause.calls[-1] == ("configure", False, False)  # wyłączenie w locie
    saved = json.loads((app.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["media_pause_mic"] is False and saved["media_pause_dictation"] is False


def test_panel_switches_call_configure_and_match_tray(app):
    model = S.SettingsModel(app.cfg, app.state)
    assert model.general()["media_pause_mic"] is False and model.general()["media_pause_dictation"] is True
    assert app.apply_settings(model.diff({**model.general(), "media_pause_mic": True}))
    assert app.mediapause.calls == [("configure", True, True)]
    assert app.apply_settings(model.diff({**model.general(), "media_pause_dictation": False}))
    assert app.mediapause.calls[-1] == ("configure", True, False)
    assert find(app._build_menu(), "toggle_media_pause_mic").flag("checked") is True  # panel -> tray


def test_same_names_in_tray_and_panel():
    import cts_settings_window as SW

    assert SW.TOGGLE_LABELS["media_pause_mic"] == "tray.media_pause_mic"
    assert SW.TOGGLE_LABELS["media_pause_dictation"] == "tray.media_pause_dictation"
    assert set(SW.TOGGLE_LABELS) == set(S.TOGGLES)
    assert SW.TOGGLE_REQUIRES == {"media_pause_dictation": "media_pause_mic"}


# ----------------------------------------------------------------------------- niedostępna (brak pakietów, system)


@pytest.mark.parametrize("reason,key", [("brak pakietu winrt-runtime", "tray.media_pause_no_packages"),
                                        ("tylko Windows", "tray.media_pause_no_system")])
def test_unavailable_disables_items_with_short_reason(app, ui_lang, reason, key):
    app.mediapause = FakeMediaPause(reason=reason)
    app.state["media_pause_mic"] = True  # nawet włączona w state: bez pakietów nie da się klikać
    main = find(app._build_menu(), "toggle_media_pause_mic")
    dictation = find(app._build_menu(), "toggle_media_pause_dictation")
    assert main.flag("enabled") is False and dictation.flag("enabled") is False
    assert main.label() == I18N.t("tray.media_pause_mic") + I18N.t(key)
    assert reason not in main.label()  # powód z modułu (po polsku) tylko w logu


# ----------------------------------------------------------------------------- nagranie, PID, zamknięcie


def test_recording_start_and_stop_call_dictation_events(app):
    app.recorder, app.idle = Recorder(), A.cts_idle.IdleUnloader(0, 0.0)
    app._live_start = app._refresh_icon = lambda: None
    app._live_end = lambda processing: None
    app._start_recording(1.0, 0xA3)
    assert app.recording and app.mediapause.names() == ["dictation_started"]
    app._stop_and_transcribe()
    assert not app.recording and app.mediapause.names() == ["dictation_started", "dictation_stopped"]


def test_failed_recording_start_does_not_start_dictation(app):
    def broken():
        raise OSError("brak mikrofonu")

    app.recorder = SimpleNamespace(start=broken)
    app._start_recording(1.0, 0xA3)
    assert not app.recording and app.mediapause.calls == []  # bez dictation_stopped nie ma czego zdejmować


def test_worker_restart_updates_own_pids(app):
    app._refresh_icon = lambda: None
    app._start_worker(manual=True)
    first = app.worker.pid
    app._start_worker()  # restart (np. po zawieszeniu): nowy PID
    assert app.worker.pid != first
    assert app.mediapause.pids == [{os.getpid(), first}, {os.getpid(), app.worker.pid}]


def test_shutdown_stops_media_pause(app):
    app._shut, app._live = False, None
    app.live = SimpleNamespace(hide=lambda: None)
    app.hook = SimpleNamespace(stop=lambda: None)
    app.shutdown()
    app.shutdown()  # drugie wywołanie (finally w main) nic nie robi
    assert app.mediapause.names() == ["stop"]


# ----------------------------------------------------------------------------- konfiguracja i API modułu


def test_legacy_media_pause_key_does_not_break_app(app):
    (app.dir / "state.json").write_text(json.dumps({"media_pause": True}), encoding="utf-8")
    state = C.load_state(C._merge(C.DEFAULTS, {"ui": {"media_pause": True}}))
    assert state["media_pause_mic"] is False
    app.state = state
    assert find(app._build_menu(), "toggle_media_pause_mic").flag("checked") is False


def test_media_pause_passes_source_list_from_config_to_core():
    mp = MP.MediaPause(mic_source=lambda: [], controller=SimpleNamespace(probe=lambda: None),
                       ignored_apps=["Fikcyjny Mikser"], allowlist=["Odtwarzacz"])
    assert mp.core.allowlist == ("Odtwarzacz",) and mp.core.ignored_apps == ("Fikcyjny Mikser",)
    assert MP.MediaPause(mic_source=lambda: [], controller=SimpleNamespace()).core.allowlist == MP.SOURCE_ALLOWLIST


def test_old_signal_module_is_gone():
    root = Path(A.__file__).resolve().parent
    # nazwy dawnego zewnętrznego narzędzia pilnuje skan kopii publicznej (lokalne wzorce właściciela), nie ten test
    assert not (root / "cts_media.py").exists()


# ----------------------------------------------------------------------------- drugi wyzwalacz: inna aplikacja gra


def test_other_trigger_switch_sits_under_mic_items_and_saves_state(app, ui_lang):
    menu = app._build_menu()
    names = [i.action[0].__name__ for i in walk(menu) if isinstance(i.action, tuple)]
    pos = names.index("toggle_media_pause_dictation")
    assert names[pos + 1] == "toggle_media_pause_other"  # pod dwiema pozycjami pauzy przy mikrofonie
    other = find(menu, "toggle_media_pause_other")
    assert other.label() == I18N.t("tray.media_pause_other")
    assert other.flag("checked") is False and other.flag("enabled") is True  # niezależny od głównego przełącznika
    click(other)
    assert app.mediapause.calls == [("configure_other", True)]
    assert other.flag("checked") is True
    saved = json.loads((app.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["media_pause_other"] is True and saved["media_pause_mic"] is False
    click(other)
    assert app.mediapause.calls[-1] == ("configure_other", False)


def test_other_trigger_switch_disabled_without_packages(app, ui_lang):
    app.mediapause = FakeMediaPause(reason="brak pakietu winrt-runtime")
    assert find(app._build_menu(), "toggle_media_pause_other").flag("enabled") is False


def test_other_trigger_in_panel_matches_tray(app):
    import cts_settings_window as SW

    assert SW.TOGGLE_LABELS["media_pause_other"] == "tray.media_pause_other"
    assert "media_pause_other" not in SW.TOGGLE_REQUIRES  # niezależny od pauzy przy mikrofonie
    model = S.SettingsModel(app.cfg, app.state)
    assert model.general()["media_pause_other"] is False
    assert app.apply_settings(model.diff({**model.general(), "media_pause_other": True}))
    assert app.mediapause.calls == [("configure_other", True)]
    assert find(app._build_menu(), "toggle_media_pause_other").flag("checked") is True


def test_other_trigger_config_default_off_and_state_round_trip(app):
    assert C.DEFAULTS["audio"]["media_pause_other"] is False
    assert C.load_state(C._merge(C.DEFAULTS, {}))["media_pause_other"] is False
    assert C.load_state(C._merge(C.DEFAULTS, {"audio": {"media_pause_other": True}}))["media_pause_other"] is True
    (app.dir / "state.json").write_text(json.dumps({"media_pause_other": False}), encoding="utf-8")
    assert C.load_state(C._merge(C.DEFAULTS, {"audio": {"media_pause_other": True}}))["media_pause_other"] is False
    example = (Path(A.__file__).resolve().parent / "config.example.toml").read_text(encoding="utf-8")
    assert "media_pause_other = false" in example


def test_other_trigger_labels():
    expected = {"en": "Pause media when another app starts playing",
                "pl": "Pauza multimediów, gdy inna aplikacja zaczyna grać"}
    old = I18N.get_language()
    try:
        for lang, text in expected.items():
            I18N.set_language(lang)
            assert I18N.t("tray.media_pause_other") == text
    finally:
        I18N.set_language(old)
