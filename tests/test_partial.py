"""Podgląd brudnopisowy cts_worker._partial z atrapą detektora mowy i modelu (word_timestamps): podział na tekst
zatwierdzony i końcówkę, wynik podejrzany, committed_until względem base, okno maksymalne. Teksty fikcyjne."""
from __future__ import annotations

import logging
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from fakes import SR, FakeModel, Seg, Word, build, install_fake_vad, runs

import cts_worker as W

log = logging.getLogger("test")
CFG = {"prompts": {"pl": "Dobrze. To jest proste.", "en": "Okay. It is simple."}, "vocabulary": [],
       "live_pause_seconds": 0.5, "live_beam": 1, "live_max_window_seconds": 15}


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    install_fake_vad(monkeypatch)


def partial(model, audio, base=0, language="pl", cfg=None):
    return W._partial(model, {"cmd": "partial", "seq": 4, "session": 2, "base": base, "audio": audio,
                              "language": language, "allowed": ["pl", "en"]}, cfg or CFG, log)


def words(*ks):
    return " ".join(f"slowo{k}" for k in ks)


def phrase(n, word_s=0.4, gap_s=0.1):
    out = []
    for i in range(n):
        out.append(("w", word_s))
        if i < n - 1:
            out.append(("p", gap_s))
    return out


def test_text_before_pause_is_committed_rest_is_tail():
    audio = build([("p", 0.3)] + phrase(5) + [("p", 0.8)] + phrase(3))
    res = partial(FakeModel(), audio, base=10 * SR)
    end_first = runs(audio)[4][1]  # koniec piątego słowa
    assert res["committed"] == words(1, 2, 3, 4, 5) and res["tail"] == words(6, 7, 8)
    assert res["committed_until"] == 10 * SR + end_first + int(0.12 * SR)  # względem base, w ciszy za mową
    assert res["event"] == "partial" and res["seq"] == 4 and res["session"] == 2 and "suspect" not in res


def test_no_pause_means_nothing_committed():
    res = partial(FakeModel(), build([("p", 0.3)] + phrase(4)))
    assert res["committed"] == "" and res["committed_until"] is None and res["tail"] == words(1, 2, 3, 4)


def test_long_speech_with_few_words_is_suspect():
    res = partial(FakeModel(), build([("p", 0.3), ("w", 1.5), ("p", 0.1), ("w", 1.5), ("p", 0.8)]))
    assert res["suspect"] is True and res["committed"] == "" and res["committed_until"] is None


def test_whole_prompt_sentence_is_suspect_but_sentence_outside_prompt_is_not():
    class EchoModel(FakeModel):
        def __init__(self, phrase_words):
            super().__init__()
            self.phrase_words = phrase_words

        def transcribe(self, audio, language=None, **kw):
            ws = [Word(" " + w, 0.3 + i * 0.5, 0.7 + i * 0.5) for i, w in enumerate(self.phrase_words)]
            return iter([Seg(" " + " ".join(self.phrase_words), 0.3, ws[-1].end, words=ws)]), SimpleNamespace(language=language)

    audio = build([("p", 0.3)] + phrase(3) + [("p", 0.8)])
    assert partial(EchoModel(["To", "jest", "proste."]), audio)["suspect"] is True
    res = partial(EchoModel(["To", "jest", "nowe."]), audio)
    assert "suspect" not in res and res["committed"] == "To jest nowe."


def test_max_window_commits_older_part_of_speech_without_pauses():
    audio = build([("p", 0.3)] + phrase(33))  # ok. 16,8 s bez pauzy >= 0,5 s
    res = partial(FakeModel(), audio, base=2 * SR)
    cutoff = len(audio) / SR - 3.0
    older = [(s, e) for s, e, _k in runs(audio) if e / SR <= cutoff]
    assert res["committed_until"] == 2 * SR + int((older[-1][1] / SR) * SR)
    assert res["committed"].split() == [f"slowo{k}" for k in range(1, len(older) + 1)]


def test_auto_language_picks_best_allowed():
    model = FakeModel(detect=("de", 0.9, [("de", 0.9), ("en", 0.06), ("pl", 0.04)]))
    res = partial(model, build([("p", 0.3)] + phrase(3)), language=None)
    assert res["language"] == "en" and model.calls[0]["language"] == "en"


def test_fast_settings_and_prompt_only_through_hotwords():
    model = FakeModel()
    partial(model, build([("p", 0.3)] + phrase(3)), cfg={**CFG, "vocabulary": ["Jira"]})
    call = model.calls[0]
    assert call["beam_size"] == 1 and call["word_timestamps"] is True and call["vad_filter"] is False
    assert call["hotwords"] == "Jira. Dobrze. To jest proste." and "initial_prompt" not in call


def test_partial_on_silence_is_empty_not_error():
    res = partial(FakeModel(), np.zeros(2 * SR, dtype=np.float32))
    assert res["committed"] == "" and res["tail"] == "" and res["committed_until"] is None and "suspect" not in res


def test_language_detection_failure_uses_first_allowed():
    def boom(audio):
        raise RuntimeError("detektor nie działa")

    model = FakeModel(detect=boom)
    res = partial(model, build([("p", 0.3)] + phrase(3)), language=None)
    assert res["language"] == "pl" and model.calls[0]["language"] == "pl"


def test_vad_failure_commits_nothing_but_still_shows_tail(monkeypatch):
    def broken(audio, opts):
        raise RuntimeError("VAD nie działa")

    monkeypatch.setattr(sys.modules["faster_whisper.vad"], "get_speech_timestamps", broken)
    res = partial(FakeModel(), build([("p", 0.3)] + phrase(5) + [("p", 0.8)] + phrase(3)))
    assert res["committed"] == "" and res["committed_until"] is None and res["tail"] == words(*range(1, 9))
