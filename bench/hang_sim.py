"""Symulacja zawieszenia procesu modelu: prawdziwy cts_worker.main w osobnym procesie (jak w aplikacji, przez
multiprocessing.Pipe), ale z atrapą faster-whisper, która „zasypia” na żądanie. Bez GPU i bez modelu.

Sprawdza:
  1. zwykłe nagranie dostaje wynik,
  2. nagranie-pułapka zawiesza proces: po limicie strażnika (cts_watchdog, podstawa 15 s — minimum aplikacji) proces jest
     zatrzymywany i startowany od nowa, czekające nagrania idą jeszcze raz, a nagranie, na którym proces zawiesił
     się drugi raz, jest odrzucane (w aplikacji: okienko z błędem),
  3. w logs\\worker-hang.log (tu: w katalogu tymczasowym) jest zrzut stosu z faulthandler i nie ma w nim tekstu.

Limity jak w aplikacji: strażnik po max(watchdog_seconds, 3 x audio) (najmniej 15 s), a zrzut stosu w procesie modelu po
3/4 tego limitu — ten sam wzór (cts_watchdog.hang_limit), więc przy marginesie 25% zrzut przychodzi przed restartem.

Uruchamiać:  .venv\\Scripts\\python.exe bench\\hang_sim.py [--watchdog-seconds 15]
Trwa ok. 1 min (dwa zawieszenia po ok. 15 s, zrzut po ok. 11 s: „Timeout (0:00:11)”). Aplikacji nie trzeba zatrzymywać (atrapa nie dotyka GPU), logi idą do katalogu tymczasowego.
"""
import argparse
import dataclasses
import multiprocessing as mp
import os
import queue
import sys
import tempfile
import threading
import time
import types

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

SR = 16000
TRAP = 0.777  # nagranie zaczynające się od tej wartości usypia atrapę modelu „na zawsze”
SECRET = "Fikcyjne zdanie, którego nie może być w zrzucie."
D_MIN = 15.0  # cts_watchdog.WATCHDOG_MIN_SECONDS (bez importu na poziomie modułu: proces potomny importuje ten plik)


@dataclasses.dataclass
class Seg:
    text: str
    start: float
    end: float
    avg_logprob: float = -0.2
    no_speech_prob: float = 0.02
    compression_ratio: float = 1.4
    words: list | None = None


class FakeWhisperModel:
    def __init__(self, model_dir, device="cuda", compute_type="int8_float16", cpu_threads=0):
        pass

    def detect_language(self, audio=None):
        return "pl", 0.99, [("pl", 0.99), ("en", 0.01)]

    def transcribe(self, audio, language=None, **kw):
        if len(audio) and abs(float(audio[0]) - TRAP) < 1e-6:
            time.sleep(10_000)  # zawieszenie: proces przestaje odpowiadać
        info = types.SimpleNamespace(language=language or "pl", language_probability=0.99,
                                     all_language_probs=[("pl", 0.99), ("en", 0.01)])
        return iter([Seg(" " + SECRET, 0.0, len(audio) / SR)]) if len(audio) > SR // 2 else iter([]), info


def _install_fakes():
    fw = types.ModuleType("faster_whisper")
    fw.WhisperModel = FakeWhisperModel
    vad = types.ModuleType("faster_whisper.vad")
    vad.VadOptions = lambda **kw: types.SimpleNamespace(**kw)
    vad.get_speech_timestamps = lambda audio, opts: [{"start": 0, "end": len(audio)}] if len(audio) else []
    fw.vad = vad
    sys.modules["faster_whisper"] = fw
    sys.modules["faster_whisper.vad"] = vad


def child(conn, cfg):
    """Cel procesu potomnego: atrapa faster-whisper, potem prawdziwy cts_worker.main."""
    _install_fakes()
    import cts_worker

    cts_worker.main(conn, cfg)


def wait_event(conn, wanted, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if conn.poll(0.2):
            msg = conn.recv()
            if msg.get("event") == wanted:
                return msg
    return None


def _sender(conn, q):
    """Jak WorkerManager._sender: wysyłka w tle; po terminate() zawieszonego procesu potok pęka i send() rzuca."""
    while True:
        item = q.get()
        if item is None:
            return
        try:
            conn.send(item)
        except Exception as e:
            print(f"   wysyłka do zatrzymanego procesu nie powiodła się (oczekiwane): {type(e).__name__}")


def start(ctx, cfg):
    parent, child_conn = ctx.Pipe()
    proc = ctx.Process(target=child, args=(child_conn, cfg), daemon=True)
    proc.start()
    child_conn.close()
    if wait_event(parent, "ready", 30) is None:
        raise SystemExit("atrapa procesu modelu nie wystartowała")
    q = queue.Queue()
    threading.Thread(target=_sender, args=(parent, q), name="hang-sim-sender", daemon=True).start()
    return proc, parent, q


def main():
    import numpy as np

    import cts_watchdog as D

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watchdog-seconds", type=float, default=D_MIN, help=f"podstawa limitu strażnika (najmniej {D_MIN:.0f} s, "
                    "jak w aplikacji); zrzut stosu po 3/4 limitu")
    args = ap.parse_args()
    if args.watchdog_seconds < D.WATCHDOG_MIN_SECONDS:
        # aplikacja i tak podniosłaby to do minimum, a termin czekania liczony z mniejszej wartości dawałby fałszywy BŁĄD
        ap.error(f"--watchdog-seconds: najmniej {D.WATCHDOG_MIN_SECONDS:.0f} s")

    logs = tempfile.mkdtemp(prefix="cts-hang-")
    cfg = {"model_key": "atrapa", "model_dir": "-", "device": "cuda", "compute_type_cuda": "int8_float16",
           "compute_type_cpu": "int8", "beam_size": 1, "vad_filter": False, "prompts": {}, "vocabulary": [],
           "mismatch_warning": False, "cross_check": False, "correction": {}, "log_dir": logs, "log_level": "INFO",
           "hang_dump": True, "watchdog_seconds": args.watchdog_seconds}
    ctx = mp.get_context("spawn")
    ok = True
    proc, conn, send_q = start(ctx, cfg)

    normal = np.full(3 * SR, 0.1, dtype=np.float32)
    send_q.put({"cmd": "transcribe", "audio": normal, "language": "pl", "allowed": ["pl", "en"]})
    res = wait_event(conn, "result", 20)
    print("1. zwykłe nagranie:", "OK" if res else "BRAK WYNIKU")
    ok &= res is not None

    trap = np.full(2 * SR, TRAP, dtype=np.float32)
    after = np.full(2 * SR, 0.2, dtype=np.float32)
    watch = D.Watchdog(args.watchdog_seconds, SR)
    pending = [(trap, 0), (after, 0)]
    restarts, results, rejected = 0, 0, 0
    deadline = time.monotonic() + 4 * args.watchdog_seconds + 30
    while (pending or watch.items) and time.monotonic() < deadline:
        for audio, r in pending:
            send_q.put({"cmd": "transcribe", "audio": audio, "language": "pl", "allowed": ["pl", "en"]})
            watch.sent(audio, "pl", time.monotonic(), r)
        pending = []
        if conn.poll(0.2):
            msg = conn.recv()
            if msg.get("event") in ("result", "error"):
                watch.answered(msg["event"], time.monotonic())
                results += msg["event"] == "result"
        stuck = watch.overdue(time.monotonic())
        if stuck is None:
            continue
        print(f"2. strażnik: brak odpowiedzi od {time.monotonic() - stuck['t']:.0f} s, restartuję proces modelu")
        items = watch.take_all()
        proc.terminate()
        proc.join(5)
        send_q.put(None)  # stary wątek wysyłki kończy się po pęknięciu potoku
        restarts += 1
        for it in items:
            n = it["restarts"] + (1 if it is stuck else 0)
            if n > D.MAX_RESTARTS_PER_RECORDING:
                print("   nagranie-pułapka zawiesiło proces drugi raz: odrzucone (w aplikacji okienko z błędem)")
                rejected += 1
                continue
            pending.append((it["audio"], n))
        proc, conn, send_q = start(ctx, cfg)
    proc.terminate()
    send_q.put(None)
    print(f"   restarty: {restarts} (oczekiwane 2), wyniki po restarcie: {results} (oczekiwany 1), odrzucone: {rejected}")
    ok &= restarts == 2 and results == 1 and rejected == 1

    dump = open(os.path.join(logs, "worker-hang.log"), encoding="utf-8").read()
    has_stack = "Timeout" in dump and "File" in dump
    print("3. zrzut stosu w worker-hang.log:", "OK" if has_stack else "BRAK", "| bez tekstu:", "OK" if SECRET not in dump else "BŁĄD")
    ok &= has_stack and SECRET not in dump
    print("   katalog logów symulacji:", logs)
    print("WYNIK:", "OK" if ok else "BŁĘDY")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
