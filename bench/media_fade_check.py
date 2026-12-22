"""Próba płynnego wyciszania pauzy multimediów na prawdziwym systemie (lokalnie, Windows; nie w testach).

Tryb podglądu (domyślny) niczego nie zmienia: wypisuje sesje wyjściowe (proces, PID, głośność aplikacji w mikserze)
i systemowe sesje multimediów (identyfikator aplikacji i status, bez tytułów) z tym, do którego procesu moduł je
dopasuje (`WasapiVolume.target`; „brak” = bez wyciszania, pauza jak dotąd).
Tryb próby (--app) na wskazanej aplikacji: ścisza jej sesję tymi samymi krokami co moduł (FADE_OUT_S co FADE_STEP_S),
trzyma ciszę, płynnie przywraca (FADE_IN_S) i wypisuje głośność przed i po. Kod wyjścia 1, gdy wartość po różni się
od wartości przed (o więcej niż VOLUME_EPS) albo próba się nie udała.
    .venv\\Scripts\\python.exe bench\\media_fade_check.py
    .venv\\Scripts\\python.exe bench\\media_fade_check.py --app Spotify.exe --hold 1.5
--app przyjmuje identyfikator aplikacji z podglądu (np. „Spotify.exe”, „Chrome”) albo nazwę procesu.
Próba: puść muzykę, uruchom podgląd, potem próbę na tej aplikacji; słuchaj, czy ściszanie i powrót są płynne,
a mikser głośności Windows pokazuje na końcu tę samą wartość co przed próbą.
"""
import argparse
import os
import sys
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
sys.path.insert(0, APP)
import cts_mediapause as MP  # noqa: E402


def preview(vol: MP.WasapiVolume) -> int:
    sessions = vol.sessions()
    print("--- sesje wyjściowe (proces, PID, głośność aplikacji) ---")
    for s in sorted(sessions, key=lambda s: s.name.lower()):
        print(f"  {s.name:<30} pid {s.pid:<7} {s.volume:.2f}")
    if not sessions:
        print("  (brak)")
    ctl = MP.WinrtMediaController()
    reason = ctl.probe()
    if reason:
        print(f"sesje multimediów niedostępne: {reason}")
        return 0
    try:
        ctl.open()
        media = ctl.sessions()
    except Exception as e:
        print(f"sesje multimediów niedostępne: {e}")
        return 0
    finally:
        ctl.close()
    print("--- sesje multimediów -> proces do wyciszania ---")
    for m in media:
        print(f"  {m.app_id:<40} {m.status:<8} -> {vol.target(m.app_id) or 'brak (bez wyciszania)'}")
    if not media:
        print("  (brak)")
    return 0


def ramp(vol: MP.WasapiVolume, target: str, start: float, end: float, seconds: float) -> None:
    t0 = time.monotonic()
    while True:
        k = min(1.0, (time.monotonic() - t0) / seconds)
        vol.set(target, end if k >= 1.0 else start + (end - start) * k)
        if k >= 1.0:
            return
        time.sleep(MP.FADE_STEP_S)


def trial(vol: MP.WasapiVolume, app: str, hold: float) -> int:
    target = vol.target(app)
    if target is None:
        names = {s.name.lower() for s in vol.sessions()}
        target = app.lower().removesuffix(".exe") if app.lower().removesuffix(".exe") in names else None
    if target is None:
        print(f"{app}: brak pewnej sesji wyjściowej z głośnością (moduł pauzowałby bez wyciszania)")
        return 1
    before = vol.get(target)
    if before is None:
        print(f"{target}: sesja zniknęła")
        return 1
    print(f"przed: {target} = {before:.3f}")
    try:
        ramp(vol, target, before, 0.0, MP.FADE_OUT_S)
        print(f"cisza: {target} = {vol.get(target):.3f} (przez {hold:.1f} s)")
        time.sleep(hold)
        ramp(vol, target, 0.0, before, MP.FADE_IN_S)
    except Exception as e:
        print(f"błąd w trakcie próby ({e}), przywracam {before:.3f}")
        try:
            vol.set(target, before)
        except Exception as e2:
            print(f"przywrócenie nieudane ({e2}): ustaw głośność aplikacji ręcznie w mikserze Windows")
        return 1
    after = vol.get(target)
    print(f"po:    {target} = {after if after is None else f'{after:.3f}'}")
    if after is None or abs(after - before) > MP.VOLUME_EPS:
        print("BŁĄD: głośność po próbie różni się od wartości przed")
        return 1
    print("OK: głośność przywrócona")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--app", help="próba na tej aplikacji (identyfikator z podglądu albo nazwa procesu)")
    ap.add_argument("--hold", type=float, default=1.0, help="ile sekund trzymać ciszę w próbie")
    args = ap.parse_args()
    vol = MP.WasapiVolume()
    reason = vol.probe()
    if reason:
        print(f"głośność sesji niedostępna: {reason}")
        return 1
    with MP.com_mta():
        return trial(vol, args.app, args.hold) if args.app else preview(vol)


if __name__ == "__main__":
    sys.exit(main())
