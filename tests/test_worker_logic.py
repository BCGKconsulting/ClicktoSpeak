"""Testy czystej logiki cts_worker po recenzji z 22.10.2026: cięcie po pauzach z atrapą VAD, cache po tożsamości
tablicy, filtry halucynacji (fałszywe odrzucenia), kolejność podpowiedzi. Bez GPU i modelu; przykłady fikcyjne."""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cts_worker as W  # noqa: E402

log = logging.getLogger("test")
SR = W.SAMPLE_RATE


def seg(text, lp=-0.2, ns=0.02, cr=1.4, start=0.0, end=1.0):
    return SimpleNamespace(text=text, avg_logprob=lp, no_speech_prob=ns, compression_ratio=cr, words=None, start=start, end=end)


def speech(*ranges_s):
    """Atrapa odcinków mowy Silero: (start, end) w sekundach -> próbki."""
    return [{"start": int(a * SR), "end": int(b * SR)} for a, b in ranges_s]


class Audio(bytearray):
    """Udaje tablicę audio: ma tylko długość (cięcie liczy granice, nie czyta próbek)."""


@pytest.fixture(autouse=True)
def _clean_caches():
    W._reset_caches()
    yield
    W._reset_caches()


def bounds_with(monkeypatch, seconds, ts):
    audio = Audio(int(seconds * SR))
    monkeypatch.setattr(W, "_speech_timestamps", lambda a: ts)
    return [(round(a / SR, 1), round(b / SR, 1)) for a, b in W._chunk_bounds(audio)]


def test_short_recording_is_one_chunk(monkeypatch):
    assert bounds_with(monkeypatch, 29.5, speech((0, 29.5))) == [(0.0, 29.5)]  # do max+slack jeden kawałek


def test_cut_in_longest_late_pause(monkeypatch):
    ts = speech((0, 10), (10.4, 20), (21.0, 27), (27.3, 40))
    assert bounds_with(monkeypatch, 40, ts) == [(0.0, 20.5), (20.5, 40.0)]  # pauza 20–21 s wygrywa z 27–27.3


def test_pause_straddling_limit_counts(monkeypatch):
    ts = speech((0, 27.5), (29.0, 45))
    assert bounds_with(monkeypatch, 45, ts) == [(0.0, 28.0), (28.0, 45.0)]  # cięcie najdalej na limicie


def test_no_late_pause_uses_early_only_if_long_enough(monkeypatch):
    assert bounds_with(monkeypatch, 45, speech((0, 1.0), (2.0, 45))) == [(0.0, 28.0), (28.0, 45.0)]  # nie 1 s
    assert bounds_with(monkeypatch, 45, speech((0, 15.0), (15.6, 45))) == [(0.0, 15.3), (15.3, 45.0)]  # >= pół limitu


def test_vad_failure_falls_back_to_hard_cuts(monkeypatch):
    assert bounds_with(monkeypatch, 70, None) == [(0.0, 28.0), (28.0, 56.0), (56.0, 70.0)]


def test_cache_is_per_array_identity(monkeypatch):
    a = Audio(int(40 * SR))
    b = Audio(int(40 * SR))
    calls = []

    def fake_ts(audio):
        calls.append(audio)
        return speech((0, 10), (10.4, 20), (21.0, 40))

    monkeypatch.setattr(W, "_speech_timestamps", fake_ts)
    W._chunk_bounds(a)
    W._chunk_bounds(a)
    W._chunk_bounds(b)
    assert len(calls) == 2  # ta sama tablica z cache, inna liczona od nowa (mimo tej samej długości)


def test_no_speech_hard_keeps_confident_long_speech():
    s = [seg(" Dobrze, w takim razie wyślę raport jutro rano i dam znać.", lp=-0.2, ns=0.65)]
    assert len(W._filter_segments(s, "pl", {"vocabulary": []}, log)) == 1
    assert len(W._filter_segments([seg(" Dziękuję.", lp=-0.6, ns=0.65)], "pl", {"vocabulary": []}, log)) == 0


def test_tail_phrase_dropped_only_after_speech_or_with_bad_metrics():
    cfg = {"vocabulary": []}
    real = [seg(" Proszę o potwierdzenie.", start=0, end=2), seg(" Dziękuję.", lp=-0.6, ns=0.3, start=2.1, end=2.8)]
    assert len(W._filter_segments(real, "pl", cfg, log, speech_end_s=2.9)) == 2  # „Dziękuję” w mowie zostaje
    echo = [seg(" Proszę o potwierdzenie.", start=0, end=2), seg(" Dziękuję.", lp=-0.6, ns=0.3, start=4.0, end=4.6)]
    assert len(W._filter_segments(echo, "pl", cfg, log, speech_end_s=2.9)) == 1  # po końcu mowy wypada
    assert len(W._filter_segments(echo, "pl", cfg, log, speech_end_s=2.9, final=False)) == 2  # kawałek w trakcie
    bad = [seg(" Thank you.", lp=-1.1, ns=0.7)]
    assert len(W._filter_segments(bad, "en", cfg, log)) == 0


def test_vocab_echo_needs_consecutive_entries():
    cfg = {"vocabulary": ["Anna Nowak", "Jan Kowalski", "Ewa Zielińska", "Jira", "Confluence"]}
    copy_of_list = [seg(" Anna Nowak, Jan Kowalski, Ewa Zielińska, Jira, Confluence.", lp=-0.3, ns=0.05)]
    assert len(W._filter_segments(copy_of_list, "pl", cfg, log)) == 0  # 5 kolejnych pozycji = echo
    real_list = [seg(" Anna Nowak, Jira i Confluence.", lp=-0.6, ns=0.05)]
    assert len(W._filter_segments(real_list, "pl", cfg, log)) == 1  # pozycje 0, 3, 4: brak 3 kolejnych
    three_weak = [seg(" Anna Nowak, Jan Kowalski, Ewa Zielińska.", lp=-0.9, ns=0.3)]
    assert len(W._filter_segments(three_weak, "pl", cfg, log)) == 0
    three_confident = [seg(" Anna Nowak, Jan Kowalski, Ewa Zielińska.", lp=-0.2, ns=0.02)]
    assert len(W._filter_segments(three_confident, "pl", cfg, log)) == 1  # 3 pozycje z dobrą pewnością zostają


def test_single_greek_symbol_survives_and_garbage_is_removed():
    cfg = {"vocabulary": []}
    out = W._filter_segments([seg(" Czas odpowiedzi 10 μs wynosi dużo.")], "pl", cfg, log)
    assert out and "μs" in out[0].text
    out = W._filter_segments([seg(" Mała lushka ce ребенm perium dalej tekst", lp=-0.3, ns=0.1)], "pl", cfg, log)
    assert out and "ребенm" not in out[0].text and "dalej tekst" in out[0].text
    assert W._filter_segments([seg(" Мала лушка це", lp=-1.3, ns=0.5)], "pl", cfg, log) == []


def test_prompt_puts_vocabulary_before_style():
    cfg = {"prompts": {"pl": "Dobrze. To jest proste.", "en": "Okay."}, "vocabulary": ["Jira"]}
    assert W._model_prompt(cfg, "pl") == "Jira. Dobrze. To jest proste."
    assert W._model_prompt(cfg, None) == "Jira. Dobrze. To jest proste."  # bez języka: wzorzec pierwszego z listy


def test_prompt_for_language_without_own_style_has_no_foreign_style():
    cfg = {"prompts": {"pl": "Dobrze. To jest proste.", "en": "Okay."}, "vocabulary": ["Jira"]}
    assert W._model_prompt(cfg, "de") == "Jira."  # nie polski wzorzec dla niemieckiej mowy
    assert W._model_prompt({**cfg, "vocabulary": []}, "de") is None


def test_quiet_background_chunk_is_skipped(monkeypatch):
    np = pytest.importorskip("numpy")
    rng = np.random.default_rng(1)
    loud = rng.normal(0, 0.2, 40 * SR).astype("float32")  # mowa przy mikrofonie
    quiet = rng.normal(0, 0.02, 20 * SR).astype("float32")  # tło po tym, jak mówca zamilkł (-20 dB)
    audio = np.concatenate([loud, quiet])
    monkeypatch.setattr(W, "_speech_timestamps", lambda a: speech((0, 20), (20.5, 40), (41.5, 60)))
    calls = []

    class FakeModel:
        def transcribe(self, frag, language=None, **kw):
            calls.append(len(frag))
            s = SimpleNamespace(text=f" frag{len(frag)}", start=0.0, end=len(frag) / SR, avg_logprob=-0.1,
                                no_speech_prob=0.01, compression_ratio=1.2, words=None)
            return iter([s]), SimpleNamespace(language=language or "pl")

    segs, info = W._run(FakeModel(), audio, "pl", {}, "wzorzec")
    assert len(calls) == 2 and max(calls) <= 28 * SR + 1  # dwa głośne kawałki przepisane, cichy pominięty
    assert all("frag" in s.text for s in segs) and info.language == "pl"


def test_replace_works_for_namespace_and_dataclass():
    import dataclasses

    @dataclasses.dataclass
    class Seg:
        text: str
        start: float

    assert W._replace(Seg("a", 1.0), start=2.0).start == 2.0
    ns = SimpleNamespace(text="a", start=1.0)
    assert W._replace(ns, start=3.0).start == 3.0 and ns.start == 1.0
