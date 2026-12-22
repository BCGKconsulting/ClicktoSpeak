"""Panel „Ustawienia…” bez Tk: SettingsModel (stan, walidacja, zmiany, słownik) i spięcie z App (te same metody co tray).
Pliki (state.json, vocabulary.txt, config.toml) wyłącznie w tmp_path; nazwy w słowniku fikcyjne."""
from __future__ import annotations

import json
import sys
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


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "APP_DIR", tmp_path)
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(C, "EXAMPLE_PATH", tmp_path / "config.example.toml")
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(C, "LOG_DIR", tmp_path / "logs")
    cfg = C._merge(C.DEFAULTS, {})
    state = C.load_state(cfg)
    return SimpleNamespace(cfg=cfg, state=state, dir=tmp_path, model=S.SettingsModel(cfg, state))


# ----------------------------------------------------------------------------- zakładka „Ogólne”


def test_general_reads_the_same_state_as_tray(env):
    env.state["quick_add"] = True
    assert env.model.general()["quick_add"] is True  # bez kopii: zmiana z traya widoczna w panelu
    assert env.model.options() == {"language_mode": ["auto", *env.cfg["language"]["allowed"]],
                                   "model": list(env.cfg["model"]["repos"]), "ui_language": ["en", "pl"]}


def test_validation_rejects_unknown_language_model_and_keys(env, ui_lang):
    ok = env.model.general()
    assert env.model.validate(ok) == []
    allowed = ", ".join(["auto", *env.cfg["language"]["allowed"]])
    assert I18N.t("settings.err_language", value="'de'", allowed=allowed) in env.model.validate({**ok, "language_mode": "de"})
    available = ", ".join(env.cfg["model"]["repos"])
    assert I18N.t("settings.err_model", value="'tiny'", available=available) in env.model.validate({**ok, "model": "tiny"})
    assert I18N.t("settings.err_unknown", keys="hotkey") in env.model.validate({**ok, "hotkey": "f13"})
    assert I18N.t("settings.err_ui_language", value="'de'", allowed="en, pl") in env.model.validate(
        {**ok, "ui_language": "de"})
    expected = {"en": "unknown language: 'de'", "pl": "nieznany język: 'de'"}[ui_lang]
    assert any(e.startswith(expected) for e in env.model.validate({**ok, "language_mode": "de"}))


def test_ui_language_choice_is_saved_like_other_panel_settings(env):
    assert env.model.general()["ui_language"] == "en"  # brak w state = język bieżącego uruchomienia
    changes = env.model.diff({**env.model.general(), "ui_language": "pl"})
    assert [(c.key, c.new) for c in changes] == [("ui_language", "pl")] and not changes[0].reload
    assert env.model.actions(changes) == [("set_ui_language", ("pl",))]


def test_diff_split_and_actions(env):
    values = {**env.model.general(), "language_mode": "pl", "model": "large-v3-turbo", "quick_add": True}
    changes = env.model.diff(values)
    assert {c.key for c in changes} == {"language_mode", "model", "quick_add"}
    now, reload = env.model.split(changes)
    assert {c.key for c in now} == {"language_mode", "quick_add"} and [c.key for c in reload] == ["model"]
    actions = env.model.actions(changes)
    assert actions[-1] == ("set_model", ("large-v3-turbo",))  # przeładowanie na końcu
    assert ("set_language", ("pl",)) in actions and ("toggle_quick_add", ()) in actions
    assert env.model.diff(env.model.general()) == []


def test_every_action_exists_on_app():
    for name in [*S.TOGGLES.values(), *S.CHOICES.values(), "reload_model"]:
        assert callable(getattr(A.App, name)), name


def test_cannot_save_while_recording(env, ui_lang):
    assert env.model.can_save(True)[0] is False and env.model.can_save(False) == (True, "")
    ok, why = env.model.can_save(False, busy=True)
    assert ok is False and why == {"en": "transcription in progress: save after the result",
                                   "pl": "trwa przepisywanie — zapis po wyniku"}[ui_lang]


def test_diff_counts_only_panel_changes_against_snapshot(env):
    # okno otwarte, w trayu zmiana modelu, w panelu zapis samego języka: model nie może się cofnąć
    snapshot = env.model.general()
    env.state["model"] = "large-v3-turbo"  # tray
    values = {**snapshot, "language_mode": "pl"}  # kontrolki okna nadal pokazują stary model
    assert [c.key for c in env.model.diff(values, snapshot)] == ["language_mode"]


def test_second_save_after_tray_model_change_does_not_revert_model(env):
    # N1: okno otwarte ze starym modelem, tray przełącza model, zapis języka, potem drugi zapis (np. quick add)
    snapshot = env.model.general()
    shown = dict(snapshot)  # kontrolki okna — nie odświeżane po zmianie w trayu
    env.state["model"] = "large-v3-turbo"  # tray
    first = env.model.diff({**shown, "language_mode": "pl"}, snapshot)
    env.state["language_mode"] = "pl"  # apply_settings
    snapshot = env.model.next_baseline(snapshot, first)
    second = env.model.diff({**shown, "language_mode": "pl", "quick_add": True}, snapshot)
    assert [c.key for c in first] == ["language_mode"] and [c.key for c in second] == ["quick_add"]


def test_failed_vocabulary_write_leaves_no_tmp(env, monkeypatch):
    def boom(a, b):
        raise OSError("dysk pełny")

    monkeypatch.setattr(S.os, "replace", boom)
    with pytest.raises(OSError):
        env.model.save_vocabulary("Nazwa Testowa\n")
    assert not (env.dir / "vocabulary.txt.tmp").exists()


def test_toggle_actions_are_idempotent(env):
    changes = env.model.diff({**env.model.general(), "quick_add": True})
    env.state["quick_add"] = True  # tray przełączył to samo po policzeniu zmian
    assert env.model.actions(changes) == []


# ----------------------------------------------------------------------------- zakładka „Słownik nazw”


def test_vocabulary_keeps_comments_and_polish_letters(env):
    text = "# osoby (fikcyjne)\nŁucja Żółtowska\nJira  # narzędzie\n\nŁucja Żółtowska\n"
    change = env.model.save_vocabulary(text)
    raw = (env.dir / "vocabulary.txt").read_bytes()
    assert raw.startswith(b"# osoby") and b"\r\n" in raw and "Żółtowska".encode() in raw  # UTF-8 bez BOM, CRLF
    assert env.model.read_vocabulary().replace("\r\n", "\n") == text
    assert C.load_vocabulary(env.cfg) == ["Łucja Żółtowska", "Jira"]  # proces modelu widzi to samo
    assert change.key == "vocabulary" and change.new == 2 and change.reload
    assert env.model.actions([change]) == [("reload_model", ())]


def test_comment_only_change_saves_without_reload(env):
    env.model.save_vocabulary("Jira\n")
    change = env.model.save_vocabulary("# narzędzia\nJira\n")
    assert change is not None and change.reload is False and env.model.actions([change]) == []
    assert "# narzędzia" in env.model.read_vocabulary()


def test_vocabulary_write_is_atomic(env, monkeypatch):
    env.model.save_vocabulary("Jira\n")
    replaced = []
    real = S.os.replace
    monkeypatch.setattr(S.os, "replace", lambda a, b: (replaced.append((Path(a).name, Path(b).name)), real(a, b)))
    env.model.save_vocabulary("Jira\nConfluence\n")
    assert replaced == [("vocabulary.txt.tmp", "vocabulary.txt")] and not (env.dir / "vocabulary.txt.tmp").exists()


def test_unchanged_vocabulary_is_not_saved_and_needs_no_reload(env):
    env.model.save_vocabulary("Jira\n")
    assert env.model.save_vocabulary("Jira") is None  # brakujący koniec linii to nie zmiana


def test_vocabulary_summary_warns_above_limit(env, ui_lang):
    assert env.model.vocabulary_summary("Jira\nConfluence\n# komentarz\n") == (2, None)
    many = "\n".join(f"Nazwa{i}" for i in range(S.VOCAB_WARN_NAMES + 1))
    n, warn = env.model.vocabulary_summary(many)
    assert n == S.VOCAB_WARN_NAMES + 1 and {"en": "punctuation", "pl": "interpunkcj"}[ui_lang] in warn
    assert env.model.vocabulary_summary("\n".join(f"Nazwa{i}" for i in range(S.VOCAB_WARN_NAMES)))[1] is None


def test_vocabulary_disabled_or_missing(env):
    assert env.model.read_vocabulary() == ""  # brak pliku
    off = S.SettingsModel(C._merge(env.cfg, {"language": {"vocabulary_file": ""}}), env.state)
    assert off.vocabulary_path() is None and off.read_vocabulary() == ""
    with pytest.raises(ValueError):
        off.save_vocabulary("Jira")


def test_vocabulary_save_does_not_log_names(env, caplog):
    with caplog.at_level("INFO", logger="cts.settings"):
        env.model.save_vocabulary("Łucja Żółtowska\n")
    assert caplog.records and all("Łucja" not in r.getMessage() for r in caplog.records)


# ----------------------------------------------------------------------------- zakładka „Zaawansowane”


def test_paths_and_config_to_open(env):
    paths = env.model.paths()
    assert paths["app_dir"] == env.dir and paths["vocabulary"] == env.dir / "vocabulary.txt"
    assert all(I18N.has(f"settings.path_{key}") for key in paths)  # okno pokazuje podpis z cts_i18n
    assert env.model.config_to_open() is None  # bez config.toml nie otwieramy wzorca do edycji
    (env.dir / "config.toml").write_text("", encoding="utf-8")
    assert env.model.config_to_open() == env.dir / "config.toml"


# ----------------------------------------------------------------------------- spięcie z App (bez Tk)


class FakeWorker:
    def __init__(self, state="ready"):
        self.state, self.info, self.pid, self.stops, self.starts = state, {"device": "cuda"}, 1, 0, 0
        self.correction_loaded = False  # przełącznik korekty: App porównuje go ze stanem po „ready”

    def stop(self):
        self.stops += 1
        self.state = "off"

    def start(self, key, correction_on_start=False):
        self.starts += 1
        self.state = "loading"
        self.correction_loaded = correction_on_start


@pytest.fixture
def app(env):
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg, a.state, a.persist_state, a.icon = env.cfg, env.state, True, None
    a.worker, a.recording, a.inflight, a.pending = FakeWorker(), False, 0, deque()
    a.mediapause = FakeMediaPause()
    a._start_failures, a._ready_pids, a._fatal_pids = 0, set(), set()
    a.window = SimpleNamespace(show=lambda *a, **k: None)
    a._chunks = a._chunk_stop = None  # tryb kawałków: bez sesji, chyba że test ją ustawi
    a.watch = A.cts_watchdog.Watchdog(45, 16000)  # strażnik: zmiana modelu go czyści
    a.env = env
    return a


def test_apply_changes_state_and_state_json_like_tray(app):
    model = S.SettingsModel(app.cfg, app.state)
    values = {**model.general(), "language_mode": "en", "quick_add": True, "media_pause_mic": True, "model": "large-v3-turbo"}
    app.apply_settings(model.diff(values))
    saved = json.loads((app.env.dir / "state.json").read_text(encoding="utf-8"))
    assert (app.state["language_mode"], app.state["quick_add"], app.state["media_pause_mic"]) == ("en", True, True)
    assert app.mediapause.calls[-1] == ("configure", True, True)  # panel woła configure: działa bez restartu
    assert saved["language_mode"] == "en" and saved["model"] == "large-v3-turbo"
    assert app.worker.stops == 1 and app.worker.starts == 1  # zmiana modelu = przeładowanie


def test_apply_ignored_while_recording(app):
    model = S.SettingsModel(app.cfg, app.state)
    app.recording = True
    assert app.apply_settings(model.diff({**model.general(), "language_mode": "pl"})) is False
    assert app.state["language_mode"] == "auto"


def test_model_change_waits_for_result_in_flight(app):
    # B2: przeładowanie w trakcie przepisywania zatrzymałoby proces z nagraniem bez wyniku
    model = S.SettingsModel(app.cfg, app.state)
    app.inflight = 1
    assert app.apply_settings(model.diff({**model.general(), "model": "large-v3-turbo"})) is False
    assert app.worker.stops == 0 and app.inflight == 1 and app.state["model"] == "large-v3"
    app.inflight, app.pending = 0, deque([([0.1], "pl", None)])
    assert app.settings_lock()[0] is False  # nagranie czekające w kolejce też blokuje
    app.pending = deque()
    app._chunk_stop = {"session": object()}
    assert app.settings_lock()[0] is False  # i nagranie czekające na ostatni skan kawałka


@pytest.mark.parametrize("busy", ["recording", "inflight"])
def test_vocabulary_not_written_while_busy(app, busy, ui_lang):
    # B1: plik zapisany w trakcie nagrania bez przeładowania modelu rozjechałby się z tym, co model zna
    setattr(app, busy, True if busy == "recording" else 1)
    ok, message = app.save_vocabulary_text("Jira\n")
    assert ok is False and message.startswith({"en": "not saved:", "pl": "nie zapisano:"}[ui_lang])
    assert not (app.env.dir / "vocabulary.txt").exists()
    assert app.worker.stops == 0


VOCAB_MESSAGES = {
    "en": ("saved 2 names · reloading the model", "no changes: the model is not reloaded",
           "saved 1 names · the model will load them on next start"),
    "pl": ("zapisano 2 nazw · przeładowanie modelu", "bez zmian — model nie jest przeładowywany",
           "zapisano 1 nazw · model wczyta je przy następnym starcie"),
}


def test_vocabulary_save_reloads_and_reports(app, ui_lang):
    reloaded, unchanged, next_start = VOCAB_MESSAGES[ui_lang]
    ok, message = app.save_vocabulary_text("Jira\nConfluence\n")
    assert ok and message == reloaded and app.worker.stops == 1
    assert app.save_vocabulary_text("Jira\nConfluence") == (True, unchanged)
    app.worker = FakeWorker(state="off")
    ok, message = app.save_vocabulary_text("Jira\n")
    assert message == next_start and app.worker.starts == 0


def test_ui_language_from_panel_lands_in_state_json(app):
    model = S.SettingsModel(app.cfg, app.state)
    assert app.apply_settings(model.diff({**model.general(), "ui_language": "pl"}))
    saved = json.loads((app.env.dir / "state.json").read_text(encoding="utf-8"))
    assert app.state["ui_language"] == saved["ui_language"] == "pl"
    assert I18N.get_language() == "en"  # bez zmiany w locie: nowy język po ponownym uruchomieniu
    assert I18N.saved_language(app.env.dir / "state.json") == "pl"


def test_media_pause_change_rebuilds_tray_menu(app):
    class Icon:
        updates = 0
        icon = title = None

        def update_menu(self):
            Icon.updates += 1

    app.icon, app._menu_sig, app._last_icon_state, app._pulse_on = Icon(), None, "ready", False
    app.history, app._icons = deque(), {"ready": None}
    app._refresh_icon()
    before = Icon.updates
    app.toggle_media_pause_mic()
    app.toggle_media_pause_dictation()
    assert Icon.updates == before + 2  # zaznaczenie w trayu odświeżone bez restartu


def test_vocabulary_reload_in_error_state_restarts_with_reset_failure_counter(app):
    app.worker.state, app._start_failures = "error", 3
    app.reload_model()
    assert app.worker.starts == 1 and app._start_failures == 0  # jak „Załaduj model”: ręczny start zeruje licznik


def test_vocabulary_reload_aborts_chunk_session(app):
    aborted = []
    app._chunks = SimpleNamespace(abort=aborted.append)
    app.reload_model()
    assert app.worker.stops == 1 and aborted == ["przeładowanie po zmianie słownika"]


def test_vocabulary_reload_restarts_loaded_model_only(app):
    app.apply_settings([S.Change("vocabulary", 1, 2)])
    assert app.worker.stops == 1 and app.worker.starts == 1
    app.worker = FakeWorker(state="off")
    app.apply_settings([S.Change("vocabulary", 2, 3)])
    assert app.worker.stops == 0 and app.worker.starts == 0  # wyładowany: wczyta słownik przy następnym starcie
