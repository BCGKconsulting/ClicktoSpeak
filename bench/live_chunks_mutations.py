"""Kontrola odwrotna trybu kawałków: po kolei wprowadza celowe błędy (mutacje M1–M9, R1–R8 poza R4 i R6, N1, N2 i N7
z opisu pull requesta live-chunks), uruchamia pytest i sprawdza, że testy PADAJĄ; po każdej mutacji przywraca plik.
Bez GPU i modelu. R4 („Zwolnij GPU” bez przerwania sesji) to ta sama linia co M9; R6 to kryteria samego symulatora
(bench/live_chunks_sim.py), których pytest nie uruchamia — sprawdza je przebieg symulatora na GPU.

Uruchamiać z katalogu programu przy czystym drzewie git (skrypt nadpisuje pliki na czas mutacji i zawsze je przywraca):
  .venv\\Scripts\\python.exe bench\\live_chunks_mutations.py [M1 R3 ...]
Wynik: lista mutacji z „PADA” (dobrze) albo „PRZECHODZI” (test nie łapie błędu); kod wyjścia 1, gdy którakolwiek
przechodzi, jej wzorca nie ma w kodzie (kod się zmienił — trzeba zaktualizować listę) albo pytest nie ruszył
(błąd importu lub składni po mutacji to nie „złapany błąd”).
"""
import os
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]

# (nazwa, plik, fragment kodu, podmiana) — fragment musi wystąpić w pliku dokładnie raz
MUTATIONS = [
    ("M1", "kawałek z final=True", "cts_worker.py",
     "log, final=False, lid_audio=audio[:max_n])", "log, final=True, lid_audio=audio[:max_n])"),
    ("M2", "cichy/pusty ogon idzie do modelu", "cts_worker.py",
     '    if skip:\n        log.info("ogon', '    if False:\n        log.info("ogon'),
    ("M3", "brak strażnika until w workerze", "cts_worker.py",
     '    if base < st["until"]:\n        skip = st["until"] - base', '    if False:\n        skip = st["until"] - base'),
    ("M4", "detekcja języka na samym kawałku", "cts_worker.py",
     "lid_audio=audio[:max_n])", "lid_audio=None)"),
    ("M5", "blokada języka bez language_locked", "cts_live.py",
     'if self.language is None and msg.get("language_locked") and', "if self.language is None and"),
    ("M6", "ostatnia zamiast pierwszej pauzy", "cts_worker.py",
     "            if cut <= limit_n:\n                return cut\n",
     "            if cut <= limit_n:\n                last = cut\n    if 'last' in dir():\n        return last\n"),
    ("M7", "cichy kawałek w skanie idzie do modelu", "cts_worker.py",
     "    if not chunk_ts or quiet:", "    if not chunk_ts:"),
    ("M8", "pętla ticków bez przypięcia do sesji", "clicktospeak.py",
     "if sess is not self._chunks or not self.recording", "if self._chunks is None or not self.recording"),
    ("M9", "Zwolnij GPU nie przerywa sesji", "clicktospeak.py",
     '        self.worker.stop()\n        self._chunks_abort(reason, flush=False)', "        self.worker.stop()"),
    ("R1", "VAD None = cisza", "cts_worker.py",
     "    if ts is None:\n        skip = None\n", '    if ts is None:\n        skip = "bez mowy"\n'),
    ("R2", "brak strażnika base w procesie głównym", "cts_live.py",
     '            elif msg.get("base") != self.until:', "            elif False:"),
    ("R3", "pauza poza limitem przyjmowana", "cts_worker.py",
     "            if cut <= limit_n:\n                return cut", "            return cut"),
    ("R5", "snapshot przed decyzją o skanie", "clicktospeak.py",
     "                req = sess.on_tick(self.recorder.samples())",
     "                self.recorder.snapshot()\n                req = sess.on_tick(self.recorder.samples())"),
    ("R7", "stan sesji zdejmowany przed wynikiem", "cts_worker.py",
     '    st = _CHUNK_SESSIONS.get(msg.get("session")) or {"loudest": 0.0}',
     '    st = _CHUNK_SESSIONS.pop(msg.get("session"), None) or {"loudest": 0.0}'),
    ("R8", "cichy ogon przy auto bez języka ostatniego kawałka", "cts_worker.py",
     'else msg.get("last_language")', 'else msg.get("language")'),
    ("N1", "miernik granic przyjmuje długie różnice przy granicy", "bench/live_chunks_sim.py",
     "    if max(i2 - i1, j2 - j1) > BOUNDARY_MAX_DIFF_WORDS:\n        return False\n", ""),
    ("N2", "nagranie bez kawałków wyprzedza czekające", "clicktospeak.py",
     '            if self._chunk_stop is not None:\n                # poprzednie nagranie wciąż czeka',
     '            if False:\n                # poprzednie nagranie wciąż czeka'),
    ("N7", "worker nie odsyła t_release", "cts_worker.py",
     '        "t_release": msg.get("t_release"),', ""),
]


def mutate(path: Path, old: str, new: str) -> bytes | None:
    orig = path.read_bytes()
    text = orig.decode("utf-8").replace("\r\n", "\n")
    if text.count(old) != 1:
        return None
    text = text.replace(old, new)
    if b"\r\n" in orig:
        text = text.replace("\n", "\r\n")
    path.write_bytes(text.encode("utf-8"))
    return orig


def dirty(files) -> list:
    """Zmienione pliki spośród mutowanych: mutacja na brudnym drzewie mierzyłaby cudze zmiany."""
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--", *files], cwd=APP, capture_output=True, text=True)
    except OSError:
        return []  # brak gita: sprawdzenie pomijamy
    return [line[3:] for line in r.stdout.splitlines() if line.strip()]


def main() -> int:
    wanted = set(sys.argv[1:])
    changed = dirty(sorted({m[2] for m in MUTATIONS}))
    if changed:
        print("Niezatwierdzone zmiany w plikach mutowanych:", ", ".join(changed), "— zatwierdź albo odłóż je najpierw.")
        return 2
    bad = 0
    for key, name, rel, old, new in MUTATIONS:
        if wanted and key not in wanted:
            continue
        path = APP / rel
        orig = mutate(path, old, new)
        if orig is None:
            print(f"{key} {name}: WZORZEC NIE PASUJE do {rel} (kod się zmienił, zaktualizuj listę)")
            bad += 1
            continue
        try:
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "tests"], cwd=APP, capture_output=True,
                               text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        finally:
            path.write_bytes(orig)
        failed = [line.split("::")[-1].split(" ")[0] for line in r.stdout.splitlines() if line.startswith("FAILED")]
        if failed:
            print(f"{key} {name}: PADA ({', '.join(failed[:2])})")
        elif r.returncode:
            tail = (r.stdout.strip().splitlines() or ["?"])[-1]
            print(f"{key} {name}: BŁĄD URUCHOMIENIA pytest (import/składnia?): {tail}")
            bad += 1
        else:
            print(f"{key} {name}: PRZECHODZI — test nie łapie tego błędu")
            bad += 1
    print("WYNIK:", "OK — każda mutacja łapana" if not bad else f"{bad} mutacji nie złapanych")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
