"""Sprawdzenie pauzy odtwarzania przy zajętym mikrofonie na prawdziwym systemie (lokalnie, Windows; nie w testach).

Bez flag wypisuje, kto teraz trzyma mikrofon (sesje nagrywania WASAPI z nazwą procesu i stanem) oraz jakie systemowe
sesje multimediów są widoczne (identyfikator aplikacji i status, bez tytułów). Z flagą --run N uruchamia moduł na
N sekund z włączoną pauzą i wypisuje zdarzenia z logu; na końcu moduł wznawia to, co sam zapauzował.
    .venv\\Scripts\\python.exe bench\\media_pause_check.py
    .venv\\Scripts\\python.exe bench\\media_pause_check.py --run 30
Uruchom przy wyłączonej pauzie w ClicktoSpeak (dwie instancje wznawiałyby nawzajem swoje pauzy).
"""
import argparse
import logging
import os
import sys
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
sys.path.insert(0, APP)
import cts_mediapause as MP  # noqa: E402

STATE_NAMES = {0: "nieaktywna", 1: "AKTYWNA", 2: "wygasła"}


def show_mic() -> None:
    print("--- sesje nagrywania (wszystkie aktywne urządzenia wejściowe) ---")
    try:
        with MP.com_mta():
            sessions = MP.enumerate_capture_sessions(active_only=False)
            rows = []
            for s in sessions:
                name = "(dźwięki systemowe)" if s.system else (MP.process_holder_name(s.pid) or f"(pid {s.pid} nie żyje)")
                ignored = MP._matches(name, MP.DEFAULT_IGNORED_APPS)
                tag = STATE_NAMES.get(s.state, str(s.state))
                if s.state == 1 and not s.system and ignored:
                    tag = "ignorowana"
                rows.append((tag, name, s.pid))
    except OSError as e:
        print(f"  BŁĄD wyliczania sesji: {e}")
        return
    if not rows:
        print("  (brak sesji)")
    for tag, name, pid in rows:
        print(f"  [{tag:<10}] {name:<24} pid={pid}")
    try:
        holders = MP.WasapiMicSource()()
    except Exception as e:
        print(f"  BŁĄD źródła: {e}")
        return
    names = [n for _, n in holders if not MP._matches(n, MP.DEFAULT_IGNORED_APPS)]
    print("  trzyma mikrofon (po liście ignorowanych):", ", ".join(names) if names else "(nikt)")


def show_media() -> bool:
    print("--- systemowe sesje multimediów (bez tytułów) ---")
    ctl = MP.WinrtMediaController()
    reason = ctl.probe()
    if reason:
        print(f"  niedostępne: {reason}")
        return False
    try:
        ctl.open()
        sessions = ctl.sessions()
    except Exception as e:
        print(f"  niedostępne: {e}")
        return False
    finally:
        ctl.close()
    if not sessions:
        print("  (brak sesji)")
    for s in sessions:
        allowed = MP._matches(s.app_id, MP.SOURCE_ALLOWLIST)
        print(f"  [{'pauzowalna' if allowed else 'pomijana  '}] {s.app_id or '(bez identyfikatora)':<40} status={s.status}")
    return True


def run(seconds: float) -> int:
    print(f"--- moduł włączony na {seconds:.0f} s (zacznij rozmowę albo nagrywanie w innym programie) ---")
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("  %(asctime)s %(message)s"))
    MP.log.addHandler(handler)
    MP.log.setLevel(logging.INFO)
    mp = MP.MediaPause(enabled=True)
    mp.set_own_pids([os.getpid()])
    mp.start()
    last = None
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            st = mp.status()
            if st != last:
                extra = f" (mikrofon: {', '.join(st.holders)})" if st.holders else ""
                print(f"  stan: {st.text()}{extra}")
                last = st
            time.sleep(MP.POLL_S)
    finally:
        mp.stop()
    print("  (koniec; moduł wznowił to, co sam zapauzował)")
    return 0 if mp.available() else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--run", type=float, default=0, metavar="N", help="uruchom moduł na N sekund")
    args = p.parse_args()
    if sys.platform != "win32":
        print("tylko Windows")
        return 1
    show_mic()
    print()
    ok = show_media()
    if args.run > 0:
        print()
        return run(args.run)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
