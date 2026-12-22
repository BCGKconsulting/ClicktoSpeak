"""WorkerManager (proces główny) z atrapą procesu i potoku zamiast multiprocessing: kolejność wysyłania, zdarzenia
`exited`/`send_failed`, zatrzymanie; App bez Tk: licznik MAX_START_FAILURES. Klasa nie wymagała zmian — atrapa
kontekstu podstawiona w miejsce `WorkerManager.ctx`."""
from __future__ import annotations

import queue
import time
from collections import deque
from types import SimpleNamespace

import pytest
from fakes import FakeMediaPause

import clicktospeak as A
import cts_config as C


class FakeConn:
    def __init__(self):
        self.sent, self.inbox, self.closed, self.fail_send = [], queue.Queue(), False, False

    def send(self, msg):
        if self.fail_send:
            raise BrokenPipeError("potok zerwany")
        self.sent.append(msg)

    def recv(self):
        item = self.inbox.get(timeout=5)
        if item is EOFError:
            raise EOFError
        return item

    def close(self):
        self.closed = True


class FakeProcess:
    def __init__(self, target=None, args=(), name=None, daemon=None):
        self.target, self.args, self.name, self.daemon = target, args, name, daemon
        self.pid, self.exitcode, self.alive, self.terminated = 4321, None, False, False

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive

    def join(self, timeout=None):
        if self.terminated:
            self.alive = False

    def terminate(self):
        self.terminated = True
        self.exitcode = -15


class FakeCtx:
    def __init__(self):
        self.parent, self.child, self.proc = FakeConn(), FakeConn(), None

    def Pipe(self):
        return self.parent, self.child

    def Process(self, **kw):
        self.proc = FakeProcess(**kw)
        return self.proc


def wait_for(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def wm(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "resolve_model_dir", lambda cfg, key: tmp_path / key)
    monkeypatch.setattr(C, "load_vocabulary", lambda cfg: ["Jira"])
    # __init__ ustawia obraz procesu modelu globalnie dla multiprocessing, gdy znajdzie clicktospeak-worker.exe
    monkeypatch.setattr(A.mp, "set_executable", lambda path: None)
    events = queue.Queue()
    m = A.WorkerManager(C._merge(C.DEFAULTS, {"model": {"beam_size": 3}, "live": {"pause_seconds": 0.6}}), events)
    m.ctx = FakeCtx()
    m.start("large-v3")
    yield m, events
    m.ctx.parent.inbox.put(EOFError)  # kończy wątek odbiorczy
    if m._send_q is not None:
        m._send_q.put(None)


def test_start_passes_settings_to_worker_process(wm):
    m, _ = wm
    proc = m.ctx.proc
    assert proc.alive and proc.daemon is True and proc.name == "cts-worker"
    wcfg = proc.args[1]
    d = C.DEFAULTS
    assert wcfg["model_key"] == "large-v3" and wcfg["vocabulary"] == ["Jira"] and wcfg["model_dir"].endswith("large-v3")
    assert wcfg["beam_size"] == 3 and wcfg["live_pause_seconds"] == 0.6  # wartości z konfiguracji, nie domyślne
    assert wcfg["split_max_seconds"] == d["model"]["split_max_seconds"] and wcfg["trim_tail"] is d["model"]["trim_tail"]
    assert wcfg["hallucination_filter"] is d["model"]["hallucination_filter"]
    assert wcfg["prompts"] == d["language"]["prompt"] and wcfg["correction"] == d["correction"]
    assert wcfg["log_dir"] == str(C.LOG_DIR) and wcfg["log_level"] == d["logging"]["level"]
    assert wcfg["live_beam"] == d["live"]["beam_size"] and wcfg["live_max_window_seconds"] == d["live"]["max_window_seconds"]
    assert wcfg["vad_filter"] is d["model"]["vad_filter"] and wcfg["context"] is d["model"]["context"]
    assert wcfg["cross_check"] is d["language"]["cross_check"]
    assert wcfg["mismatch_warning"] is d["language"]["mismatch_warning"]
    assert m.state == "loading" and m.ctx.child.closed
    m.start("large-v3")  # drugi start przy żywym procesie nic nie robi
    assert m.ctx.proc is proc


def test_commands_are_sent_in_order(wm):
    m, _ = wm
    m.transcribe([0.1], "pl", ["pl", "en"], correction={"enabled": True})
    m.partial([0.2], seq=1, session=1, base=0, language=None)
    m.transcribe(None, "auto", ["pl", "en"], file="nagranie.wav")
    assert wait_for(lambda: len(m.ctx.parent.sent) == 3)
    sent = m.ctx.parent.sent
    assert [s["cmd"] for s in sent] == ["transcribe", "partial", "transcribe"]
    assert sent[0] == {"cmd": "transcribe", "language": "pl", "allowed": ["pl", "en"], "correction": {"enabled": True}, "audio": [0.1]}
    assert sent[1]["base"] == 0 and sent[1]["session"] == 1 and sent[2]["file"] == "nagranie.wav" and "audio" not in sent[2]
    assert sent[2]["correction"] == {"enabled": False}


def test_reader_tags_events_with_pid_and_reports_exit(wm):
    m, events = wm
    m.ctx.parent.inbox.put({"event": "ready", "device": "cuda"})
    kind, msg = events.get(timeout=3)
    assert kind == "worker" and msg == {"event": "ready", "device": "cuda", "_pid": 4321}
    m.ctx.proc.exitcode = 3
    m.ctx.parent.inbox.put(EOFError)
    kind, msg = events.get(timeout=7)
    assert msg == {"event": "exited", "exitcode": 3, "_pid": 4321}


def test_failed_send_is_reported_with_message(wm):
    m, events = wm
    m.ctx.parent.fail_send = True
    m.transcribe([0.5], "pl", ["pl"])
    kind, msg = events.get(timeout=3)
    assert msg["event"] == "send_failed" and msg["msg"]["audio"] == [0.5] and msg["_pid"] == 4321


def test_stop_sends_quit_terminates_hanging_process_and_closes_pipe(wm):
    m, _ = wm
    m.stop()
    assert m.state == "off" and m.proc is None and m._send_q is None
    assert wait_for(lambda: m.ctx.parent.sent[-1:] == [{"cmd": "quit"}])
    proc = m.ctx.proc
    assert proc.terminated and m.ctx.parent.closed  # atrapa „nie kończy się sama”, więc terminate
    with pytest.raises(RuntimeError):
        m.transcribe([0.1])


# ----------------------------------------------------------------------------- App: limit nieudanych startów


class FakeWorker:
    def __init__(self):
        self.pid, self.state, self.info, self.starts = 1, "ready", {"device": "cuda"}, 0
        self.correction_loaded = False  # przełącznik korekty: App porównuje go ze stanem po „ready”

    def start(self, key, correction_on_start=False):
        self.starts += 1
        self.pid += 1
        self.state = "loading"
        self.correction_loaded = correction_on_start

    def stop(self):
        self.state = "off"

    def transcribe(self, *a, **kw):
        pass


@pytest.fixture
def app():
    # App.__new__ omija __init__ (Tk, tray, hook, rekorder): atrybuty poniżej to te, których używa testowana logika.
    # Nowy atrybut w App.__init__ używany przez _on_worker/_start_worker trzeba dopisać tutaj, inaczej AttributeError.
    a = A.App.__new__(A.App)
    a.cfg = C._merge(C.DEFAULTS, {})
    a.state = {"model": "large-v3", "correction": False, "correction_cloud": False}
    a.persist_state, a.icon = False, None
    a.worker, a.mediapause = FakeWorker(), FakeMediaPause()  # _start_worker podaje jej PID nowego procesu modelu
    a.shown = []
    a.window = SimpleNamespace(show=lambda text, meta="", alt_text=None: a.shown.append((text, meta)))
    a.pending, a.inflight = deque(), 0
    a._start_failures, a._ready_pids, a._fatal_pids = 0, set(), set()
    a._notify = lambda message: None
    a._chunks = a._chunk_stop = None  # tryb kawałków: brak sesji (na tym App nie nagrywa)
    a.idle = A.cts_idle.IdleUnloader(0, A.time.monotonic())  # licznik bezczynności (wyłączony): „ready” go dotyka
    a.watch = A.cts_watchdog.Watchdog(45, 16000)  # strażnik: _flush_pending i _on_worker odkładają tu wysłane nagrania
    return a


def test_worker_dying_before_ready_stops_after_max_start_failures(app, ui_lang):
    app.pending.append(([0.1], "pl", None, 0))
    for i in range(A.MAX_START_FAILURES):
        app._on_worker({"_pid": app.worker.pid, "event": "exited", "exitcode": 1})
        if i < A.MAX_START_FAILURES - 1:
            assert app.worker.starts == i + 1 and len(app.pending) == 1  # nagranie czeka, kolejna próba
    assert app.worker.starts == A.MAX_START_FAILURES - 1
    assert app.worker.state == "error" and not app.pending and app.shown[-1][0] == A.t("error.worker_restarts")


def test_ready_resets_failure_counter_and_flushes_pending(app):
    app._start_failures = 1
    app.worker.state = "loading"
    app.pending.append(([0.1], "pl", None, 0))
    app._on_worker({"_pid": app.worker.pid, "event": "ready", "device": "cuda", "model": "large-v3"})
    assert app._start_failures == 0 and not app.pending and app.inflight == 1


def test_events_from_old_process_are_ignored(app):
    app.inflight = 2
    app._on_worker({"_pid": 999, "event": "result", "text": "x"})
    assert app.inflight == 2


def test_send_failed_puts_recording_back_first(app):
    app.pending.append(([0.2], "en", None, 0))
    app.inflight = 1
    app._on_worker({"_pid": app.worker.pid, "event": "send_failed", "msg": {"cmd": "transcribe", "audio": [0.1], "language": "pl"}})
    # krotki (audio, język, pola kawałków | None, restarty strażnika): ponowienie bez sesji kawałków ma None i 0 restartów
    assert list(app.pending) == [([0.1], "pl", None, 0), ([0.2], "en", None, 0)] and app.inflight == 0 and app.worker.state == "error"
