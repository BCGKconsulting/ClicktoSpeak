"""Szybka kontrola slownika nazw: te same zdania (PL i EN, glosy SAPI) przepisane torem produkcyjnym
BEZ i ZE slownikiem z vocabulary.txt. Uruchamiac przy ZATRZYMANEJ aplikacji."""
import glob
import logging
import os
import sys
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # katalog aplikacji (bench\ jest w repo)
AB = os.path.dirname(os.path.abspath(__file__))
FILES = [("vocab_pl.wav", "pl"), ("vocab_en.wav", "en")]
NAMES = []  # wypelniane z vocabulary.txt w main() (prawdziwe nazwy nie sa w repo)


def hits(text):
    low = text.lower()
    return [n for n in NAMES if n.lower() in low]


def main():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    sys.path.insert(0, APP)
    os.chdir(APP)
    logging.basicConfig(level=logging.WARNING)
    log = logging.getLogger("vocab")
    import cts_config as C
    import cts_worker as W
    W._preload_cuda_dlls(log)
    import numpy as np
    from faster_whisper import WhisperModel, decode_audio

    cfg = C.load_config()
    vocab = C.load_vocabulary(cfg)
    NAMES[:] = vocab
    print("slownik:", vocab, flush=True)
    base = {"prompts": cfg["language"]["prompt"], "vocabulary": []}
    withv = {"prompts": cfg["language"]["prompt"], "vocabulary": vocab}
    print("podpowiedz PL ze slownikiem:", W._model_prompt(withv, "pl"), flush=True)
    kw = dict(beam_size=int(cfg["model"]["beam_size"]), vad_filter=True, condition_on_previous_text=False, without_timestamps=False)
    snap = glob.glob(os.path.expanduser(r"~/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3/snapshots/*"))[0]
    t0 = time.perf_counter()
    model = WhisperModel(snap, device="cuda", compute_type="int8_float16")
    print(f"model zaladowany w {time.perf_counter() - t0:.1f} s", flush=True)
    list(model.transcribe(np.zeros(16000, dtype=np.float32), language="pl", beam_size=1, vad_filter=False, without_timestamps=True)[0])
    for f, lang in FILES:
        audio = decode_audio(os.path.join(AB, f), sampling_rate=16000)
        print(f"\n=== {f} ===")
        for label, c in (("BEZ slownika", base), ("ZE slownikiem", withv)):
            t1 = time.perf_counter()
            segs, _ = W._run(model, audio, lang, kw, W._model_prompt(c, lang))
            text = W._join_without_echo(segs, c["prompts"].get(lang), log)
            print(f"[{label}] {time.perf_counter() - t1:.2f} s, trafione nazwy {len(hits(text))}/{len(NAMES)}: {text}", flush=True)


if __name__ == "__main__":
    main()
