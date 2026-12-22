"""Normalizacja liczb do WER w bench/ (wer_norm): cyfry i liczebniki PL/EN liczą się jako to samo słowo.
Przykłady fikcyjne; bez GPU i modelu — skrypty bench/ są tu tylko importowane, nie uruchamiane."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))

import wer_norm as N  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location(name, BENCH / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("digits, spelled", [
    # daty
    ("24 października", "dwudziestego czwartego października"),
    ("1 maja 2026", "pierwszego maja dwa tysiące dwudziestego szóstego"),
    ("3 listopada", "trzeciego listopada"),
    ("on the 24th of October", "on the twenty-fourth of October"),
    ("the 2nd of May", "the second of May"),
    # godziny
    ("o 15:30", "o piętnastej trzydzieści"),
    ("o 8:05", "o ósmej pięć"),
    ("at 12:45", "at twelve forty-five"),
    # kwoty do milionów
    ("2500 zł", "dwa tysiące pięćset złotych"),
    ("2 500 zł", "dwa tysiące pięćset złotych"),
    ("5 200 000 zł", "pięć milionów dwieście tysięcy złotych"),
    ("1 999 999", "milion dziewięćset dziewięćdziesiąt dziewięć tysięcy dziewięćset dziewięćdziesiąt dziewięć"),
    ("$1,200", "one thousand two hundred dollars"),
    ("205 dollars", "two hundred and five dollars"),
    ("123 osoby", "sto dwadzieścia trzy osoby"),
    # cyfra + mnożnik słowny
    ("5 milionów zł", "pięć milionów złotych"),
    ("2 tysiące zł", "dwa tysiące złotych"),
    # godziny z zerem i pełne
    ("o 10:05", "o dziesiątej zero pięć"),
    ("o 10:05", "o dziesiątej pięć"),
    ("o 15:00", "o piętnastej"),
])
def test_digits_and_words_normalize_the_same(digits, spelled):
    assert N.words(digits) == N.words(spelled)


def test_separate_numbers_stay_separate():
    # godzina to dwie liczby, a „trzecia czwarta” to dwa liczebniki — nie jedna suma
    assert N.words("piętnasta trzydzieści") == ["15", "30"]
    assert N.words("trzecia czwarta") == ["3", "4"]
    assert N.words("rok 2024, 100 osób") == ["rok", "2024", "100", "osób"]  # 4 cyfry + 3 cyfry to nie grupa tysięcy


def test_and_joins_only_after_hundreds_or_thousands():
    assert N.words("two hundred and five") == ["205"]
    assert N.words("twenty and five") == ["20", "and", "5"]  # „and” między dziesiątkami a jednościami to słowo
    assert N.words("bread and one egg") == ["bread", "and", "1", "egg"]


def test_dollar_sign_before_amount_becomes_currency_word():
    assert N.words("$300") == N.words("300 dollars") == ["300", "usd"]


def test_text_without_numbers_is_only_lowercased_and_split():
    assert N.words("Ala, ma kota!") == ["ala", "ma", "kota"]
    assert N.words("Narzędzie Alfa i Beta") == ["narzędzie", "alfa", "i", "beta"]


def test_sim_wer_counts_number_spelling_as_no_error():
    sim = _load("live_chunks_sim")
    ref = "Spotkanie dwudziestego czwartego października o piętnastej trzydzieści."
    assert sim.wer(ref, "Spotkanie 24 października o 15:30.") == 0.0
    assert sim.wer(ref, "Spotkanie 25 października o 15:30.") > 0.0  # inna liczba to dalej błąd


def test_ab_chunking_norm_uses_number_normalization():
    ab = _load("ab_chunking")
    assert ab.norm("Faktura na 2 500 zł") == ab.norm("Faktura na dwa tysiące pięćset złotych")
    # zgubione bloki i liczby słów liczone jak dawniej, bez normalizacji liczb (raporty porównywalne)
    assert ab.norm_raw("Faktura na 2 500 zł") == ["faktura", "na", "2", "500", "zł"]
    assert ab.wer(ab.norm("on the twenty-fourth of October"), ab.norm("on the 24th of October")) == 0.0
