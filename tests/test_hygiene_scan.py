"""Skan prywatności: przebieg po lokalnym słowniku nazw (bez prawdziwych nazw, bez git)."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hygiene_scan", ROOT / "tools" / "hygiene" / "scan.py")
scan = importlib.util.module_from_spec(spec)
sys.modules["hygiene_scan"] = scan
spec.loader.exec_module(scan)

VOCAB = "# osoby\nAnna Testowa\nFirma Przykładowa  # klient\nJira\n\nAnna Testowa\n"  # duplikat pomijany
EXAMPLE = "Jira\nConfluence\n"


def test_private_terms_skip_public_and_number_by_position():
    assert scan.private_terms(VOCAB, EXAMPLE) == [(1, "Anna Testowa"), (2, "Firma Przykładowa")]
    assert scan.private_terms(VOCAB, "") == [(1, "Anna Testowa"), (2, "Firma Przykładowa"), (3, "Jira")]


def test_scan_reports_position_not_name():
    vocab = scan.vocabulary_patterns(scan.private_terms(VOCAB, EXAMPLE))
    text = "Spotkanie z firma przykładowa w czwartek.\nBez nazw.\nAnna Testowak to inne słowo.\n"
    found = scan.scan_text("docs/notatka.md", text, vocab)
    assert found == ["docs/notatka.md:1: pozycja nr 2 lokalnego słownika nazw (nazwy nie wypisuję)"]
    assert "Przykładowa" not in found[0]  # nazwa nie wycieka do komunikatu


def test_example_file_may_contain_terms():
    vocab = scan.vocabulary_patterns(scan.private_terms(VOCAB, ""))
    assert scan.scan_text("vocabulary.example.txt", "Jira\nAnna Testowa\n", vocab) == []


def test_general_patterns_still_apply_with_vocabulary_pass():
    vocab = scan.vocabulary_patterns(scan.private_terms(VOCAB, EXAMPLE))
    # adres składany z kawałków: sam plik testu nie może zawierać wzorca, bo hook pre-commit skanuje też testy
    line = "mail = " + "ktos" + "@" + "przyklad" + ".pl\n"
    assert scan.scan_text("x.py", line, vocab) == ["x.py:1: adres e-mail"]


def test_missing_local_vocabulary_means_no_patterns(tmp_path, monkeypatch):
    monkeypatch.setattr(scan, "VOCABULARY_FILE", tmp_path / "vocabulary.txt")
    assert scan.local_vocabulary_patterns() == []
