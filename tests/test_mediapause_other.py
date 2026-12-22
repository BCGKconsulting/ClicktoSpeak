"""Drugi wyzwalacz pauzy multimediów („inna aplikacja zaczyna grać”) bez Windowsa: automat MediaPauseCore
i PlaybackTracker na atrapach sesji multimediów, miernika sesji wyjściowych WASAPI, mikrofonu i zegara.
Prawdziwe sesje sprawdza bench/media_pause_other_check.py (tryb podglądu, bez sterowania)."""
from __future__ import annotations

import logging

from test_mediapause import TEAMS, Clock, FakeController, FakeMic, Src

import cts_mediapause as MP

SPOTIFY = "Spotify.exe"  # A: odtwarzacz z sesją multimediów, na liście źródeł pauzowalnych
CHROME = "Chrome"
VOICE = "Contoso.Messenger"  # B z sesją multimediów, spoza listy pauzowalnych (komunikator)


class FakeRender:
    """Poziomy sesji wyjściowych WASAPI: słownik nazwa procesu -> (pid, szczyt)."""

    def __init__(self):
        self.levels: dict[str, tuple[int, float]] = {}
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return [(pid, name, peak) for name, (pid, peak) in self.levels.items()]


def make(*sources, holders=(), enabled=False, other=True, during_dictation=False):
    clock = Clock()
    mic = FakeMic(*holders)
    ctl = FakeController(*sources)
    render = FakeRender()
    core = MP.MediaPauseCore(mic, ctl, clock=clock, enabled=enabled, during_dictation=during_dictation,
                             other=other, render_source=render)
    return core, mic, ctl, render, clock


def run(core, clock, seconds: float, dt: float = 0.25) -> None:
    """Obiegi co dt przez `seconds` sekund (pierwszy od razu). Krok 0,25 s (blisko POLL_S) jest dokładny w liczbach
    zmiennoprzecinkowych, więc granice progów nie zależą od zaokrągleń."""
    end = clock.t + seconds
    core.step()
    while clock.t + dt <= end + 1e-9:
        clock.t += dt
        core.step()


def start_b(core, clock, b: Src) -> None:
    b.status = MP.PLAYING
    run(core, clock, MP.OTHER_START_S + 0.3)


def stop_b_and_wait(core, clock, b: Src) -> None:
    b.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S + 0.3)


# ----------------------------------------------------------------------------- podstawowy przebieg


def test_new_session_pauses_earlier_source_and_resumes_after_it_ends():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, _, ctl, _, clock = make(a, b)
    run(core, clock, 2.0)  # A gra od początku: punkt wyjścia
    assert ctl.calls["pause"] == 0
    b.status = MP.PLAYING
    run(core, clock, MP.OTHER_START_S - 0.4)
    assert ctl.calls["pause"] == 0  # chwilowe „playing” jeszcze nic nie robi
    run(core, clock, 0.6)
    assert ctl.paused_ids == [SPOTIFY] and b.status == MP.PLAYING  # B zostaje
    assert core.other_paused == [SPOTIFY] and core.status().state == "paused"
    b.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S - 0.4)
    assert ctl.played_ids == []  # krótkie opóźnienie przed wznowieniem
    run(core, clock, 0.6)
    assert ctl.played_ids == [SPOTIFY] and a.status == MP.PLAYING
    assert core.other_paused == [] and core.status().state == "watching"


def test_closed_b_session_also_ends_the_hold():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, _, ctl, _, clock = make(a, b)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    ctl.sources.remove(b)  # komunikator zamknięty
    run(core, clock, MP.OTHER_RESUME_S + 0.3)
    assert ctl.played_ids == [SPOTIFY]


def test_sources_already_playing_when_enabled_do_nothing():
    core, _, ctl, _, clock = make(Src(SPOTIFY), Src(CHROME), Src(VOICE))
    run(core, clock, 10.0)
    assert ctl.calls["pause"] == 0


def test_source_started_later_than_b_is_not_paused():
    a, b = Src(SPOTIFY, MP.PAUSED), Src(VOICE)  # B gra od początku, A rusza później
    core, _, ctl, _, clock = make(a, b)
    run(core, clock, 1.0)
    a.status = MP.PLAYING
    run(core, clock, 5.0)
    assert ctl.calls["pause"] == 0  # pauzujemy tylko źródło, które grało wcześniej niż nowe


def test_newer_browser_video_pauses_earlier_music():
    a, b = Src(SPOTIFY), Src(CHROME, MP.PAUSED)
    core, _, ctl, _, clock = make(a, b)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    assert ctl.paused_ids == [SPOTIFY] and b.status == MP.PLAYING  # nowe źródło zostaje, mimo że też pauzowalne
    stop_b_and_wait(core, clock, b)
    assert ctl.played_ids == [SPOTIFY]


def test_two_sessions_of_the_same_app_are_both_paused():
    # wybór źródeł idzie po sesjach, nie po aplikacjach: druga sesja tej samej aplikacji nie jest pomijana
    a1, a2, b = Src(SPOTIFY), Src(SPOTIFY), Src(CHROME, MP.PAUSED)
    core, _, ctl, _, clock = make(a1, a2, b)
    run(core, clock, 1.0)
    targets = core._earlier_targets(ctl.sessions(), CHROME, clock.t)
    assert [s.handle for s in targets] == [a1, a2]
    start_b(core, clock, b)
    assert ctl.paused_ids == [SPOTIFY, SPOTIFY]
    assert a1.status == MP.PAUSED and a2.status == MP.PAUSED and b.status == MP.PLAYING
    assert core.other_paused == [SPOTIFY]  # rejestr pauz trzyma aplikację raz


def test_source_that_started_after_b_is_not_paused_even_before_it_counts_as_active():
    a, b, c = Src(SPOTIFY), Src(VOICE, MP.PAUSED), Src(CHROME, MP.PAUSED)
    core, _, ctl, _, clock = make(a, b, c)
    run(core, clock, 1.0)
    b.status = MP.PLAYING
    run(core, clock, 0.5)
    c.status = MP.PLAYING  # ruszyło po B, jeszcze przed progiem OTHER_START_S
    run(core, clock, MP.OTHER_START_S)
    assert ctl.paused_ids == [SPOTIFY] and c.status == MP.PLAYING
    b.status = MP.PAUSED
    run(core, clock, 5.0)
    assert ctl.played_ids == []  # C ruszyło po B i nadal gra: A dalej czeka
    c.status = MP.PAUSED
    run(core, clock, MP.OTHER_RESUME_S + 0.5)
    assert ctl.played_ids == [SPOTIFY]


# ----------------------------------------------------------------------------- tylko własne pauzy


def test_user_resumed_a_meanwhile_is_left_alone():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, _, ctl, _, clock = make(a, b)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    a.status = MP.PLAYING  # użytkownik sam wznowił A, gdy B jeszcze gra
    run(core, clock, MP.OTHER_GRACE_S + 0.3)
    assert core.other_paused == []
    stop_b_and_wait(core, clock, b)
    a.status = MP.PAUSED  # a potem sam zapauzował: to już nie nasza pauza
    run(core, clock, 10.0)
    assert ctl.calls["play"] == 0 and ctl.calls["pause"] == 1


def test_user_resumed_a_while_b_plays_does_not_pause_b():
    a, b = Src(SPOTIFY), Src(CHROME, MP.PAUSED)  # B to film w przeglądarce (też z listy pauzowalnych)
    core, _, ctl, _, clock = make(a, b)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    assert ctl.paused_ids == [SPOTIFY]
    a.status = MP.PLAYING  # użytkownik świadomie puścił muzykę na film
    run(core, clock, MP.OTHER_GRACE_S + MP.OTHER_QUIET_S + 10.0)
    assert ctl.calls["pause"] == 1 and b.status == MP.PLAYING  # program niczego nie rusza
    assert ctl.calls["play"] == 0
    b.status = MP.PAUSED  # film się kończy; ręcznie wznowiona muzyka gra dalej i nie trzyma automatu
    run(core, clock, MP.OTHER_RESUME_S + MP.OTHER_QUIET_S + 0.5)
    voice = Src(VOICE, MP.PAUSED)
    ctl.sources.append(voice)
    run(core, clock, 0.5)
    start_b(core, clock, voice)  # nowe B później: zwykła pauza muzyki
    assert ctl.calls["pause"] == 2 and ctl.paused_ids == [SPOTIFY, SPOTIFY]


def test_user_stopped_a_meanwhile_is_forgotten():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, _, ctl, _, clock = make(a, b)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    a.status = MP.OTHER  # zatrzymane (stop), nie pauza
    run(core, clock, 0.6)
    assert core.other_paused == []
    a.status = MP.PAUSED
    stop_b_and_wait(core, clock, b)
    run(core, clock, 5.0)
    assert ctl.calls["play"] == 0


# ----------------------------------------------------------------------------- aplikacje bez sesji multimediów (miernik)


def test_short_notification_sound_does_nothing():
    core, _, ctl, render, clock = make(Src(SPOTIFY))
    run(core, clock, 1.0)
    render.levels["Contoso Chat"] = (500, 0.4)  # dźwięk powiadomienia, krótszy niż próg
    run(core, clock, MP.LEVEL_START_S - 0.5)
    render.levels["Contoso Chat"] = (500, 0.0)
    run(core, clock, 5.0)
    render.levels["Contoso Chat"] = (500, 0.3)  # kolejne powiadomienie: rozbieg liczony od nowa
    run(core, clock, MP.LEVEL_START_S - 0.8)
    render.levels["Contoso Chat"] = (500, 0.0)
    run(core, clock, 3.0)
    assert ctl.calls["pause"] == 0


def test_app_without_media_session_pauses_a_and_resumes_after_silence():
    a = Src(SPOTIFY)
    core, _, ctl, render, clock = make(a)
    run(core, clock, 1.0)
    render.levels["Contoso Chat"] = (500, 0.2)  # wiadomość głosowa w komunikatorze bez sesji multimediów
    run(core, clock, MP.LEVEL_START_S - 0.4)
    assert ctl.calls["pause"] == 0
    run(core, clock, 0.6)
    assert ctl.paused_ids == [SPOTIFY]
    render.levels["Contoso Chat"] = (500, 0.0)  # pauza między zdaniami: jeszcze nie koniec
    run(core, clock, MP.SILENCE_END_S - 0.9)
    render.levels["Contoso Chat"] = (500, 0.2)
    run(core, clock, 1.0)
    render.levels["Contoso Chat"] = (500, 0.0)
    run(core, clock, MP.SILENCE_END_S + MP.OTHER_RESUME_S - 0.6)
    assert ctl.played_ids == []
    run(core, clock, 1.2)
    assert ctl.played_ids == [SPOTIFY]


def test_clicktospeak_itself_is_never_b():
    core, _, ctl, render, clock = make(Src(SPOTIFY), Src("ClicktoSpeak", MP.PAUSED))
    core.set_own_pids([4242])
    run(core, clock, 1.0)
    render.levels["python"] = (4242, 0.5)  # dźwięki programu z własnego procesu
    render.levels["ClicktoSpeak"] = (4300, 0.5)
    ctl.sources[1].status = MP.PLAYING
    run(core, clock, 10.0)
    assert ctl.calls["pause"] == 0


def test_player_process_is_heard_only_through_its_media_session():
    a = Src(SPOTIFY)
    core, _, ctl, render, clock = make(a)
    run(core, clock, 1.0)
    render.levels["Spotify"] = (600, 0.5)  # dźwięk A z miernika to wciąż A, nie nowe B
    render.levels["firefox"] = (601, 0.5)  # przeglądarka z listy źródeł: tylko droga sesji multimediów
    run(core, clock, 10.0)
    assert ctl.calls["pause"] == 0


# ----------------------------------------------------------------------------- bez pętli


def test_resuming_a_does_not_pause_b_or_anything_else():
    # Chrome nie obsługuje pauzy, więc gra dalej; po wznowieniu Spotify nie może zostać „nowym źródłem”, które
    # pauzuje Chrome (ani B).
    a, other, b = Src(SPOTIFY), Src(CHROME), Src(VOICE, MP.PAUSED)
    core, _, ctl, render, clock = make(a, other, b)
    run(core, clock, 1.0)
    real_pause = ctl.pause

    def pause(session):
        if session.app_id == CHROME:
            ctl.calls["pause"] += 1
            return False
        return real_pause(session)

    ctl.pause = pause
    start_b(core, clock, b)
    assert ctl.paused_ids == [SPOTIFY]
    stop_b_and_wait(core, clock, b)
    assert ctl.played_ids == [SPOTIFY]
    pauses = ctl.calls["pause"]
    render.levels["Spotify"] = (600, 0.5)
    run(core, clock, MP.OTHER_QUIET_S + 10.0)
    assert ctl.calls["pause"] == pauses and other.status == MP.PLAYING and b.status == MP.PAUSED


# ----------------------------------------------------------------------------- wspólny rejestr z pauzą przy mikrofonie


def test_busy_mic_and_b_playing_resume_only_after_both_mic_first_free():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, mic, ctl, _, clock = make(a, b, enabled=True)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    assert ctl.paused_ids == [SPOTIFY]
    mic.holders = [TEAMS]
    run(core, clock, 1.0)
    assert ctl.calls["pause"] == 1 and SPOTIFY in core.paused  # bez podwójnej pauzy, oba trzymają A
    mic.holders = []
    run(core, clock, MP.RESUME_DEBOUNCE_S + 1.0)
    assert ctl.played_ids == []  # mikrofon wolny, ale B nadal gra
    stop_b_and_wait(core, clock, b)
    assert ctl.played_ids == [SPOTIFY] and core.paused == [] and core.other_paused == []


def test_busy_mic_and_b_playing_resume_only_after_both_b_first_ends():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, mic, ctl, _, clock = make(a, b, enabled=True)
    run(core, clock, 1.0)
    mic.holders = [TEAMS]
    run(core, clock, 0.6)
    assert ctl.paused_ids == [SPOTIFY]
    start_b(core, clock, b)  # B zaczyna grać w trakcie rozmowy (A już stoi)
    assert core.other_paused == [SPOTIFY] and ctl.calls["pause"] == 1
    stop_b_and_wait(core, clock, b)
    run(core, clock, 5.0)
    assert ctl.played_ids == []  # B skończył, ale mikrofon nadal zajęty: bez wznowienia w trakcie rozmowy
    mic.holders = []
    run(core, clock, MP.RESUME_DEBOUNCE_S + 0.6)
    assert ctl.played_ids == [SPOTIFY]


def test_dictation_holds_a_paused_by_other_trigger():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, _, ctl, _, clock = make(a, b, enabled=True, during_dictation=True)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    core.dictation_started()
    run(core, clock, 0.6)
    stop_b_and_wait(core, clock, b)
    run(core, clock, 5.0)
    assert ctl.played_ids == []  # bez wznowienia w trakcie dyktowania
    core.dictation_stopped()
    run(core, clock, MP.RESUME_DEBOUNCE_S + 0.6)
    assert ctl.played_ids == [SPOTIFY]


# ----------------------------------------------------------------------------- przełącznik


def test_disabled_makes_zero_control_calls():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, mic, ctl, render, clock = make(a, b, other=False)
    run(core, clock, 1.0)
    b.status = MP.PLAYING
    render.levels["Contoso Chat"] = (500, 0.5)
    run(core, clock, 10.0)
    assert ctl.wasapi_calls() == 0 and render.calls == 0 and mic.calls == 0
    assert core.status().state == "disabled" and not core.needs_step()


def test_mic_trigger_alone_never_reads_output_levels():
    core, mic, ctl, render, clock = make(Src(SPOTIFY), holders=[TEAMS], enabled=True, other=False)
    run(core, clock, 3.0)
    assert ctl.paused_ids == [SPOTIFY] and render.calls == 0


def test_disable_on_the_fly_resumes_own_pause_once_then_stops():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, _, ctl, render, clock = make(a, b)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    core.configure(other=False)
    assert core.needs_step()
    core.step()
    assert ctl.played_ids == [SPOTIFY] and core.other_paused == [] and not core.needs_step()
    calls, rcalls = ctl.wasapi_calls(), render.calls
    run(core, clock, 5.0)
    assert ctl.wasapi_calls() == calls and render.calls == rcalls


def test_shutdown_resumes_pause_held_by_both_triggers():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, mic, ctl, _, clock = make(a, b, enabled=True)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    mic.holders = [TEAMS]
    run(core, clock, 0.6)
    core.shutdown()
    assert ctl.played_ids == [SPOTIFY] and ctl.calls["close"] == 1


def test_mic_trigger_disabled_does_not_release_pause_held_by_other():
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    core, mic, ctl, _, clock = make(a, b, enabled=True)
    run(core, clock, 1.0)
    start_b(core, clock, b)
    mic.holders = [TEAMS]
    run(core, clock, 0.6)
    core.configure(enabled=False)
    run(core, clock, 1.0)
    assert ctl.played_ids == [] and core.other_paused == [SPOTIFY]  # B nadal gra
    stop_b_and_wait(core, clock, b)
    assert ctl.played_ids == [SPOTIFY]


# ----------------------------------------------------------------------------- prywatność i API


def test_logs_contain_only_app_ids_never_titles(caplog):
    a, b = Src(SPOTIFY), Src(VOICE, MP.PAUSED)
    a.title, b.title = "Tajny Utwór", "Wiadomość od Kogoś"  # atrapa ma tytuły; moduł ich nie czyta
    core, _, ctl, render, clock = make(a, b)
    with caplog.at_level(logging.DEBUG, logger=MP.log.name):
        run(core, clock, 1.0)
        start_b(core, clock, b)
        stop_b_and_wait(core, clock, b)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert SPOTIFY in text and VOICE in text
    assert "Tajny" not in text and "Wiadomość od" not in text


def test_media_pause_passes_other_flag_and_render_source():
    render = FakeRender()
    mp = MP.MediaPause(mic_source=lambda: [], controller=FakeController(), other=True, render_source=render)
    assert mp.core.other_enabled is True and mp.core._render is render
    mp.configure(other=False)
    assert mp.core.other_enabled is False
    assert MP.MediaPause(mic_source=lambda: [], controller=FakeController()).core.other_enabled is False


def test_render_source_maps_names_and_skips_dead_processes():
    from contextlib import nullcontext

    levels = [MP.RenderLevel(10, 0.3), MP.RenderLevel(11, 0.5), MP.RenderLevel(10, 0.1)]
    src = MP.WasapiRenderSource(enumerate_fn=lambda: levels, name_fn={10: "Contoso Chat", 11: None}.get,
                                com_scope=nullcontext)
    assert src() == [(10, "Contoso Chat", 0.3), (10, "Contoso Chat", 0.1)]


def test_same_app_matching():
    assert MP._same_app("Spotify", "Spotify.exe") and MP._same_app("chrome.exe", "Chrome")
    assert MP._same_app("msedge", "MSEdge") and not MP._same_app("Contoso Chat", "Spotify.exe")
    assert not MP._same_app("", "Chrome") and not MP._same_app("x", "")
