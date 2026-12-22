"""Transkrypcja pliku z menu: zadanie pliku w procesie głównym (kolejka, strażnik, wynik, błędy, przerwanie)
i odczyt pliku w procesie modelu. Bez Tk, GPU, modelu i FFmpeg: atrapa WorkerManager, zegar podmieniony, atrapa
`faster_whisper.decode_audio`. Nazwy plików i teksty fikcyjne.
"""
from __future__ import annotations

import logging
import sys
import types
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fakes import FakeMediaPause, FakeModel, build, install_fake_vad, phrases

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_i18n as I18N  # noqa: E402
import cts_watchdog as D  # noqa: E402
import cts_worker as W  # noqa: E402

SR = 16000
log = logging.getLogger("test")


class FakeWorker:
    def __init__(self):
        self.pid, self.state, self.info = 100, "ready", {"device": "cuda", "model": "large-v3"}
        self.sent, self.starts, self.stops = [], 0, 0
        self.correction_loaded = False

    def start(self, key, correction_on_start=False):
        self.starts += 1
        self.pid += 1
        self.state = "loading"

    def stop(self, graceful=True):
        self.stops += 1
        self.graceful = graceful
        self.state = "off"

    def diagnostics(self):
        return {"pid": self.pid, "alive": True}

    def transcribe(self, audio, language="auto", allowed=("pl", "en"), file=None, correction=None, chunks=None):
        self.sent.append({"audio": audio, "file": file, "language": language, "correction": correction})


class Window:
    """Atrapa okienka wyniku z tą samą umową co prawdziwe: `update` działa tylko dla bieżącego znacznika."""

    def __init__(self):
        self.shown, self.updates, self.tag = [], [], None

    def show(self, text, meta="", alt_text=None, tag=None):
        self.shown.append((text, meta))
        self.tag = tag

    def update(self, tag, text=None, meta=None):
        if tag is None or tag != self.tag:
            return False
        self.updates.append((text, meta))
        return True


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
    a.state = {"model": "large-v3", "correction": True, "correction_cloud": False, "live_preview": False,
               "quick_add": True, "language_mode": "auto"}
    a.persist_state, a.icon, a._quitting, a.recording, a._live = False, None, False, False, None
    a.root = SimpleNamespace(after=lambda ms, fn: None)
    a.live = SimpleNamespace(hide=lambda: None, set_meta=lambda meta: None)
    a.copied = []
    a.copy_to_clipboard = lambda text: a.copied.append(text) or True
    a.worker, a.window, a.history = FakeWorker(), Window(), deque(maxlen=5)
    a.mediapause = FakeMediaPause()
    a.watch = D.Watchdog(45, SR)
    a.idle = A.cts_idle.IdleUnloader(0, clock())
    a.notified = []
    a._notify = lambda message: a.notified.append(message)
    a.pending, a.inflight = deque(), 0
    a._start_failures, a._ready_pids, a._fatal_pids = 0, set(), set()
    a._chunks = a._chunk_stop = None
    a.clock = clock
    return a


def ready(app):
    app._on_worker({"_pid": app.worker.pid, "event": "ready", "model": "large-v3", "device": "cuda",
                    "compute_type": "int8_float16", "load_seconds": 2.0})


def result(app, text="To jest tekst z pliku.", **extra):
    app._on_worker({"_pid": app.worker.pid, "event": "result", "source": "file", "text": text, "language": "pl",
                    "language_probability": 0.99, "audio_seconds": 120.0, "seconds": 40.0, "device": "cuda", **extra})


# ----------------------------------------------------------------------------- wysyłka


def test_file_goes_to_ready_worker_without_correction(app, tmp_path):
    src = tmp_path / "spotkanie.mp3"
    assert app.start_file_job(str(src), "pl") is True
    sent = app.worker.sent[-1]
    assert sent["file"] == str(src) and sent["audio"] is None and sent["language"] == "pl"
    assert not (sent["correction"] or {}).get("enabled")  # korekta AI włączona w stanie, ale plik idzie bez niej
    assert app.inflight == 1 and app._file_job["sent"] is True
    assert app.watch.items[0]["file"] == str(src)


def test_second_file_is_refused_while_one_is_in_progress(app, tmp_path):
    assert app.start_file_job(str(tmp_path / "a.wav")) is True
    assert app.start_file_job(str(tmp_path / "b.wav")) is False
    assert len(app.worker.sent) == 1


def test_unloaded_model_is_loaded_and_file_sent_when_ready(app, tmp_path):
    app.worker.state = "off"
    app.start_file_job(str(tmp_path / "a.wav"))
    assert app.worker.starts == 1 and app.worker.sent == [] and app._file_job["sent"] is False
    assert app._status() == I18N.t("status.loading_pending") and app._icon_state() == "loading"
    ready(app)
    assert app.worker.sent[-1]["file"].endswith("a.wav") and app._file_job["sent"] is True


# ----------------------------------------------------------------------------- wynik


def test_result_is_saved_next_to_file_and_shown_without_clipboard_or_paste(app, tmp_path, ui_lang):
    src = tmp_path / "spotkanie.mp3"
    app.start_file_job(str(src))
    result(app)
    out = tmp_path / "spotkanie.txt"
    assert out.read_text(encoding="utf-8") == "To jest tekst z pliku.\n"
    text, meta = app.window.shown[-1]
    assert text == "To jest tekst z pliku." and str(out) in meta
    assert app.copied == []  # schowek użytkownika zostaje nietknięty, także przy włączonym szybkim wklejaniu
    assert app._file_job is None and app.inflight == 0 and not app.watch.items
    assert app.history[0] == "To jest tekst z pliku."


def test_existing_text_file_is_never_overwritten(app, tmp_path):
    src = tmp_path / "notatka.ogg"
    (tmp_path / "notatka.txt").write_text("poprawiony wcześniej tekst", encoding="utf-8")
    app.start_file_job(str(src))
    result(app)
    assert (tmp_path / "notatka.txt").read_text(encoding="utf-8") == "poprawiony wcześniej tekst"
    assert (tmp_path / "notatka (2).txt").read_text(encoding="utf-8") == "To jest tekst z pliku.\n"


def test_unwritable_folder_still_shows_text(app, tmp_path, monkeypatch, ui_lang):
    def refuse(self, *a, **k):
        raise PermissionError("brak dostępu")

    app.start_file_job(str(tmp_path / "a.wav"))
    monkeypatch.setattr(Path, "write_text", refuse)
    result(app)
    text, meta = app.window.shown[-1]
    assert text == "To jest tekst z pliku." and I18N.t("file.not_saved") in meta


def test_file_without_speech_writes_nothing(app, tmp_path, ui_lang):
    app.start_file_job(str(tmp_path / "cisza.wav"))
    result(app, text="")
    assert app.window.shown[-1][0] == I18N.t("result.no_speech")
    assert not (tmp_path / "cisza.txt").exists() and app._file_job is None


def test_dictation_result_keeps_old_path_while_file_waits(app, tmp_path):
    # wynik bez `source` to dyktowanie: schowek i okienko jak dotąd, zadanie pliku zostaje
    app.state["quick_add"] = False
    app.start_file_job(str(tmp_path / "a.wav"))
    app._on_worker({"_pid": app.worker.pid, "event": "result", "text": "Dyktowany tekst.", "language": "pl",
                    "language_probability": 0.99, "audio_seconds": 3.0, "seconds": 0.5})
    assert app.copied == ["Dyktowany tekst."] and app._file_job is not None


# ----------------------------------------------------------------------------- okno postępu


def progress(app, done, total=600.0, text="Pierwsze zdanie."):
    app._on_worker({"_pid": app.worker.pid, "event": "file_progress", "done_seconds": done, "total_seconds": total,
                    "text": text})


def test_window_opens_at_once_and_follows_progress(app, tmp_path, ui_lang):
    app.start_file_job(str(tmp_path / "wyklad.mp3"))
    assert app.window.shown == [("", I18N.t("file.progress_reading"))] and app.window.tag == A.FILE_TAG
    app._on_worker({"_pid": app.worker.pid, "event": "file_info", "audio_seconds": 600.0})
    assert app.window.updates[-1] == (None, I18N.t("file.progress_start", length=I18N.t("file.minutes", n=10)))
    app.clock.t += 60.0
    progress(app, 150.0)
    text, meta = app.window.updates[-1]
    # 150 s z 600 s w minutę: 25%, a reszta w tym tempie to 3 minuty
    assert text == "Pierwsze zdanie." and meta == I18N.t("file.progress", percent=25, remaining=I18N.t("file.minutes", n=3))
    assert app._status() == I18N.t("status.file_progress", percent=25)
    assert len(app.window.shown) == 1  # postęp tylko odświeża okno: bez ponownego pokazania, czyli bez zabierania fokusu


def test_window_waits_for_model_then_reports_reading(app, tmp_path, ui_lang):
    app.worker.state = "off"
    app.start_file_job(str(tmp_path / "a.wav"))
    assert app.window.shown[-1] == ("", I18N.t("file.progress_loading"))
    ready(app)
    assert app.window.updates[-1] == (None, I18N.t("file.progress_reading"))


def test_progress_never_claims_100_percent_before_result(app, tmp_path, ui_lang):
    app.start_file_job(str(tmp_path / "a.wav"))
    app._on_worker({"_pid": app.worker.pid, "event": "file_info", "audio_seconds": 60.0})
    app.clock.t += 20.0
    progress(app, 60.0, 60.0)
    assert "99%" in app.window.updates[-1][1]


def test_dictation_result_takes_window_and_progress_leaves_it_alone(app, tmp_path):
    app.state["quick_add"] = False
    app.start_file_job(str(tmp_path / "a.wav"))
    app._on_worker({"_pid": app.worker.pid, "event": "file_info", "audio_seconds": 600.0})
    app._on_worker({"_pid": app.worker.pid, "event": "result", "text": "Dyktowany tekst.", "language": "pl",
                    "language_probability": 0.99, "audio_seconds": 3.0, "seconds": 0.5})
    n = len(app.window.updates)
    app.clock.t += 10.0
    progress(app, 100.0)
    assert app.window.shown[-1][0] == "Dyktowany tekst." and len(app.window.updates) == n
    assert app._file_job["done"] == 100.0  # postęp nadal liczony (menu przy zegarze), tylko okno nie jest ruszane


def test_cancel_marks_window_and_late_progress_is_ignored(app, tmp_path, ui_lang):
    app.start_file_job(str(tmp_path / "a.wav"))
    app.cancel_file()
    assert app.window.updates[-1] == (None, I18N.t("file.cancelled"))
    n = len(app.window.updates)
    progress(app, 10.0)
    assert len(app.window.updates) == n and app._file_job is None


def test_every_stage_shows_a_percent_from_the_first_second(ui_lang):
    # ładowanie modelu i odczyt pliku też mają „0%”: od pierwszej chwili widać, że praca ruszyła
    for key, kw in (("file.progress_loading", {}), ("file.progress_reading", {}), ("file.progress_start", {"length": "x"})):
        assert "0%" in I18N.t(key, **kw), key


def test_duration_and_percent_texts(ui_lang):
    assert A.duration_text(4) == I18N.t("file.seconds", n=10) and A.duration_text(44) == I18N.t("file.seconds", n=40)
    assert A.duration_text(90) == I18N.t("file.minutes", n=2) and A.duration_text(3600) == I18N.t("file.minutes", n=60)
    assert A.file_percent(0, 0) == 0 and A.file_percent(30, 60) == 50 and A.file_percent(61, 60) == 99


# ----------------------------------------------------------------------------- strażnik


def test_watchdog_waits_for_long_file_once_length_is_known(app, tmp_path):
    app.start_file_job(str(tmp_path / "wyklad.mp3"))
    app._on_worker({"_pid": app.worker.pid, "event": "file_info", "audio_seconds": 3600.0})
    assert app._file_job["seconds"] == 3600.0
    app.clock.t += 3000.0  # 50 minut pracy nad godzinnym plikiem to nie zawieszenie
    app._check_watchdog()
    assert app.worker.stops == 0 and app._file_job is not None
    assert "60 min" in app._status()


def test_recording_queued_behind_file_does_not_trigger_restart(app, tmp_path):
    app.start_file_job(str(tmp_path / "wyklad.mp3"))
    app._on_worker({"_pid": app.worker.pid, "event": "file_info", "audio_seconds": 1800.0})
    app.pending.append((np.zeros(SR * 5, dtype=np.float32), "pl", None, 0))
    app._flush_pending()
    app.clock.t += 600.0  # nagranie czeka w kolejce procesu modelu; zegar biegnie tylko dla pliku
    app._check_watchdog()
    assert app.worker.stops == 0


def test_file_that_hangs_is_dropped_with_message_and_recording_is_resent(app, tmp_path, ui_lang):
    app.start_file_job(str(tmp_path / "a.wav"))
    app._on_worker({"_pid": app.worker.pid, "event": "file_info", "audio_seconds": 60.0})
    audio = np.zeros(SR * 5, dtype=np.float32)
    app.pending.append((audio, "pl", None, 0))
    app._flush_pending()
    app.clock.t += 60.0 * D.WATCHDOG_FACTOR + 1.0
    app._check_watchdog()
    assert app.worker.stops == 1 and app._file_job is None
    assert app.window.shown[-1][0] == I18N.t("file.error_hang")
    assert app.notified == []  # dymek „nagranie pójdzie jeszcze raz” nie dotyczy pliku
    ready(app)
    assert app.worker.sent[-1]["audio"] is audio  # nagranie zza pliku poszło jeszcze raz


def test_file_waiting_behind_hung_recording_is_sent_again(app, tmp_path):
    audio = np.zeros(SR * 5, dtype=np.float32)
    app.pending.append((audio, "pl", None, 0))
    app._flush_pending()
    app.start_file_job(str(tmp_path / "a.wav"))
    app.clock.t += 46.0 + D.CORRECTION_EXTRA_SECONDS  # korekta AI jest włączona w stanie: limit nagrania ma jej zapas
    app._check_watchdog()
    assert app.worker.stops == 1 and app._file_job is not None and app._file_job["sent"] is False
    ready(app)
    assert [s["file"] for s in app.worker.sent[-2:]] == [None, str(tmp_path / "a.wav")]


# ----------------------------------------------------------------------------- błędy i przerwanie


def test_unreadable_file_shows_plain_message_and_ends_job(app, tmp_path, ui_lang):
    app.start_file_job(str(tmp_path / "dokument.pdf"))
    app._on_worker({"_pid": app.worker.pid, "event": "error", "fatal": False, "source": "file",
                    "error_kind": "file_decode", "message": "InvalidDataError"})
    assert app.window.shown[-1][0] == I18N.t("file.error_decode")
    assert app._file_job is None and app.inflight == 0 and not app.watch.items


def test_worker_exit_during_file_reports_and_does_not_retry(app, tmp_path, ui_lang):
    app.start_file_job(str(tmp_path / "a.wav"))
    app._on_worker({"_pid": app.worker.pid, "event": "exited", "exitcode": 1})
    assert app._file_job is None and app.worker.starts == 0
    assert app.window.shown[-1][0] == I18N.t("file.error_stopped")


def test_cancel_restarts_worker_and_keeps_waiting_recording(app, tmp_path):
    app.start_file_job(str(tmp_path / "a.wav"))
    audio = np.zeros(SR * 5, dtype=np.float32)
    app.pending.append((audio, "pl", None, 0))
    app._flush_pending()
    app.cancel_file()
    assert app._file_job is None and app.worker.stops == 1 and app.worker.graceful is False and app.worker.starts == 1
    ready(app)
    assert app.worker.sent[-1]["audio"] is audio and app.worker.sent[-1]["file"] is None


def test_cancel_before_model_is_ready_only_drops_job(app, tmp_path):
    app.worker.state = "loading"
    app.start_file_job(str(tmp_path / "a.wav"))
    app.cancel_file()
    assert app._file_job is None and app.worker.stops == 0
    ready(app)
    assert app.worker.sent == []


def test_model_change_sends_file_again_and_unload_drops_it(app, tmp_path):
    app.cfg["model"]["repos"]["large-v3-turbo"] = "x"
    app.start_file_job(str(tmp_path / "a.wav"))
    app.set_model("large-v3-turbo")
    assert app._file_job is not None and app._file_job["sent"] is False and not app.watch.items
    ready(app)
    assert app.worker.sent[-1]["file"] == str(tmp_path / "a.wav")
    app._unload_model()
    assert app._file_job is None


def test_log_has_no_file_name_and_no_text(app, tmp_path, caplog):
    with caplog.at_level(logging.DEBUG):
        app.start_file_job(str(tmp_path / "tajne-spotkanie.mp3"))
        result(app)
    assert "tajne-spotkanie" not in caplog.text and "To jest tekst z pliku" not in caplog.text
    assert ".mp3" in caplog.text  # typ pliku wolno zapisać


# ----------------------------------------------------------------------------- proces modelu


CFG = {"beam_size": 5, "vad_filter": True, "context": False, "cross_check": True, "mismatch_warning": False,
       "prompts": {"pl": "Dobrze. To jest proste.", "en": "Okay. It is simple."}, "vocabulary": []}


@pytest.fixture
def worker_fakes(monkeypatch):
    install_fake_vad(monkeypatch)
    W._reset_caches()
    yield
    W._reset_caches()


def fake_decoder(monkeypatch, fn):
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(decode_audio=fn))


def test_worker_reads_file_reports_length_and_marks_result(monkeypatch, worker_fakes):
    audio = build(phrases(2))
    fake_decoder(monkeypatch, lambda path, sampling_rate: audio)
    events = []
    res = W._transcribe(FakeModel(), {"file": "nagranie.mp3", "language": "auto", "allowed": ["pl", "en"]}, CFG, log,
                        notify=events.append)
    assert events == [{"event": "file_info", "audio_seconds": round(len(audio) / SR, 2)}]
    assert res["source"] == "file" and res["text"]


def test_worker_reports_progress_piece_by_piece_only_for_file(monkeypatch, worker_fakes):
    monkeypatch.setattr(W, "SPLIT", dict(W.SPLIT, enabled=True, max_seconds=28.0, slack_seconds=2.0, min_pause_ms=300,
                                         late_window_seconds=12.0, quiet_ratio=0.3))
    monkeypatch.setitem(W.FILTER, "trim_tail", False)
    audio = build(phrases(16))  # ok. 51 s: co najmniej dwa kawałki
    fake_decoder(monkeypatch, lambda path, sampling_rate: audio)
    events = []
    res = W._transcribe(FakeModel(), {"file": "nagranie.mp3", "language": "pl", "allowed": ["pl", "en"]}, CFG, log,
                        notify=events.append)
    steps = [e for e in events if e["event"] == "file_progress"]
    assert len(steps) >= 2
    assert [e["done_seconds"] for e in steps] == sorted(e["done_seconds"] for e in steps)
    assert steps[-1]["done_seconds"] == steps[-1]["total_seconds"] == round(len(audio) / SR, 1)
    assert steps[0]["text"] and steps[-1]["text"].startswith(steps[0]["text"])  # tekst roboczy tylko rośnie
    assert steps[-1]["text"].split()[-1] in res["text"]
    assert W._PROGRESS is None  # po pliku wyłączone: następne dyktowanie nie zgłasza postępu
    events.clear()
    W._transcribe(FakeModel(), {"audio": audio, "language": "pl", "allowed": ["pl", "en"]}, CFG, log, notify=events.append)
    assert events == []


def test_progress_hook_is_cleared_when_transcription_fails(monkeypatch, worker_fakes):
    fake_decoder(monkeypatch, lambda path, sampling_rate: build(phrases(2)))

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(W, "_transcribe_audio", boom)
    with pytest.raises(RuntimeError):
        W._transcribe(FakeModel(), {"file": "a.mp3", "language": "pl", "allowed": ["pl"]}, CFG, log, notify=lambda m: None)
    assert W._PROGRESS is None


def test_progress_text_restarts_when_file_is_read_again():
    events = []
    report = W._file_progress(events.append)
    seg = lambda text: types.SimpleNamespace(text=text)  # noqa: E731
    report(SR * 20, SR * 40, [seg(" Pierwsze. ")])
    report(SR * 40, SR * 40, [seg("Drugie.")])
    report(SR * 20, SR * 40, [seg("Od nowa.")])  # drugi przebieg po tym samym pliku
    assert [e["text"] for e in events] == ["Pierwsze.", "Pierwsze. Drugie.", "Od nowa."]


def test_recording_result_has_no_source_field(worker_fakes):
    res = W._transcribe(FakeModel(), {"audio": build(phrases(2)), "language": "auto", "allowed": ["pl", "en"]}, CFG, log)
    assert "source" not in res


def test_unreadable_file_error_has_no_path(monkeypatch):
    def boom(path, sampling_rate):
        raise OSError(f"[Errno 2] No such file: {path}")

    fake_decoder(monkeypatch, boom)
    with pytest.raises(W.FileDecodeError) as err:
        W._decode_file("C:/dane/tajne-spotkanie.mp3")
    assert "tajne-spotkanie" not in str(err.value)
    msg = {"cmd": "transcribe", "file": "C:/dane/tajne-spotkanie.mp3"}
    reply = W._transcribe_error(msg, err.value)
    assert reply["source"] == "file" and reply["error_kind"] == "file_decode" and "tajne" not in reply["message"]


def test_empty_file_is_an_error(monkeypatch):
    fake_decoder(monkeypatch, lambda path, sampling_rate: np.zeros(0, dtype=np.float32))
    with pytest.raises(W.FileDecodeError):
        W._decode_file("pusty.wav")


def test_recording_error_keeps_old_shape():
    assert W._transcribe_error({"cmd": "transcribe", "audio": [0.0]}, RuntimeError("x")) == {
        "event": "error", "fatal": False, "message": "x"}


# ----------------------------------------------------------------------------- nazwa pliku wyniku


def test_output_path_numbers_instead_of_overwriting(tmp_path):
    src = tmp_path / "wywiad.m4a"
    assert A.file_output_path(src) == tmp_path / "wywiad.txt"
    (tmp_path / "wywiad.txt").write_text("a", encoding="utf-8")
    (tmp_path / "wywiad (2).txt").write_text("b", encoding="utf-8")
    assert A.file_output_path(src) == tmp_path / "wywiad (3).txt"
