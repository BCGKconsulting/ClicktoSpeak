"""Symulacja trybu kawałków ([live] mode = "chunks") na nagraniach bench\\: nagranie jest „odtwarzane” do
symulowanego rekordera, co tick_seconds idzie skan (cts_worker._chunk_scan, ten sam kod co w aplikacji),
sesja w procesie głównym to cts_live.ChunkSession, a po „puszczeniu klawisza” ogon idzie przez
cts_worker._handle_transcribe. Wynik porównywany jest z dzisiejszą pełną ścieżką (cts_worker._transcribe
na całym nagraniu) i z tekstem wzorcowym ref_*.txt.

Kryteria odbioru (kod wyjścia 0 tylko, gdy wszystkie spełnione):
  - WER trybu kawałków względem ref_*.txt nie gorszy niż WER pełnej ścieżki + 1 p.p.; różnice w oknie ±2 słów od
    granicy kawałka nie wchodzą do tego porównania (np. data zapisana cyframi na granicy: 3 słowa -> 1),
  - różnice względem pełnej ścieżki tylko w oknie ±2 słów od granicy kawałka,
  - tick bez zamknięcia kawałka = 0 wywołań model.transcribe (licznik przez opakowanie modelu), a łącznie
    wywołań = kawałki z modelem + ogon (+ kontrola krzyżowa przy języku auto),
  - ogon po ostatnim kawałku <= min_chunk + pauza + jeden tick: skan idzie co tick_seconds, więc kawałek zamyka się
    najpóźniej jeden tick po spełnieniu warunku (min_chunk + pauza), a ogon to wszystko od tego zamknięcia,
  - nagranie dłuższe niż jeden kawałek kończy się planem „chunks” (plan „full” = błąd, z powodem z ChunkSession),
  - p95 czasu od puszczenia klawisza do wyniku <= 5 s.

Domyślnie zegar wirtualny (bez czekania): tick co tick_seconds, a gdy skan trwa dłużej niż tick, kolejny
skan startuje w pierwszym ticku po jego końcu — tak jak w aplikacji (jeden skan w locie). --realtime
odtwarza w tempie rzeczywistym (sleep), np. żeby obserwować moc GPU w HWiNFO/nvidia-smi.

Uruchamiać przy ZATRZYMANEJ aplikacji:  .venv\\Scripts\\python.exe bench\\live_chunks_sim.py [--realtime]
  [--pause 0.7] [--min-chunk 10] [--auto] [pl_long.wav ...]
Pliki podaje się SAMĄ NAZWĄ (np. pl_long.wav, nie bench\\pl_long.wav) — skrypt szuka ich w katalogu bench\\.
Model: [model] default z config.toml (lokalny cache albo [model.paths]), urządzenie i typ obliczeń też z config.
"""
import argparse
import difflib
import logging
import os
import sys
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
AB = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP)
sys.path.insert(0, AB)

import wer_norm  # noqa: E402

import cts_live as L  # noqa: E402
import cts_worker as W  # noqa: E402

FILES = [("pl_long.wav", "pl"), ("en_long.wav", "en"), ("pl_xlong.wav", "pl"), ("en_xlong.wav", "en")]
SR = 16000
WER_MARGIN = 0.01  # tryb kawałków może być gorszy od pełnej ścieżki najwyżej o 1 p.p.
BOUNDARY_WORDS = 2  # różnica dalej niż tyle słów od granicy kawałka = błąd, nie efekt cięcia
# Efekt cięcia to drobna zmiana zapisu na styku kawałków (data cyframi: 3 słowa -> 1). Dłuższe usunięcie albo wstawienie
# przy granicy to zgubione albo zdublowane zdanie — dokładnie błąd, przed którym miernik ma chronić.
BOUNDARY_MAX_DIFF_WORDS = 3
LATENCY_P95_MAX = 5.0


class CountingModel:
    """Opakowanie modelu: liczy wywołania transcribe (GPU), resztę przekazuje dalej."""

    def __init__(self, model):
        self._model = model
        self.calls = 0

    def transcribe(self, *a, **kw):
        self.calls += 1
        return self._model.transcribe(*a, **kw)

    def __getattr__(self, name):
        return getattr(self._model, name)


def simulate(model, audio, wcfg, log, *, language="auto", allowed=("pl", "en"), tick=1.5, min_audio=1.0, realtime=False,
             session_id=1):
    """Jedno nagranie przez tryb kawałków. Zwraca słownik: text, chunks, cuts (s), boundaries (pozycje słów granic
    w tekście), latency (s od puszczenia klawisza do wyniku), scans, model_scans, idle_calls (wywołania modelu
    w skanach bez zamknięcia), chunk_calls (wywołania w skanach z zamknięciem), tail_calls, calls (wszystkie),
    skipped_chunks (zamknięte bez modelu: cisza albo tło), tail_skipped (powód albo None), tail_seconds, plan, result."""
    n = len(audio)
    m = CountingModel(model)
    sess = L.ChunkSession(session_id, language, allowed, SR, min_audio, W.CHUNKS["min_chunk_seconds"], W.CHUNKS["pause_seconds"])
    t0 = time.perf_counter()
    clock = 0.0  # czas nagrania (s) w chwili ticku
    busy_until = 0.0  # do kiedy (czas nagrania) proces modelu liczy ostatni skan
    scans = model_scans = idle_calls = chunk_calls = skipped_chunks = 0
    cuts = []
    while True:
        clock += tick
        if realtime:
            time.sleep(max(0.0, t0 + clock - time.perf_counter()))
        if clock * SR >= n:
            break
        if clock < busy_until:
            continue  # skan w locie: tick pominięty, jak w aplikacji
        req = sess.on_tick(int(clock * SR))
        if req is None:
            continue
        before = m.calls
        t1 = time.perf_counter()
        reply = W._chunk_scan(m, {**req, "audio": audio[req["base"]:req["end"]]}, wcfg, log)
        busy_until = clock + time.perf_counter() - t1
        scans += 1
        if reply.get("until") is not None:
            cuts.append(reply["until"] / SR)
            model_scans += m.calls > before
            chunk_calls += m.calls - before
            skipped_chunks += m.calls == before
        else:
            idle_calls += m.calls - before
        sess.on_chunk(reply)
    wait = max(0.0, busy_until - n / SR)  # ostatni skan mógł jeszcze trwać w chwili puszczenia klawisza
    plan = sess.on_stop()
    msg = {"cmd": "transcribe", "language": language, "allowed": list(allowed), "correction": {"enabled": False}}
    if plan["mode"] == "chunks":
        msg.update(audio=audio[plan["base"]:], language=plan["language"] or language, chunks_text=plan["chunks_text"],
                   audio_seconds_total=round(n / SR, 2), detected=plan["detected"], session=sess.id,
                   language_probability=plan["language_probability"], forced_language=plan["forced_language"],
                   last_language=plan["last_language"])
    else:
        msg["audio"] = audio
    t1 = time.perf_counter()
    before = m.calls
    res = W._handle_transcribe(m, msg, wcfg, log)
    latency = wait + time.perf_counter() - t1
    tail_calls = m.calls - before
    boundaries, acc = [], 0
    for t in plan.get("chunks_text") or []:
        acc += len(t.split())
        boundaries.append(acc)
    return {"text": res["text"], "chunks": len(plan.get("chunks_text") or []), "cuts": cuts, "boundaries": boundaries,
            "latency": latency, "scans": scans, "model_scans": model_scans, "idle_calls": idle_calls, "calls": m.calls,
            "chunk_calls": chunk_calls, "tail_calls": tail_calls, "skipped_chunks": skipped_chunks,
            "tail_skipped": res.get("tail_skipped"), "tail_seconds": (n - (plan.get("base") or 0)) / SR,
            "plan": plan["mode"], "reason": plan.get("reason"), "result": res}


def word_diff(a: str, b: str) -> list:
    """Różnice na poziomie słów: [(oczekiwane, otrzymane, j1, j2, i1, i2)] — j1:j2 w tekście b, i1:i2 w tekście a."""
    wa, wb = a.split(), b.split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=wa, b=wb, autojunk=False).get_opcodes():
        if op != "equal":
            out.append((" ".join(wa[i1:i2]), " ".join(wb[j1:j2]), j1, j2, i1, i2))
    return out


def cut_effect(i1: int, i2: int, j1: int, j2: int, boundaries: list) -> bool:
    """Czy różnica to efekt samego cięcia: krótka (najwyżej BOUNDARY_MAX_DIFF_WORDS słów po każdej stronie) i CAŁA
    w oknie ±BOUNDARY_WORDS od jednej granicy (pozycje w tekście kawałków)."""
    if max(i2 - i1, j2 - j1) > BOUNDARY_MAX_DIFF_WORDS:
        return False
    return any(b - BOUNDARY_WORDS <= j1 and j2 <= b + BOUNDARY_WORDS for b in boundaries)


def boundary_neutral(full: str, sim: str, boundaries: list) -> str:
    """Tekst kawałków, w którym efekty cięcia (cut_effect) zastąpiono wersją pełnej ścieżki — do porównania WER;
    pozostałe różnice (także długie przy granicy: zgubione zdanie, dubel) zostają i liczą się do WER."""
    wa, wb = full.split(), sim.split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=wa, b=wb, autojunk=False).get_opcodes():
        out.extend(wa[i1:i2] if op == "equal" or cut_effect(i1, i2, j1, j2, boundaries) else wb[j1:j2])
    return " ".join(out)


def calls_ok(sim: dict, forced: bool, allowed: list) -> bool:
    """Wywołania modelu: zamknięte kawałki z modelem po 1 + ogon (jeśli nie pominięty); przy języku auto pierwszy
    kawałek może dołożyć kontrolę krzyżową (po jednym przejściu na dozwolony język)."""
    expected = sim["model_scans"] + (0 if sim["tail_skipped"] or sim["plan"] != "chunks" else 1)
    extra = sim["chunk_calls"] + sim["tail_calls"] - expected
    return sim["idle_calls"] == 0 and (extra == 0 if forced else extra in (0, len(allowed)))


def wer(ref: str, hyp: str) -> float:
    """Word error rate po normalizacji (wer_norm: małe litery, bez interpunkcji, liczby jako cyfry — „24 października”
    i „dwudziestego czwartego października” to to samo): odległość edycyjna / liczba słów wzorca."""
    r, h = wer_norm.words(ref), wer_norm.words(hyp)
    prev = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hw in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rw != hw))
        prev = cur
    return prev[-1] / max(1, len(r))


def p95(values: list) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))] if v else 0.0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", help="pliki z bench\\ samą nazwą (domyślnie nagrania 49–100 s)")
    ap.add_argument("--realtime", action="store_true", help="odtwarzanie w tempie rzeczywistym")
    ap.add_argument("--pause", type=float, help="[live] chunk_pause_seconds (domyślnie z config.toml)")
    ap.add_argument("--min-chunk", type=float, help="[live] min_chunk_seconds (domyślnie z config.toml)")
    ap.add_argument("--auto", action="store_true", help="język auto zamiast wymuszonego (test detekcji na 1. kawałku)")
    args = ap.parse_args()

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.chdir(APP)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("sim")
    W._preload_cuda_dlls(log)
    from faster_whisper import WhisperModel, decode_audio

    import cts_config as C

    cfg = C.load_config()
    m, live = cfg["model"], cfg["live"]
    W.SPLIT.update({"enabled": bool(m["split_on_pauses"]), "max_seconds": float(m["split_max_seconds"]),
                    "min_pause_ms": int(m["split_min_pause_ms"]), "late_window_seconds": float(m["split_late_window_seconds"]),
                    # na razie bez kluczy w config.toml — wtedy zostają wartości z cts_worker, jak w aplikacji
                    "slack_seconds": float(m.get("split_slack_seconds", W.SPLIT["slack_seconds"])),
                    "quiet_ratio": float(m.get("split_quiet_ratio", W.SPLIT["quiet_ratio"]))})
    W.FILTER.update({"enabled": bool(m["hallucination_filter"]), "trim_tail": bool(m["trim_tail"])})
    W.CHUNKS.update({"pause_seconds": float(args.pause if args.pause is not None else live["chunk_pause_seconds"]),
                     "min_chunk_seconds": float(args.min_chunk if args.min_chunk is not None else live["min_chunk_seconds"])})
    print("SPLIT:", W.SPLIT, "\nCHUNKS:", W.CHUNKS, flush=True)
    wcfg = {"beam_size": m["beam_size"], "vad_filter": m["vad_filter"], "context": m["context"],
            "cross_check": cfg["language"]["cross_check"], "prompts": cfg["language"]["prompt"],
            "vocabulary": C.load_vocabulary(cfg), "mismatch_warning": cfg["language"]["mismatch_warning"]}
    allowed = list(cfg["language"]["allowed"])

    model_dir = C.resolve_model_dir(cfg, m["default"])
    device = str(m["device"])
    model = WhisperModel(str(model_dir), device=device, compute_type=m["compute_type_cuda"] if device == "cuda" else m["compute_type_cpu"])
    print(f"model: {m['default']} ({model_dir}) na {device}", flush=True)
    import numpy as np

    list(model.transcribe(np.zeros(SR, dtype=np.float32), language="pl", beam_size=1, vad_filter=False, without_timestamps=True)[0])

    files = [(f, "pl" if f.startswith("pl") else "en") for f in args.files] or FILES
    ok_all, latencies = True, []
    for idx, (f, lang) in enumerate(files, 1):
        audio = decode_audio(os.path.join(AB, f), sampling_rate=SR)
        ref_path = os.path.join(AB, "ref_" + os.path.splitext(f)[0] + ".txt")
        ref = open(ref_path, encoding="utf-8").read() if os.path.exists(ref_path) else None
        language = "auto" if args.auto else lang
        t1 = time.perf_counter()
        full = W._transcribe(model, {"audio": audio, "language": language, "allowed": allowed}, wcfg, log)
        full_s = time.perf_counter() - t1
        sim = simulate(model, audio, wcfg, log, language=language, allowed=allowed, tick=float(live["tick_seconds"]),
                       min_audio=float(live["min_audio_seconds"]), realtime=args.realtime, session_id=idx)
        latencies.append(sim["latency"])
        diffs = word_diff(full["text"], sim["text"])
        far = [d for d in diffs if not cut_effect(d[4], d[5], d[2], d[3], sim["boundaries"])]
        wer_full = wer(ref, full["text"]) if ref else None
        wer_sim = wer(ref, sim["text"]) if ref else None
        wer_adj = wer(ref, boundary_neutral(full["text"], sim["text"], sim["boundaries"])) if ref else None
        ok_wer = ref is None or wer_adj <= wer_full + WER_MARGIN
        tail_limit = W.CHUNKS["min_chunk_seconds"] + W.CHUNKS["pause_seconds"] + float(live["tick_seconds"])
        ok_tail = sim["plan"] != "chunks" or sim["tail_seconds"] <= tail_limit
        ok_calls = calls_ok(sim, forced=not args.auto, allowed=allowed)
        # nagranie dłuższe niż jeden kawałek pełnej ścieżki (split_max + slack) ma kończyć się planem „chunks”;
        # „full” = sesja przerwana. Krótsze może przejść pełną ścieżką bez straty (i tak byłoby jednym oknem).
        ok_plan = sim["plan"] == "chunks" or len(audio) / SR <= W.SPLIT["max_seconds"] + W.SPLIT["slack_seconds"]
        ok = ok_wer and not far and ok_calls and ok_tail and ok_plan
        ok_all &= ok
        # WER po normalizacji liczb (wer_norm) — nieporównywalny z wynikami sprzed tej zmiany
        wers = f"WER* {wer_full:.1%} -> {wer_sim:.1%} (bez granic {wer_adj:.1%})" if ref else "brak ref_*.txt"
        print(f"{'OK     ' if ok else 'BŁĄD   '} {f}: {len(audio) / SR:.0f} s, kawałki {sim['chunks']} "
              f"(cięcia {[round(c, 1) for c in sim['cuts']]} s), {wers}, różnice {len(diffs)} (poza ±{BOUNDARY_WORDS} "
              f"słowami od granicy: {len(far)}), skany {sim['scans']} (z modelem {sim['model_scans']}, wywołania "
              f"w skanach bez zamknięcia {sim['idle_calls']}), model.transcribe łącznie {sim['calls']}, czekanie po "
              f"puszczeniu {sim['latency']:.2f} s (pełna ścieżka {full_s:.2f} s), język {sim['result']['language']}, "
              f"pominięte kawałki (cisza/tło) {sim['skipped_chunks']}, ogon {sim['tail_seconds']:.1f} s"
              f"{' pominięty: ' + sim['tail_skipped'] if sim['tail_skipped'] else ''}"
              f"{'' if ok_calls else ' | BŁĄD: liczba wywołań modelu'}{'' if ok_tail else f' | BŁĄD: ogon > {tail_limit:.1f} s'}"
              f"{'' if ok_plan else ' | BŁĄD: plan full (' + str(sim['reason']) + ')'}",
              flush=True)
        for exp, got, j1, j2, i1, i2 in diffs:
            dist = min((abs(j1 - b) for b in sim["boundaries"]), default=None)
            kind = "efekt cięcia" if cut_effect(i1, i2, j1, j2, sim["boundaries"]) else "BŁĄD"
            print(f"   słowo {j1} (od granicy: {dist}, {kind}): pełna ścieżka {exp!r} -> kawałki {got!r}")
    lat95 = p95(latencies)
    ok_all &= lat95 <= LATENCY_P95_MAX
    print(f"p95 czekania po puszczeniu klawisza: {lat95:.2f} s (próg {LATENCY_P95_MAX:.0f} s)")
    print("WER* = po normalizacji liczb (bench/wer_norm.py: cyfry = słownie); nieporównywalny ze starszymi wynikami")
    print("WYNIK:", "OK — kryteria spełnione" if ok_all else "KRYTERIA NIESPEŁNIONE (szczegóły wyżej)")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
