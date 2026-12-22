"""Weryfikacja wdrozenia ciecia po pauzach: produkcyjny tor (cts_worker._run + _join_without_echo) na nagraniach
bench\\ ma dac dokladnie teksty wariantu C z ab_results_2026-10-20_chunking.json. Dodatkowo sprawdza, ze czasy
segmentow sa przesuniete (pokrycie ~1.0) i ze SPLIT wylaczony odtwarza stare zachowanie na jednym pliku.
Uruchamiac przy ZATRZYMANEJ aplikacji."""
import glob
import json
import logging
import os
import sys
import time
import tomllib

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
AB = os.path.dirname(os.path.abspath(__file__))
FILES = [("pl_short.wav", "pl"), ("pl_urzad.wav", "pl"), ("pl_long.wav", "pl"), ("en_long.wav", "en"),
         ("pl_xlong.wav", "pl"), ("en_xlong.wav", "en")]
SR = 16000


def main():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    sys.path.insert(0, APP)
    os.chdir(APP)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("verify")
    import cts_worker as W
    W._preload_cuda_dlls(log)
    import numpy as np
    from faster_whisper import WhisperModel, decode_audio

    with open(os.path.join(APP, "config.toml"), "rb") as fh:
        cfg = tomllib.load(fh)
    m = cfg["model"]
    W.SPLIT.update({"enabled": bool(m["split_on_pauses"]), "max_seconds": float(m["split_max_seconds"]),
                    "min_pause_ms": int(m["split_min_pause_ms"]), "late_window_seconds": float(m["split_late_window_seconds"])})
    print("SPLIT z config.toml:", W.SPLIT, flush=True)
    prompts = cfg["language"]["prompt"]
    kw = dict(beam_size=int(m["beam_size"]), vad_filter=bool(m["vad_filter"]), condition_on_previous_text=False, without_timestamps=False)
    with open(os.path.join(AB, "ab_results_2026-10-20_chunking.json"), encoding="utf-8") as fh:
        expected = json.load(fh)

    snap = glob.glob(os.path.expanduser(r"~/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3/snapshots/*"))[0]
    t0 = time.perf_counter()
    model = WhisperModel(snap, device="cuda", compute_type="int8_float16")
    print(f"model zaladowany w {time.perf_counter() - t0:.1f} s", flush=True)
    list(model.transcribe(np.zeros(SR, dtype=np.float32), language="pl", beam_size=1, vad_filter=False, without_timestamps=True)[0])

    ok_all = True
    for f, lang in FILES:
        audio = decode_audio(os.path.join(AB, f), sampling_rate=SR)
        t1 = time.perf_counter()
        segs, info = W._run(model, audio, lang, kw, prompts.get(lang))
        text = W._join_without_echo(segs, prompts.get(lang), log)
        secs = time.perf_counter() - t1
        conf, cov = W._quality(segs, len(audio) / SR)
        exp = expected[f]["variants"]["C_pauzy"]["text"]
        same = text == exp
        ok_all &= same
        last_end = max((s.end for s in segs), default=0.0)
        print(f"{'OK  ' if same else 'ROZNICA'} {f}: {secs:.2f} s, pokrycie {cov:.2f}, koniec ostatniego segmentu {last_end:.1f}/{len(audio) / SR:.1f} s, jezyk info={info.language}", flush=True)
        if not same:
            print("   oczekiwane:", exp)
            print("   otrzymane: ", text)

    # kontrola: wylaczone ciecie = stare zachowanie (jedno wywolanie, strata na pl_xlong), potem wlaczone z powrotem
    W.SPLIT["enabled"] = False
    audio = decode_audio(os.path.join(AB, "pl_xlong.wav"), sampling_rate=SR)
    segs, _ = W._run(model, audio, "pl", kw, prompts.get("pl"))
    old_text = W._join_without_echo(segs, prompts.get("pl"), log)
    W.SPLIT["enabled"] = True
    print(f"SPLIT wylaczony, pl_xlong: {len(old_text.split())} slow (oczekiwane ok. 89 — stare gubienie), wlaczony: "
          f"{len(expected['pl_xlong.wav']['variants']['C_pauzy']['text'].split())} slow", flush=True)
    print("WYNIK:", "OK — produkcja daje dokladnie wariant C" if ok_all else "SA ROZNICE")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
