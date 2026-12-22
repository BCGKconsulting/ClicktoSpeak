"""Sprawdzenie strażnika głośności mikrofonu na prawdziwym urządzeniu (lokalnie, Windows; nie w testach).

Uruchamia strażnika z celem = bieżący poziom domyślnego mikrofonu, kilka razy obniża głośność o 6 pkt (tak jak
automatyczna regulacja wzmocnienia w komunikatorach) i mierzy czas do przywrócenia. Na końcu zawsze zostawia poziom
wyjściowy. Wypisuje czasy i WYNIK: OK/BŁĄD. Uruchom przy zamkniętym ClicktoSpeak (dwa strażniki walczyłyby ze sobą):
    .venv\\Scripts\\python.exe bench\\mic_guard_check.py
"""
import logging
import os
import sys
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
sys.path.insert(0, APP)
import cts_micguard as M  # noqa: E402

DROP = 0.06  # krok ściszenia zmierzony przy automatycznej regulacji wzmocnienia (95 -> 89 -> 83)
ROUNDS = 5
TIMEOUT_S = 3.0  # przy odpytywaniu co POLL_S przywrócenie powinno trwać najwyżej ok. 2 x POLL_S
OK_MAX_S = 1.0  # próg „OK” dla najdłuższego przywrócenia


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    times: list[float] = []
    with M.com_mta():
        probe = M.acquire_default()
        try:
            start = probe.get_level()
            target = round(start * 100)
            print(f"poziom wyjściowy: {start * 100:.1f}%, cel strażnika: {target}%")
            if target < 7:
                print("WYNIK: BŁĄD — poziom za niski, żeby obniżyć o 6 pkt (ustaw mikrofon wyżej i powtórz)")
                return 1
            guard = M.MicGuardThread(M.MicGuard(True, target, M.acquire_default))
            guard.start()
            try:
                time.sleep(2 * M.POLL_S)
                for i in range(1, ROUNDS + 1):
                    probe.set_level(start - DROP)
                    t0 = time.perf_counter()
                    restored = False
                    while time.perf_counter() - t0 < TIMEOUT_S:
                        if probe.get_level() * 100 >= target - M.TOLERANCE_PTS:
                            restored = True
                            break
                        time.sleep(0.01)
                    dt = time.perf_counter() - t0
                    print(f"  próba {i}: {'przywrócono' if restored else 'BRAK przywrócenia'} po {dt:.2f} s")
                    times.append(dt if restored else float("inf"))
                    time.sleep(1.0)
            finally:
                guard.stop()
        finally:
            try:
                probe.set_level(start)  # zawsze zostaw poziom wyjściowy
                print(f"poziom przywrócony do wyjściowego: {probe.get_level() * 100:.1f}%")
            finally:
                probe.close()
    worst = max(times) if times else float("inf")
    ok = worst <= OK_MAX_S
    print(f"czasy: min {min(times):.2f} s, max {worst:.2f} s" if times else "brak pomiarów")
    print("WYNIK:", "OK — każde obniżenie wróciło do celu" if ok else f"BŁĄD — przywrócenie dłuższe niż {OK_MAX_S} s albo brak")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
