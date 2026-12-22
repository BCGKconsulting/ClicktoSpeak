"""Porownanie sposobow dzielenia dlugiego nagrania (ten sam model int8_float16, ten sam prompt):
  A  produkcja: sztywne okna 30 s (W._run)                      -> baseline
  B  faster-whisper BatchedInferencePipeline (VAD, cisza usuwana, chunki <=30 s, bez znacznikow czasu)
  C  wlasne ciecie po pauzach: VAD wyznacza pauzy, nagranie ciete W SRODKU najdluzszej pauzy przed limitem,
     kazdy kawalek przepisany torem produkcyjnym (okno trzyma cisze w srodku, wiec interpunkcja nie cierpi)
Uruchamiac przy ZATRZYMANEJ aplikacji. Wynik: ab_results_<data>_chunking.md/.json"""
import datetime
import difflib
import glob
import json
import logging
import os
import sys
import time
import tomllib

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
AB = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AB)
import wer_norm  # noqa: E402  (bench/wer_norm.py: liczby slownie i cyframi licza sie jako to samo slowo)

FILES = [("pl_short.wav", "pl", "ref_pl_short.txt"), ("pl_urzad.wav", "pl", "ref_pl_urzad.txt"),
         ("pl_long.wav", "pl", "ref_pl_long.txt"), ("en_long.wav", "en", "ref_en_long.txt"),
         ("pl_xlong.wav", "pl", "ref_pl_xlong.txt"), ("en_xlong.wav", "en", "ref_en_xlong.txt")]
SR = 16000
MAX_CHUNK_S = 28.0      # C: maksymalna dlugosc kawalka (margines pod 30 s okno)
LATE_WINDOW_S = 12.0    # C: pauzy do ciecia szukamy w ostatnich 12 s przed limitem (dluzsze kawalki = mniej granic)
MIN_PAUSE_MS = 300      # C: minimalna cisza uznawana za pauze


def norm(t):
    # tylko do WER: zapis liczb ujednolicony (wer_norm), "24 pazdziernika" i "dwudziestego czwartego pazdziernika"
    # to nie blad
    return wer_norm.words(t)


def norm_raw(t):
    # zgubione bloki i liczby slow jak dotad (bez normalizacji liczb), zeby raporty byly porownywalne ze starymi
    return wer_norm.WORD_RE.findall(t.lower())


def wer(ref_words, hyp_words):
    r, h = ref_words, hyp_words
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return d[len(h)] / max(1, len(r))


def lost_runs(ref_words, hyp_words):
    """Zgubiona tresc: bloki >=3 slow wzorca bez odpowiednika (delete) albo zastapione czyms o >=3 slowa krotszym."""
    runs = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=ref_words, b=hyp_words, autojunk=False).get_opcodes():
        if tag == "delete" and i2 - i1 >= 3:
            runs.append(" ".join(ref_words[i1:i2]))
        elif tag == "replace" and (i2 - i1) - (j2 - j1) >= 3:
            runs.append(" ".join(ref_words[i1:i2]) + "  ->  " + " ".join(hyp_words[j1:j2]))
    return runs


def lost_word_count(runs):
    return sum(len(x.split("  ->  ")[0].split()) for x in runs)


def punct(t):
    return sum(t.count(c) for c in ".,?!;:")


def chunk_bounds(audio, get_speech_timestamps, VadOptions):
    """Granice kawalkow (w probkach): ciecie w srodku najdluzszej pauzy w ostatnich LATE_WINDOW_S przed limitem."""
    opts = VadOptions(min_silence_duration_ms=MIN_PAUSE_MS, speech_pad_ms=0, max_speech_duration_s=float("inf"))
    ts = get_speech_timestamps(audio, opts)
    n = len(audio)
    bounds, start = [], 0
    max_n, late_n = int(MAX_CHUNK_S * SR), int(LATE_WINDOW_S * SR)
    while True:
        if n - start <= max_n:
            bounds.append((start, n))
            break
        limit = start + max_n
        cands = [(ts[k + 1]["start"] - ts[k]["end"], (ts[k]["end"] + ts[k + 1]["start"]) // 2)
                 for k in range(len(ts) - 1) if start < ts[k]["end"] <= limit and ts[k + 1]["start"] <= limit]
        if not cands:
            cut = limit  # brak pauzy: twarde ciecie (jak dotychczas)
        else:
            late = [c for c in cands if c[1] >= limit - late_n]
            cut = max(late or cands, key=lambda c: c[0])[1]
        bounds.append((start, cut))
        start = cut
    return bounds


def main():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    sys.path.insert(0, APP)
    os.chdir(APP)
    logging.basicConfig(level=logging.WARNING)
    log = logging.getLogger("ab")
    import cts_worker as W
    W._preload_cuda_dlls(log)
    import numpy as np
    from faster_whisper import BatchedInferencePipeline, WhisperModel, decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    with open(os.path.join(APP, "config.toml"), "rb") as fh:
        cfg = tomllib.load(fh)
    prompts = cfg["language"]["prompt"]
    beam = int(cfg["model"]["beam_size"])
    kw = dict(beam_size=beam, vad_filter=True, condition_on_previous_text=False, without_timestamps=False)
    snap = glob.glob(os.path.expanduser(r"~/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3/snapshots/*"))[0]

    t0 = time.perf_counter()
    model = WhisperModel(snap, device="cuda", compute_type="int8_float16")
    print(f"model zaladowany w {time.perf_counter() - t0:.1f} s", flush=True)
    list(model.transcribe(np.zeros(SR, dtype=np.float32), language="pl", beam_size=1, vad_filter=False, without_timestamps=True)[0])
    batched = BatchedInferencePipeline(model=model)

    def run_A(audio, lang, prompt):
        segs, _ = W._run(model, audio, lang, kw, prompt)
        return W._join_without_echo(segs, prompt, log), None

    def run_B(audio, lang, prompt):
        segs, _ = batched.transcribe(audio, language=lang, beam_size=beam, batch_size=8, vad_filter=True,
                                     initial_prompt=prompt, hotwords=prompt, condition_on_previous_text=False)
        return W._join_without_echo(list(segs), prompt, log), None

    def run_C(audio, lang, prompt):
        bounds = chunk_bounds(audio, get_speech_timestamps, VadOptions)
        parts = []
        for s, e in bounds:
            segs, _ = W._run(model, audio[s:e], lang, kw, prompt)
            txt = W._join_without_echo(segs, prompt, log)
            if txt:
                parts.append(txt)
        return " ".join(parts), [round(e / SR, 1) for _, e in bounds[:-1]]

    variants = [("A_okna30s", run_A), ("B_batched_vad", run_B), ("C_pauzy", run_C)]
    results = {}
    for f, lang, r in FILES:
        audio = decode_audio(os.path.join(AB, f), sampling_rate=SR)
        ref = open(os.path.join(AB, r), encoding="utf-8").read().strip()
        rw, rw_raw = norm(ref), norm_raw(ref)
        results[f] = {"audio_s": round(len(audio) / SR, 1), "ref_words": len(rw_raw), "ref": ref, "variants": {}}
        for name, fn in variants:
            t1 = time.perf_counter()
            text, cuts = fn(audio, lang, prompts.get(lang))
            secs = time.perf_counter() - t1
            hw, hw_raw = norm(text), norm_raw(text)
            lost = lost_runs(rw_raw, hw_raw)
            results[f]["variants"][name] = {"seconds": round(secs, 2), "wer": round(wer(rw, hw), 4), "words": len(hw_raw),
                                            "punct": punct(text), "lost_runs": lost, "lost_words": lost_word_count(lost),
                                            "cuts_s": cuts, "text": text}
            extra = f", ciecia {cuts}" if cuts else ""
            print(f"[{name}] {f}: {secs:.2f} s, WER {wer(rw, hw):.1%}, slow {len(hw_raw)}/{len(rw_raw)}, interp {punct(text)}, "
                  f"zgubione bloki {len(lost)}{extra}", flush=True)

    stamp = datetime.date.today().isoformat()
    lines = [f"# Dzielenie nagrania: A okna 30 s / B batched VAD / C ciecie po pauzach ({stamp}, large-v3 int8_float16, beam {beam})", "",
             "WER po normalizacji liczb (bench/wer_norm.py: cyfry = slownie) - nieporownywalny z raportami sprzed tej zmiany.", "",
             "| plik | audio | wariant | czas | WER | slowa (wzorzec) | interp. | zgubione bloki (slow) | ciecia C [s] |",
             "|---|---|---|---|---|---|---|---|---|"]
    for f, _, _ in FILES:
        R = results[f]
        for name, _ in variants:
            v = R["variants"][name]
            cuts = v["cuts_s"] or ""
            lines.append(f"| {f} | {R['audio_s']} s | {name} | {v['seconds']} s | {v['wer']:.1%} | {v['words']} ({R['ref_words']}) | "
                         f"{v['punct']} | {len(v['lost_runs'])} ({v['lost_words']}) | {cuts} |")
    lines += ["", "| wariant | czas razem | zgubione slowa razem | interpunkcja razem |", "|---|---|---|---|"]
    for name, _ in variants:
        tsec = sum(results[f]["variants"][name]["seconds"] for f, _, _ in FILES)
        tlost = sum(results[f]["variants"][name]["lost_words"] for f, _, _ in FILES)
        tp = sum(results[f]["variants"][name]["punct"] for f, _, _ in FILES)
        lines.append(f"| {name} | {tsec:.1f} s | {tlost} | {tp} |")
    lines.append("")
    for f, _, _ in FILES:
        R = results[f]
        lines += [f"## {f} ({R['audio_s']} s)", f"- REF: {R['ref']}"]
        for name, _ in variants:
            v = R["variants"][name]
            lines.append(f"- {name}: {v['text']}")
            for x in v["lost_runs"]:
                lines.append(f"  - ZGUBIONE: {x}")
        lines.append("")
    with open(os.path.join(AB, f"ab_results_{stamp}_chunking.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    with open(os.path.join(AB, f"ab_results_{stamp}_chunking.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)
    print("\n".join(lines[: 4 + 3 * len(FILES) + 7]))


if __name__ == "__main__":
    main()
