"""Strażnik głośności mikrofonu bez Windowsa: MicGuard i MicGuardThread na atrapach „końca” i zegara, ustawienia,
panel i spięcie z App. Warstwa Windows tylko na win32 i bez prawdziwej głośności (atrapa obiektu COM w pamięci);
prawdziwy mikrofon sprawdza bench/mic_guard_check.py."""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
import tomllib
from collections import deque
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

import clicktospeak as A
import cts_config as C
import cts_micguard as M
import cts_settings as S


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeEndpoint:
    def __init__(self, level: float, device_id: str = "mic-a"):
        self.level = level
        self.device_id = device_id
        self.sets: list[float] = []
        self.closed = False
        self.fail_get = False

    def get_level(self) -> float:
        if self.fail_get:
            raise OSError("urządzenie zniknęło")
        return self.level

    def set_level(self, x: float) -> None:
        self.sets.append(x)
        self.level = x

    def close(self) -> None:
        self.closed = True


class Acquirer:
    """Kolejne „końce” przy każdym pozyskaniu; wyjątek z listy = nieudane pozyskanie (brak mikrofonu)."""

    def __init__(self, *items):
        self.items = list(items)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        item = self.items.pop(0) if len(self.items) > 1 else self.items[0]
        if isinstance(item, Exception):
            raise item
        return item


def make(level=0.95, enabled=True, target=95, clock=None):
    ep = FakeEndpoint(level)
    acq = Acquirer(ep)
    g = M.MicGuard(enabled, target, acq, clock or Clock())
    return g, ep, acq


# ----------------------------------------------------------------------------- czysta logika


def test_drop_95_to_89_is_restored_to_95():
    g, ep, _ = make(level=0.95)
    assert g.step() is False and ep.sets == []
    ep.level = 0.89
    assert g.step() is True
    assert ep.sets == [pytest.approx(0.95)] and g.restores == 1


def test_disabled_guard_changes_nothing_and_does_not_acquire():
    g, ep, acq = make(level=0.80, enabled=False)
    for _ in range(5):
        assert g.step() is False
    assert ep.sets == [] and acq.calls == 0  # wyłączony: zero wywołań urządzenia


def test_raise_above_target_stays():
    g, ep, _ = make(level=1.0, target=95)
    assert g.step() is False and ep.sets == []


def test_tolerance_one_point():
    g, ep, _ = make(level=0.9405, target=95)  # 94,05: zaokrąglenie skali, nie ściszenie
    assert g.step() is False and ep.sets == []
    ep.level = 0.938
    assert g.step() is True


def test_target_change_on_the_fly_and_disable_enable():
    g, ep, _ = make(level=0.89, target=95)
    g.configure(level=80)
    assert g.step() is False  # 89 > 80: nic do przywracania
    g.configure(level=92)
    assert g.step() is True and ep.sets[-1] == pytest.approx(0.92)
    g.configure(enabled=False)
    ep.level = 0.50
    assert g.step() is False and ep.level == 0.50
    g.configure(enabled=True)
    assert g.step() is True and ep.level == pytest.approx(0.92)


def test_endpoint_error_reacquires_and_keeps_working(caplog):
    first, second = FakeEndpoint(0.95, "mic-a"), FakeEndpoint(0.80, "mic-a")
    acq = Acquirer(first, second)
    g = M.MicGuard(True, 95, acq, Clock())
    assert g.step() is False
    first.fail_get = True
    with caplog.at_level(logging.WARNING, logger=M.log.name):
        assert g.step() is False  # błąd odczytu nie wychodzi poza step
        assert g.step() is True  # następny obieg: nowe urządzenie i przywrócenie
    assert first.closed and acq.calls == 2 and second.sets == [pytest.approx(0.95)]
    assert sum("błąd" in r.getMessage() for r in caplog.records) == 1


def test_missing_microphone_is_retried_without_flooding_the_log(caplog):
    ep = FakeEndpoint(0.70)
    acq = Acquirer(OSError("brak mikrofonu"), OSError("brak mikrofonu"), OSError("brak mikrofonu"), ep)
    g = M.MicGuard(True, 95, acq, Clock())
    with caplog.at_level(logging.INFO, logger=M.log.name):
        assert [g.step() for _ in range(4)] == [False, False, False, True]
    msgs = [r.getMessage() for r in caplog.records]
    assert sum("błąd" in m for m in msgs) == 1 and any("znowu dostępny" in m for m in msgs)


def test_periodic_reacquire_logs_device_change(caplog):
    clock = Clock()
    a, b = FakeEndpoint(0.95, "mic-a"), FakeEndpoint(0.95, "mic-b")
    acq = Acquirer(a, b)
    g = M.MicGuard(True, 95, acq, clock)
    g.step()
    clock.t += M.REACQUIRE_S - 0.1
    g.step()
    assert acq.calls == 1
    clock.t += 0.2
    with caplog.at_level(logging.INFO, logger=M.log.name):
        g.step()
    assert acq.calls == 2 and a.closed
    assert [r.getMessage() for r in caplog.records] == ["mic-guard: zmiana domyślnego mikrofonu"]


def test_restore_log_is_rate_limited(caplog):
    clock = Clock()
    g, ep, _ = make(level=0.95, clock=clock)
    with caplog.at_level(logging.INFO, logger=M.log.name):
        for _ in range(4):  # inna aplikacja ścisza w pętli co 0,3 s
            ep.level = 0.89
            assert g.step() is True
            clock.t += M.POLL_S
        clock.t += M.LOG_MIN_INTERVAL_S
        ep.level = 0.83
        g.step()
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs == ["mic-guard: 89 -> 95", "mic-guard: 83 -> 95"]
    assert g.restores == 5  # przywraca za każdym razem, ogranicza tylko wpisy


@pytest.mark.parametrize("value, expected", [(95, 95), (150, 100), (-5, 0), ("80", 80), (72.9, 72),
                                             (True, 95), ("bzdura", 95), (None, 95), (float("inf"), 95)])
def test_normalize_level_clamps_and_rejects(value, expected):
    assert M.normalize_level(value) == expected


def test_guard_clamps_target():
    g, ep, _ = make(level=0.95, target=150)
    assert g.level == 100
    assert g.step() is True and ep.sets == [pytest.approx(1.0)]
    g.configure(level=-20)
    assert g.level == 0


# ----------------------------------------------------------------------------- wątek


def _wait_until(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_thread_restores_wakes_on_configure_and_stops():
    ep = FakeEndpoint(0.80)
    acq = Acquirer(ep)
    g = M.MicGuard(False, 95, acq)
    t = M.MicGuardThread(g, com_scope=nullcontext, poll_s=0.01)
    t.start()
    try:
        time.sleep(0.05)
        assert acq.calls == 0  # wyłączony śpi na zdarzeniu
        t.configure(enabled=True)
        assert _wait_until(lambda: ep.sets == [pytest.approx(0.95)])
        t.configure(enabled=False)
        assert _wait_until(lambda: ep.closed)  # wyłączenie zwalnia urządzenie na wątku strażnika
    finally:
        t.stop()
    assert not any(th.name == "mic-guard" and th.is_alive() for th in threading.enumerate())


def test_thread_survives_unexpected_error_in_step():
    calls = []

    class Boom(M.MicGuard):
        def step(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("niespodziewany")
            return False

    t = M.MicGuardThread(Boom(True, 95, Acquirer(FakeEndpoint(0.95))), com_scope=nullcontext, poll_s=0.01)
    t.start()
    try:
        assert _wait_until(lambda: len(calls) >= 3)
    finally:
        t.stop()


# ----------------------------------------------------------------------------- ustawienia i panel


def test_config_keys_in_defaults_and_example():
    assert C.DEFAULTS["audio"]["mic_guard"] is False
    assert C.DEFAULTS["audio"]["mic_guard_level"] == 95
    example = tomllib.loads((Path(C.__file__).parent / "config.example.toml").read_text(encoding="utf-8"))
    assert example["audio"]["mic_guard"] is False and example["audio"]["mic_guard_level"] == 95


def test_load_state_reads_config_then_state_json(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    st = C.load_state(C._merge(C.DEFAULTS, {"audio": {"mic_guard": True, "mic_guard_level": 120}}))
    assert st["mic_guard"] is True and st["mic_guard_level"] == 100
    (tmp_path / "state.json").write_text(json.dumps({"mic_guard": False, "mic_guard_level": "bzdura"}), encoding="utf-8")
    st = C.load_state(C._merge(C.DEFAULTS, {"audio": {"mic_guard": True, "mic_guard_level": 80}}))
    assert st["mic_guard"] is False and st["mic_guard_level"] == 95


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "APP_DIR", tmp_path)
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    cfg = C._merge(C.DEFAULTS, {})
    state = C.load_state(cfg)
    return SimpleNamespace(cfg=cfg, state=state, dir=tmp_path, model=S.SettingsModel(cfg, state))


def test_settings_model_toggle_and_level(env):
    m = env.model
    assert m.general()["mic_guard"] is False and m.general()["mic_guard_level"] == 95
    values = {**m.general(), "mic_guard": True, "mic_guard_level": "90"}  # pole Tk oddaje tekst
    assert m.validate(values) == []
    changes = m.diff(values)
    assert {(c.key, c.new) for c in changes} == {("mic_guard", True), ("mic_guard_level", 90)}
    assert not any(c.reload for c in changes)  # bez przeładowania modelu
    actions = m.actions(changes)
    assert ("toggle_mic_guard", ()) in actions and ("set_mic_guard_level", (90,)) in actions


@pytest.mark.parametrize("bad", ["", "abc", "101", "-1", "9.5"])
def test_settings_model_rejects_bad_level(env, bad, ui_lang):
    values = {**env.model.general(), "mic_guard_level": bad}
    prefix = {"en": "microphone volume:", "pl": "głośność mikrofonu:"}[ui_lang]
    assert any(e.startswith(prefix) for e in env.model.validate(values))
    assert env.model.diff(values) == []


class FakeGuardThread:
    def __init__(self):
        self.configs = []

    def configure(self, enabled=None, level=None):
        self.configs.append((enabled, level))


@pytest.fixture
def app(env):
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg, a.state, a.persist_state, a.icon = env.cfg, env.state, True, None
    a.recording, a.inflight, a.pending, a._chunk_stop = False, 0, deque(), None
    a.micguard = FakeGuardThread()
    a.env = env
    return a


def test_app_applies_panel_changes_to_guard_without_restart(app):
    model = S.SettingsModel(app.cfg, app.state)
    assert app.apply_settings(model.diff({**model.general(), "mic_guard": True, "mic_guard_level": "88"})) is True
    assert app.state["mic_guard"] is True and app.state["mic_guard_level"] == 88
    assert (True, None) in app.micguard.configs and (None, 88) in app.micguard.configs
    saved = json.loads((app.env.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["mic_guard"] is True and saved["mic_guard_level"] == 88


# ----------------------------------------------------------------------------- warstwa Windows (bez prawdziwej głośności)


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes COM tylko na Windows")
def test_win_endpoint_calls_vtable_and_releases():
    """Atrapa obiektu COM w pamięci (tablica metod z funkcjami Pythona): sprawdza indeksy metod, typy argumentów
    i Release bez dotykania prawdziwego mikrofonu."""
    import ctypes

    calls = {"set": [], "release": 0}
    HR = ctypes.HRESULT
    release_t = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    get_t = ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float))
    set_t = ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, ctypes.c_float, ctypes.c_void_p)

    def release(_self):
        calls["release"] += 1
        return 0

    def get(_self, out):
        out[0] = 0.89
        return 0

    def set_(_self, value, ctx):
        calls["set"].append((round(value, 4), ctx))
        return 0

    funcs = [release_t(release), get_t(get), set_t(set_)]
    vtbl = (ctypes.c_void_p * 12)()
    vtbl[M._RELEASE] = ctypes.cast(funcs[0], ctypes.c_void_p)
    vtbl[M._VOLUME_GET_MASTER_SCALAR] = ctypes.cast(funcs[1], ctypes.c_void_p)
    vtbl[M._VOLUME_SET_MASTER_SCALAR] = ctypes.cast(funcs[2], ctypes.c_void_p)
    obj = ctypes.c_void_p(ctypes.addressof(vtbl))  # pierwsze pole obiektu COM = wskaźnik na tablicę metod
    ep = M.WinEndpoint(ctypes.c_void_p(ctypes.addressof(obj)), "atrapa")
    assert ep.get_level() == pytest.approx(0.89)
    ep.set_level(1.5)  # przycięte do 1.0
    assert calls["set"] == [(1.0, None)]
    ep.close()
    ep.close()  # drugie zamknięcie nic nie robi
    assert calls["release"] == 1


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes COM tylko na Windows")
def test_win_endpoint_failed_hresult_raises_oserror():
    import ctypes

    get_t = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float))
    fn = get_t(lambda _self, out: -2147023728)  # 0x80070490 E_NOTFOUND
    vtbl = (ctypes.c_void_p * 12)()
    vtbl[M._VOLUME_GET_MASTER_SCALAR] = ctypes.cast(fn, ctypes.c_void_p)
    obj = ctypes.c_void_p(ctypes.addressof(vtbl))
    ep = M.WinEndpoint(ctypes.c_void_p(ctypes.addressof(obj)))
    with pytest.raises(OSError):
        ep.get_level()


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes COM tylko na Windows")
def test_guid_layout():
    g = M._guid(M._IID_IAUDIO_ENDPOINT_VOLUME)
    assert (g.Data1, g.Data2, g.Data3, bytes(g.Data4)) == (0x5CDF2C82, 0x841E, 0x4546, bytes.fromhex("97220CF74078229A"))
