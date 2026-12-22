"""Atrapy dla testów toru transkrypcji: audio syntetyczne, detektor mowy, model. Bez GPU i bez faster-whisper.

Audio: słowo to odcinek próbek o stałym poziomie 0,5 + numer·1e-5 (numer słowa w ułamku, poziom ten sam, żeby
SPLIT["quiet_ratio"] nie brał słów za tło), cisza to zera. Atrapa VAD (podmieniany moduł faster_whisper.vad)
znajduje odcinki niezerowe i skleja te z przerwą krótszą niż min_silence_duration_ms. Atrapa modelu „przepisuje”
odcinki na słowa „slowoN”; frazy rozdzielone pauzą >= 0,3 s to osobne segmenty. Teksty są fikcyjne.
"""
from __future__ import annotations

import dataclasses
import sys
from types import ModuleType, SimpleNamespace

import numpy as np

SR = 16000
LEVEL = 0.5


def build(plan) -> np.ndarray:
    """plan: ("w", sekundy) = słowo, ("p", sekundy) = cisza. Kolejne słowa dostają numery 1, 2, 3…"""
    parts, k = [], 0
    for kind, secs in plan:
        n = int(round(secs * SR))
        if kind == "w":
            k += 1
            parts.append(np.full(n, LEVEL + k * 1e-5, dtype=np.float32))
        else:
            parts.append(np.zeros(n, dtype=np.float32))
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)


def phrases(n: int, words: int = 5, word_s: float = 0.4, gap_s: float = 0.1, pause_s: float = 0.8, lead_s: float = 0.3):
    plan = [("p", lead_s)] if lead_s else []
    for _ in range(n):
        for i in range(words):
            plan.append(("w", word_s))
            if i < words - 1:
                plan.append(("p", gap_s))
        plan.append(("p", pause_s))
    return plan


def runs(audio):
    """Odcinki niezerowe [(start, end, numer słowa)] w próbkach."""
    mask = np.asarray(audio) != 0
    if not mask.any():
        return []
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    return [(int(s), int(e), round((float(audio[s]) - LEVEL) * 1e5)) for s, e in zip(starts, ends)]


def fake_vad(audio, opts):
    out = []
    gap = int(opts.min_silence_duration_ms * SR / 1000)
    for s, e, _k in runs(audio):
        if out and s - out[-1]["end"] < gap:
            out[-1]["end"] = e
        else:
            out.append({"start": s, "end": e})
    return out


def install_fake_vad(monkeypatch) -> None:
    fw = ModuleType("faster_whisper")
    vad = ModuleType("faster_whisper.vad")
    vad.VadOptions = lambda **kw: SimpleNamespace(**kw)
    vad.get_speech_timestamps = fake_vad
    fw.vad = vad
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", vad)


@dataclasses.dataclass
class Word:
    word: str
    start: float
    end: float
    probability: float = 0.9


@dataclasses.dataclass
class Seg:
    text: str
    start: float
    end: float
    avg_logprob: float = -0.2
    no_speech_prob: float = 0.02
    compression_ratio: float = 1.4
    words: list | None = None


class FakeModel:
    """Atrapa WhisperModel.

    detect: (język, p, [(język, p), ...]) zwracane przez detect_language — stałe albo funkcja audio -> krotka.
    conf: pewność (avg_logprob) segmentów w danym języku; keep: jaka część segmentów zostaje w danym języku
    (mniej = „wersja pomijająca część nagrania”); text: funkcja (słowa, język) -> tekst segmentu.
    """

    def __init__(self, detect=("pl", 0.98, [("pl", 0.98), ("en", 0.02)]), conf=None, keep=None, text=None):
        self.detect = detect
        self.conf = conf or {}
        self.keep = keep or {}
        self.text = text or (lambda words, lang: " ".join(words) + ".")
        self.calls: list[dict] = []
        self.detects: list[int] = []

    def detect_language(self, audio=None):
        self.detects.append(len(audio))
        return self.detect(audio) if callable(self.detect) else self.detect

    def transcribe(self, audio, language=None, **kw):
        self.calls.append({"n": len(audio), "language": language, **kw})
        groups, cur, last_end = [], [], None
        for s, e, k in runs(audio):
            if last_end is not None and s - last_end >= int(0.3 * SR):
                groups.append(cur)
                cur = []
            cur.append((s, e, k))
            last_end = e
        if cur:
            groups.append(cur)
        lang = language or (self.detect[0] if not callable(self.detect) else "pl")
        keep = self.keep.get(lang, 1.0)
        groups = groups[: max(0, int(round(len(groups) * keep)))] if groups else groups
        segs = []
        for g in groups:
            names = [f"slowo{k}" for *_x, k in g]
            words = [Word(f" slowo{k}", s / SR, e / SR) for s, e, k in g] if kw.get("word_timestamps") else None
            segs.append(Seg(" " + self.text(names, lang), g[0][0] / SR, g[-1][1] / SR,
                            avg_logprob=self.conf.get(lang, -0.2), words=words))
        probs = self.detect[2] if not callable(self.detect) else [("pl", 0.98)]
        info = SimpleNamespace(language=lang, language_probability=0.98, all_language_probs=probs)
        return iter(segs), info


class FakeMediaPause:
    """Atrapa cts_mediapause.MediaPause dla testów App: notuje wywołania, bez wątku, COM i WinRT.
    reason = powód niedostępności (None = dostępna), jak MediaPauseCore.unavailable_reason()."""

    def __init__(self, reason: str | None = None):
        self.reason = reason
        self.calls: list = []
        self.pids: list[set] = []

    def configure(self, enabled=None, during_dictation=None, ignored_apps=None, other=None, fade=None):
        if fade is not None:
            self.calls.append(("configure_fade", fade))  # płynne wyciszanie: osobny przełącznik (tylko panel)
            return
        if other is not None and enabled is None and during_dictation is None:
            self.calls.append(("configure_other", other))  # drugi wyzwalacz: osobny przełącznik
            return
        self.calls.append(("configure", enabled, during_dictation))

    def set_own_pids(self, pids):
        self.pids.append({p for p in pids if p is not None})

    def dictation_started(self):
        self.calls.append(("dictation_started",))

    def dictation_stopped(self):
        self.calls.append(("dictation_stopped",))

    def start(self):
        self.calls.append(("start",))

    def stop(self, timeout=None):
        self.calls.append(("stop",))

    def available(self) -> bool:
        return self.reason is None

    def status(self):
        import cts_mediapause

        if self.reason is not None:
            return cts_mediapause.MediaPauseStatus("unavailable", reason=self.reason)
        return cts_mediapause.MediaPauseStatus("watching")

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]
