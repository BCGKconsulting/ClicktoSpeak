"""Test halucynacji na koncu nagrania: mowa PL (pl_long.wav, 49 s) + ogon BEZ mowy w dwu wariantach:
  tlo   = cicha angielska mowa (Zira, -18 dB) + szum, 14 s  -> udaje teledysk/TV grajacy po tym, jak mowiacy przestal mowic
  cisza = sam szum pokoju (12 s)
Kazdy wariant przez produkcyjne _transcribe w trybie PRZED (stare zachowanie: bez filtrow, hotwords) i PO (nowe).
Pokazuje tekst za koncem wzorca (to, czego mowiacy nie powiedzial). Uruchamiac przy ZATRZYMANEJ aplikacji."""
import glob
import logging
import os
import re
import sys
import time
import wave

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
AB = os.path.dirname(os.path.abspath(__file__))
SR = 16000
WORD = re.compile(r"\w+", re.UNICODE)


def save_wav(path, audio):
    import numpy as np
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


def build_inputs(decode_audio):
    import numpy as np
    rng = np.random.default_rng(7)
    speech = decode_audio(os.path.join(AB, "pl_long.wav"), sampling_rate=SR)
    bg = decode_audio(os.path.join(AB, "vocab_en.wav"), sampling_rate=SR)
    gap = np.zeros(int(1.5 * SR), dtype=np.float32)
    tail_bg = (bg[: 14 * SR] * 0.12 + rng.normal(0, 0.003, 14 * SR)).astype(np.float32)
    tail_silence = rng.normal(0, 0.002, 12 * SR).astype(np.float32)
    a = np.concatenate([speech, gap, tail_bg]).astype(np.float32)
    b = np.concatenate([speech, gap, tail_silence]).astype(np.float32)
    save_wav(os.path.join(AB, "hallu_pl_tlo.wav"), a)
    save_wav(os.path.join(AB, "hallu_pl_cisza.wav"), b)
    return [("tlo (cicha mowa EN + szum)", a), ("cisza (szum pokoju)", b)]


def extra_after_ref(text, ref):
    """Slowa wyniku po ostatnich 3 slowach wzorca (czyli to, czego nie bylo w mowie)."""
    tw, rw = WORD.findall(text.lower()), WORD.findall(ref.lower())
    tail = rw[-3:]
    for i in range(len(tw) - 2, -1, -1):
        if tw[i:i + 3] == tail:
            return tw[i + 3:]
    return tw  # wzorca nie znaleziono w calosci


def main():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    sys.path.insert(0, APP)
    os.chdir(APP)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("faster_whisper",):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    log = logging.getLogger("cts.worker")
    import cts_config as C
    import cts_worker as W
    W._preload_cuda_dlls(log)
    import numpy as np
    from faster_whisper import WhisperModel, decode_audio

    cfg_file = C.load_config()
    m = cfg_file["model"]
    cfg = {
        "beam_size": int(m["beam_size"]), "vad_filter": bool(m["vad_filter"]), "context": False,
        "cross_check": True, "mismatch_warning": False,
        "prompts": cfg_file["language"]["prompt"], "vocabulary": C.load_vocabulary(cfg_file),
        "split_on_pauses": True,
    }
    ref = open(os.path.join(AB, "ref_pl_long.txt"), encoding="utf-8").read().strip()
    inputs = build_inputs(decode_audio)

    snap = glob.glob(os.path.expanduser(r"~/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3/snapshots/*"))[0]
    t0 = time.perf_counter()
    model = WhisperModel(snap, device="cuda", compute_type="int8_float16")
    print(f"model zaladowany w {time.perf_counter() - t0:.1f} s", flush=True)
    list(model.transcribe(np.zeros(SR, dtype=np.float32), language="pl", beam_size=1, vad_filter=False, without_timestamps=True)[0])

    modes = [
        ("PRZED (bez filtrow, hotwords+initial_prompt)", {"enabled": False, "hotwords": True}),
        ("PO (filtry + uciecie ogona, tylko initial_prompt)", {"enabled": True, "trim_tail": True, "hotwords": False}),
    ]
    summary = []
    for label, audio in inputs:
        print(f"\n===== {label}: {len(audio) / SR:.1f} s =====", flush=True)
        for mname, flags in modes:
            W.FILTER.update({"enabled": True, "trim_tail": True, "hotwords": False})
            W.FILTER.update(flags)
            W._TS_CACHE.clear(); W._SPLIT_CACHE.clear()
            t1 = time.perf_counter()
            res = W._transcribe(model, {"audio": audio, "language": "pl", "allowed": ["pl", "en"]}, cfg, log)
            secs = time.perf_counter() - t1
            text = res["text"]
            extra = extra_after_ref(text, ref)
            nonlatin = len(W.NONLATIN_RE.findall(text))
            print(f"[{mname}] {secs:.1f} s, {len(WORD.findall(text))} slow, po koncu wzorca {len(extra)} slow, znaki obce {nonlatin}", flush=True)
            print(f"   TEKST: {text}", flush=True)
            if extra:
                print(f"   NADMIAR: {' '.join(extra)}", flush=True)
            summary.append((label, mname, len(extra), nonlatin))
    print("\n===== PODSUMOWANIE (slowa dopisane po koncu mowy) =====")
    for label, mname, extra, nonlatin in summary:
        print(f"{label:28} | {mname:52} | nadmiar {extra:3} slow | obce znaki {nonlatin}")
    W.FILTER.update({"enabled": True, "trim_tail": True, "hotwords": False})


if __name__ == "__main__":
    main()
