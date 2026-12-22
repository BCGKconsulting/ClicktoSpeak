"""Pełny tor cts_worker._transcribe z atrapą modelu i detektora mowy: wybór języka, kontrola krzyżowa, cięcie po
pauzach, ucięcie ogona, filtry, pola wyniku. Bez GPU i modelu; teksty fikcyjne (atrapa: „slowoN”)."""
from __future__ import annotations

import logging

import pytest
from fakes import SR, FakeModel, Seg, build, install_fake_vad, phrases

import cts_worker as W

log = logging.getLogger("test")
CFG = {"beam_size": 5, "vad_filter": True, "context": False, "cross_check": True, "mismatch_warning": False,
       "prompts": {"pl": "Dobrze. To jest proste.", "en": "Okay. It is simple."}, "vocabulary": []}
UNSURE = ("pl", 0.6, [("pl", 0.6), ("en", 0.4)])


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    install_fake_vad(monkeypatch)
    monkeypatch.setattr(W, "SPLIT", dict(W.SPLIT, enabled=True, max_seconds=28.0, slack_seconds=2.0, min_pause_ms=300,
                                         late_window_seconds=12.0, quiet_ratio=0.3))
    monkeypatch.setattr(W, "FILTER", dict(W.FILTER, enabled=True, trim_tail=True))
    W._reset_caches()
    yield
    W._reset_caches()


def transcribe(model, audio, language="auto", cfg=None):
    return W._transcribe(model, {"audio": audio, "language": language, "allowed": ["pl", "en"]}, cfg or CFG, log)


def all_words(n_phrases, words=5):
    return " ".join(" ".join(f"slowo{k}" for k in range(p * words + 1, p * words + words + 1)) + "." for p in range(n_phrases))


def test_result_has_expected_fields_and_full_text():
    res = transcribe(FakeModel(), build(phrases(3)))
    assert {"text", "language", "language_probability", "seconds", "audio_seconds", "forced_language", "mismatch",
            "corrected", "correction"} <= set(res)
    assert res["text"] == all_words(3) and res["language"] == "pl" and res["forced_language"] is False
    assert res["corrected"] is None and res["correction"] is None and res["mismatch"] is None


def test_forced_language_skips_detection():
    model = FakeModel(detect=("en", 0.99, [("en", 0.99), ("pl", 0.01)]))
    res = transcribe(model, build(phrases(3)), language="pl")
    assert res["language"] == "pl" and model.detects == [] and {c["language"] for c in model.calls} == {"pl"}


def test_forced_language_mismatch_warning_when_enabled():
    model = FakeModel(detect=("en", 0.95, [("en", 0.95), ("pl", 0.05)]))
    res = transcribe(model, build(phrases(3)), language="pl", cfg={**CFG, "mismatch_warning": True})
    assert res["mismatch"] == "en" and res["language"] == "pl"


def test_auto_sure_detects_in_three_windows_without_cross_check():
    model = FakeModel(detect=("en", 0.97, [("en", 0.97), ("pl", 0.01)]))
    audio = build(phrases(3))  # > 8 s: trzy okna detekcji
    res = transcribe(model, audio)
    assert res["language"] == "en" and len(model.detects) == 3 and len(model.calls) == 1
    assert res["language_probability"] == pytest.approx(0.97)


def test_unsure_cross_check_prefers_coverage_before_confidence():
    # angielska wersja pewniejsza, ale gubi połowę nagrania: wygrywa polska (pokrycie najpierw)
    model = FakeModel(detect=UNSURE, conf={"pl": -0.4, "en": -0.1}, keep={"en": 0.5})
    res = transcribe(model, build(phrases(4)))
    assert res["language"] == "pl" and res["forced_language"] is False
    assert sorted({c["language"] for c in model.calls}) == ["en", "pl"]


def test_unsure_cross_check_switches_to_clearly_more_confident_language():
    model = FakeModel(detect=UNSURE, conf={"pl": -0.4, "en": -0.1})
    res = transcribe(model, build(phrases(4)))
    assert res["language"] == "en" and res["forced_language"] is True


def test_unsure_without_cross_check_keeps_detector_choice():
    model = FakeModel(detect=UNSURE, conf={"pl": -0.4, "en": -0.1})
    res = transcribe(model, build(phrases(4)), cfg={**CFG, "cross_check": False})
    assert res["language"] == "pl" and {c["language"] for c in model.calls} == {"pl"}


def test_language_outside_allowed_is_replaced_by_best_allowed():
    model = FakeModel(detect=("de", 0.9, [("de", 0.9), ("pl", 0.07), ("en", 0.03)]))
    res = transcribe(model, build(phrases(3)), cfg={**CFG, "cross_check": False})
    assert res["language"] == "pl" and res["forced_language"] is True


def test_trim_tail_cuts_silence_after_speech_before_model():
    audio = build(phrases(2) + [("p", 3.0)])
    model = FakeModel()
    res = transcribe(model, audio, language="pl")
    speech_end = int((audio != 0).nonzero()[0][-1]) + 1
    # ucięte za mową z marginesem, dokładna próbka zależy od zaokrągleń — przedział, nie równość
    assert speech_end < model.calls[0]["n"] <= speech_end + int(W.FILTER["tail_margin_s"] * SR) + 1
    assert res["audio_seconds"] == pytest.approx(model.calls[0]["n"] / SR, abs=0.01)


def test_trim_tail_off_keeps_whole_recording(monkeypatch):
    monkeypatch.setitem(W.FILTER, "trim_tail", False)
    audio = build(phrases(2) + [("p", 3.0)])
    model = FakeModel()
    transcribe(model, audio, language="pl")
    assert model.calls[0]["n"] == len(audio)


def test_long_recording_is_cut_on_pauses_and_text_is_complete(monkeypatch):
    # bez ucięcia ogona: końcowa cisza (0,8 s) leży blisko progu _trim_tail (0,3 s marginesu + 0,5 s), a test dotyczy cięcia
    monkeypatch.setitem(W.FILTER, "trim_tail", False)
    audio = build(phrases(16))  # ok. 51 s, pauzy równej długości: cięcie na pierwszej w późnym oknie
    model = FakeModel()
    res = transcribe(model, audio, language="pl")
    assert len(model.calls) >= 2 and all(c["n"] <= 30 * SR for c in model.calls)
    assert sum(c["n"] for c in model.calls) == len(audio)  # kawałki pokrywają całe nagranie, bez zakładek
    assert res["text"] == all_words(16)  # żadne słowo nie zginęło ani nie zdublowało się na cięciu


def test_filters_keep_normal_speech_and_drop_prompt_echo():
    # echo = charakterystyczne (>= 4 słowa) zdanie wzorca na początku segmentu; krótkie zwroty („Dobrze.”) zostają
    cfg = {**CFG, "prompts": {"pl": "Dobrze. Wyjaśnię to teraz krótko.", "en": "Okay."}}
    model = FakeModel(text=lambda words, lang: ("Wyjaśnię to teraz krótko. " if words[0] == "slowo1" else "") + " ".join(words) + ".")
    assert transcribe(model, build(phrases(2)), language="pl", cfg=cfg)["text"] == all_words(2)
    model = FakeModel(text=lambda words, lang: ("Dobrze. " if words[0] == "slowo1" else "") + " ".join(words) + ".")
    assert transcribe(model, build(phrases(2)), language="pl", cfg=cfg)["text"] == "Dobrze. " + all_words(2)


def test_prompt_goes_through_initial_prompt_only_for_short_fragments():
    cfg = {**CFG, "vocabulary": ["Jira"]}
    model = FakeModel()
    transcribe(model, build(phrases(2)), language="pl", cfg=cfg)
    assert model.calls[0]["initial_prompt"] == "Jira. Dobrze. To jest proste." and model.calls[0]["hotwords"] is None


@pytest.mark.parametrize("offset, kept", [(0.1, False), (-0.6, True)])  # filtr ma margines 0,3 s przed końcem mowy
def test_tail_phrase_after_speech_is_dropped_via_speech_end(offset, kept):
    # „Dziękuję.” z dobrymi metrykami, ale zaczynające się już za końcem mowy wg VAD: odrzucane tylko dzięki temu,
    # że _transcribe przekazuje speech_end_s do filtrów. Kontrola pozytywna: ta sama fraza jeszcze w mowie zostaje.
    audio = build(phrases(2) + [("p", 2.0)])
    speech_end = int((audio != 0).nonzero()[0][-1] + 1) / SR

    class TailModel(FakeModel):
        def transcribe(self, a, language=None, **kw):
            segs, info = super().transcribe(a, language=language, **kw)
            segs = list(segs) + [Seg(" Dziękuję.", speech_end + offset, speech_end + offset + 0.15)]
            return iter(segs), info

    res = transcribe(TailModel(), audio, language="pl")
    assert res["text"] == (all_words(2) + " Dziękuję." if kept else all_words(2))


def test_language_detection_failure_falls_back_to_whisper():
    def boom(audio):
        raise RuntimeError("detektor nie działa")

    model = FakeModel(detect=boom)
    res = transcribe(model, build(phrases(3)))
    assert res["text"] == all_words(3) and model.calls[0]["language"] is None  # język zostawiony Whisperowi


def test_whisper_language_outside_allowed_is_rerun_in_best_allowed():
    def boom(audio):
        raise RuntimeError("detektor nie działa")

    class GermanModel(FakeModel):
        def transcribe(self, audio, language=None, **kw):
            segs, info = super().transcribe(audio, language=language, **kw)
            if language is None:
                info.language, info.all_language_probs = "de", [("de", 0.8), ("en", 0.15), ("pl", 0.05)]
            return segs, info

    model = GermanModel(detect=boom)
    res = transcribe(model, build(phrases(3)))
    assert [c["language"] for c in model.calls] == [None, "en"] and res["language"] == "en" and res["forced_language"]
