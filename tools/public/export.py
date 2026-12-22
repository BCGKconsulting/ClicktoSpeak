"""Eksport czystej kopii repo do publikacji (tylko biblioteka standardowa).

Użycie: `python tools/public/export.py <katalog_docelowy>`. Kopiuje pliki śledzone przez git (`git ls-files`),
bez pozycji z `tools/public/exclude.txt`, do pustego (albo nieistniejącego) katalogu, a potem uruchamia na kopii
skan publiczny (`tools/hygiene/scan.py --public <katalog>`). Kod wyjścia: 0 = kopia czysta, 1 = skan znalazł ślady
albo brakuje lokalnego pliku wzorców skanu, 2 = zły argument albo katalog niepusty. Nie robi `git init`, nie
pushuje i nie łączy się z siecią: publikacja (nowe repo z czystą historią) to osobny, ręczny krok właściciela.

Bez lokalnego pliku wzorców (`tools/hygiene/local_patterns.txt`) skan sprawdziłby kopię tylko częściowo, więc
eksport odmawia, zanim cokolwiek skopiuje. `--allow-missing-local-patterns` pozwala mimo to (kopia publiczna
i testy nie mają tego pliku).
"""
from __future__ import annotations

import fnmatch
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXCLUDE_FILE = ROOT / "tools" / "public" / "exclude.txt"
SCAN = ROOT / "tools" / "hygiene" / "scan.py"
LOCAL_PATTERNS = ROOT / "tools" / "hygiene" / "local_patterns.txt"
ALLOW_MISSING = "--allow-missing-local-patterns"


def load_excludes(text: str) -> list[str]:
    """Wpisy listy wykluczeń: jedna ścieżka/glob w linii, `#` = komentarz, puste linie pomijane."""
    out: list[str] = []
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip().replace("\\", "/")
        if entry:
            out.append(entry)
    return out


def is_excluded(rel: str, excludes: list[str]) -> bool:
    # wpis z "/" na końcu = cały katalog; inny = dokładna ścieżka albo glob (fnmatch, z rozróżnieniem wielkości liter)
    for pat in excludes:
        if pat.endswith("/"):
            if rel.startswith(pat):
                return True
        elif fnmatch.fnmatchcase(rel, pat):
            return True
    return False


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


def export(root: Path, target: Path, excludes: list[str]) -> tuple[list[str], list[str]]:
    """Kopiuje pliki do `target`; zwraca (skopiowane, pominięte). Plik śledzony, ale usunięty z dysku, jest pomijany
    po cichu w kopii (nie ma czego kopiować) i nie trafia do żadnej listy."""
    copied: list[str] = []
    skipped: list[str] = []
    for rel in tracked_files(root):
        if is_excluded(rel, excludes):
            skipped.append(rel)
            continue
        src = root / rel
        if not src.is_file():
            continue
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(rel)
    return copied, skipped


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    allow_missing = ALLOW_MISSING in args
    args = [a for a in args if a != ALLOW_MISSING]
    if len(args) != 1 or args[0].startswith("-"):
        print(f"użycie: python tools/public/export.py [{ALLOW_MISSING}] <katalog_docelowy>")
        return 2
    if not LOCAL_PATTERNS.exists() and not allow_missing:
        print(f"eksport: brak lokalnego pliku wzorców ({LOCAL_PATTERNS.relative_to(ROOT).as_posix()}): kopia byłaby "
              f"sprawdzona tylko częściowo, przerywam. Utwórz plik według local_patterns.example.txt albo dodaj "
              f"{ALLOW_MISSING}.")
        return 1
    target = Path(args[0]).resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        print(f"eksport: katalog docelowy nie jest pusty, przerywam: {target}")
        return 2
    try:
        target.relative_to(ROOT)
        print(f"eksport: katalog docelowy nie może leżeć w repo: {target}")
        return 2
    except ValueError:
        pass
    target.mkdir(parents=True, exist_ok=True)
    excludes = load_excludes(EXCLUDE_FILE.read_text(encoding="utf-8")) if EXCLUDE_FILE.exists() else []
    copied, skipped = export(ROOT, target, excludes)
    print(f"eksport: skopiowano {len(copied)} plików do {target}")
    print(f"eksport: pominięto {len(skipped)} plików z listy wykluczeń:")
    for rel in skipped:
        print("  " + rel)
    sys.stdout.flush()
    code = subprocess.run([sys.executable, str(SCAN), "--public", str(target)]).returncode
    if code != 0:
        print("eksport: skan publiczny znalazł ślady — kopia NIE nadaje się do publikacji")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
