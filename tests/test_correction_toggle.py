"""Przełącznik korekty AI ładuje i zwalnia model: komenda `correction` w procesie modelu (atrapa cts_correct.Corrector),
wstępne ładowanie według stanu przełącznika, proces główny bez Tk. Bez GPU i bez llama.cpp."""
from __future__ import annotations

import logging
import queue
import re
import sys
from collections import deque
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_worker as W  # noqa: E402

log = logging.getLogger("test")
REAL_VRAM_USED_MB = W._vram_used_mb


class FakeCorrector:
    instances: list = []
    fail = None

    def __init__(self, cfg):
        self.cfg, self.loaded, self.closed = cfg, [], 0
        FakeCorrector.instances.append(self)

    def backend(self, name):
        if FakeCorrector.fail:
            raise RuntimeError(FakeCorrector.fail)
        self.loaded.append(name)

    def close(self):
        self.closed += 1


@pytest.fixture(autouse=True)
def fake_correct(monkeypatch):
    mod = ModuleType("cts_correct")
    mod.Corrector = FakeCorrector
    monkeypatch.setitem(sys.modules, "cts_correct", mod)
    monkeypatch.setattr(W, "_CORRECTOR", None)
    monkeypatch.setattr(W, "_vram_used_mb", lambda: 1600)
    FakeCorrector.instances, FakeCorrector.fail = [], None
    yield


CFG = {"correction": {"backend": "llama_cpp", "enabled": False}}


# ----------------------------------------------------------------------------- proces modelu


def test_enable_loads_backend_and_answers():
    res = W._set_correction(True, CFG, log)
    assert set(res) == {"event", "enabled", "seconds", "error"}
    assert res["event"] == "correction" and res["enabled"] is True and res["error"] is None
    assert isinstance(res["seconds"], float) and res["seconds"] >= 0
    assert FakeCorrector.instances[0].loaded == ["llama_cpp"] and W._CORRECTOR is FakeCorrector.instances[0]


def test_disable_closes_and_forgets_corrector():
    W._set_correction(True, CFG, log)
    corr = W._CORRECTOR
    res = W._set_correction(False, CFG, log)
    assert res["enabled"] is False and res["error"] is None
    assert corr.closed == 1 and W._CORRECTOR is None
    assert W._set_correction(False, CFG, log)["error"] is None  # drugie wyłączenie: nic do zamknięcia


@pytest.mark.parametrize("backend", ["anthropic", "cos_innego"])
def test_enable_refuses_backend_that_is_not_local(backend, caplog):
    cfg = {"correction": {"backend": backend, "enabled": False}}
    with caplog.at_level(logging.WARNING, logger="test"):
        res = W._set_correction(True, cfg, log)
    assert res["enabled"] is True and res["error"] and res["error_kind"] == "other"
    assert FakeCorrector.instances == []  # korektor nie powstał, więc żaden backend się nie załadował
    assert "nie została włączona" in caplog.text


def test_load_error_is_reported():
    FakeCorrector.fail = "brak pliku models/qwen.gguf"
    res = W._set_correction(True, CFG, log)
    assert res["enabled"] is True and "brak pliku" in res["error"]


def test_log_has_load_time_and_vram(caplog):
    with caplog.at_level(logging.INFO, logger="test"):
        W._set_correction(True, CFG, log)
    assert any(re.fullmatch(r"korekta AI załadowana w \d+\.\d s, VRAM 1600 -> 1600 MB", r.getMessage())
               for r in caplog.records)


def test_disable_without_loaded_model_is_silent(monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(W, "_vram_used_mb", lambda: calls.append(1) or 1600)
    with caplog.at_level(logging.INFO, logger="test"):
        res = W._set_correction(False, CFG, log)
    assert res["error"] is None and calls == []
    assert not any("zwolniona" in r.getMessage() for r in caplog.records)


def test_enable_on_cpu_does_not_load_ahead():
    res = W._set_correction(True, CFG, log, device="cpu")
    assert res["enabled"] is True and res["error"] is None and FakeCorrector.instances == []
    assert res["skipped"] is True and W._set_correction(False, CFG, log)["skipped"] is True


@pytest.mark.parametrize("enabled", [True, False])
def test_main_process_does_not_log_skipped_answer_as_load_or_release(app, caplog, enabled):
    with caplog.at_level(logging.DEBUG, logger=A.log.name):
        app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": enabled, "seconds": 0.0,
                        "error": None, "skipped": True})
    msgs = [r.getMessage() for r in caplog.records]
    assert not any("załadowany" in m or "zwolniony" in m for m in msgs) and any("bez zmian" in m for m in msgs)


def test_failed_startup_load_is_released_by_later_disable(caplog):
    # nieudane ładowanie zostawia obiekt korektora; wyłączenie po cofnięciu przełącznika zamyka go zwykłą ścieżką
    FakeCorrector.fail = "brak pliku"
    W._startup_correction(SentConn(), {**CFG, "correction_on_start": True}, "cuda", log)
    corr = W._CORRECTOR
    with caplog.at_level(logging.INFO, logger="test"):
        res = W._set_correction(False, CFG, log)
    assert corr is not None and corr.closed == 1 and W._CORRECTOR is None and "skipped" not in res
    assert any("zwolniona" in r.getMessage() for r in caplog.records)


def test_vram_query_without_nvidia_smi_is_none(monkeypatch):
    import subprocess

    def missing(*a, **k):
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(subprocess, "run", missing)
    assert REAL_VRAM_USED_MB() is None
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=9, stdout=""))
    assert REAL_VRAM_USED_MB() is None


class SentConn:
    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)


def test_startup_load_follows_toggle_state_not_config():
    conn = SentConn()
    W._startup_correction(conn, {**CFG, "correction": {"enabled": True}, "correction_on_start": False}, "cuda", log)
    assert conn.sent == [] and FakeCorrector.instances == []
    W._startup_correction(conn, {**CFG, "correction_on_start": True}, "cuda", log)
    assert conn.sent[-1]["enabled"] is True and conn.sent[-1]["error"] is None
    assert FakeCorrector.instances[0].loaded == ["llama_cpp"]


def test_startup_load_error_reaches_main_process():
    # zła model_path przy starcie: proces główny dostaje błąd jak przy przełączeniu i cofa przełącznik
    FakeCorrector.fail = "brak pliku models/qwen.gguf"
    conn = SentConn()
    W._startup_correction(conn, {**CFG, "correction_on_start": True}, "cuda", log)
    # atrapa cts_correct nie ma error_kind: rodzaj ogólny, stare pola bez zmian
    assert conn.sent == [{"event": "correction", "enabled": True, "seconds": conn.sent[0]["seconds"],
                          "error": "brak pliku models/qwen.gguf", "error_kind": "other"}]


def test_load_error_carries_error_kind_from_cts_correct():
    # atrapa modułu z funkcją rozpoznania rodzaju: proces modelu przekazuje jej wynik w nowym polu zdarzenia
    sys.modules["cts_correct"].error_kind = lambda e, backend: "cant_run" if backend == "llama_cpp" else "x"
    FakeCorrector.fail = "[WinError -1073741795] Windows Error 0xc000001d"
    res = W._set_correction(True, CFG, log)
    assert res["error_kind"] == "cant_run" and "WinError" in res["error"]  # surowy błąd zostaje w polu dla logu


def test_drain_keeps_correction_behind_transcribe():
    class Conn:
        def __init__(self, items):
            self.items = list(items)

        def poll(self):
            return bool(self.items)

        def recv(self):
            return self.items.pop(0)

    out = W._drain(Conn([{"cmd": "correction", "enabled": False}, {"cmd": "partial", "seq": 1}]), {"cmd": "transcribe"})
    assert [m["cmd"] for m in out] == ["transcribe", "correction"]


# ----------------------------------------------------------------------------- proces główny bez Tk


class FakeWorker:
    def __init__(self, state="ready"):
        self.pid, self.state, self.info = 7, state, {"device": "cuda", "model": "large-v3"}
        self.sent, self.starts = [], []
        self.correction_loaded = False

    def correction(self, enabled):
        self.sent.append(enabled)

    def start(self, key, correction_on_start=False):
        self.starts.append(correction_on_start)
        self.correction_loaded = correction_on_start
        self.state = "loading"


@pytest.fixture
def app():
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg = C._merge(C.DEFAULTS, {})
    a.state = {"model": "large-v3", "correction": False, "correction_cloud": False}
    a.persist_state, a.icon = False, None
    a.worker = FakeWorker()
    a.shown = []
    a.window = SimpleNamespace(show=lambda text, meta="", alt_text=None: a.shown.append((text, meta)))
    a.pending, a.inflight = deque(), 0
    a._start_failures, a._ready_pids, a._fatal_pids = 0, set(), set()
    a._notify = lambda message: None
    a.idle = A.cts_idle.IdleUnloader(0, A.time.monotonic())  # licznik bezczynności (wyłączony): „ready” go dotyka
    return a


def test_toggle_sends_command_only_when_worker_ready(app):
    app.toggle_correction()
    assert app.worker.sent == [True]
    app.toggle_correction()
    assert app.worker.sent == [True, False]
    app.worker.state = "loading"
    app.toggle_correction()
    assert app.worker.sent == [True, False] and app.state["correction"] is True


def test_worker_start_gets_toggle_state_and_ready_resyncs(app):
    app.state["correction"] = True
    app.worker.state = "off"
    app._start_worker()
    assert app.worker.starts == [True]
    app.toggle_correction()  # wyłączone w trakcie ładowania: nic nie idzie do procesu
    assert app.worker.sent == []
    app._on_worker({"_pid": app.worker.pid, "event": "ready", "device": "cuda", "model": "large-v3"})
    assert app.worker.sent == [False]  # po gotowości nadrabiamy zmianę


def test_load_error_reverts_toggle_and_shows_window(app):
    app.toggle_correction()
    app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": True, "seconds": 0.1,
                    "error": "brak pliku C:/x/models/qwen.gguf", "error_kind": "no_model"})
    text, title = app.shown[-1]
    assert app.state["correction"] is False
    assert (title, text) == (A.correction_error_text("no_model")[0], A.correction_error_text("no_model")[1])
    assert "brak pliku" not in text and "qwen.gguf" not in text  # surowy błąd i ścieżka zostają w logu


def test_load_error_without_kind_shows_general_message(app):
    app.toggle_correction()  # zdarzenie bez error_kind (starszy proces modelu): ogólne zdanie, nie surowy błąd
    app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": True, "seconds": 0.1,
                    "error": "RuntimeError: coś"})
    assert app.shown[-1][0] == A.correction_error_text("other")[1] and "RuntimeError" not in app.shown[-1][0]


def test_error_after_manual_disable_shows_no_window(app):
    app.toggle_correction()
    app.toggle_correction()  # użytkownik wyłączył, zanim przyszedł błąd ładowania
    app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": True, "seconds": 0.1, "error": "brak pliku"})
    assert app.state["correction"] is False and app.shown == [] and app.worker.sent == [True, False]


def test_race_error_off_on_ends_with_model_released(app):
    # wł. (błąd) / wył. / wł. (sukces): błąd pierwszego przychodzi po trzecim kliknięciu i cofa przełącznik —
    # proces modelu musi wtedy dostać wyłączenie, inaczej model zostaje w VRAM przy wyłączonym przełączniku
    for _ in range(3):
        app.toggle_correction()
    app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": True, "seconds": 0.1, "error": "brak pliku"})
    app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": True, "seconds": 2.0, "error": None})
    assert app.state["correction"] is False and app.worker.sent == [True, False, True, False]


def test_cloud_does_not_load_local_model(app):
    app.toggle_cloud()  # chmura włącza też korektę, ale lokalny model nie jest potrzebny
    assert app.state["correction"] is True and app.worker.sent == []
    app.toggle_cloud()  # z chmury na lokalną korektę: dopiero teraz ładujemy
    assert app.worker.sent == [True]
    app.toggle_cloud()
    assert app.worker.sent == [True, False]


def test_cloud_enabled_while_loading_sends_no_load(app):
    app.worker.state = "off"
    app._start_worker()
    app.toggle_cloud()
    app._on_worker({"_pid": app.worker.pid, "event": "ready", "device": "cuda", "model": "large-v3"})
    assert app.worker.starts == [False] and app.worker.sent == []


def test_local_load_error_keeps_cloud_on(app):
    app.toggle_correction()
    app.toggle_cloud()  # przejście na chmurę, zanim przyszedł błąd lokalnego modelu
    app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": True, "seconds": 0.1, "error": "brak pliku"})
    assert app.state["correction"] is True and app.state["correction_cloud"] is True and app.shown == []


def test_send_failed_of_partial_or_correction_keeps_inflight(app):
    app.inflight = 1
    for cmd in ("partial", "correction"):
        app._on_worker({"_pid": app.worker.pid, "event": "send_failed", "msg": {"cmd": cmd}})
    assert app.inflight == 1
    app._on_worker({"_pid": app.worker.pid, "event": "send_failed", "msg": {"cmd": "transcribe", "audio": None}})
    assert app.inflight == 0


def test_success_event_changes_nothing(app):
    app.toggle_correction()
    app._on_worker({"_pid": app.worker.pid, "event": "correction", "enabled": True, "seconds": 2.1, "error": None})
    assert app.state["correction"] is True and app.shown == []


def test_wcfg_carries_correction_on_start(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "resolve_model_dir", lambda cfg, key: tmp_path)
    monkeypatch.setattr(C, "load_vocabulary", lambda cfg: [])
    captured = {}

    class Ctx:
        def Pipe(self):
            conn = SimpleNamespace(close=lambda: None, recv=lambda: (_ for _ in ()).throw(EOFError()), send=lambda m: None)
            return conn, conn

        def Process(self, target=None, args=(), name=None, daemon=None):
            captured["wcfg"] = args[1]
            return SimpleNamespace(start=lambda: None, is_alive=lambda: False, join=lambda t=None: None, pid=1, exitcode=0)

    m = A.WorkerManager(C._merge(C.DEFAULTS, {}), queue.Queue())
    m.ctx = Ctx()
    m.start("large-v3", correction_on_start=True)
    assert captured["wcfg"]["correction_on_start"] is True and m.correction_loaded is True
    m._send_q.put(None)  # kończy wątek wysyłki


def test_manager_correction_puts_command():
    # osobny obiekt bez start(): bez wątku wysyłki, który mógłby wyjąć komendę z kolejki przed sprawdzeniem
    m = A.WorkerManager(C._merge(C.DEFAULTS, {}), queue.Queue())
    with pytest.raises(RuntimeError):
        m.correction(True)  # proces nie działa
    m._send_q = queue.Queue()
    m.correction(False)
    assert m._send_q.get_nowait() == {"cmd": "correction", "enabled": False}
