"""Krótsze opóźnienie drugiego wyzwalacza pauzy (droga sesji multimediów): B gra 0,5 s -> pauza A; mignięcie „playing”
krótsze niż próg -> nic; ustawienie [audio] media_pause_other_delay działa (z dolnym ograniczeniem); szybszy obieg tylko
w trakcie potwierdzania kandydata; droga miernika (aplikacje bez sesji) bez zmian."""
from __future__ import annotations

import tomllib
from pathlib import Path

from test_mediapause import Src
from test_mediapause_other import SPOTIFY, VOICE, FakeRender, make  # noqa: F401

import cts_config as C
import cts_mediapause as MP

ROOT = Path(__file__).resolve().parents[1]


def run(core, clock, seconds: float, dt: float = 0.1) -> None:
    """Obiegi co dt (jak CONFIRM_POLL_S) przez `seconds` sekund, bez obiegu w chwili startu."""
    steps = int(round(seconds / dt))
    for _ in range(steps):
        clock.t = round(clock.t + dt, 6)
        core.step()


def setup_playing_a(**kw):
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, _, ctl, render, clock = make(a, b, **kw)
    core.step()
    run(core, clock, 1.0)  # A gra od początku: punkt wyjścia
    return a, b, core, ctl, render, clock


def test_b_playing_half_a_second_pauses_a():
    a, b, core, ctl, _, clock = setup_playing_a()
    b.status = MP.PLAYING
    core.step()  # pierwszy obieg widzi start B
    run(core, clock, 0.5)
    assert ctl.paused_ids == [SPOTIFY] and core.other_paused == [SPOTIFY]


def test_pause_comes_at_threshold_not_before():
    a, b, core, ctl, _, clock = setup_playing_a()
    b.status = MP.PLAYING
    core.step()
    run(core, clock, MP.OTHER_START_S - 0.1)
    assert ctl.calls["pause"] == 0
    run(core, clock, 0.2)  # próg (+ jeden obieg na zaokrąglenia zmiennoprzecinkowe)
    assert ctl.paused_ids == [SPOTIFY]


def test_short_playing_blip_does_nothing():
    a, b, core, ctl, _, clock = setup_playing_a()
    for _ in range(5):  # przełączanie utworu: kilka krótkich „playing” krótszych niż próg
        b.status = MP.PLAYING
        core.step()
        run(core, clock, 0.2)
        b.status = MP.PAUSED
        run(core, clock, 0.3)
    assert ctl.calls["pause"] == 0 and core.other_paused == []


def test_delay_setting_changes_the_threshold():
    a, b, core, ctl, _, clock = setup_playing_a(other=True)
    core.configure(other_delay=1.0)
    b.status = MP.PLAYING
    core.step()
    run(core, clock, 0.5)
    assert ctl.calls["pause"] == 0  # z progiem 1 s pół sekundy to jeszcze nic
    run(core, clock, 0.5)
    assert ctl.paused_ids == [SPOTIFY]


def test_delay_from_constructor_and_lower_bound():
    core, *_ = make(Src(SPOTIFY), other=True)
    assert core._tracker.start_s == MP.OTHER_START_S
    core = MP.MediaPauseCore(lambda: [], None, other=True, other_delay=0.01)
    assert core._tracker.start_s == MP.OTHER_DELAY_MIN_S
    core.configure(other_delay=99)
    assert core._tracker.start_s == MP.OTHER_DELAY_MAX_S
    mp = MP.MediaPause(mic_source=lambda: [], controller=object(), render_source=lambda: [], other_delay=0.7)
    assert mp.core._tracker.start_s == 0.7


def test_config_default_example_and_validation(caplog):
    assert C.DEFAULTS["audio"]["media_pause_other_delay"] == MP.OTHER_START_S
    ex = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
    assert ex["audio"]["media_pause_other_delay"] == MP.OTHER_START_S
    assert C.normalize_other_delay(0.5) == 0.5
    assert C.normalize_other_delay(0.05) == MP.OTHER_DELAY_MIN_S
    assert C.normalize_other_delay(60) == MP.OTHER_DELAY_MAX_S
    warned = []
    for bad in ("szybko", None, True, float("nan")):
        assert C.normalize_other_delay(bad, warn=warned.append) == MP.OTHER_START_S
    assert len(warned) == 4


def test_fast_cycle_only_while_confirming_a_candidate():
    a, b, core, ctl, _, clock = setup_playing_a()
    assert core.confirming() is False  # A gra od dawna: obieg zwykły (POLL_S), bez dodatkowych wywołań
    b.status = MP.PLAYING
    core.step()
    assert core.confirming() is True  # kandydat na B: obieg co CONFIRM_POLL_S
    run(core, clock, 0.5)
    assert ctl.paused_ids == [SPOTIFY] and core.confirming() is False  # trzymamy B: znów zwykły obieg
    core.configure(other=False)
    assert core.confirming() is False


def test_level_path_threshold_stays_long():
    # aplikacja bez sesji multimediów: 1 s dźwięku (np. powiadomienie) nadal nic nie pauzuje
    a, b, core, ctl, render, clock = setup_playing_a()
    render.levels["Contoso.Voice.exe"] = (900, 0.3)
    core.step()
    run(core, clock, 1.0)
    assert ctl.calls["pause"] == 0
    run(core, clock, MP.LEVEL_START_S)
    assert ctl.paused_ids == [SPOTIFY]
