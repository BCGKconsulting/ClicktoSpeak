"""Testy dymne bez GPU, modelu i Windowsa: czysta logika z cts_worker i cts_config.

Uruchamiane w chmurze i lokalnie: `python -m pytest -q`. Segmenty są atrapami (SimpleNamespace) z polami, których
używa cts_worker._filter_segments. Przykłady są fikcyjne.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cts_config as C  # noqa: E402
import cts_worker as W  # noqa: E402

log = logging.getLogger("test")
VOCAB = ["Anna Kowalska", "Jan Nowak", "Urząd Miasta", "Jira", "Confluence"]


def seg(text, lp=-0.2, ns=0.02, cr=1.4, start=0.0, end=1.0):
    return SimpleNamespace(text=text, avg_logprob=lp, no_speech_prob=ns, compression_ratio=cr, words=None, start=start, end=end)


def texts(segments):
    return [s.text.strip() for s in segments]


def test_defaults_have_split_and_filter_keys():
    m = C.DEFAULTS["model"]
    assert m["split_on_pauses"] is True and m["split_max_seconds"] == 28.0
    assert m["hallucination_filter"] is True and m["trim_tail"] is True
    assert C.DEFAULTS["language"]["vocabulary_file"] == "vocabulary.txt"


def test_merge_keeps_defaults_for_missing_keys():
    cfg = C._merge(C.DEFAULTS, {"model": {"beam_size": 2}})
    assert cfg["model"]["beam_size"] == 2
    assert cfg["model"]["split_max_seconds"] == C.DEFAULTS["model"]["split_max_seconds"]
    assert cfg["live"]["tick_seconds"] == C.DEFAULTS["live"]["tick_seconds"]


def test_model_prompt_joins_style_and_vocabulary():
    cfg = {"prompts": {"pl": "Dobrze. To jest proste.", "en": "Okay. It is simple."}, "vocabulary": VOCAB}
    # słownik PRZED wzorcem: faster-whisper zachowuje ostatnie ~223 tokeny podpowiedzi, wzorzec stylu ma zostać
    assert W._model_prompt(cfg, "pl") == "Anna Kowalska, Jan Nowak, Urząd Miasta, Jira, Confluence. Dobrze. To jest proste."
    assert W._model_prompt({"prompts": cfg["prompts"], "vocabulary": []}, "en") == "Okay. It is simple."
    assert W._model_prompt({"prompts": {}, "vocabulary": []}, "pl") is None


def test_filter_drops_hallucinations_and_keeps_speech():
    cfg = {"vocabulary": VOCAB}
    segments = [
        seg(" Dzień dobry, projekt umowy trafi do działu prawnego."),
        seg(" Anna Kowalska, Jan Nowak, Urząd Miasta, Jira, Confluence.", lp=-0.9, ns=0.4),  # echo słownika
        seg(" Mała lushka ce ребенm perium", lp=-1.3, ns=0.5),  # obcy alfabet, bez mowy
        seg(" Anna Kowalska i Jan Nowak przygotują notatkę w Confluence."),  # mowa z nazwami
        seg(" Jan Nowak, Jira and Confluence.", lp=-0.3, ns=0.05),  # prawdziwe wyliczenie, dobre metryki
        seg(" To jest proste kwritten code.", lp=-1.4, ns=0.6),  # śmieci bez mowy
        seg(" Dziękuję.", lp=-0.7, ns=0.5, start=12.0, end=12.6),  # zapchajdziura PO końcu mowy (mowa do 10 s)
    ]
    kept = texts(W._filter_segments(segments, "pl", cfg, log, speech_end_s=10.0))
    assert kept == [
        "Dzień dobry, projekt umowy trafi do działu prawnego.",
        "Anna Kowalska i Jan Nowak przygotują notatkę w Confluence.",
        "Jan Nowak, Jira and Confluence.",
    ]


def test_filter_keeps_confident_thank_you_and_runs_only_when_enabled():
    real = [seg(" Thank you, and I look forward to your reply."), seg(" Thank you.", lp=-0.2, ns=0.05)]
    assert len(W._filter_segments(real, "en", {"vocabulary": []}, log)) == 2
    old = dict(W.FILTER)
    try:
        W.FILTER["enabled"] = False
        junk = [seg(" Mała lushka ce ребенm perium", lp=-1.3, ns=0.5)]
        assert len(W._filter_segments(junk, "pl", {"vocabulary": []}, log)) == 1
    finally:
        W.FILTER.update(old)


def test_echo_filter_removes_prompt_sentences_but_keeps_speech():
    prompt = "Dobrze. Wyjaśnię to teraz krótko. To jest proste, naprawdę. Masz teraz chwilę?"
    segments = [SimpleNamespace(text=" Wyjaśnię to teraz krótko. To jest proste, naprawdę."), SimpleNamespace(text=" Spotkanie przenosimy na środę.")]
    assert W._join_without_echo(segments, prompt, log) == "Spotkanie przenosimy na środę."
