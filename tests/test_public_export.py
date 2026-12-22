"""Eksport kopii publicznej (tools/public/export.py) i skan publiczny (tools/hygiene/scan.py --public).

Wszystkie ślady i wzorce lokalne są fikcyjne: ten plik trafia do kopii publicznej i sam przechodzi skan.
Eksport „na czysto” idzie z tymczasowego repo git z fikcyjnymi plikami, nie z prawdziwego drzewa."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


scan = _load("hygiene_scan_public", ROOT / "tools" / "hygiene" / "scan.py")
export = _load("public_export", ROOT / "tools" / "public" / "export.py")

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="brak gita")

# Fikcyjny plik lokalnych wzorców właściciela (format jak tools/hygiene/local_patterns.example.txt).
LOCAL_TEXT = (
    "# komentarz\n"
    "\n"
    r"katalog roboczy = (?i)[A-Z]:[\\/]+Workshop(?!\w)" "\n"
    "nazwa wewnętrznego narzędzia = (?i)DemoRecorder|SampleMuter\n"
    r"skrót autora = (?<![\w.-])QZ(?![\w-])" "\n"
)
# (linia z fikcyjnym śladem, oczekiwany rodzaj): wzorzec ogólny skanu i po jednej na każdy wzorzec lokalny
TRACES = [
    ("cache at C:/" + "Us" + "ers" + "/someone/cache", "ścieżka profilu użytkownika Windows"),
    ("path = r'D:" + "\\" + "Workshop" + "\\app'", "katalog roboczy"),
    ("shared with DemoRecorder", "nazwa wewnętrznego narzędzia"),
    ("signal for samplemuter", "nazwa wewnętrznego narzędzia"),
    ("# QZ prefers short output", "skrót autora"),
]
CLEAN = (
    "Push-to-talk dictation for Windows.\n"
    "Supports QZX files? No: audio is kept in RAM.\n"
    "Workshops and recorder settings live in config.example.toml.\n"
    "Models go to models/ next to the program (C:/Program Files is not used).\n"
)
FAKE_USER = "jkowal" + "ski"
OTHER_MAIL = "ktos" + "@" + "przyklad" + ".pl"


@pytest.fixture(autouse=True)
def _no_owner_files(monkeypatch, tmp_path):
    # testy w procesie nie mogą zależeć od lokalnych plików właściciela (wzorce, słownik) obok prawdziwego repo
    monkeypatch.setattr(scan, "LOCAL_PATTERNS_FILE", tmp_path / "brak_wzorcow.txt")
    monkeypatch.setattr(scan, "VOCABULARY_FILE", tmp_path / "brak_slownika.txt")


def _patterns():
    return scan.PUBLIC_PATTERNS + scan.parse_local_patterns(LOCAL_TEXT)


@pytest.mark.parametrize("line,label", TRACES)
def test_public_scan_detects_each_kind_of_trace(line, label):
    assert scan.scan_text("docs/x.md", line + "\n", [], _patterns()) == [f"docs/x.md:1: {label}"]


def test_public_scan_passes_clean_file():
    assert scan.scan_text("README.md", CLEAN, [], _patterns()) == []


def test_local_patterns_format():
    parsed = scan.parse_local_patterns(LOCAL_TEXT)
    assert [label for _, label in parsed] == ["katalog roboczy", "nazwa wewnętrznego narzędzia", "skrót autora"]
    # wielkość liter rozróżniana, chyba że wzorzec zaczyna się od (?i)
    assert scan.scan_text("x.md", "qz wrote this\n", [], parsed) == []
    assert scan.scan_text("x.md", "see demorecorder\n", [], parsed) == ["x.md:1: nazwa wewnętrznego narzędzia"]
    assert scan.parse_local_patterns("# tylko komentarz\n\n") == []
    with pytest.raises(ValueError, match="wiersz 2"):
        scan.parse_local_patterns("ok = a\nbez znaku rownosci\n")
    with pytest.raises(ValueError, match="wiersz 1"):
        scan.parse_local_patterns("zly = (niedomkniety\n")


def test_public_patterns_read_the_local_file(monkeypatch, tmp_path):
    monkeypatch.setenv("USERNAME", "runner")
    line = "shared with DemoRecorder\n"
    assert scan.local_public_patterns() is None  # brak pliku: tylko wzorce ogólne
    assert scan.scan_text("a.md", line, [], scan.public_patterns()) == []
    local = tmp_path / "local_patterns.txt"
    local.write_text(LOCAL_TEXT, encoding="utf-8")
    monkeypatch.setattr(scan, "LOCAL_PATTERNS_FILE", local)
    assert scan.scan_text("a.md", line, [], scan.public_patterns()) == ["a.md:1: nazwa wewnętrznego narzędzia"]


def test_local_patterns_file_can_never_be_committed():
    found = scan.scan_files(["tools/hygiene/local_patterns.txt", "tools/hygiene/local_patterns.example.txt"])
    assert len(found) == 1 and found[0].startswith("tools/hygiene/local_patterns.txt: plik tego rodzaju")


def test_public_scan_detects_windows_username_without_printing_it(monkeypatch):
    monkeypatch.setenv("USERNAME", FAKE_USER)
    found = scan.scan_text("notes.md", "Author: " + FAKE_USER.capitalize() + "\n", [], scan.public_patterns())
    assert found == ["notes.md:1: nazwa użytkownika Windows"]
    assert FAKE_USER not in found[0].casefold()


def test_generic_or_short_usernames_are_ignored():
    assert scan.username_pattern("runner") is None and scan.username_pattern("ab") is None
    assert scan.username_pattern(FAKE_USER).search("by " + FAKE_USER)


def test_scan_without_public_flag_is_unchanged():
    traces = "".join(line + "\n" for line, _ in TRACES)
    assert scan.scan_text("docs/x.md", traces, []) == []  # te ślady tylko z --public
    assert scan.scan_text("x.py", "mail = " + OTHER_MAIL + "\n", []) == ["x.py:1: adres e-mail"]
    assert scan.parse_args([]) == (False, False, None)
    assert scan.parse_args(["--staged"]) == (True, False, None)
    assert scan.parse_args(["--public"]) == (False, True, None)


def test_only_the_contact_address_is_allowed():
    allowed = sorted(scan.ALLOWED_EMAILS)[0]
    assert len(scan.ALLOWED_EMAILS) == 1
    assert scan.scan_text("SECURITY.md", "email `" + allowed + "`\n", []) == []
    assert scan.scan_text("SECURITY.md", "Email " + allowed.upper() + ".\n", []) == []
    both = "write to " + allowed + " or " + OTHER_MAIL + "\n"
    assert scan.scan_text("SECURITY.md", both, []) == ["SECURITY.md:1: adres e-mail"]


def test_exclude_list_parsing_and_matching():
    entries = export.load_excludes("# komentarz\nCLAUDE.md\n\ndocs/*-brief.md  # briefy\ntools/cloud/\n")
    assert entries == ["CLAUDE.md", "docs/*-brief.md", "tools/cloud/"]
    assert export.is_excluded("docs/tests-brief.md", entries)
    assert export.is_excluded("tools/cloud/setup.sh", entries)
    assert not export.is_excluded("docs/ARCHITECTURE.md", entries)
    assert not export.is_excluded("tools/cloudy.txt", entries)
    assert not export.is_excluded("sub/CLAUDE.md", entries)


def test_real_exclude_list_covers_workshop_files():
    entries = export.load_excludes((ROOT / "tools" / "public" / "exclude.txt").read_text(encoding="utf-8"))
    for rel in ("CLAUDE.md", "docs/live-chunks-brief.md", "tools/cloud/session-start.sh", ".claude/settings.json"):
        assert export.is_excluded(rel, entries), rel
    for rel in ("CONTRIBUTING.md", "docs/ARCHITECTURE.md", "tools/hygiene/scan.py", "bench/hallu_check.py"):
        assert not export.is_excluded(rel, entries), rel


def _fake_repo(tmp_path: Path, files: dict[str, str], local_patterns: str | None = None) -> Path:
    repo = tmp_path / "repo"
    for rel in ("tools/public/export.py", "tools/public/exclude.txt", "tools/hygiene/scan.py"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, repo / rel)
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    if local_patterns is not None:  # po `git add`: plik lokalny jest poza gitem, jak u właściciela
        (repo / "tools" / "hygiene" / "local_patterns.txt").write_text(local_patterns, encoding="utf-8")
    return repo


def _run_export(repo: Path, target: Path, allow_missing: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", USERNAME="runner", USER="runner")
    flags = [export.ALLOW_MISSING] if allow_missing else []
    return subprocess.run([sys.executable, str(repo / "tools" / "public" / "export.py"), *flags, str(target)],
                          cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)


FAKE_FILES = {
    "README.md": CLEAN,
    "app.py": "print('hello')\n",
    # pliki z listy wykluczeń dostają fikcyjne ślady z TRACES: eksport ich nie kopiuje, więc skan kopii przechodzi
    "CLAUDE.md": TRACES[0][0] + "\n",
    "docs/demo-brief.md": TRACES[4][0] + "\n",
    "docs/ARCHITECTURE.md": "Plain architecture notes.\n",
    "tools/cloud/setup.sh": "echo " + TRACES[2][0] + "\n",
    ".claude/settings.json": "{}\n",
}


@needs_git
def test_export_skips_excluded_files_and_passes_clean_copy(tmp_path):
    repo = _fake_repo(tmp_path, FAKE_FILES)
    out = tmp_path / "out"
    r = _run_export(repo, out)
    assert r.returncode == 0, r.stdout + r.stderr
    for rel in ("CLAUDE.md", "docs/demo-brief.md", "tools/cloud/setup.sh", ".claude/settings.json"):
        assert not (out / rel).exists(), rel
        assert "  " + rel in r.stdout  # lista pominiętych
    for rel in ("README.md", "app.py", "docs/ARCHITECTURE.md", "tools/hygiene/scan.py", "tools/public/export.py"):
        assert (out / rel).read_bytes() == (repo / rel).read_bytes(), rel
    assert not (out / ".git").exists()  # bez git init
    assert "skopiowano 6 plików" in r.stdout and "pominięto 4 plików" in r.stdout
    assert "skan publiczny: OK (6 plików)" in r.stdout
    assert "OSTRZEŻENIE: brak lokalnego pliku wzorców" in r.stdout  # kopia sprawdzona tylko wzorcami ogólnymi


@needs_git
def test_export_refuses_without_local_patterns_file(tmp_path):
    repo = _fake_repo(tmp_path, FAKE_FILES)
    out = tmp_path / "out"
    r = _run_export(repo, out, allow_missing=False)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "brak lokalnego pliku wzorców" in r.stdout and export.ALLOW_MISSING in r.stdout
    assert not out.exists()  # odmowa przed skopiowaniem czegokolwiek


@needs_git
def test_export_with_local_patterns_file_checks_owner_traces(tmp_path):
    repo = _fake_repo(tmp_path, FAKE_FILES, local_patterns=LOCAL_TEXT)
    out = tmp_path / "out"
    r = _run_export(repo, out, allow_missing=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OSTRZEŻENIE" not in r.stdout
    assert not (out / "tools" / "hygiene" / "local_patterns.txt").exists()  # plik lokalny nie trafia do kopii
    files = dict(FAKE_FILES, **{"docs/ARCHITECTURE.md": "Plain notes.\n" + TRACES[2][0] + "\n"})
    repo2 = _fake_repo(tmp_path / "drugi", files, local_patterns=LOCAL_TEXT)
    r = _run_export(repo2, tmp_path / "out2", allow_missing=False)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "docs/ARCHITECTURE.md:2: nazwa wewnętrznego narzędzia" in r.stdout


@needs_git
def test_export_fails_when_copy_contains_trace(tmp_path):
    files = dict(FAKE_FILES, **{"docs/ARCHITECTURE.md": "Plain notes.\n" + TRACES[0][0] + "\n"})
    repo = _fake_repo(tmp_path, files)
    r = _run_export(repo, tmp_path / "out")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "docs/ARCHITECTURE.md:2: ścieżka profilu użytkownika Windows" in r.stdout


@needs_git
def test_export_refuses_non_empty_target(tmp_path):
    repo = _fake_repo(tmp_path, FAKE_FILES)
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("x", encoding="utf-8")
    r = _run_export(repo, out)
    assert r.returncode == 2 and "nie jest pusty" in r.stdout
    assert sorted(p.name for p in out.iterdir()) == ["keep.txt"]


def test_public_scan_of_directory_reports_relative_paths(tmp_path, monkeypatch, capsys):
    local = tmp_path / "local_patterns.txt"
    local.write_text(LOCAL_TEXT, encoding="utf-8")
    monkeypatch.setattr(scan, "LOCAL_PATTERNS_FILE", local)
    monkeypatch.setenv("USERNAME", "runner")
    (tmp_path / "copy" / "docs").mkdir(parents=True)
    (tmp_path / "copy" / "docs" / "a.md").write_text("ok\n" + TRACES[2][0] + "\n", encoding="utf-8")
    (tmp_path / "copy" / "b.md").write_text(CLEAN, encoding="utf-8")
    files = scan.dir_files(tmp_path / "copy")
    assert files == ["b.md", "docs/a.md"]
    found = scan.scan_files(files, base=tmp_path / "copy", public=scan.public_patterns())
    assert found == ["docs/a.md:2: nazwa wewnętrznego narzędzia"]
    assert scan.main(["--public", str(tmp_path / "copy")]) == 1
    (tmp_path / "copy" / "docs" / "a.md").write_text("ok\n", encoding="utf-8")
    assert scan.main(["--public", str(tmp_path / "copy")]) == 0
    assert "OSTRZEŻENIE" not in capsys.readouterr().out


def test_public_scan_warns_without_local_file_and_stops_on_bad_one(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("USERNAME", "runner")
    (tmp_path / "copy").mkdir()
    (tmp_path / "copy" / "a.md").write_text(TRACES[2][0] + "\n", encoding="utf-8")
    assert scan.main(["--public", str(tmp_path / "copy")]) == 0  # bez pliku lokalnego tego śladu nie widać
    assert "OSTRZEŻENIE: brak lokalnego pliku wzorców" in capsys.readouterr().out
    bad = tmp_path / "local_patterns.txt"
    bad.write_text("zly = (niedomkniety\n", encoding="utf-8")
    monkeypatch.setattr(scan, "LOCAL_PATTERNS_FILE", bad)
    assert scan.main(["--public", str(tmp_path / "copy")]) == 2
    assert "wiersz 1" in capsys.readouterr().out
