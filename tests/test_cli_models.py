"""Diagnostyka z wiersza poleceń, gdy brakuje modelu: po zwykłej instalacji pobrany jest jeden z dwóch modeli,
więc brak drugiego nie może kończyć `--selftest` wyjątkiem ani oknem błędu krytycznego."""
from __future__ import annotations

import pytest

import clicktospeak as M
import cts_config as C
import cts_i18n as I18N


@pytest.fixture(autouse=True)
def _english():
    before = I18N._current
    I18N.set_language("en")
    yield
    I18N.set_language(before)


def test_text_field_may_be_named_key():
    assert I18N.t("cli.model_missing", key="large-v3-turbo", error="not here") == "model large-v3-turbo: MISSING (not here)"
    I18N.set_language("pl")
    assert I18N.t("cli.model_missing", key="large-v3-turbo", error="x") == "model large-v3-turbo: BRAK (x)"


def test_cli_start_with_missing_model_prints_reason_and_starts_nothing(monkeypatch, capsys):
    def missing(cfg, key):
        raise FileNotFoundError(I18N.t("error.model_missing", repo="example/model", path="cache"))

    def no_worker(*a, **k):
        raise AssertionError("proces modelu nie może startować bez modelu")

    monkeypatch.setattr(C, "resolve_model_dir", missing)
    monkeypatch.setattr(M, "WorkerManager", no_worker)
    cfg = C._merge(C.DEFAULTS, {})
    assert M._start_worker_cli(cfg, {"model": "large-v3"}) == (None, None)
    out = capsys.readouterr().out
    assert "example/model" in out and "download-model.py" in out


def test_cli_file_transcription_with_missing_model_returns_error_code(monkeypatch, capsys):
    monkeypatch.setattr(M, "_start_worker_cli", lambda cfg, state: (None, None))
    assert M.cli_transcribe_file({}, {}, "recording.wav") == 1
