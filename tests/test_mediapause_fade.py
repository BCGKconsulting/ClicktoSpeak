"""Płynne wyciszanie w pauzie multimediów ([audio] media_pause_fade) bez Windowsa: automat MediaPauseCore na atrapach
sesji multimediów, głośności sesji aplikacji, miernika i zegara; WasapiVolume na atrapie wyliczenia sesji; podpięcie
w App (panel, plik stanu). Prawdziwe sesje sprawdza bench/media_fade_check.py."""
from __future__ import annotations

import json
import logging
import time
from contextlib import nullcontext
from pathlib import Path

import pytest
from test_mediapause import TEAMS, Clock, FakeController, FakeMic, Src
from test_mediapause_wiring import app, find  # noqa: F401  (fikstura App bez Tk)

import cts_config as C
import cts_mediapause as MP
import cts_settings as S

SPOTIFY = "Spotify.exe"  # A: odtwarzacz z sesją multimediów (proces „Spotify”)
VOICE = "Contoso.Messenger"  # B z sesją multimediów, spoza listy pauzowalnych
DT = 0.05  # krok symulacji: blisko FADE_STEP_S, kilka kroków na ściszanie


class FakeVolume:
    """Głośność sesji aplikacji: nazwa procesu -> 0–1. target() dopasowuje jak WasapiVolume (`_same_app`);
    set_errors = lista wyjątków dla kolejnych set() (None = udane)."""

    def __init__(self, **levels):
        self.levels: dict[str, float] = dict(levels)
        self.calls: list[tuple] = []
        self.history: list[tuple[str, float]] = []  # udane set()
        self.set_errors: list = []
        self.get_error: Exception | None = None
        self.no_target = False

    def target(self, app_id):
        self.calls.append(("target", app_id))
        if self.no_target:
            return None
        names = [n for n in self.levels if MP._same_app(n, app_id)]
        return names[0] if len(names) == 1 else None

    def get(self, target):
        self.calls.append(("get", target))
        if self.get_error is not None:
            raise self.get_error
        return self.levels.get(target)

    def set(self, target, value):
        self.calls.append(("set", target, value))
        err = self.set_errors.pop(0) if self.set_errors else None
        if err is not None:
            raise err
        if target not in self.levels:
            raise OSError("brak sesji")
        self.levels[target] = value
        self.history.append((target, value))
        return 1


class Persist:
    def __init__(self):
        self.saves: list[dict] = []

    def __call__(self, saved):
        self.saves.append(json.loads(json.dumps(saved)))  # jak zapis do state.json

    @property
    def last(self):
        return self.saves[-1] if self.saves else None


def make(*sources, vol=None, fade=True, other=True, enabled=False, holders=(), saved=None):
    clock = Clock()
    ctl = FakeController(*sources)
    vol = vol if vol is not None else FakeVolume(spotify=0.8)
    persist = Persist()
    core = MP.MediaPauseCore(FakeMic(*holders), ctl, clock=clock, enabled=enabled, other=other,
                             render_source=lambda: [], volume=vol, fade=fade, saved_volumes=saved, persist=persist)
    return core, ctl, vol, persist, clock


def run(core, clock, seconds: float, dt: float = DT) -> None:
    end = clock.t + seconds
    core.step()
    while clock.t + dt <= end + 1e-9:
        clock.t += dt
        core.step()


def started(core, clock):
    """A gra od początku (punkt wyjścia), B jeszcze nie."""
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core._ctl.sources.extend([a, b])
    run(core, clock, 1.0)
    return a, b


# ----------------------------------------------------------------------------- start B, potwierdzenie, koniec B


def test_start_b_fades_a_at_once_then_pauses_and_restores_volume():
    core, ctl, vol, persist, clock = make()
    a, b = started(core, clock)
    assert vol.history == []
    b.status = MP.PLAYING
    core.step()  # pierwszy odczyt, w którym B gra
    assert persist.last == {SPOTIFY: {"target": "spotify", "volume": 0.8}}  # zapis trwały przed pierwszą zmianą
    assert vol.history == []
    run(core, clock, 0.2)
    steps = [v for _, v in vol.history]
    assert len(steps) >= 3 and all(x > y for x, y in zip(steps, steps[1:])) and 0 < steps[-1] < 0.8
    assert ctl.calls["pause"] == 0  # ściszanie idzie przed progiem potwierdzenia
    run(core, clock, MP.FADE_OUT_S)
    assert ctl.paused_ids == [SPOTIFY] and core.other_paused == [SPOTIFY]
    assert min(v for _, v in vol.history) == 0.0  # pauza dopiero w ciszy
    run(core, clock, MP.FADE_RESTORE_AFTER_PAUSE_S + 0.1)
    assert vol.levels["spotify"] == 0.8 and persist.last == {}  # zapauzowane, głośność z powrotem, zapis skasowany
    assert a.status == MP.PAUSED and b.status == MP.PLAYING


def test_pause_waits_for_fade_end_even_after_threshold():
    core, ctl, vol, _, clock = make()
    _, b = started(core, clock)
    core.configure(other_delay=MP.OTHER_DELAY_MIN_S)  # próg krótszy niż ściszanie
    b.status = MP.PLAYING
    run(core, clock, MP.FADE_OUT_S - 0.1)
    assert ctl.calls["pause"] == 0 and vol.levels["spotify"] > 0  # potwierdzone, ale A jeszcze cichnie
    assert core.confirming() is True  # szybszy obieg do chwili pauzy
    run(core, clock, 0.3)
    assert ctl.paused_ids == [SPOTIFY]


def test_false_alarm_restores_volume_without_pause():
    core, ctl, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 0.15)
    assert 0 < vol.levels["spotify"] < 0.8
    b.status = MP.PAUSED  # mignięcie przy przełączaniu utworu
    run(core, clock, MP.FADE_IN_S + 0.2)
    assert ctl.calls["pause"] == 0 and core.other_paused == []
    assert vol.levels["spotify"] == 0.8 and persist.last == {}
    ups = [v for _, v in vol.history][-4:]
    assert ups == sorted(ups)  # powrót płynny, nie skokiem


def test_end_of_b_resumes_quietly_and_fades_back_in():
    core, ctl, vol, persist, clock = make()
    a, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 1.5)
    assert ctl.paused_ids == [SPOTIFY] and vol.levels["spotify"] == 0.8
    at_play = []
    real_play = ctl.play
    ctl.play = lambda s: (at_play.append(vol.levels["spotify"]), real_play(s))[1]
    b.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S + 0.2)
    assert ctl.played_ids == [SPOTIFY] and at_play == [0.0]  # rusza cicho
    assert persist.last == {SPOTIFY: {"target": "spotify", "volume": 0.8}}  # w trakcie powrotu zapis trzyma wartość
    assert 0 < vol.levels["spotify"] < 0.8
    run(core, clock, MP.FADE_IN_S)
    assert vol.levels["spotify"] == 0.8 and persist.last == {} and a.status == MP.PLAYING


def test_failed_resume_restores_volume_at_once():
    core, ctl, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 1.5)
    ctl.play_results = [False]
    b.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S + 0.1)
    assert ctl.calls["play"] == 1 and vol.levels["spotify"] == 0.8 and persist.last == {}


# ----------------------------------------------------------------------------- bezpieczeństwo głośności


def test_error_during_fade_restores_volume():
    core, ctl, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 0.1)
    assert vol.levels["spotify"] < 0.8
    vol.set_errors = [OSError("COM padł")]  # jeden krok ściszania pada; przywrócenie już przechodzi
    run(core, clock, 0.1)
    assert vol.levels["spotify"] == 0.8 and persist.last == {} and core._fades == {}
    run(core, clock, 1.0)
    assert ctl.paused_ids == [SPOTIFY]  # pauza jak dotąd, tylko bez wyciszenia


def test_lasting_error_keeps_saved_volume_and_retries():
    core, _, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 0.1)
    low = vol.levels["spotify"]
    vol.set_errors = [OSError("COM padł")] * 2  # krok i przywrócenie padają
    run(core, clock, 0.05)
    assert vol.levels["spotify"] == low and persist.last == {SPOTIFY: {"target": "spotify", "volume": 0.8}}
    run(core, clock, MP.FADE_RECOVER_S + 0.1)  # ponowienie przywrócenia
    assert vol.levels["spotify"] == 0.8 and persist.last == {}


def test_startup_with_unfinished_fade_restores_volume_and_logs(caplog):
    vol = FakeVolume(spotify=0.1)
    saved = {SPOTIFY: {"target": "spotify", "volume": 0.8}}
    with caplog.at_level(logging.INFO, logger="cts.mediapause"):
        core, ctl, _, persist, clock = make(vol=vol, other=False, fade=False, saved=saved)
        assert core.needs_step() is True  # obie pauzy wyłączone, ale jest głośność do przywrócenia
        core.step()
    assert vol.levels["spotify"] == 0.8 and persist.last == {}
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "niedokończone ściszenie" in text and "przywrócona z 0.10 do 0.80" in text
    assert core.needs_step() is False and ctl.calls["sessions"] == 0


def test_startup_restore_waits_for_session_and_keeps_user_raise():
    vol = FakeVolume()  # sesji aplikacji jeszcze nie ma
    saved = {SPOTIFY: {"target": "spotify", "volume": 0.8}, "Chrome": {"target": "chrome", "volume": 0.5}}
    core, _, _, persist, clock = make(vol=vol, other=False, saved=saved)
    core.step()
    assert persist.saves == []  # zapis zostaje: przywrócimy, gdy sesja wróci
    vol.levels.update(spotify=0.0, chrome=0.9)  # chrome: użytkownik już podniósł głośność
    run(core, clock, MP.FADE_RECOVER_S + 0.1)
    assert vol.levels == {"spotify": 0.8, "chrome": 0.9} and persist.last == {}


def test_user_change_during_pause_wins():
    core, ctl, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, MP.FADE_OUT_S + 0.2)  # wyciszone i zapauzowane, głośność jeszcze nie przywrócona
    assert ctl.paused_ids == [SPOTIFY] and vol.levels["spotify"] == 0.0
    vol.levels["spotify"] = 0.5  # użytkownik w mikserze
    run(core, clock, 1.0)
    assert vol.levels["spotify"] == 0.5 and persist.last == {}


def test_user_change_during_fade_out_is_not_overridden():
    core, ctl, vol, persist, clock = make()
    core.configure(other_delay=1.0)  # dłuższy próg: kandydat gra dalej po zmianie użytkownika
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 0.1)
    vol.levels["spotify"] = 0.75
    run(core, clock, 0.5)
    assert vol.levels["spotify"] == 0.75 and persist.last == {}  # bez ponownego ściszania tym samym kandydatem
    run(core, clock, 1.0)
    assert ctl.paused_ids == [SPOTIFY] and vol.levels["spotify"] == 0.75  # pauza jak dotąd, głośność użytkownika


def test_user_change_during_fade_in_wins():
    core, ctl, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 1.5)
    b.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S + 0.1)
    assert ctl.played_ids == [SPOTIFY] and vol.levels["spotify"] < 0.8
    vol.levels["spotify"] = 0.3
    run(core, clock, MP.FADE_IN_S + 0.5)
    assert vol.levels["spotify"] == 0.3 and persist.last == {}


def test_shutdown_and_disable_restore_volume():
    core, _, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 0.15)
    core.shutdown()
    assert vol.levels["spotify"] == 0.8 and persist.last == {}

    core, _, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 0.15)
    core.configure(fade=False)
    core.step()
    assert vol.levels["spotify"] == 0.8 and persist.last == {} and core._fades == {}


def test_disabling_other_trigger_restores_volume():
    core, _, vol, persist, clock = make()
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 0.15)
    core.configure(other=False)
    core.step()
    assert vol.levels["spotify"] == 0.8 and persist.last == {}


# ----------------------------------------------------------------------------- kiedy wyciszania nie ma


def test_fade_off_makes_zero_volume_calls():
    vol = FakeVolume(spotify=0.8)
    core, ctl, _, persist, clock = make(vol=vol, fade=False)
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, MP.OTHER_START_S + 0.2)
    assert ctl.paused_ids == [SPOTIFY]
    b.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S + 0.5)
    assert ctl.played_ids == [SPOTIFY]
    assert vol.calls == [] and persist.saves == []


def test_no_session_with_volume_behaves_as_before():
    vol = FakeVolume(spotify=0.8)
    vol.no_target = True  # np. dwa procesy pasujące do jednego identyfikatora
    core, ctl, _, persist, clock = make(vol=vol)
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, MP.OTHER_START_S - 0.1)
    assert ctl.calls["pause"] == 0
    run(core, clock, 0.3)
    assert ctl.paused_ids == [SPOTIFY]  # jak dotąd: po progu
    b.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S + 0.5)
    assert ctl.played_ids == [SPOTIFY]
    assert not [c for c in vol.calls if c[0] == "set"] and persist.saves == []


def test_no_fade_when_b_plays_from_the_same_process():
    vol = FakeVolume(chrome=1.0)
    core, ctl, _, _, clock = make(vol=vol)
    a, b = Src("Chrome"), Src("Chrome._crx_fikcyjna", MP.PAUSED)  # aplikacja PWA w tym samym procesie
    ctl.sources.extend([a, b])
    run(core, clock, 1.0)
    b.status = MP.PLAYING
    run(core, clock, 1.0)
    assert ctl.paused_ids == ["Chrome"] and vol.history == []  # ściszenie A ściszyłoby też B


def test_mic_pause_stays_instant_and_resume_fades_in():
    vol = FakeVolume(spotify=0.8)
    core, ctl, _, persist, clock = make(Src(SPOTIFY), vol=vol, other=False, enabled=True)
    core._mic.holders = [TEAMS]
    core.step()
    assert ctl.paused_ids == [SPOTIFY] and vol.history == []  # pauza od razu, bez ściszania przed nią
    core._mic.holders = []
    run(core, clock, MP.RESUME_DEBOUNCE_S + 0.1)
    assert ctl.played_ids == [SPOTIFY] and vol.history[0] == ("spotify", 0.0)
    run(core, clock, MP.FADE_IN_S)
    assert vol.levels["spotify"] == 0.8 and persist.last == {}


def test_volume_unavailable_falls_back_silently():
    vol = FakeVolume(spotify=0.8)
    vol.probe = lambda: "tylko Windows"
    core, ctl, _, _, clock = make(vol=vol)
    _, b = started(core, clock)
    b.status = MP.PLAYING
    run(core, clock, 1.0)
    assert ctl.paused_ids == [SPOTIFY] and vol.calls == []


def test_saved_volumes_are_normalized():
    raw = {"A": {"target": "Proc", "volume": 1.5}, "B": {"target": "x", "volume": True}, "": {"target": "y", "volume": 1},
           "C": "zle", "D": {"target": "", "volume": 0.5}, "E": {"target": "e", "volume": float("nan")}}
    assert MP.normalize_saved_volumes(raw) == {"A": {"target": "proc", "volume": 1.0}}
    assert MP.normalize_saved_volumes(None) == {} and MP.normalize_saved_volumes([1]) == {}


# ----------------------------------------------------------------------------- wątek: kroki głośności między obiegami


def test_thread_fades_between_polls():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    ctl, vol = FakeController(a, b), FakeVolume(spotify=0.8)
    mp = MP.MediaPause(FakeMic(), ctl, com_scope=nullcontext, poll_s=0.3, other=True, render_source=lambda: [],
                       volume=vol, fade=True)
    mp.start()
    try:
        time.sleep(0.4)
        b.status = MP.PLAYING
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not ctl.paused_ids:
            time.sleep(0.01)
        assert ctl.paused_ids == [SPOTIFY]
        between = [v for _, v in vol.history if 0 < v < 0.8]
        assert len(between) >= 4  # ściszanie krokami co FADE_STEP_S, nie co obieg POLL_S
    finally:
        mp.stop()
    assert vol.levels["spotify"] == 0.8  # zamknięcie przywraca głośność


# ----------------------------------------------------------------------------- WasapiVolume (bez prawdziwych sesji)


class FakeEnum:
    def __init__(self, sessions):
        self.sessions = sessions  # lista [pid, nazwa, głośność]

    def __call__(self, name_fn, set_name, value):
        out = []
        for s in self.sessions:
            if set_name is not None and s[1].lower() == set_name:
                s[2] = value
            out.append(MP.VolumeSession(s[0], s[1], s[2]))
        return out


def wasapi(*sessions):
    return MP.WasapiVolume(enumerate_fn=FakeEnum([list(s) for s in sessions]), com_scope=nullcontext)


def test_wasapi_volume_matches_one_process_only():
    v = wasapi((1, "Spotify", 0.7), (2, "chrome", 1.0), (3, "chrome", 1.0))
    assert v.probe() is None
    assert v.target("Spotify.exe") == "spotify" and v.target("Chrome") == "chrome"
    assert v.target("308046B0AF4A39CB") is None  # identyfikator bez nazwy procesu: niepewne
    assert wasapi((1, "chrome", 1.0), (2, "chrome", 0.4)).target("Chrome") is None  # różne głośności sesji
    assert wasapi((1, "Spotify", 1.0), (2, "SpotifyHelper", 1.0)).target("Spotify.exe") is None  # dwa procesy


def test_wasapi_volume_get_and_set():
    v = wasapi((1, "chrome", 1.0), (2, "chrome", 0.2), (3, "Spotify", 0.5))
    assert v.get("chrome") == 0.2 and v.get("brak") is None
    assert v.set("chrome", 1.7) == 2 and v.get("chrome") == 1.0
    with pytest.raises(OSError):
        v.set("brak", 0.5)


def test_wasapi_volume_errors_and_platform(monkeypatch):
    def broken(*a):
        raise OSError("COM")

    v = MP.WasapiVolume(enumerate_fn=broken, com_scope=nullcontext)
    with pytest.raises(OSError):
        v.get("chrome")
    monkeypatch.setattr(MP.sys, "platform", "linux")
    assert MP.WasapiVolume().probe() == "tylko Windows"


# ----------------------------------------------------------------------------- ustawienie, panel, plik stanu


def test_fade_setting_defaults_on_and_round_trips(app):  # noqa: F811
    assert C.DEFAULTS["audio"]["media_pause_fade"] is True
    st = C.load_state(C._merge(C.DEFAULTS, {}))
    assert st["media_pause_fade"] is True and st["media_pause_fade_saved"] == {}
    assert C.load_state(C._merge(C.DEFAULTS, {"audio": {"media_pause_fade": False}}))["media_pause_fade"] is False
    saved = {SPOTIFY: {"target": "spotify", "volume": 0.8}}
    (app.dir / "state.json").write_text(json.dumps({"media_pause_fade": False, "media_pause_fade_saved": saved}),
                                        encoding="utf-8")
    st = C.load_state(C._merge(C.DEFAULTS, {}))
    assert st["media_pause_fade"] is False and st["media_pause_fade_saved"] == saved
    text = (Path(MP.__file__).resolve().parent / "config.example.toml").read_text(encoding="utf-8")
    assert "media_pause_fade = true" in text


def test_panel_toggle_configures_fade_without_tray_item(app):  # noqa: F811
    import cts_settings_window as SW

    assert SW.TOGGLE_LABELS["media_pause_fade"] == "settings.media_pause_fade"
    assert "media_pause_fade" not in SW.TOGGLE_REQUIRES
    model = S.SettingsModel(app.cfg, app.state)
    assert model.general()["media_pause_fade"] is True
    assert app.apply_settings(model.diff({**model.general(), "media_pause_fade": False}))
    assert app.mediapause.calls == [("configure_fade", False)]
    saved = json.loads((app.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["media_pause_fade"] is False
    with pytest.raises(StopIteration):
        find(app._build_menu(), "toggle_media_pause_fade")  # bez nowej pozycji w menu


def test_app_persists_saved_volumes_to_state_file(app):  # noqa: F811
    app._save_fade_volumes({SPOTIFY: {"target": "spotify", "volume": 0.8}})
    saved = json.loads((app.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["media_pause_fade_saved"] == {SPOTIFY: {"target": "spotify", "volume": 0.8}}
    app._save_fade_volumes({})
    assert json.loads((app.dir / "state.json").read_text(encoding="utf-8"))["media_pause_fade_saved"] == {}
