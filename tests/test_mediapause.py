"""Pauza odtwarzania przy zajętym mikrofonie bez Windowsa: automat MediaPauseCore i wątek MediaPause na atrapach
źródła „kto trzyma mikrofon”, sterownika sesji multimediów i zegara. Warstwa Windows tylko na win32 i bez
prawdziwych sesji (atrapa obiektu COM w pamięci); prawdziwe sesje sprawdza bench/media_pause_check.py."""
from __future__ import annotations

import logging
import sys
import threading
import time
from contextlib import nullcontext

import pytest

import cts_mediapause as MP


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeMic:
    """Lista (pid, nazwa) zwracana przy każdym odczycie; wyjątek w `error` = awaria źródła."""

    def __init__(self, *holders):
        self.holders = list(holders)
        self.error: Exception | None = None
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return list(self.holders)


class Src:
    """Jedno źródło odtwarzania po stronie atrapy systemu."""

    def __init__(self, app_id: str, status: str = MP.PLAYING):
        self.app_id = app_id
        self.status = status


class FakeController:
    def __init__(self, *sources, probe_reason=None, open_error=None):
        self.sources = list(sources)
        self.probe_reason = probe_reason
        self.open_error = open_error
        self.pause_result = True  # True/False albo wyjątek
        self.play_results: list = []  # kolejne wyniki play (po wyczerpaniu: True)
        self.paused_ids: list[str] = []
        self.played_ids: list[str] = []
        self.calls = {"probe": 0, "open": 0, "sessions": 0, "pause": 0, "play": 0, "close": 0}
        self.sessions_error: Exception | None = None

    def probe(self):
        self.calls["probe"] += 1
        return self.probe_reason

    def open(self):
        self.calls["open"] += 1
        if self.open_error is not None:
            raise self.open_error

    def sessions(self):
        self.calls["sessions"] += 1
        if self.sessions_error is not None:
            raise self.sessions_error
        return [MP.MediaSession(s.app_id, s.status, s) for s in self.sources]

    def pause(self, session):
        self.calls["pause"] += 1
        if isinstance(self.pause_result, Exception):
            raise self.pause_result
        if self.pause_result:
            session.handle.status = MP.PAUSED
            self.paused_ids.append(session.app_id)
        return self.pause_result

    def play(self, session):
        self.calls["play"] += 1
        res = self.play_results.pop(0) if self.play_results else True
        if isinstance(res, Exception):
            raise res
        if res:
            session.handle.status = MP.PLAYING
            self.played_ids.append(session.app_id)
        return res

    def close(self):
        self.calls["close"] += 1

    def wasapi_calls(self):
        return sum(v for k, v in self.calls.items() if k != "probe")


TEAMS = (100, "Teams")
CHROME = "Chrome"
SPOTIFY = "Spotify.exe"


def make(*sources, holders=(), enabled=True, during_dictation=False, **ctl_kw):
    clock = Clock()
    mic = FakeMic(*holders)
    ctl = FakeController(*sources, **ctl_kw)
    core = MP.MediaPauseCore(mic, ctl, clock=clock, enabled=enabled, during_dictation=during_dictation)
    return core, mic, ctl, clock


def run_until_resumed(core, clock, seconds=MP.RESUME_DEBOUNCE_S):
    """Mikrofon już wolny: obieg wchodzi w oczekiwanie, potem upływa okno debounce i kolejny obieg wznawia."""
    core.step()
    clock.t += seconds
    core.step()


# ----------------------------------------------------------------------------- automat


def test_busy_mic_pauses_only_playing_allowlisted_sources():
    chrome, spotify, call = Src(CHROME), Src(SPOTIFY, MP.PAUSED), Src("Telegram", MP.PLAYING)
    core, mic, ctl, _ = make(chrome, spotify, call)
    core.step()
    assert ctl.calls["pause"] == 0 and core.status().state == "watching"
    mic.holders = [TEAMS]
    core.step()
    assert ctl.paused_ids == [CHROME]  # Spotify już stał, dźwięk komunikatora nie jest na liście źródeł
    assert call.status == MP.PLAYING
    st = core.status()
    assert (st.state, st.paused, st.holders) == ("paused", 1, ("Teams",)) and st.text() == "zapauzowano 1 źródło"


def test_resume_after_debounce_only_own_pauses():
    chrome, spotify = Src(CHROME), Src(SPOTIFY, MP.PAUSED)  # Spotify zapauzował użytkownik przed rozmową
    core, mic, ctl, clock = make(chrome, spotify, holders=[TEAMS])
    core.step()
    mic.holders = []
    core.step()
    clock.t += MP.RESUME_DEBOUNCE_S - 0.1
    core.step()
    assert ctl.played_ids == []  # za wcześnie: push-to-talk nie miga muzyką
    clock.t += 0.2
    core.step()
    assert ctl.played_ids == [CHROME] and spotify.status == MP.PAUSED
    assert core.state == MP.IDLE and core.status().state == "watching"


def test_mic_back_within_debounce_keeps_pause_without_repausing():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, holders=[TEAMS])
    core.step()
    mic.holders = []
    core.step()
    clock.t += 1.0
    mic.holders = [TEAMS]
    core.step()
    assert ctl.calls["pause"] == 1 and ctl.played_ids == [] and core.state == MP.ACTIVE


def test_source_resumed_by_user_is_not_touched():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, holders=[TEAMS])
    core.step()
    mic.holders = []
    chrome.status = MP.PLAYING  # użytkownik sam wznowił, gdy mikrofon był już wolny
    run_until_resumed(core, clock)
    assert ctl.calls["play"] == 0 and core.paused == [] and core.state == MP.IDLE
    chrome.status = MP.PAUSED  # a potem sam zapauzował: to już nie nasza pauza
    for _ in range(3):
        clock.t += MP.RESUME_DEBOUNCE_S
        core.step()
    assert ctl.calls["play"] == 0


def test_closed_source_is_retried_then_abandoned():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, holders=[TEAMS])
    core.step()
    mic.holders = []
    ctl.sources = []  # użytkownik zamknął kartę
    core.step()
    for _ in range(MP.RESUME_MAX_ATTEMPTS - 1):
        clock.t += MP.RESUME_DEBOUNCE_S
        core.step()
        assert core.paused == [CHROME] and core.state == MP.PENDING
    clock.t += MP.RESUME_DEBOUNCE_S
    core.step()
    assert core.paused == [] and core.state == MP.IDLE and ctl.calls["play"] == 0


def test_failed_resume_is_retried_until_success():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, holders=[TEAMS])
    core.step()
    mic.holders = []
    ctl.play_results = [False, TimeoutError("limit"), True]
    run_until_resumed(core, clock)
    assert ctl.calls["play"] == 1 and core.paused == [CHROME]
    clock.t += MP.RESUME_DEBOUNCE_S - 0.1
    core.step()
    assert ctl.calls["play"] == 1  # ponowienie dopiero po kolejnym oknie debounce
    clock.t += 0.1
    core.step()
    clock.t += MP.RESUME_DEBOUNCE_S
    core.step()
    assert ctl.calls["play"] == 3 and ctl.played_ids == [CHROME] and core.state == MP.IDLE


def test_failing_resume_is_abandoned_after_limit():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, holders=[TEAMS])
    core.step()
    mic.holders = []
    ctl.play_results = [False] * 10
    core.step()
    for _ in range(MP.RESUME_MAX_ATTEMPTS):
        clock.t += MP.RESUME_DEBOUNCE_S
        core.step()
    assert ctl.calls["play"] == MP.RESUME_MAX_ATTEMPTS and core.paused == [] and core.state == MP.IDLE
    clock.t += MP.RESUME_DEBOUNCE_S
    core.step()
    assert ctl.calls["play"] == MP.RESUME_MAX_ATTEMPTS


def test_playback_started_during_call_is_paused_too():
    chrome, spotify = Src(CHROME), Src(SPOTIFY, MP.PAUSED)
    core, mic, ctl, clock = make(chrome, spotify, holders=[TEAMS])
    core.step()
    spotify.status = MP.PLAYING  # ruszyło w trakcie rozmowy
    core.step()
    assert ctl.paused_ids == [CHROME, SPOTIFY] and core.paused == [CHROME, SPOTIFY]
    mic.holders = []
    run_until_resumed(core, clock)
    assert sorted(ctl.played_ids) == [CHROME, SPOTIFY]


def test_unsupported_pause_is_not_tracked_and_timeout_is():
    chrome = Src(CHROME)
    core, mic, ctl, _ = make(chrome, holders=[TEAMS])
    ctl.pause_result = False
    core.step()
    assert core.paused == []
    core2, _, ctl2, _ = make(Src(CHROME), holders=[TEAMS])
    ctl2.pause_result = TimeoutError("limit")
    core2.step()
    assert core2.paused == [CHROME]  # operacja mogła się udać: śledzimy defensywnie


def test_ignored_apps_do_not_trigger_and_can_change_on_the_fly():
    chrome = Src(CHROME)
    core, mic, ctl, _ = make(chrome, holders=[(7, "obs64"), (8, "IntelAudioService")])
    core.step()
    assert ctl.calls["pause"] == 0 and core.holders == ()
    core.configure(ignored_apps=["teams"])
    mic.holders = [TEAMS]
    core.step()
    assert ctl.calls["pause"] == 0  # dopasowanie fragmentu bez względu na wielkość liter
    core.configure(ignored_apps=[])
    core.step()
    assert ctl.paused_ids == [CHROME]


def test_own_pids_are_skipped_and_changeable_on_the_fly():
    chrome = Src(CHROME)
    core, mic, ctl, _ = make(chrome, holders=[(4242, "python")])
    core.set_own_pids([4242, 4243])
    core.step()
    assert ctl.calls["pause"] == 0
    core.set_own_pids([4243])  # np. restart procesu modelu z nowym PID
    core.step()
    assert ctl.paused_ids == [CHROME] and core.holders == ("python",)


def test_dictation_counts_only_with_during_dictation():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome)
    core.dictation_started()
    core.step()
    assert ctl.calls["pause"] == 0
    core.configure(during_dictation=True)
    core.step()
    assert ctl.paused_ids == [CHROME] and core.holders == (MP.OWN_HOLDER,)
    core.dictation_stopped()
    run_until_resumed(core, clock)
    assert ctl.played_ids == [CHROME]


def test_stuck_dictation_flag_expires():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, during_dictation=True)
    core.dictation_started()
    core.step()
    assert core.paused == [CHROME]
    clock.t += MP.DICTATION_MAX_S
    run_until_resumed(core, clock)
    assert ctl.played_ids == [CHROME]


def test_holders_are_deduplicated_case_insensitive():
    core, mic, _, _ = make(Src(CHROME), holders=[(1, "Teams"), (2, "teams"), (3, "Contoso")])
    core.step()
    assert core.holders == ("Teams", "Contoso")


def test_disable_on_the_fly_resumes_and_then_does_nothing():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, holders=[TEAMS])
    core.step()
    assert core.paused == [CHROME]
    core.configure(enabled=False)
    assert core.needs_step()  # zostało coś do wznowienia
    core.step()
    assert ctl.played_ids == [CHROME] and core.paused == [] and core.state == MP.IDLE
    assert core.status().state == "disabled" and core.status().text() == "wyłączone"
    assert not core.needs_step()
    mic_calls, ctl_calls = mic.calls, ctl.wasapi_calls()
    for _ in range(5):
        clock.t += 1
        core.step()
    assert mic.calls == mic_calls and ctl.wasapi_calls() == ctl_calls


def test_disabled_from_start_makes_no_calls():
    core, mic, ctl, _ = make(Src(CHROME), holders=[TEAMS], enabled=False)
    for _ in range(3):
        core.step()
    assert mic.calls == 0 and ctl.wasapi_calls() == 0 and core.status().state == "disabled"


def test_missing_winrt_means_unavailable_and_zero_actions(caplog):
    core, mic, ctl, _ = make(Src(CHROME), holders=[TEAMS], probe_reason="brak pakietu winrt-Windows.Media.Control")
    with caplog.at_level(logging.INFO, logger=MP.log.name):
        assert core.available() is False
        for _ in range(5):
            core.step()
        st = core.status()
    assert (st.state, st.reason) == ("unavailable", "brak pakietu winrt-Windows.Media.Control")
    assert st.text().startswith("niedostępne: ")
    assert mic.calls == 0 and ctl.wasapi_calls() == 0 and not core.needs_step()
    assert len(caplog.records) == 1  # jedna linia w logu


def test_system_without_media_sessions_is_unavailable():
    core, mic, ctl, _ = make(Src(CHROME), holders=[TEAMS], open_error=OSError("klasa niezarejestrowana"))
    core.step()
    core.step()
    assert core.available() is False and "klasa niezarejestrowana" in core.status().reason
    assert ctl.calls["open"] == 1 and ctl.calls["pause"] == 0 and mic.calls == 0


def test_source_errors_are_logged_once_and_cycle_survives(caplog):
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome)
    mic.error = OSError("COM padł")
    with caplog.at_level(logging.WARNING, logger=MP.log.name):
        for _ in range(5):
            core.step()
            clock.t += MP.POLL_S
    assert sum("błąd źródła" in r.getMessage() for r in caplog.records) == 1
    mic.error, mic.holders = None, [TEAMS]
    ctl.sessions_error = OSError("menedżer zgubiony")
    core.step()
    assert core.state == MP.ACTIVE and core.paused == []
    ctl.sessions_error = None
    core.step()  # następny obieg: odtwarzanie z ACTIVE też łapane
    assert core.paused == [CHROME]


def test_watchdog_resumes_and_waits_for_free_mic():
    chrome = Src(CHROME)
    core, mic, ctl, clock = make(chrome, holders=[TEAMS])
    core.step()
    clock.t += MP.MAX_PAUSE_HOLD_S
    core.step()
    assert ctl.played_ids == [CHROME] and core.state == MP.SUPPRESSED
    core.step()
    assert ctl.calls["pause"] == 1  # martwy uchwyt nadal „zajęty”: nie pauzujemy od nowa
    mic.holders = []
    core.step()
    mic.holders = [TEAMS]
    core.step()
    assert ctl.calls["pause"] == 2


def test_shutdown_resumes_own_pauses_and_closes():
    chrome = Src(CHROME)
    core, _, ctl, _ = make(chrome, holders=[TEAMS])
    core.step()
    core.shutdown()
    assert ctl.played_ids == [CHROME] and ctl.calls["close"] == 1 and core.paused == []


@pytest.mark.parametrize("n, word", [(1, "źródło"), (2, "źródła"), (4, "źródła"), (5, "źródeł"), (12, "źródeł"),
                                     (22, "źródła")])
def test_status_text_plural(n, word):
    assert MP.MediaPauseStatus("paused", paused=n).text() == f"zapauzowano {n} {word}"


@pytest.mark.parametrize("value, expected", [(None, ()), ("obs", ("obs",)), (["a", " ", "", 3, " b "], ("a", "b"))])
def test_normalize_apps(value, expected):
    assert MP.normalize_apps(value) == expected


@pytest.mark.parametrize("path, name", [
    ("C:\\Program Files\\WindowsApps\\Contoso.Chat_1.0.0.0_x64__abc123\\app\\chat.exe", "Contoso.Chat"),
    ("C:\\Program Files\\Example Messenger\\Messenger.EXE", "Messenger"),
    ("D:/apps/recorder", "recorder"),
    ("", ""),
])
def test_holder_name_from_path(path, name):
    assert MP.holder_name_from_path(path) == name


# ----------------------------------------------------------------------------- wątek


def _wait_until(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def _thread_alive():
    return any(th.name == "media-pause" and th.is_alive() for th in threading.enumerate())


def test_thread_wakes_on_configure_pauses_and_stop_resumes():
    chrome = Src(CHROME)
    mic, ctl = FakeMic(TEAMS), FakeController(chrome)
    mp = MP.MediaPause(mic, ctl, com_scope=nullcontext, poll_s=0.01)
    mp.start()
    try:
        time.sleep(0.05)
        assert mic.calls == 0 and ctl.wasapi_calls() == 0  # wyłączony śpi na zdarzeniu
        mp.configure(enabled=True)
        assert _wait_until(lambda: ctl.paused_ids == [CHROME])
        assert mp.status().state == "paused" and mp.available()
    finally:
        mp.stop()
    assert ctl.played_ids == [CHROME] and ctl.calls["close"] == 1
    assert not _thread_alive()


def test_thread_disable_on_the_fly_resumes():
    chrome = Src(CHROME)
    mic, ctl = FakeMic(TEAMS), FakeController(chrome)
    mp = MP.MediaPause(mic, ctl, com_scope=nullcontext, poll_s=0.01, enabled=True)
    mp.start()
    try:
        assert _wait_until(lambda: ctl.paused_ids == [CHROME])
        mp.configure(enabled=False)
        assert _wait_until(lambda: ctl.played_ids == [CHROME])
        time.sleep(0.05)
        calls = mic.calls
        time.sleep(0.05)
        assert mic.calls == calls  # wyłączony: żadnych odczytów mikrofonu
    finally:
        mp.stop()


def test_thread_dictation_api():
    chrome = Src(CHROME)
    mic, ctl = FakeMic(), FakeController(chrome)
    mp = MP.MediaPause(mic, ctl, com_scope=nullcontext, poll_s=0.01, enabled=True, during_dictation=True)
    mp.set_own_pids([1])
    mp.start()
    try:
        mp.dictation_started()
        assert _wait_until(lambda: ctl.paused_ids == [CHROME])
        mp.dictation_stopped()
    finally:
        mp.stop()
    assert ctl.played_ids == [CHROME]


def test_thread_survives_source_error_and_unexpected_step_error():
    chrome = Src(CHROME)
    mic, ctl = FakeMic(TEAMS), FakeController(chrome)
    mic.error = OSError("COM padł")
    mp = MP.MediaPause(mic, ctl, com_scope=nullcontext, poll_s=0.01, enabled=True)
    real_step, boom = mp.core.step, []

    def step():
        if not boom:
            boom.append(1)
            raise RuntimeError("niespodziewany")
        real_step()

    mp.core.step = step
    mp.start()
    try:
        assert _wait_until(lambda: mic.calls >= 3)
        mic.error = None
        assert _wait_until(lambda: ctl.paused_ids == [CHROME])
        assert _thread_alive()
    finally:
        mp.stop()


def test_thread_unavailable_does_nothing():
    mic, ctl = FakeMic(TEAMS), FakeController(Src(CHROME), probe_reason="tylko Windows")
    mp = MP.MediaPause(mic, ctl, com_scope=nullcontext, poll_s=0.01, enabled=True)
    mp.start()
    try:
        time.sleep(0.05)
        assert mp.available() is False and mp.status().state == "unavailable"
    finally:
        mp.stop()
    assert mic.calls == 0 and ctl.wasapi_calls() == 0


# ----------------------------------------------------------------------------- warstwa Windows (bez prawdziwych sesji)


def test_winrt_probe_reports_missing_package(monkeypatch):
    from importlib import metadata

    def version(name):
        if name == "winrt-Windows.Media.Control":
            raise metadata.PackageNotFoundError(name)
        return "3.0"

    monkeypatch.setattr(MP.sys, "platform", "win32")
    monkeypatch.setattr(metadata, "version", version)
    assert MP.WinrtMediaController().probe() == "brak pakietu winrt-Windows.Media.Control"
    monkeypatch.setattr(MP.sys, "platform", "linux")
    assert MP.WinrtMediaController().probe() == "tylko Windows"


def test_wasapi_source_maps_names_and_times_out():
    sessions = [MP.CaptureSession(10, 1, False), MP.CaptureSession(11, 1, False)]
    names = {10: "Teams", 11: None}  # 11: proces już nie żyje
    src = MP.WasapiMicSource(enumerate_fn=lambda active_only: sessions, name_fn=names.get, com_scope=nullcontext)
    assert src() == [(10, "Teams")]

    gate = threading.Event()

    def hang(active_only):
        gate.wait(5)
        return []

    slow = MP.WasapiMicSource(timeout_s=0.05, enumerate_fn=hang, name_fn=names.get, com_scope=nullcontext)
    try:
        with pytest.raises(TimeoutError):
            slow()
        with pytest.raises(TimeoutError):
            slow()  # drugi odczyt czeka na ten sam zawieszony wątek
        assert sum(th.name == "media-pause-wasapi" and th.is_alive() for th in threading.enumerate()) == 1
    finally:
        gate.set()


def test_wasapi_source_propagates_enumeration_error():
    def fail(active_only):
        raise OSError("brak urządzeń")

    src = MP.WasapiMicSource(enumerate_fn=fail, name_fn=str, com_scope=nullcontext)
    with pytest.raises(OSError):
        src()


def _fake_session_control(state: int, system_hr: int, pid: int, pid_hr: int = 0):
    """Atrapa IAudioSessionControl2 w pamięci: tablica metod z funkcjami Pythona pod indeksami z modułu."""
    import ctypes

    HR = ctypes.HRESULT
    get_state_t = ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))
    is_sys_t = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)
    get_pid_t = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))

    def get_state(_self, out):
        out[0] = state
        return 0

    def get_pid(_self, out):
        out[0] = pid
        return pid_hr

    funcs = [get_state_t(get_state), is_sys_t(lambda _self: system_hr), get_pid_t(get_pid)]
    vtbl = (ctypes.c_void_p * 20)()
    vtbl[MP._CTL_GET_STATE] = ctypes.cast(funcs[0], ctypes.c_void_p)
    vtbl[MP._CTL2_IS_SYSTEM_SOUNDS] = ctypes.cast(funcs[1], ctypes.c_void_p)
    vtbl[MP._CTL2_GET_PROCESS_ID] = ctypes.cast(funcs[2], ctypes.c_void_p)
    obj = ctypes.c_void_p(ctypes.addressof(vtbl))
    keep = (funcs, vtbl, obj)
    return ctypes.c_void_p(ctypes.addressof(obj)), keep


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes COM tylko na Windows")
def test_read_session_uses_vtable_indices():
    ptr, _keep = _fake_session_control(state=1, system_hr=1, pid=4321)
    assert MP._read_session(ptr) == MP.CaptureSession(4321, 1, False)
    ptr, _keep2 = _fake_session_control(state=0, system_hr=0, pid=0)
    assert MP._read_session(ptr) == MP.CaptureSession(0, 0, True)
    ptr, _keep3 = _fake_session_control(state=1, system_hr=1, pid=77, pid_hr=0x08890010)  # wiele procesów
    assert MP._read_session(ptr).pid == 77


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes tylko na Windows")
def test_process_holder_name_for_own_process_and_missing_pid():
    import os

    assert MP.process_holder_name(0) is None
    name = MP.process_holder_name(os.getpid())
    assert name and name.lower().startswith("python")


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes COM tylko na Windows")
def test_guid_layout():
    g = MP._guid(MP._IID_IAUDIO_SESSION_CONTROL2)
    assert (g.Data1, g.Data2, g.Data3, bytes(g.Data4)) == (0xBFB7FF88, 0x7239, 0x4FC9, bytes.fromhex("8FA207C950BE9C6D"))
