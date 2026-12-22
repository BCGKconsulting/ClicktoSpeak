"""A/B precyzji large-v3: int8_float16 vs float16 na nagraniach testowych (ten sam tor co produkcja).
Uruchamiac przy ZATRZYMANEJ aplikacji (jeden model na GPU naraz). Wyniki: ab_results.md / ab_results.json."""
import difflib
import gc
import glob
import json
import logging
import os
import re
import subprocess
import sys
import time
import tomllib

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
AB = os.path.dirname(os.path.abspath(__file__))  # katalog bench w projekcie (nagrania syntetyczne SAPI + teksty wzorcowe)
FILES = [("pl_long.wav", "pl", "ref_pl_long.txt"), ("en_long.wav", "en", "ref_en_long.txt"),
         ("pl_short.wav", "pl", "ref_pl_short.txt"), ("pl_urzad.wav", "pl", "ref_pl_urzad.txt")]
WORD = re.compile(r"\w+", re.UNICODE)


def vram():
    try:
        out = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], text=True)
        return int(out.strip().splitlines()[0])
    except Exception:
        return -1


def norm(t):
    return WORD.findall(t.lower())


def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return d[len(h)] / max(1, len(r)), len(r)


def punct(t):
    return sum(t.count(c) for c in ".,?!;:")


def conf(segs):
    chars = sum(len(s.text or "") for s in segs) or 1
    return sum((s.avg_logprob or 0.0) * len(s.text or "") for s in segs) / chars


def main():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    sys.path.insert(0, APP)
    os.chdir(APP)
    logging.basicConfig(level=logging.WARNING)
    log = logging.getLogger("ab")
    import cts_worker as W
    W._preload_cuda_dlls(log)
    import numpy as np
    from faster_whisper import WhisperModel, decode_audio

    with open(os.path.join(APP, "config.toml"), "rb") as fh:
        cfg = tomllib.load(fh)
    prompts = cfg["language"]["prompt"]
    beam = int(cfg["model"]["beam_size"])
    vad = bool(cfg["model"]["vad_filter"])
    snap = glob.glob(os.path.expanduser(r"~/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3/snapshots/*"))[0]
    audio = {f: decode_audio(os.path.join(AB, f), sampling_rate=16000) for f, _, _ in FILES}
    refs = {f: open(os.path.join(AB, r), encoding="utf-8").read().strip() for f, _, r in FILES}
    kw = dict(beam_size=beam, vad_filter=vad, condition_on_previous_text=False, without_timestamps=False)

    results = {}
    for ct in ["int8_float16", "float16"]:
        v0 = vram()
        t0 = time.perf_counter()
        model = WhisperModel(snap, device="cuda", compute_type=ct)
        load_s = time.perf_counter() - t0
        v1 = vram()
        list(model.transcribe(np.zeros(16000, dtype=np.float32), language="pl", beam_size=1, vad_filter=False, without_timestamps=True)[0])
        out = {"load_s": round(load_s, 1), "vram_delta_mb": v1 - v0, "vram_total_mb": v1, "files": {}, "nondeterministic": []}
        for f, lang, _ in FILES:
            times, text, c = [], None, None
            for _rep in range(2):
                t1 = time.perf_counter()
                segs, _info = W._run(model, audio[f], lang, kw, prompts.get(lang))
                txt = W._join_without_echo(segs, prompts.get(lang), log)
                times.append(time.perf_counter() - t1)
                if text is None:
                    text, c = txt, conf(segs)
                elif txt != text:
                    out["nondeterministic"].append(f)
            w, n = wer(refs[f], text)
            out["files"][f] = {"seconds_best": round(min(times), 2), "seconds_all": [round(t, 2) for t in times],
                               "wer": round(w, 4), "ref_words": n, "punct": punct(text), "conf": round(c, 3), "text": text}
            print(f"[{ct}] {f}: {min(times):.2f} s, WER {w:.1%}, interp {punct(text)}, conf {c:.3f}", flush=True)
        results[ct] = out
        del model
        gc.collect()
        time.sleep(2)
        out["vram_after_release_mb"] = vram()
        print(f"[{ct}] load {load_s:.1f} s, VRAM +{v1 - v0} MB (total {v1}), po zwolnieniu {out['vram_after_release_mb']} MB", flush=True)

    a, b = results["int8_float16"], results["float16"]
    lines = [f"# A/B int8_float16 vs float16 (large-v3, beam {beam}, vad {vad})", "",
             "| | int8_float16 | float16 |", "|---|---|---|",
             f"| ladowanie | {a['load_s']} s | {b['load_s']} s |",
             f"| VRAM modelu | +{a['vram_delta_mb']} MB | +{b['vram_delta_mb']} MB |", "",
             "| plik | czas int8 | czas fp16 | WER int8 | WER fp16 | interp. int8/fp16 | conf int8/fp16 | slowa rozne |",
             "|---|---|---|---|---|---|---|---|"]
    for f, _, _ in FILES:
        fa, fb = a["files"][f], b["files"][f]
        wa, wb = norm(fa["text"]), norm(fb["text"])
        ops = [op for op in difflib.SequenceMatcher(a=wa, b=wb).get_opcodes() if op[0] != "equal"]
        ndiff = sum(max(i2 - i1, j2 - j1) for _, i1, i2, j1, j2 in ops)
        lines.append(f"| {f} | {fa['seconds_best']} s | {fb['seconds_best']} s | {fa['wer']:.1%} | {fb['wer']:.1%} | "
                     f"{fa['punct']}/{fb['punct']} | {fa['conf']}/{fb['conf']} | {ndiff} |")
    lines.append("")
    for f, _, _ in FILES:
        fa, fb = a["files"][f], b["files"][f]
        lines += [f"## {f}", f"- REF : {refs[f]}", f"- INT8: {fa['text']}", f"- FP16: {fb['text']}"]
        wa, wb = norm(fa["text"]), norm(fb["text"])
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=wa, b=wb).get_opcodes():
            if tag != "equal":
                lines.append(f"  - roznica: int8 '{' '.join(wa[i1:i2])}' | fp16 '{' '.join(wb[j1:j2])}'")
        lines.append("")
    if a["nondeterministic"] or b["nondeterministic"]:
        lines.append(f"Niedeterministyczne (2 przebiegi dały różny tekst): int8 {a['nondeterministic']}, fp16 {b['nondeterministic']}")
    with open(os.path.join(AB, "ab_results.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    with open(os.path.join(AB, "ab_results.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)
    print("\n".join(lines[:14]))


if __name__ == "__main__":
    main()
