"""Skan prywatności i sekretów dla repo ClicktoSpeak (tylko biblioteka standardowa).

Użycie: `python tools/hygiene/scan.py` (wszystkie pliki śledzone przez git) albo `--staged` (hook pre-commit).
Kończy się kodem 1, gdy znajdzie: plik, który nigdy nie może trafić do repo (konfiguracja i dane użytkownika, logi,
nagrania, klucze), albo treść wyglądającą na sekret, adres e-mail lub ścieżkę z czyjejś maszyny.
Reguły w tym pliku są ogólne (wzorce) i nie zawierają żadnych prawdziwych nazw: te leżą tylko w lokalnych
plikach właściciela, poza repo.

Dodatkowo, gdy w katalogu programu leży lokalny `vocabulary.txt` (słownik nazw własnych, poza repo), skan sprawdza,
czy żadna jego pozycja nie trafiła do commitowanej treści: wpis w komunikacie podaje tylko numer pozycji w słowniku,
nigdy nazwę. Pozycje obecne też w `vocabulary.example.txt` są publiczne (np. nazwy popularnych narzędzi) i nie liczą
się. Bez pliku słownika (chmura, CI) ten przebieg jest pomijany.

Skan publiczny: `--public [katalog]` dokłada wzorce tego, co nie może trafić do kopii publikowanej: ogólne
(ścieżka profilu i nazwa użytkownika Windows) oraz własne wzorce właściciela z lokalnego pliku
`tools/hygiene/local_patterns.txt` (poza repo; format w `local_patterns.example.txt`). Bez tego pliku (kopia
publiczna, CI) skan publiczny sprawdza tylko wzorce ogólne i mówi o tym w ostrzeżeniu. Z katalogiem skanuje
wszystkie pliki w nim (kopia z `tools/public/export.py`, bez gita), bez katalogu pliki śledzone przez git.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FORBIDDEN_PATHS = [
    re.compile(p)
    for p in (
        r"^config\.toml$", r"^vocabulary\.txt$", r"^state\.json$", r"^secrets/", r"^logs/", r"^models/",
        r"^wheelhouse/", r"^\.venv/", r"\.wav$", r"\.log$", r"\.key$", r"^\.env", r"\.pem$", r"\.pfx$",
        r"^bench/ref_vocab_", r"^bench/vocab_results_", r"^tools/hygiene/local_patterns\.txt$",
    )
]
# Pliki, w których wzorce występują z natury (opis reguł), więc skan treści je pomija.
CONTENT_EXEMPT = {"tools/hygiene/scan.py", "CLAUDE.md", ".gitignore"}
# Adresy, które mają być publiczne (kanał kontaktu w dokumentach); każdy inny adres e-mail zatrzymuje skan.
ALLOWED_EMAILS = {"kontakt@bcgkconsulting.com"}
CONTENT_PATTERNS = [
    (re.compile(r"[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com|example\.com)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "adres e-mail"),
    (re.compile(r"C:\\\\?Users\\\\?[^\\\s]+", re.I), "ścieżka profilu użytkownika Windows"),
    (re.compile(r"/home/(?!runner|user)[a-z0-9_-]+/", re.I), "ścieżka domowa z cudzej maszyny"),
    (re.compile(r"\b(gho|ghp|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"), "token GitHub"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"), "klucz Anthropic"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}"), "klucz API"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "klucz AWS"),
    (re.compile(r"\bxox[abp]-[A-Za-z0-9-]{10,}"), "token Slack"),
    (re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"), "klucz prywatny"),
    (re.compile(r"\b[0-9]{3}-[0-9]{3}-[0-9]{3}\b"), "numer wyglądający na telefon/identyfikator"),
]

# Wzorce ogólne dla kopii publicznej (--public). Ciąg składany z fragmentów: dosłowne wystąpienie w tym pliku
# samo byłoby znaleziskiem skanu kopii. Wzorce właściciela leżą poza repo (LOCAL_PATTERNS_FILE).
PUBLIC_PATTERNS = [
    (re.compile(r"[A-Z]:[\\/]+" + "Us" + "ers" + r"[\\/]+[^\\/\s]+", re.I), "ścieżka profilu użytkownika Windows"),
]
# Lokalne wzorce właściciela (w .gitignore i w FORBIDDEN_PATHS): to, co jest śladem tylko w jego warsztacie.
LOCAL_PATTERNS_FILE = Path(__file__).with_name("local_patterns.txt")


def parse_local_patterns(text: str) -> list[tuple[re.Pattern, str]]:
    """Wiersze `etykieta = wyrażenie regularne`; wiersz zaczynający się od `#` to komentarz. Etykieta trafia do
    komunikatu skanu, więc sama nie może zdradzać nazwy. Wielkość liter rozróżniana, chyba że wzorzec zaczyna się
    od `(?i)`. Zły wiersz zatrzymuje skan (ValueError z numerem wiersza): cichy błąd przepuściłby ślad."""
    out: list[tuple[re.Pattern, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        label, sep, pattern = line.partition("=")
        label, pattern = label.strip(), pattern.strip()
        if not sep or not label or not pattern:
            raise ValueError(f"wiersz {lineno}: oczekiwano `etykieta = wyrażenie regularne`")
        try:
            out.append((re.compile(pattern), label))
        except re.error as e:
            raise ValueError(f"wiersz {lineno}: błędne wyrażenie regularne ({e})") from None
    return out


def local_public_patterns() -> list[tuple[re.Pattern, str]] | None:
    """Wzorce z lokalnego pliku właściciela albo None, gdy pliku nie ma (kopia publiczna, CI)."""
    if not LOCAL_PATTERNS_FILE.exists():
        return None
    return parse_local_patterns(LOCAL_PATTERNS_FILE.read_text(encoding="utf-8-sig"))


# Nazwy kont, które nic nie zdradzają (CI, kontenery) albo są zbyt ogólne, żeby szukać ich w tekście.
GENERIC_USERNAMES = {"runner", "root", "user", "admin", "administrator", "test", "vscode", "codespace"}


def username_pattern(name: str | None = None) -> re.Pattern | None:
    """Wzorzec nazwy bieżącego użytkownika Windows (z USERNAME/USER, nie z pliku), całe słowo. Nazwa nie trafia
    do komunikatu; ogólne i bardzo krótkie nazwy są pomijane, bo dawałyby fałszywe alarmy."""
    name = (os.environ.get("USERNAME") or os.environ.get("USER") or "") if name is None else name
    name = name.strip()
    if len(name) < 3 or name.casefold() in GENERIC_USERNAMES:
        return None
    return re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I)


def public_patterns() -> list[tuple[re.Pattern, str]]:
    user = username_pattern()
    return PUBLIC_PATTERNS + (local_public_patterns() or []) + ([(user, "nazwa użytkownika Windows")] if user else [])


TEXT_SUFFIXES = {".py", ".md", ".toml", ".txt", ".json", ".ps1", ".sh", ".vbs", ".cfg", ".ini", ".yml", ".yaml", ""}
VOCABULARY_FILE = ROOT / "vocabulary.txt"  # lokalny słownik właściciela (w .gitignore); brak pliku = przebieg pomijany
VOCABULARY_EXAMPLE = ROOT / "vocabulary.example.txt"  # wzorzec w repo: jego pozycje są publiczne
VOCAB_EXEMPT = {"vocabulary.example.txt"}  # jedyny plik, w którym pozycje słownika mogą stać z natury


def parse_vocabulary(text: str) -> list[str]:
    """Jak cts_config.parse_vocabulary (jedna nazwa w linii, # = komentarz), powtórzone tu, bo skan jest samodzielny."""
    out: list[str] = []
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry and entry not in out:
            out.append(entry)
    return out


def private_terms(vocabulary: str, example: str = "") -> list[tuple[int, str]]:
    """(numer pozycji, nazwa) z lokalnego słownika bez pozycji publicznych (obecnych we wzorcu); numeracja od 1
    według kolejności w pliku, bo w komunikatach skanu nazwy nie wolno wypisać."""
    public = {t.casefold() for t in parse_vocabulary(example)}
    return [(i, t) for i, t in enumerate(parse_vocabulary(vocabulary), 1) if t.casefold() not in public]


def vocabulary_patterns(terms: list[tuple[int, str]]) -> list[tuple[int, re.Pattern]]:
    # całe słowa/frazy, bez rozróżniania wielkości liter: „Nazwa” w zdaniu tak, „Nazwak” nie
    return [(i, re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)", re.I)) for i, t in terms]


def local_vocabulary_patterns() -> list[tuple[int, re.Pattern]]:
    if not VOCABULARY_FILE.exists():
        return []
    example = VOCABULARY_EXAMPLE.read_text(encoding="utf-8-sig") if VOCABULARY_EXAMPLE.exists() else ""
    return vocabulary_patterns(private_terms(VOCABULARY_FILE.read_text(encoding="utf-8-sig"), example))


def scan_text(rel: str, text: str, vocab: list[tuple[int, re.Pattern]],
              public: list[tuple[re.Pattern, str]] | None = None) -> list[str]:
    """Wyniki dla jednego pliku: wzorce ogólne (poza CONTENT_EXEMPT) i pozycje lokalnego słownika (poza VOCAB_EXEMPT);
    z `public` (skan publiczny) także ślady warsztatu, bez wyjątków dla plików."""
    findings: list[str] = []
    patterns = [] if rel in CONTENT_EXEMPT else CONTENT_PATTERNS
    vocab = [] if rel in VOCAB_EXEMPT else vocab
    for lineno, line in enumerate(text.splitlines(), 1):
        for pat, label in patterns:
            # dozwolony adres kontaktowy nie jest znaleziskiem; każde inne dopasowanie w tej samej linii nadal jest
            if any(m.group(0).casefold() not in ALLOWED_EMAILS for m in pat.finditer(line)):
                findings.append(f"{rel}:{lineno}: {label}")
                break
        for pat, label in public or []:
            if pat.search(line):
                findings.append(f"{rel}:{lineno}: {label}")
                break
        for idx, pat in vocab:
            if pat.search(line):
                findings.append(f"{rel}:{lineno}: pozycja nr {idx} lokalnego słownika nazw (nazwy nie wypisuję)")
                break
    return findings


def git_files(staged: bool) -> list[str]:
    cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"] if staged else ["git", "ls-files"]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


def dir_files(base: Path) -> list[str]:
    """Wszystkie pliki w katalogu (kopia publiczna nie ma gita), ścieżki względne z `/`, bez katalogu `.git`."""
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*")
                  if p.is_file() and ".git" not in p.relative_to(base).parts)


def read_text(rel: str, staged: bool, base: Path = ROOT) -> str | None:
    if staged:
        res = subprocess.run(["git", "show", f":{rel}"], cwd=ROOT, capture_output=True)
        data = res.stdout if res.returncode == 0 else b""
    else:
        p = base / rel
        data = p.read_bytes() if p.exists() else b""
    if b"\x00" in data[:4096]:
        return None  # plik binarny
    return data.decode("utf-8", errors="replace")


def scan_files(files: list[str], staged: bool = False, base: Path = ROOT,
               public: list[tuple[re.Pattern, str]] | None = None) -> list[str]:
    vocab = local_vocabulary_patterns()
    findings: list[str] = []
    for rel in files:
        for pat in FORBIDDEN_PATHS:
            if pat.search(rel):
                findings.append(f"{rel}: plik tego rodzaju nie może trafić do repo ({pat.pattern})")
                break
        else:
            if Path(rel).suffix.lower() not in TEXT_SUFFIXES:
                continue
            text = read_text(rel, staged, base)
            if text is None:
                continue
            findings.extend(scan_text(rel, text, vocab, public))
    return findings


def parse_args(argv: list[str]) -> tuple[bool, bool, Path | None]:
    """(staged, public, katalog skanu publicznego albo None = pliki śledzone przez git)."""
    staged = "--staged" in argv
    public, target = False, None
    if "--public" in argv:
        public = True
        i = argv.index("--public")
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            target = Path(argv[i + 1]).resolve()
    return staged, public, target


def main(argv: list[str] | None = None) -> int:
    staged, public, target = parse_args(sys.argv[1:] if argv is None else argv)
    if target is not None and not target.is_dir():
        print(f"skan publiczny: brak katalogu {target}")
        return 2
    base = target or ROOT
    files = dir_files(target) if target is not None else git_files(staged)
    patterns = None
    if public:
        try:
            patterns = public_patterns()
        except ValueError as e:
            print(f"skan publiczny: błąd w {LOCAL_PATTERNS_FILE.name}: {e}")
            return 2
        if not LOCAL_PATTERNS_FILE.exists():
            print(f"skan publiczny: OSTRZEŻENIE: brak lokalnego pliku wzorców ({LOCAL_PATTERNS_FILE.name}), "
                  "sprawdzam tylko wzorce ogólne")
    findings = scan_files(files, staged, base, patterns)
    if findings:
        if public:
            print("SKAN PUBLICZNY: ślady warsztatu lub dane prywatne:")
        else:
            print("SKAN PRYWATNOŚCI: znaleziono problemy — commit zatrzymany:" if staged else "SKAN PRYWATNOŚCI: problemy:")
        for f in findings:
            print("  " + f)
        return 1
    print(f"skan {'publiczny' if public else 'prywatności'}: OK ({len(files)} plików)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
