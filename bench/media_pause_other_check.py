"""Podgląd drugiego wyzwalacza pauzy multimediów („inna aplikacja zaczyna grać”) na prawdziwym systemie (lokalnie,
Windows; nie w testach). Niczego nie pauzuje ani nie wznawia: tylko wypisuje.

Co POLL_S odczytuje systemowe sesje multimediów (identyfikator aplikacji i status, bez tytułów) i poziomy aktywnych
sesji odtwarzania WASAPI (nazwa procesu i szczyt), przepuszcza je przez ten sam `PlaybackTracker`, którego używa
moduł, i wypisuje zdarzenia „B zaczął / B skończył” oraz to, co moduł by zapauzował. Próg drogi sesji multimediów
bierze z ustawienia [audio] media_pause_other_delay (config.toml, a bez niego config.example.toml), jak program.
    .venv\\Scripts\\python.exe bench\\media_pause_other_check.py            (60 s)
    .venv\\Scripts\\python.exe bench\\media_pause_other_check.py --run 120 --levels
Próba: puść muzykę (np. Spotify), uruchom skrypt, potem włącz wiadomość głosową albo film w innej aplikacji
i zatrzymaj ją; sprawdź też krótki dźwięk powiadomienia (nie powinien dać „B zaczął”).
"""
import argparse
import os
import sys
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
sys.path.insert(0, APP)
import cts_config as C  # noqa: E402
import cts_mediapause as MP  # noqa: E402


def other_delay(cfg: dict) -> float:
    """Próg drogi sesji multimediów jak w programie: [audio] media_pause_other_delay z config.toml (albo
    config.example.toml), przycięty do zakresu tak samo jak przy starcie programu."""
    value = (cfg.get("audio") or {}).get("media_pause_other_delay", MP.OTHER_START_S)
    return C.normalize_other_delay(value, warn=lambda v: print(
        f"[audio] media_pause_other_delay ma złą wartość ({v!r}), przyjmuję {MP.OTHER_START_S} s"))


def would_pause(sessions, tracker, b) -> list[str]:
    """Te same warunki co w automacie: sesje grające wcześniej niż B, z listy źródeł pauzowalnych, inne niż B."""
    out = []
    for s in sessions:
        if s.status != MP.PLAYING or not s.app_id or s.app_id == b.app_id or s.app_id in out:
            continue
        if not MP._matches(s.app_id, MP.SOURCE_ALLOWLIST):
            continue
        since = tracker.since(s.app_id)
        if since is None or since < b.start:
            out.append(s.app_id)
    return out


def run(seconds: float, show_levels: bool, delay: float) -> int:
    ctl = MP.WinrtMediaController()
    reason = ctl.probe()
    if reason:
        print(f"sesje multimediów niedostępne: {reason}")
        return 1
    render = MP.WasapiRenderSource()
    tracker = MP.PlaybackTracker(delay)
    own = frozenset({os.getpid()})
    t0 = time.monotonic()
    print(f"--- podgląd przez {seconds:.0f} s (bez sterowania; progi: sesja {delay} s, "
          f"poziom {MP.LEVEL_MIN} przez {MP.LEVEL_START_S} s, cisza {MP.SILENCE_END_S} s) ---")
    with MP.com_mta():
        try:
            ctl.open()
        except Exception as e:
            print(f"sesje multimediów niedostępne: {e}")
            return 1
        try:
            last_sessions, active_prev, last_levels_print = None, {}, 0.0
            while time.monotonic() - t0 < seconds:
                now = time.monotonic()
                stamp = f"{now - t0:6.1f} s"
                try:
                    sessions = ctl.sessions()
                except Exception as e:
                    print(f"{stamp}  błąd sesji multimediów: {e}")
                    sessions = []
                try:
                    levels = render()
                except Exception as e:
                    print(f"{stamp}  błąd poziomów WASAPI: {e}")
                    levels = []
                view = tuple((s.app_id, s.status) for s in sessions)
                if view != last_sessions:
                    print(f"{stamp}  sesje: " + (", ".join(f"{a or '(bez id)'}={st}" for a, st in view) or "(brak)"))
                    last_sessions = view
                if show_levels and now - last_levels_print >= 1.0:
                    loud = [f"{name}({pid})={peak:.3f}" for pid, name, peak in levels if peak >= MP.LEVEL_MIN]
                    print(f"{stamp}  poziomy: " + (", ".join(loud) or "(cisza)"))
                    last_levels_print = now
                active = tracker.observe(now, sessions, levels, own, MP.SOURCE_ALLOWLIST)
                for key, src in active.items():
                    if key not in active_prev:
                        if src.start is None:
                            print(f"{stamp}  gra od początku (punkt wyjścia): {src.name}")
                        else:
                            targets = would_pause(sessions, tracker, src)
                            print(f"{stamp}  B ZACZĄŁ: {src.name}  -> moduł zapauzowałby: "
                                  + (", ".join(targets) or "(nic: brak wcześniejszego źródła z listy)"))
                for key, src in active_prev.items():
                    if key not in active and src.start is None:
                        print(f"{stamp}  przestało grać: {src.name}")
                    elif key not in active:
                        print(f"{stamp}  B SKOŃCZYŁ: {src.name}  -> wznowienie po {MP.OTHER_RESUME_S} s")
                active_prev = active
                time.sleep(MP.POLL_S)
        finally:
            ctl.close()
    print("--- koniec podglądu (niczego nie zmieniono) ---")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--run", type=float, default=60, metavar="N", help="czas podglądu w sekundach (domyślnie 60)")
    p.add_argument("--levels", action="store_true", help="co sekundę wypisz poziomy sesji odtwarzania")
    args = p.parse_args()
    if sys.platform != "win32":
        print("tylko Windows")
        return 1
    cfg = C.load_config()
    print(f"konfiguracja: {cfg['_source']}")
    return run(args.run, args.levels, other_delay(cfg))


if __name__ == "__main__":
    sys.exit(main())
