"""Zwalnianie karty po bezczynności: IdleUnloader na zegarze wirtualnym i App bez Tk (atrapa WorkerManager)."""
from __future__ import annotations

import json
import logging
import sys
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import FakeMediaPause

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_idle as I  # noqa: E402

MIN = 60.0


# ----------------------------------------------------------------------------- czysta logika


def test_due_after_n_minutes_without_touch():
    u = I.IdleUnloader(10, now=0.0)
    assert not u.due(10 * MIN - 1)
    assert u.due(10 * MIN)


def test_touch_resets_and_zero_means_never():
    u = I.IdleUnloader(10, now=0.0)
    u.touch(9 * MIN)
    assert not u.due(15 * MIN) and u.due(19 * MIN)
    assert not I.IdleUnloader(0, now=0.0).due(10_000 * MIN)


def test_busy_blocks_and_restarts_the_count():
    u = I.IdleUnloader(10, now=0.0)
    assert not u.due(30 * MIN, busy=True)  # długa praca: nie zwalniamy
    assert not u.due(35 * MIN) and u.due(40 * MIN)  # licznik od końca pracy


def test_set_minutes_counts_from_now_and_normalizes():
    u = I.IdleUnloader(0, now=0.0)
    u.set_minutes(20, now=100 * MIN)
    assert u.minutes == 20 and not u.due(110 * MIN) and u.due(120 * MIN)
    assert I.normalize_minutes("x", 5) == 5 and I.normalize_minutes(-3) == 0 and I.normalize_minutes("10") == 10


def test_normalize_rejects_bool_and_reports_junk():
    seen = []
    assert I.normalize_minutes(True, warn=seen.append) == 0  # `true` w TOML nie znaczy „po 1 min”
    assert I.normalize_minutes("bzdura", warn=seen.append) == 0 and I.normalize_minutes(-5, warn=seen.append) == 0
    assert I.normalize_minutes(20, warn=seen.append) == 20 and I.normalize_minutes(0, warn=seen.append) == 0
    assert seen == [True, "bzdura", -5]
    seen.clear()
    assert I.normalize_minutes(float("inf"), warn=seen.append) == 0 and seen == [float("inf")]  # TOML `inf`
    cut = []
    assert I.normalize_minutes(12.5, warn=seen.append, truncated=lambda v, m: cut.append((v, m))) == 12
    assert cut == [(12.5, 12)] and len(seen) == 1  # ułamek: osobny komunikat, nie „odrzucone”
    assert I.normalize_minutes(10.0, warn=seen.append, truncated=lambda v, m: cut.append((v, m))) == 10
    assert len(cut) == 1 and len(seen) == 1  # 10.0 bez ostrzeżenia


MENU_LABELS = {
    "en": (["Never", "After 10 min", "After 20 min", "After 60 min"],
           "Free GPU when idle: never", "Free GPU when idle: after 20 min"),
    "pl": (["Nigdy", "Po 10 min", "Po 20 min", "Po 60 min"],
           "Zwalniaj GPU po bezczynności: nigdy", "Zwalniaj GPU po bezczynności: po 20 min"),
}


def test_menu_items_and_label(ui_lang):
    items, never, after20 = MENU_LABELS[ui_lang]
    assert I.menu_minutes(20) == [0, 10, 20, 60]
    assert I.menu_minutes(5) == [0, 5, 10, 20, 60]  # wartość spoza listy z config.toml widoczna w podmenu
    assert [I.item_label(m) for m in I.menu_minutes(0)] == items
    assert I.menu_label(0) == never
    assert I.menu_label(20) == after20


# ----------------------------------------------------------------------------- proces główny bez Tk


class FakeWorker:
    def __init__(self):
        self.pid, self.state, self.info, self.stops = 3, "ready", {"device": "cuda", "model": "large-v3"}, 0
        self.correction_loaded = False  # przełącznik korekty: App porównuje go ze stanem po „ready”

    def stop(self):
        self.stops += 1
        self.state = "off"

    def start(self, key, **kw):
        self.state = "loading"
        self.correction_loaded = bool(kw.get("correction_on_start", False))


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def app(monkeypatch, tmp_path):
    clock = Clock()
    monkeypatch.setattr(A.time, "monotonic", clock)
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg = C._merge(C.DEFAULTS, {})
    a.state = {"model": "large-v3", "gpu_loaded": True, "unload_after_minutes": 10, "language_mode": "auto"}
    a.persist_state, a.icon = True, None
    a.live = SimpleNamespace(hide=lambda: None)
    a.window = SimpleNamespace(show=lambda text, meta="", alt_text=None: None)
    a.worker, a.mediapause = FakeWorker(), FakeMediaPause()
    a.pending, a.inflight, a.recording, a._live = deque(), 0, False, None
    a.idle = I.IdleUnloader(10, clock())
    a.watch = A.cts_watchdog.Watchdog(45, 16000)  # strażnik: _on_worker i _unload_model go dotykają
    a._chunks = a._chunk_stop = None  # tryb kawałków: bez sesji, chyba że test ją ustawi
    a._start_failures, a._ready_pids, a._fatal_pids = 0, set(), set()
    a._notify = lambda message: None
    a.clock = clock
    return a


def _still_loaded_after(app, minutes):
    app.clock.t += minutes * MIN
    app._check_idle()
    return app.worker.stops == 0


def test_due_unloads_through_gpu_path_and_saves_state(app, tmp_path):
    app.clock.t += 10 * MIN
    app._check_idle()
    assert app.worker.stops == 1 and app.state["gpu_loaded"] is False
    assert json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["gpu_loaded"] is False
    app.clock.t += 60 * MIN
    app._check_idle()
    assert app.worker.stops == 1  # model już zwolniony: drugi raz nic


@pytest.mark.parametrize("busy", ["recording", "inflight", "pending", "live", "chunk_stop"])
def test_no_unload_while_busy(app, busy):
    if busy == "recording":
        app.recording = True
    elif busy == "inflight":
        app.inflight = 1
    elif busy == "pending":
        app.pending.append(([0.1], "pl", None))
    elif busy == "live":
        app._live = {"id": 1}
    else:
        app._chunk_stop = {"session": object()}  # nagranie czeka na ostatni skan kawałka
    app.clock.t += 60 * MIN
    app._check_idle()
    assert app.worker.stops == 0


def test_unload_aborts_chunk_session(app):
    # sesja kawałków żyje w zatrzymywanym procesie; 'exited' przyjdzie ze starego pid i zostanie pominięte
    aborted = []
    app._chunks = SimpleNamespace(abort=aborted.append)
    app._unload_model()
    assert app.worker.stops == 1 and aborted == ["model wyładowany"]


def test_zero_minutes_never_unloads(app):
    app.set_unload_minutes(0)
    app.clock.t += 10_000 * MIN
    app._check_idle()
    assert app.worker.stops == 0 and app.state["unload_after_minutes"] == 0


def test_dictation_result_touches_the_counter(app):
    app.clock.t += 9 * MIN
    app._on_worker({"_pid": app.worker.pid, "event": "result", "text": "", "language": "pl"})  # „(nie rozpoznano mowy)”
    assert _still_loaded_after(app, 9)


def test_recording_start_touches_the_counter(app):
    app.recorder = SimpleNamespace(start=lambda: None)
    app.hotkeys, app._live_start, app._refresh_icon = {}, lambda: None, lambda: None
    app.clock.t += 9 * MIN
    app._start_recording(0.0, 0xA5)
    app.recording = False  # nagranie skończone bez wyniku (np. za krótkie)
    assert _still_loaded_after(app, 9)


def test_manual_load_touches_the_counter(app):
    app.worker.state = "off"
    app.clock.t += 60 * MIN
    app.toggle_gpu()  # „Załaduj model”
    app.worker.state = "ready"  # bez zdarzenia `ready`, które też zeruje licznik
    assert _still_loaded_after(app, 9)


def test_ready_event_touches_the_counter(app):
    app.worker.state = "loading"  # np. po zmianie modelu
    app.clock.t += 60 * MIN
    app._on_worker({"_pid": app.worker.pid, "event": "ready", "device": "cuda", "model": "large-v3"})
    app.worker.state = "ready"  # jawnie: _check_idle działa tylko przy gotowym modelu
    assert _still_loaded_after(app, 9)


def test_no_unload_while_model_is_loading(app):
    app.worker.state = "loading"
    assert _still_loaded_after(app, 60)


def test_manual_and_idle_unload_both_call_unload_model(app, monkeypatch):
    calls = []
    real = app._unload_model
    monkeypatch.setattr(app, "_unload_model", lambda: calls.append(1) or real())
    app.pending.append(([0.1], "pl", None))
    app.inflight = 1
    app.toggle_gpu()  # „Zwolnij GPU”
    assert calls == [1] and not app.pending and app.inflight == 0 and app.state["gpu_loaded"] is False
    app.worker.state = "ready"
    app.clock.t += 10 * MIN
    app._check_idle()
    assert calls == [1, 1] and app.worker.stops == 2


@pytest.mark.parametrize("clears_info", [False, True])
@pytest.mark.parametrize("device, suffix", [("cuda", " (GPU wolne)"), ("cpu", "")])
def test_idle_log_mentions_gpu_only_on_cuda(app, caplog, device, suffix, clears_info):
    app.worker.info["device"] = device
    if clears_info:  # wpis nie może zależeć od tego, czy stop() zostawia info (dziś zostawia)
        real_stop = app.worker.stop
        app.worker.stop = lambda: (real_stop(), setattr(app.worker, "info", {}))
    app.clock.t += 10 * MIN
    with caplog.at_level(logging.INFO, logger=A.log.name):
        app._check_idle()
    assert f"model zwolniony po 10 min bezczynności{suffix}" in [r.getMessage() for r in caplog.records]


def test_state_and_config_keys(tmp_path, monkeypatch):
    assert C.DEFAULTS["model"]["unload_after_minutes"] == 0
    import tomllib

    example = tomllib.loads((Path(C.__file__).parent / "config.example.toml").read_text(encoding="utf-8"))
    assert example["model"]["unload_after_minutes"] == 0
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    assert C.load_state(C._merge(C.DEFAULTS, {"model": {"unload_after_minutes": 20}}))["unload_after_minutes"] == 20
    (tmp_path / "state.json").write_text(json.dumps({"unload_after_minutes": "bzdura"}), encoding="utf-8")
    assert C.load_state(C._merge(C.DEFAULTS, {}))["unload_after_minutes"] == 0
    (tmp_path / "state.json").write_text(json.dumps({"unload_after_minutes": 60}), encoding="utf-8")
    assert C.load_state(C._merge(C.DEFAULTS, {}))["unload_after_minutes"] == 60


def test_load_state_rejects_bool_and_warns(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    with caplog.at_level(logging.WARNING, logger="cts.config"):
        assert C.load_state(C._merge(C.DEFAULTS, {"model": {"unload_after_minutes": True}}))["unload_after_minutes"] == 0
    assert any("config.toml" in r.getMessage() for r in caplog.records)
    caplog.clear()
    (tmp_path / "state.json").write_text(json.dumps({"unload_after_minutes": "bzdura"}), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="cts.config"):
        assert C.load_state(C._merge(C.DEFAULTS, {}))["unload_after_minutes"] == 0
    assert any("state.json" in r.getMessage() for r in caplog.records)
    # śmieć w state.json daje 0 (wyłączone), a nie wartość z config.toml: state.json już nadpisał wartość startową
    assert C.load_state(C._merge(C.DEFAULTS, {"model": {"unload_after_minutes": 20}}))["unload_after_minutes"] == 0
    caplog.clear()
    (tmp_path / "state.json").write_text(json.dumps({"unload_after_minutes": 12.5}), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="cts.config"):
        assert C.load_state(C._merge(C.DEFAULTS, {}))["unload_after_minutes"] == 12
    msgs = [r.getMessage() for r in caplog.records]
    assert any("obcięto do 12" in m for m in msgs) and not any("przyjmuję 0" in m for m in msgs)
