"""Strażnik procesu modelu i zrzut stanu przy zawieszeniu, bez GPU, modelu i Windowsa.

Proces główny bez Tk: App z atrapą WorkerManager (rejestruje start/stop/wysyłkę), zegar podmieniony. Proces modelu:
same funkcje limitu i ścieżki zrzutu. Przykłady fikcyjne.
"""
from __future__ import annotations

import io
import logging
import queue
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
import cts_logs  # noqa: E402
import cts_watchdog as D  # noqa: E402
import cts_worker as W  # noqa: E402

SR = 16000


# ----------------------------------------------------------------------------- czysta logika strażnika


def test_limit_from_base_and_audio_length():
    assert D.hang_limit(5.0, 45) == 45
    assert D.hang_limit(100.0, 45) == 300
    assert D.hang_limit(5.0, 45, cpu=True) == 45 * D.WATCHDOG_CPU_FACTOR


def test_clock_runs_only_for_first_waiting_recording():
    w = D.Watchdog(45, SR)
    a, b = np.zeros(10 * SR), np.zeros(10 * SR)
    w.sent(a, "pl", now=0.0)
    w.sent(b, "pl", now=1.0)
    assert w.overdue(40.0) is None and w.overdue(46.0)["audio"] is a
    w.answered("result", now=44.0)  # b dopiero teraz trafia do modelu
    assert w.overdue(80.0) is None and w.overdue(90.0)["audio"] is b


def test_fallback_restarts_clock_and_discard_removes():
    w = D.Watchdog(45, SR)
    a = np.zeros(SR)
    w.sent(a, "pl", now=0.0)
    w.answered("fallback", now=40.0)
    assert w.overdue(80.0) is None and w.overdue(86.0) is not None
    w.discard(a)
    assert w.overdue(1000.0) is None


def test_live_preview_warns_once_per_silence():
    w = D.Watchdog()
    w.live_sent(0.0)
    w.live_sent(10.0)  # kolejny podgląd nie przesuwa początku ciszy
    assert w.live_overdue(29.0) is None
    assert w.live_overdue(31.0) == pytest.approx(31.0)
    assert w.live_overdue(60.0) is None
    w.live_answered()
    w.live_sent(70.0)
    assert w.live_overdue(101.0) == pytest.approx(31.0)


# ----------------------------------------------------------------------------- proces główny bez Tk


class FakeWorker:
    def __init__(self):
        self.pid, self.state, self.info = 100, "ready", {"device": "cuda", "model": "large-v3"}
        self.sent, self.starts, self.stops = [], 0, 0
        self.correction_loaded = False  # przełącznik korekty: App porównuje go ze stanem po „ready”

    def start(self, key, correction_on_start=False):
        self.starts += 1
        self.pid += 1
        self.state = "loading"
        self.correction_loaded = correction_on_start

    def stop(self, graceful=True):
        self.stops += 1
        self.graceful = graceful
        self.state = "off"

    def diagnostics(self):
        return {"pid": self.pid, "alive": True, "send_queue": 0, "reader_alive": True, "sender_alive": False}

    def transcribe(self, audio, language="auto", allowed=("pl", "en"), file=None, correction=None, chunks=None):
        self.sent.append(audio)


class Window:
    def __init__(self):
        self.shown = []

    def show(self, text, meta="", alt_text=None):
        self.shown.append((text, meta))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def app(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(A.time, "monotonic", clock)
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    a.cfg = C._merge(C.DEFAULTS, {})
    a.state = {"model": "large-v3", "correction": False, "correction_cloud": False, "live_preview": False}
    a.persist_state, a.icon, a._quitting, a.recording, a._live = False, None, False, False, None
    a.root = SimpleNamespace(after=lambda ms, fn: None)
    a.live = SimpleNamespace(hide=lambda: None, set_meta=lambda meta: None)
    a.copy_to_clipboard = lambda text: True  # schowek to Windows; tu tylko logika
    a.worker, a.window, a.history = FakeWorker(), Window(), deque(maxlen=5)
    a.mediapause = FakeMediaPause()
    a.watch = D.Watchdog(45, SR)
    a.idle = A.cts_idle.IdleUnloader(0, clock())  # licznik bezczynności (wyłączony): „ready” i wyniki go dotykają
    a.notified = []
    a._notify = lambda message: a.notified.append(message)
    a.pending, a.inflight = deque(), 0
    a._start_failures, a._ready_pids, a._fatal_pids = 0, set(), set()
    a._chunks = a._chunk_stop = None  # tryb kawałków: bez sesji, chyba że test ją ustawi
    a.clock = clock
    return a


def ready(app):
    app._on_worker({"_pid": app.worker.pid, "event": "ready", "model": "large-v3", "device": "cuda",
                    "compute_type": "int8_float16", "load_seconds": 2.0})


def test_hung_worker_is_restarted_and_recording_resent(app):
    audio = np.ones(10 * SR, dtype=np.float32)
    app.pending.append((audio, "pl", None, 0))
    app._flush_pending()
    app.clock.t += 44
    app._tick()
    assert app.worker.stops == 0  # jeszcze w limicie
    app.clock.t += 2
    app._tick()
    assert app.worker.stops == 1 and app.worker.starts == 1 and app.inflight == 0
    ready(app)
    assert app.worker.sent == [audio, audio] and app.worker.sent[1] is audio  # to samo audio, wysłane drugi raz
    app._on_worker({"_pid": app.worker.pid, "event": "result", "text": "Tekst.", "language": "pl", "seconds": 1.0,
                    "audio_seconds": 10.0})
    assert app.watch.overdue(app.clock.t + 1000) is None


def test_second_hang_on_same_recording_is_an_error_without_restart_loop(app, ui_lang):
    audio = np.ones(10 * SR, dtype=np.float32)
    other = np.ones(3 * SR, dtype=np.float32)
    app.pending.extend([(audio, "pl", None, 0), (other, "pl", None, 0)])
    app._flush_pending()
    app.clock.t += 46
    app._tick()
    ready(app)
    app.clock.t += 46
    app._tick()  # drugie zawieszenie na tym samym nagraniu
    assert app.window.shown and app.window.shown[-1][0] == A.t("error.hang_twice")
    assert app.history[0].startswith({"en": "[error]", "pl": "[błąd]"}[ui_lang]) and A.is_history_error(app.history[0])
    ready(app)
    assert [len(a) for a in app.worker.sent] == [10 * SR, 3 * SR, 10 * SR, 3 * SR, 3 * SR]  # pierwsze już nie wraca
    app._on_worker({"_pid": app.worker.pid, "event": "result", "text": "Inne.", "language": "pl"})
    starts = app.worker.starts
    app.clock.t += 1000
    app._tick()
    assert app.worker.starts == starts  # nic nie czeka: bez kolejnych restartów


def test_restart_respects_max_start_failures(app, ui_lang):
    app._start_failures = A.MAX_START_FAILURES
    app.pending.append((np.ones(SR, dtype=np.float32), "pl", None, 0))
    app._flush_pending()
    app.clock.t += 46
    app._tick()
    assert app.worker.starts == 0 and app.worker.state == "error"
    assert app.window.shown[-1][0].startswith({"en": "The model process", "pl": "Proces modelu"}[ui_lang])


def test_unload_gpu_is_not_a_hang(app):
    app.pending.append((np.ones(SR, dtype=np.float32), "pl", None, 0))
    app._flush_pending()
    app.toggle_gpu()
    app.clock.t += 1000
    app._tick()
    assert app.worker.starts == 0 and app.worker.stops == 1


def test_live_preview_without_answer_only_warns(app, caplog):
    app.watch.live_sent(app.clock.t)
    app.clock.t += 31
    with caplog.at_level(logging.WARNING, logger="cts"):
        app._tick()
        app._tick()
    assert app.worker.stops == 0
    assert len([r for r in caplog.records if "podgląd: proces modelu nie odpowiada" in r.getMessage()]) == 1


def test_restart_aborts_chunk_session_and_waiting_recording_goes_full_path(app):
    # R3: sesja kawałków żyje w zabitym procesie (stan „until”, poziom tła). Restart ją przerywa, a nagranie czekające
    # na ostatni skan idzie całe, pełną ścieżką — za nagraniem, na którym proces się zawiesił (kolejność nagrań).
    import cts_live

    stuck_audio = np.ones(10 * SR, dtype=np.float32)
    app.pending.append((stuck_audio, "pl", None, 0))
    app._flush_pending()
    recording = cts_live.ChunkSession(1, "pl", ("pl", "en"))
    waiting = cts_live.ChunkSession(2, "pl", ("pl", "en"))
    waiting.inflight = 1  # klawisz puszczony, ostatni skan w locie (jak po _chunks_stop)
    assert waiting.on_stop() is None
    waiting_audio = np.full(5 * SR, 0.5, dtype=np.float32)
    app._chunks = recording
    app._chunk_stop = {"session": waiting, "audio": waiting_audio, "language": "pl", "t_release": app.clock.t}
    app.clock.t += 46
    app._tick()
    assert app.worker.stops == 1 and recording.failed and app._chunk_stop is None
    assert [p[0] is a for p, a in zip(app.pending, (stuck_audio, waiting_audio))] == [True, True]
    assert app.pending[1][2] is None and app.pending[0][3] == 1  # czekające: całe nagranie; zawieszone: 1 restart


def test_restart_resends_tail_with_its_chunks(app):
    # ogon trybu kawałków zawieszony w procesie modelu: po restarcie idzie jeszcze raz z tymi samymi kawałkami,
    # bez ponownego przepisywania całego nagrania
    tail = np.ones(3 * SR, dtype=np.float32)
    chunks = {"chunks_text": ["Pierwszy kawałek."], "session": 5}
    app.pending.append((tail, "pl", chunks, 0))
    app._flush_pending()
    app.clock.t += 46
    app._tick()
    assert app.pending[0][0] is tail and app.pending[0][2] is chunks and app.pending[0][3] == 1


def test_send_failed_keeps_restart_count(app):
    audio = np.ones(SR, dtype=np.float32)
    app.pending.append((audio, "pl", None, 1))
    app._flush_pending()
    app._on_worker({"_pid": app.worker.pid, "event": "send_failed", "msg": {"cmd": "transcribe", "audio": audio, "language": "pl"}})
    assert app.pending[0][0] is audio and app.pending[0][3] == 1 and not app.watch.items  # (audio, język, kawałki, restarty)


# ----------------------------------------------------------------------------- proces modelu: zrzut stanu


def test_hang_dump_limit_depends_on_command_and_audio_length(monkeypatch):
    monkeypatch.setitem(W.HANG, "watchdog_seconds", 45.0)
    f = W.HANG["dump_fraction"]
    assert W._hang_limit({"cmd": "partial", "audio": np.zeros(300 * SR)}) == 60
    assert W._hang_limit({"cmd": "transcribe", "audio": np.zeros(10 * SR)}) == pytest.approx(f * 45)
    assert W._hang_limit({"cmd": "transcribe", "audio": np.zeros(100 * SR)}) == pytest.approx(f * 300)
    assert W._hang_limit({"cmd": "transcribe", "file": "nagranie.wav"}) == W.HANG["file_seconds"]


@pytest.mark.parametrize("watchdog", [15, 45, 120])
@pytest.mark.parametrize("seconds", [1, 10, 60, 300])
@pytest.mark.parametrize("cpu", [False, True])
@pytest.mark.parametrize("correction", [{"enabled": False}, {"enabled": True}, {"enabled": False, "cloud": True}])
def test_dump_always_comes_before_watchdog_restart(monkeypatch, watchdog, seconds, cpu, correction):
    # przy marginesie 25% zrzut stosu zapisuje się, zanim strażnik zabije proces — inaczej diagnoza nie powstaje
    monkeypatch.setitem(W.HANG, "watchdog_seconds", float(watchdog))
    msg = {"cmd": "transcribe", "audio": np.zeros(seconds * SR), "correction": correction}
    w = D.Watchdog(watchdog, SR)
    extra = D.CORRECTION_EXTRA_SECONDS if correction.get("enabled") or correction.get("cloud") else 0.0
    assert W._hang_limit(msg, cpu=cpu) < D.hang_limit(seconds, w.base, cpu, extra)


@pytest.mark.parametrize("correction", [{"enabled": True}, {"enabled": False, "cloud": True}])
def test_dump_waits_longer_when_correction_runs(monkeypatch, correction):
    # korekta AI wydłuża polecenie zgodnie z prawem — zrzut bez tego zapasu oznaczałby zdrowe nagrania jako zawieszone
    monkeypatch.setitem(W.HANG, "watchdog_seconds", 45.0)
    audio = np.zeros(10 * SR)
    plain = W._hang_limit({"cmd": "transcribe", "audio": audio, "correction": {"enabled": False}})
    with_ai = W._hang_limit({"cmd": "transcribe", "audio": audio, "correction": correction})
    assert with_ai == pytest.approx(plain + W.HANG["dump_fraction"] * D.CORRECTION_EXTRA_SECONDS)


def test_dump_limit_with_watchdog_disabled(monkeypatch):
    # strażnik wyłączony (0): zrzut dalej działa, z podstawą 60 s w tym samym wzorze (×3 audio, CPU, korekta)
    monkeypatch.setitem(W.HANG, "watchdog_seconds", 0.0)
    f = W.HANG["dump_fraction"]
    assert W._hang_limit({"cmd": "transcribe", "audio": np.zeros(10 * SR)}) == pytest.approx(f * 60)
    assert W._hang_limit({"cmd": "transcribe", "audio": np.zeros(100 * SR)}) == pytest.approx(f * 300)
    assert W._hang_limit({"cmd": "transcribe", "audio": np.zeros(100 * SR)}, cpu=True) == pytest.approx(
        f * 300 * D.WATCHDOG_CPU_FACTOR)


def test_hang_arm_never_breaks_the_command_loop(monkeypatch, caplog):
    def boom(*a, **k):
        raise OverflowError("timeout value is too large")

    monkeypatch.setattr(W.faulthandler, "dump_traceback_later", boom)
    with caplog.at_level(logging.WARNING, logger="test"):
        W._hang_arm(io.StringIO(), {"cmd": "transcribe", "audio": np.zeros(SR)}, logging.getLogger("test"))
    assert any("nie mogę uzbroić" in r.getMessage() for r in caplog.records)


def test_rotation_failure_still_opens_dump_file(tmp_path, monkeypatch):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "worker-hang.log").write_text("x" * (cts_logs.LOG_MAX_BYTES + 1), encoding="utf-8")
    monkeypatch.setitem(W.HANG, "enabled", True)

    def locked(*a, **k):
        raise OSError("plik używany przez inny proces")

    monkeypatch.setattr(W.os, "replace", locked)
    f = W._open_hang_dump({"log_dir": str(log_dir)}, logging.getLogger("test"))
    assert f is not None  # rotacja się nie udała, ale zrzut dalej działa (dopisujemy do dużego pliku)
    f.close()
    assert "start workera" in (log_dir / "worker-hang.log").read_text(encoding="utf-8")[-200:]


def test_hang_dump_file_in_log_dir_without_dictation(tmp_path, monkeypatch):
    cfg = {"log_dir": str(tmp_path / "logs")}
    assert W._hang_dump_path(cfg) == tmp_path / "logs" / "worker-hang.log"
    monkeypatch.setitem(W.HANG, "enabled", True)
    f = W._open_hang_dump(cfg, logging.getLogger("test"))
    try:
        W._hang_arm(f, {"cmd": "transcribe", "audio": np.zeros(SR), "text": "Tajne zdanie z dyktowania."}, logging.getLogger("test"))
        W._hang_cancel(f)
        W._hang_arm(f, {"cmd": "partial", "audio": np.zeros(SR)}, logging.getLogger("test"))
        W._hang_cancel(f)
    finally:
        f.close()
    content = (tmp_path / "logs" / "worker-hang.log").read_text(encoding="utf-8")
    assert "polecenie transcribe, limit 34 s" in content and "Tajne" not in content and "partial" not in content
    monkeypatch.setitem(W.HANG, "enabled", False)
    assert W._open_hang_dump(cfg, logging.getLogger("test")) is None


def test_config_keys_in_defaults_and_example():
    import tomllib

    m = C.DEFAULTS["model"]
    assert m["watchdog_seconds"] == 45 and m["hang_dump"] is True
    example = tomllib.loads((Path(A.__file__).parent / "config.example.toml").read_text(encoding="utf-8"))
    assert example["model"]["watchdog_seconds"] == 45 and example["model"]["hang_dump"] is True


# ----------------------------------------------------------------------------- runda po recenzji


def test_late_partial_after_session_end_does_not_warn(app, caplog):
    app._live = {"id": 1, "inflight": 3}
    app.watch.live_sent(app.clock.t)
    app._live_end(processing=True)  # klawisz puszczony: na podgląd już nie czekamy
    app.clock.t += 31
    with caplog.at_level(logging.WARNING, logger="cts"):
        app._tick()
    app.watch.live_sent(app.clock.t)
    app._on_worker({"_pid": app.worker.pid, "event": "partial", "session": 99, "seq": 1})  # spóźniony, inna sesja
    app.clock.t += 31
    with caplog.at_level(logging.WARNING, logger="cts"):
        app._tick()
    assert not [r for r in caplog.records if "podgląd: proces modelu nie odpowiada" in r.getMessage()]


def test_watchdog_stops_without_graceful_join_and_dumps_main_stack(app, tmp_path, monkeypatch, ui_lang):
    monkeypatch.setattr(C, "LOG_DIR", tmp_path)
    app.pending.append((np.ones(SR, dtype=np.float32), "pl", None, 0))
    app._flush_pending()
    app.clock.t += 46
    app._tick()
    assert app.worker.graceful is False
    dump = (tmp_path / "worker-hang.log").read_text(encoding="utf-8")
    assert "strażnik w procesie głównym" in dump and "'sender_alive': False" in dump and "File" in dump
    restarting = {"en": "Restarting it", "pl": "uruchamiam go ponownie"}[ui_lang]
    assert app.notified and restarting in app.notified[0]


def test_manager_stop_not_graceful_terminates_at_once():
    class Proc:
        pid, exitcode = 5, None

        def __init__(self):
            self.alive, self.joins = True, []

        def is_alive(self):
            return self.alive

        def join(self, timeout=None):
            self.joins.append(timeout)

        def terminate(self):
            self.alive = False

    m = A.WorkerManager.__new__(A.WorkerManager)
    m.proc, m.conn, m._send_q, m._threads = Proc(), SimpleNamespace(close=lambda: None), queue.Queue(), {}
    proc, q = m.proc, m._send_q
    m.stop(graceful=False)
    assert not proc.alive and proc.joins[0] != 2.0 and q.get_nowait() is None  # bez quit i bez join(2)


def test_correction_adds_margin_and_zero_disables():
    assert D.hang_limit(5.0, 45, extra=D.CORRECTION_EXTRA_SECONDS) == 45 + D.CORRECTION_EXTRA_SECONDS
    w = D.Watchdog(45, SR)
    w.sent(np.zeros(SR), "pl", now=0.0, extra=D.CORRECTION_EXTRA_SECONDS)
    assert w.overdue(60.0) is None and w.overdue(91.0) is not None
    off = D.Watchdog(0, SR)
    off.sent(np.zeros(SR), "pl", now=0.0)
    assert off.overdue(10_000.0) is None
    assert D.Watchdog(3, SR).base == D.WATCHDOG_MIN_SECONDS


def test_app_passes_correction_margin(app):
    app.state["correction"] = True
    app.pending.append((np.ones(SR, dtype=np.float32), "pl", None, 0))
    app._flush_pending()
    assert app.watch.items[0]["extra"] == D.CORRECTION_EXTRA_SECONDS


def test_flush_pending_reads_correction_once_per_recording(app, monkeypatch):
    # jedna decyzja na nagranie: przełącznik zmieniony między dwoma odczytami dałby workerowi i strażnikowi różne limity
    calls = []
    monkeypatch.setattr(app, "_correction_opts", lambda: calls.append(1) or {"enabled": True, "cloud": False})
    for _ in range(2):
        app.pending.append((np.ones(SR, dtype=np.float32), "pl", None, 0))
    app._flush_pending()
    assert len(calls) == 2 and [i["extra"] for i in app.watch.items] == [D.CORRECTION_EXTRA_SECONDS] * 2


def test_hang_dump_limit_on_cpu_and_rotation(tmp_path, monkeypatch):
    monkeypatch.setitem(W.HANG, "watchdog_seconds", 45.0)
    assert W._hang_limit({"cmd": "transcribe", "audio": np.zeros(100 * SR)}, cpu=True) == pytest.approx(
        W.HANG["dump_fraction"] * 300 * D.WATCHDOG_CPU_FACTOR)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "worker-hang.log").write_text("x" * (cts_logs.LOG_MAX_BYTES + 1), encoding="utf-8")
    monkeypatch.setitem(W.HANG, "enabled", True)
    f = W._open_hang_dump({"log_dir": str(log_dir)}, logging.getLogger("test"))
    f.close()
    assert (log_dir / "worker-hang.log.1").stat().st_size > cts_logs.LOG_MAX_BYTES
    assert (log_dir / "worker-hang.log").stat().st_size < 200


def test_error_history_entry_is_not_copyable(app, monkeypatch, ui_lang):
    class Item:
        def __init__(self, text, action=None, **kw):
            self.text, self.action, self.kw = text, action, kw

    class Menu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    fake = types.ModuleType("pystray")
    fake.Menu, fake.MenuItem = Menu, Item
    monkeypatch.setitem(sys.modules, "pystray", fake)
    monkeypatch.setattr(A.os, "startfile", lambda path: None, raising=False)  # tylko Windows
    app.state.update(language_mode="auto", quick_add=False, live_preview=False, media_pause_mic=True)
    app.history.extend(["[błąd] nagranie 3.0 s nie zostało przepisane", "Zwykły tekst."])
    app._ui = lambda fn, *args: (fn, args)
    menu = app._build_menu()
    recent = next(i for i in menu.items if isinstance(i, Item) and i.text == A.t("tray.recent"))
    entries = recent.action.items[0]()
    assert entries[0].action is None and entries[0].kw.get("enabled") is False
    assert entries[1].action is not None


def test_watchdog_seconds_validation():
    assert D.parse_seconds("bzdura") == 45.0 and D.parse_seconds(-5) == 45.0 and D.parse_seconds("30") == 30.0
    assert D.effective_base(0) is None and D.effective_base(5) == D.WATCHDOG_MIN_SECONDS
    assert D.Watchdog("bzdura", SR).enabled and D.Watchdog("bzdura", SR).base == 45.0
    # inf i nan to poprawny TOML; w procesie modelu faulthandler kończył się wtedy OverflowError
    assert D.parse_seconds(float("inf")) == 45.0 and D.parse_seconds("nan") == 45.0 and D.parse_seconds(True) == 45.0
    assert D.parse_seconds(1e30) == D.WATCHDOG_MAX_SECONDS


def test_late_exit_of_killed_process_is_ignored(app):
    app.pending.append((np.ones(SR, dtype=np.float32), "pl", None, 0))
    app._flush_pending()
    old_pid = app.worker.pid
    app.clock.t += 46
    app._tick()  # restart: nowy proces, nowy pid
    ready(app)
    failures, starts = app._start_failures, app.worker.starts
    app._on_worker({"_pid": old_pid, "event": "exited", "exitcode": 1})  # spóźniony koniec zabitego procesu
    assert app._start_failures == failures and app.worker.starts == starts and app.worker.state == "ready"


def test_error_entry_not_shown_as_last_text_nor_recalled(app):
    app.history.extendleft(["Prawdziwy tekst.", "[błąd] nagranie 3.0 s nie zostało przepisane"])
    copied = []
    app.copy_to_clipboard = lambda text: copied.append(text) or True
    app.show_last()
    assert app.window.shown[-1][0] == "Prawdziwy tekst."
    app.recall("[błąd] nagranie 3.0 s nie zostało przepisane")
    assert copied == []
