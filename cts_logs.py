"""Rotacja plików logów procesu modelu (logs/worker.log i logs/worker-hang.log) według rozmiaru — jeden schemat.

worker.log pisze RotatingFileHandler (1 MB, dwie kopie: .1, .2). worker-hang.log dostaje zrzuty z faulthandler, który
pisze wprost do otwartego deskryptora, więc handler loggingu go nie obróci; plik obracamy przy otwarciu tym samym
schematem (te same progi i nazwy kopii), żeby oba pliki zajmowały na dysku tyle samo i dało się je czytać tak samo.
Tylko biblioteka standardowa (importuje to proces główny i proces modelu).
"""
from __future__ import annotations

import logging
import logging.handlers
import os
from pathlib import Path

LOG_MAX_BYTES = 1_000_000  # powyżej tego plik idzie do .1 (jak dotąd worker.log)
LOG_BACKUPS = 2  # .1 i .2; starsze znikają — logi to diagnostyka z ostatnich dni, nie archiwum
LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"


def rotating_handler(path: Path) -> logging.Handler:
    """Handler dla worker.log: rotacja przy zapisie, gdy plik przekroczy LOG_MAX_BYTES."""
    fh = logging.handlers.RotatingFileHandler(path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
    fh.setFormatter(logging.Formatter(LOG_FORMAT))
    return fh


def rotate_if_large(path: Path, log: logging.Logger | None = None) -> bool:
    """Ten sam schemat co RotatingFileHandler (.2 znika, .1 → .2, plik → .1), wywoływany przed otwarciem pliku.
    False = bez rotacji (plik mały albo nie istnieje) albo nieudana (np. plik otwarty w edytorze albo trzymany przez
    zawieszony proces modelu: dopisujemy dalej, zrzut ważniejszy niż rotacja).

    Najpierw odsuwamy sam plik główny: na Windows to on bywa zablokowany. Gdyby kopie przesuwać przed nim, nieudane
    przeniesienie pliku głównego zostawiłoby .1 i .2 przesunięte o jedno, a najstarszy zrzut zniknąłby na nic."""
    moving = path.with_name(f"{path.name}.rotating")
    try:
        if not path.exists() or path.stat().st_size <= LOG_MAX_BYTES:
            return False
        os.replace(path, moving)
    except OSError as e:
        if log is not None:
            log.warning("nie mogę obrócić %s: %s", path.name, e)
        return False
    try:
        for i in range(LOG_BACKUPS - 1, 0, -1):
            src = path.with_name(f"{path.name}.{i}")
            if src.exists():
                os.replace(src, path.with_name(f"{path.name}.{i + 1}"))
        os.replace(moving, path.with_name(f"{path.name}.1"))
        return True
    except OSError as e:
        os.replace(moving, path)  # kopie zostają nietknięte w miarę możliwości, plik główny wraca na miejsce
        if log is not None:
            log.warning("nie mogę obrócić %s: %s", path.name, e)
        return False
