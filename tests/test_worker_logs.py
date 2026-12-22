"""Logi procesu modelu: wspólna rotacja rozmiarowa worker.log i worker-hang.log (cts_logs) oraz prywatność zrzutu
stosu — prawdziwy faulthandler w trakcie „transkrypcji”, która trzyma tekst dyktowania w zmiennych. Wszystko
w tmp_path, tekst fikcyjny; bez GPU i modelu."""
from __future__ import annotations

import logging
import sys
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_logs  # noqa: E402
import cts_worker as W  # noqa: E402

SR = 16000
SECRET = "Tajne zdanie z dyktowania o spotkaniu z panią Testową."
log = logging.getLogger("test")


def big(path: Path, tag: str) -> None:
    path.write_text(tag * (cts_logs.LOG_MAX_BYTES + 1), encoding="utf-8")


# ----------------------------------------------------------------------------- rotacja


def test_rotate_if_large_keeps_two_copies(tmp_path):
    p = tmp_path / "worker-hang.log"
    assert cts_logs.rotate_if_large(p) is False  # brak pliku
    p.write_text("mały", encoding="utf-8")
    assert cts_logs.rotate_if_large(p) is False and p.exists()
    for tag in "abc":
        big(p, tag)
        assert cts_logs.rotate_if_large(p) is True and not p.exists()
    # najnowszy w .1, starszy w .2, najstarszy („a”) usunięty — jak w RotatingFileHandler
    assert (tmp_path / "worker-hang.log.1").read_text(encoding="utf-8")[0] == "c"
    assert (tmp_path / "worker-hang.log.2").read_text(encoding="utf-8")[0] == "b"
    assert not (tmp_path / "worker-hang.log.3").exists()


def test_rotation_failure_is_logged_not_raised(tmp_path, monkeypatch, caplog):
    p = tmp_path / "worker-hang.log"
    big(p, "x")

    def locked(*a, **k):
        raise OSError("plik używany przez inny proces")

    monkeypatch.setattr(cts_logs.os, "replace", locked)
    with caplog.at_level(logging.WARNING, logger="test"):
        assert cts_logs.rotate_if_large(p, log) is False
    assert p.exists() and any("nie mogę obrócić" in r.getMessage() for r in caplog.records)


def test_locked_main_file_leaves_backups_untouched(tmp_path, monkeypatch):
    # zawieszony proces trzyma worker-hang.log (Windows): nieudane przeniesienie pliku głównego nie może przesunąć
    # ani skasować kopii .1 i .2
    p = tmp_path / "worker-hang.log"
    big(p, "n")
    (tmp_path / "worker-hang.log.1").write_text("jeden", encoding="utf-8")
    (tmp_path / "worker-hang.log.2").write_text("dwa", encoding="utf-8")
    real = cts_logs.os.replace

    def replace(src, dst):
        if Path(src) == p:
            raise OSError("plik używany przez inny proces")
        real(src, dst)

    monkeypatch.setattr(cts_logs.os, "replace", replace)
    assert cts_logs.rotate_if_large(p, log) is False
    assert (tmp_path / "worker-hang.log.1").read_text(encoding="utf-8") == "jeden"
    assert (tmp_path / "worker-hang.log.2").read_text(encoding="utf-8") == "dwa"
    assert p.read_text(encoding="utf-8")[0] == "n" and not (tmp_path / "worker-hang.log.rotating").exists()


def test_worker_log_and_hang_log_use_the_same_scheme(tmp_path):
    logger = logging.getLogger("cts.worker")
    corr = logging.getLogger("cts.correct")  # _setup_logging dopina ten sam handler do warstwy korekty
    saved, saved_corr = list(logger.handlers), list(corr.handlers)
    logger.handlers.clear()
    try:
        W._setup_logging({"log_dir": str(tmp_path)})
        fh = logger.handlers[0]
        assert (fh.maxBytes, fh.backupCount) == (cts_logs.LOG_MAX_BYTES, cts_logs.LOG_BACKUPS)
        chunk = "z" * 200_000
        for _ in range(20):  # ok. 4 MB: handler obraca kilka razy
            logger.info(chunk)
        fh.close()
    finally:
        for h in logger.handlers:
            h.close()
        logger.handlers[:] = saved
        corr.handlers[:] = saved_corr
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["worker.log", "worker.log.1", "worker.log.2"]  # te same nazwy kopii co dla worker-hang.log


def test_hang_dump_opened_at_worker_start_rotates_with_two_copies(tmp_path, monkeypatch):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    big(log_dir / "worker-hang.log", "n")
    (log_dir / "worker-hang.log.1").write_text("stary", encoding="utf-8")
    monkeypatch.setitem(W.HANG, "enabled", True)
    f = W._open_hang_dump({"log_dir": str(log_dir)}, log)
    f.close()
    assert (log_dir / "worker-hang.log.2").read_text(encoding="utf-8") == "stary"
    assert (log_dir / "worker-hang.log.1").read_text(encoding="utf-8")[0] == "n"
    assert "start workera" in (log_dir / "worker-hang.log").read_text(encoding="utf-8")


# ----------------------------------------------------------------------------- prywatność zrzutu stosu


def test_real_stack_dump_has_no_dictated_text(tmp_path, monkeypatch):
    # faulthandler wypisuje tylko pliki, linie i nazwy funkcji — nie wartości zmiennych. Sprawdzamy to na prawdziwym
    # zrzucie z „transkrypcji”, która ma tekst dyktowania w argumencie, w zmiennej lokalnej i w poleceniu.
    monkeypatch.setitem(W.HANG, "enabled", True)
    monkeypatch.setattr(W, "_hang_limit", lambda msg, cpu=False: 0.05)
    f = W._open_hang_dump({"log_dir": str(tmp_path)}, log)

    def fake_transcribe_holding_text(text):
        partial_result = text.upper()  # noqa: F841 — zmienna lokalna z treścią, widoczna w ramce
        time.sleep(0.4)  # „zawieszenie”: zrzut przychodzi w trakcie

    msg = {"cmd": "transcribe", "audio": np.zeros(SR), "chunks_text": SECRET, "language": "pl"}
    try:
        W._hang_arm(f, msg, log)
        fake_transcribe_holding_text(SECRET)
        W._hang_cancel(f)
    finally:
        f.close()
    dump = (tmp_path / "worker-hang.log").read_text(encoding="utf-8")
    assert "fake_transcribe_holding_text" in dump  # zrzut naprawdę powstał, z ramką „transkrypcji”
    assert "Tajne" not in dump and SECRET.upper() not in dump and "Testow" not in dump


def test_main_process_dump_has_no_dictated_text(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "LOG_DIR", tmp_path)
    big(tmp_path / "worker-hang.log", "s")  # przy okazji: zrzut z procesu głównego też obraca plik
    a = A.App.__new__(A.App)  # bez Tk: tylko to, czego potrzebuje _dump_hang_state
    a.cfg = C._merge(C.DEFAULTS, {})
    a.history = deque([SECRET])
    a.pending = deque([(np.zeros(SR), "pl", 0)])
    a.worker = SimpleNamespace(diagnostics=lambda: {"pid": 7, "alive": True, "send_queue": 1})
    a._dump_hang_state()
    dump = (tmp_path / "worker-hang.log").read_text(encoding="utf-8")
    assert "strażnik w procesie głównym" in dump and "File" in dump
    assert "Tajne" not in dump and "Testow" not in dump
    assert (tmp_path / "worker-hang.log.1").read_text(encoding="utf-8")[0] == "s"


def test_log_dir_is_never_in_repo():
    # worker.log i worker-hang.log są zawsze w logs/ (poza repo); .gitignore i skan prywatności pilnują commitów
    gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "logs/" in gitignore.splitlines()
