"""Tryb kawałków podglądu na żywo ([live] mode = "chunks") bez GPU, modelu, mikrofonu i Windowsa.

Atrapy: detektor mowy (moduł faster_whisper.vad podmieniony w sys.modules), model (transcribe/detect_language)
i proces główny bez Tk. Audio syntetyczne o STAŁYM poziomie (inaczej SPLIT["quiet_ratio"] brałby ciche słowa
za tło): słowo to odcinek próbek o wartości 0,5 + numer·1e-5 (numer słowa w ułamku), „tło” to 0,1 + numer·1e-5,
cisza to zera. Atrapa VAD znajduje odcinki niezerowe, atrapa modelu „przepisuje” je na tekst „slowoN”, a frazy
rozdzielone pauzą >= 0,3 s to osobne segmenty. Teksty są fikcyjne.

Uwaga: zgodność tekstu z pełną ścieżką na atrapie nie dowodzi jakości na prawdziwym modelu — to sprawdza
bench/live_chunks_sim.py lokalnie. Tu sprawdzamy logikę: gdzie tniemy, co trafia do modelu, co do procesu głównego.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import logging
import queue
import random
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest
from fakes import FakeMediaPause

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_live as L  # noqa: E402
import cts_watchdog  # noqa: E402
import cts_worker as W  # noqa: E402

SR = 16000
log = logging.getLogger("test")
WCFG = {"beam_size": 5, "vad_filter": True, "context": False, "cross_check": True, "mismatch_warning": False,
        "prompts": {"pl": "Dobrze. To jest proste.", "en": "Okay. It is simple."}, "vocabulary": []}
LOUD, QUIET, THANKS = 0.5, 0.1, 999  # poziomy atrapy i numer „słowa”, które atrapa modelu czyta jako „Dziękuję”


# ----------------------------------------------------------------------------- atrapy


def build(plan) -> np.ndarray:
    """plan: ("w", s) słowo, ("q", s) słowo tła (ciche), ("t", s) „Dziękuję”, ("p", s) cisza. Numery 1, 2, 3…"""
    parts, k = [], 0
    for kind, secs in plan:
        n = int(round(secs * SR))
        if kind == "p":
            parts.append(np.zeros(n, dtype=np.float32))
        elif kind == "t":
            parts.append(np.full(n, LOUD + THANKS * 1e-5, dtype=np.float32))
        else:
            k += 1
            parts.append(np.full(n, (LOUD if kind == "w" else QUIET) + k * 1e-5, dtype=np.float32))
    return np.concatenate(parts)


def phrases(n: int, words: int = 6, word_s: float = 0.4, gap_s: float = 0.1, pause_s: float = 0.8, kind: str = "w", lead_s: float = 0.3):
    """`n` fraz po `words` słów (przerwy między słowami < 0,3 s), po każdej frazie pauza `pause_s`."""
    plan = [("p", lead_s)] if lead_s else []
    for _ in range(n):
        for i in range(words):
            plan.append((kind, word_s))
            if i < words - 1:
                plan.append(("p", gap_s))
        plan.append(("p", pause_s))
    return plan


def runs(audio):
    """Odcinki niezerowe [(start, end, wartość)] w próbkach."""
    mask = np.asarray(audio) != 0
    if not mask.any():
        return []
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    return [(int(s), int(e), float(audio[s])) for s, e in zip(starts, ends)]


def fake_vad(audio, opts):
    out = []
    gap = int(opts.min_silence_duration_ms * SR / 1000)
    for s, e, _v in runs(audio):
        if out and s - out[-1]["end"] < gap:
            out[-1]["end"] = e
        else:
            out.append({"start": s, "end": e})
    return out


def word_of(v: float) -> str:
    base = LOUD if v > 0.3 else QUIET
    k = round((v - base) * 1e5)
    return "Dziękuję" if k == THANKS else f"slowo{k}"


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
    def __init__(self, lang="pl", sure=True):
        self.lang = lang
        self.sure = sure
        self.calls: list[int] = []  # długości audio przekazanego do transcribe
        self.detects: list[int] = []  # długości audio przekazanego do detect_language

    def _probs(self):
        other = "en" if self.lang == "pl" else "pl"
        p = 0.98 if self.sure else 0.6
        return [(self.lang, p), (other, 1 - p)]

    def detect_language(self, audio=None):
        self.detects.append(len(audio))
        return self.lang, self._probs()[0][1], self._probs()

    def transcribe(self, audio, language=None, **kw):
        self.calls.append(len(audio))
        groups, cur, last_end = [], [], None
        for s, e, v in runs(audio):
            if last_end is not None and s - last_end >= int(0.3 * SR):
                groups.append(cur)
                cur = []
            cur.append((s, e, v))
            last_end = e
        if cur:
            groups.append(cur)
        out = []
        for g in groups:
            words = [word_of(v) for *_x, v in g]
            weak = words == ["Dziękuję"]  # zapchajdziura: słabe metryki, jak w prawdziwym modelu
            out.append(Seg(" " + " ".join(words) + ".", g[0][0] / SR, g[-1][1] / SR,
                           avg_logprob=-0.9 if weak else -0.2, no_speech_prob=0.55 if weak else 0.02))
        info = SimpleNamespace(language=language or self.lang, language_probability=0.98, all_language_probs=self._probs())
        return iter(out), info


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    fw = ModuleType("faster_whisper")
    vad = ModuleType("faster_whisper.vad")
    vad.VadOptions = lambda **kw: SimpleNamespace(**kw)
    vad.get_speech_timestamps = fake_vad
    fw.vad = vad
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", vad)
    monkeypatch.setattr(W, "SPLIT", dict(W.SPLIT, enabled=True, max_seconds=28.0, slack_seconds=2.0, min_pause_ms=300,
                                         late_window_seconds=12.0, quiet_ratio=0.3))
    monkeypatch.setattr(W, "FILTER", dict(W.FILTER, enabled=True, trim_tail=True))
    monkeypatch.setattr(W, "CHUNKS", dict(W.CHUNKS, pause_seconds=0.7, min_chunk_seconds=10.0, margin_seconds=0.12))
    W._reset_caches()
    W._CHUNK_SESSIONS.clear()
    yield
    W._reset_caches()
    W._CHUNK_SESSIONS.clear()


def ts(*pairs):
    return [{"start": int(a * SR), "end": int(b * SR)} for a, b in pairs]


def scan(model, audio, base=0, session=1, seq=1, language="pl"):
    return W._chunk_scan(model, {"cmd": "chunk_scan", "session": session, "seq": seq, "base": base, "audio": audio,
                                 "language": language, "allowed": ["pl", "en"]}, WCFG, log)


# ----------------------------------------------------------------------------- decyzja o zamknięciu kawałka


def test_no_cut_before_min_chunk_seconds():
    assert W._chunk_cut(ts((0.2, 4.0), (5.0, 8.0)), int(9.0 * SR)) is None  # pauza 1 s, ale po 4 s mowy


def test_first_qualifying_pause_wins_and_cut_is_margin_after_speech():
    t = ts((0.2, 10.5), (11.5, 14.0), (15.0, 16.0))
    assert W._chunk_cut(t, int(16.5 * SR)) == int(10.5 * SR) + int(0.12 * SR)  # pierwsza, nie późniejsza


def test_cut_not_past_middle_of_pause(monkeypatch):
    monkeypatch.setitem(W.CHUNKS, "margin_seconds", 1.0)
    t = ts((0.2, 10.5), (11.5, 14.0))
    assert W._chunk_cut(t, int(14.5 * SR)) == (int(10.5 * SR) + int(11.5 * SR)) // 2


def test_trailing_pause_counts():
    assert W._chunk_cut(ts((0.2, 11.0)), int(11.8 * SR)) == int(11.0 * SR) + int(0.12 * SR)


def test_pause_shorter_than_chunk_pause_does_not_close():
    assert W._chunk_cut(ts((0.2, 11.0), (11.5, 12.0)), int(12.3 * SR)) is None


def test_without_pause_limit_rule_only_past_what_full_path_takes_in_one_piece():
    t = ts((0.2, 6.0), (6.4, 20.0), (20.4, 29.0))  # pauzy tylko po 0,4 s
    assert W._chunk_cut(t, int(29.5 * SR)) is None  # <= max+slack: pełna ścieżka też nie cięłaby
    t = ts((0.2, 6.0), (6.4, 20.0), (20.4, 31.0))
    assert W._chunk_cut(t, int(31.0 * SR)) == W._limit_cut(t, 0) == (int(20.0 * SR) + int(20.4 * SR)) // 2


def test_cut_never_inside_speech_on_random_layouts():
    rng = random.Random(7)
    for _layout in range(60):
        plan, t = [("p", 0.3)], 0.3
        while t < 70:
            w = rng.uniform(0.15, 0.6)
            plan.append(("w", w))
            gap = rng.choice([rng.uniform(0.05, 0.25)] * 3 + [rng.uniform(0.3, 1.6)])
            plan.append(("p", gap))
            t += w + gap
        audio = build(plan)
        segs = fake_vad(audio, SimpleNamespace(min_silence_duration_ms=300))
        base = 0
        for end in range(int(1.5 * SR), len(audio), int(1.5 * SR)):
            buf = audio[base:end]
            cut = W._chunk_cut(fake_vad(buf, SimpleNamespace(min_silence_duration_ms=300)), len(buf))
            if cut is None:
                continue
            at = base + cut
            assert 0 < cut <= len(buf)
            inside = [s for s in segs if s["start"] < at < s["end"]]
            assert not inside, f"cięcie {at / SR:.2f} s w mowie {inside}"
            base = at


# ----------------------------------------------------------------------------- worker: skan


def test_scan_without_cut_does_not_touch_model():
    model = FakeModel()
    reply = scan(model, build(phrases(2)), base=5 * SR, session=3, seq=7)
    assert reply == {"event": "chunk", "session": 3, "seq": 7, "base": 5 * SR, "text": None, "until": None}
    assert model.calls == [] and model.detects == []  # tick bez zamknięcia = tylko VAD, GPU nie pracuje


def test_scan_closes_chunk_with_full_text_at_first_long_pause():
    model = FakeModel()
    audio = build(phrases(4))  # frazy po 2,9 s + pauza 0,8 s: trzecia kończy się w 10,6 s
    reply = scan(model, audio, base=5 * SR)
    cut = reply["until"] - 5 * SR
    assert 10 * SR <= cut < len(audio) and np.all(audio[cut - int(0.1 * SR):cut] == 0)  # w ciszy, nie w słowie
    assert reply["text"] == " ".join(" ".join(f"slowo{k}" for k in range(f * 6 + 1, f * 6 + 7)) + "." for f in range(3))
    assert reply["language"] == "pl" and reply["language_locked"] is True and len(model.calls) == 1


def test_chunk_filter_keeps_thank_you_at_end_of_chunk():
    # „Dziękuję.” na końcu KAWAŁKA to środek dyktowania; reguła końcówki działa tylko na ogonie nagrania
    plan = phrases(3, pause_s=0.4) + [("t", 0.4), ("p", 1.0)]
    reply = scan(FakeModel(), build(plan))
    assert reply["until"] is not None and reply["text"].endswith("Dziękuję.")


def test_tail_filter_drops_thank_you_at_end_of_recording():
    msg = {"audio": build([("p", 0.3), ("w", 0.4), ("p", 0.5), ("t", 0.4), ("p", 1.0)]), "language": "pl",
           "allowed": ["pl"], "chunks_text": ["Gotowy tekst."], "session": 1}
    assert W._handle_transcribe(FakeModel(), msg, WCFG, log)["text"] == "Gotowy tekst. slowo1."


def test_quiet_chunk_after_loud_one_is_skipped_without_model():
    model = FakeModel()
    first = scan(model, build(phrases(4)), base=0, seq=1)
    assert first["text"] and len(model.calls) == 1
    quiet = build(phrases(4, kind="q"))
    second = scan(model, quiet, base=first["until"], seq=2)
    assert second["until"] is not None and second["text"] == "" and len(model.calls) == 1


def test_scan_starting_before_closed_boundary_is_trimmed_not_duplicated():
    model = FakeModel()
    audio = build(phrases(4) + phrases(4, lead_s=0))
    first = scan(model, audio[: int(14 * SR)], base=0, seq=1)
    again = scan(model, audio[: int(28 * SR)], base=0, seq=2)  # ten sam base: wyścig skanów
    assert again["base"] == first["until"]
    words = (first["text"] + " " + (again["text"] or "")).split()
    assert len(words) == len(set(words))


def test_auto_language_detected_on_whole_buffer_and_locked_when_sure():
    model = FakeModel(lang="en")
    audio = build(phrases(4) + [("p", 3.0)])
    reply = scan(model, audio, language=None)
    assert model.detects and model.detects[0] == len(audio) > reply["until"]  # cały bufor, nie tylko kawałek
    assert reply["language"] == "en" and reply["language_locked"] is True


def test_unsure_detector_cross_checks_and_locks_only_then(monkeypatch):
    model = FakeModel(sure=False)
    reply = scan(model, build(phrases(4)), language=None)
    assert reply["language_locked"] is True and len(model.calls) == 3  # dwa języki na buforze + kawałek
    W._CHUNK_SESSIONS.clear()
    no_xcheck = W._chunk_scan(FakeModel(sure=False), {"session": 2, "seq": 1, "base": 0, "audio": build(phrases(4)),
                                                      "language": None, "allowed": ["pl", "en"]},
                              {**WCFG, "cross_check": False}, log)
    assert no_xcheck["language_locked"] is False
    s = L.ChunkSession(2, "auto", ["pl", "en"], SR)
    s.on_tick(12 * SR)
    s.on_chunk({**no_xcheck, "seq": s.inflight})
    assert s.language is None and s.on_tick(30 * SR)["language"] is None  # niepewny wynik nie blokuje języka


# ----------------------------------------------------------------------------- worker: koniec nagrania


def test_transcribe_with_chunks_joins_and_corrects_whole_text(monkeypatch):
    seen = []

    class Corr:
        def correct(self, text, language, cloud=False):
            seen.append(text)
            return {"applied": True, "text": text.upper(), "backend": "llama_cpp", "seconds": 0.1, "change": 0.0}

    monkeypatch.setattr(W, "_corrector", lambda cfg: Corr())
    msg = {"cmd": "transcribe", "audio": build(phrases(1)), "language": "pl", "allowed": ["pl", "en"], "detected": True,
           "language_probability": 0.93, "forced_language": True, "chunks_text": ["Pierwszy kawałek.", "", "Drugi kawałek."],
           "audio_seconds_total": 61.5, "correction": {"enabled": True}}
    res = W._handle_transcribe(FakeModel(), msg, WCFG, log)
    assert res["text"] == "Pierwszy kawałek. Drugi kawałek. " + " ".join(f"slowo{k}" for k in range(1, 7)) + "."
    assert res["chunks"] == 2 and res["audio_seconds"] == 61.5 and res["mismatch"] is None
    assert res["language_probability"] == 0.93 and res["forced_language"] is True  # z detekcji na 1. kawałku
    assert seen == [res["text"]] and res["corrected"] == res["text"].upper()  # korekta raz, na całości


@pytest.mark.parametrize("tail", [np.zeros(int(2.5 * SR), dtype=np.float32), np.zeros(int(0.05 * SR), dtype=np.float32),
                                  np.zeros(0, dtype=np.float32)])
def test_silent_tail_skips_model(tail):
    model = FakeModel()
    res = W._handle_transcribe(model, {"audio": tail, "language": "pl", "allowed": ["pl"], "chunks_text": ["Gotowy tekst."]}, WCFG, log)
    assert res["text"] == "Gotowy tekst." and res["language"] == "pl" and model.calls == [] and model.detects == []


def test_quiet_tail_after_loud_chunks_skips_model():
    model = FakeModel()
    first = scan(model, build(phrases(4)), session=5)
    res = W._handle_transcribe(model, {"audio": build(phrases(1, kind="q")), "language": "pl", "allowed": ["pl"],
                                       "chunks_text": [first["text"]], "session": 5}, WCFG, log)
    assert res["text"] == first["text"] and len(model.calls) == 1


# ----------------------------------------------------------------------------- worker: kolejka komend


class FakeConn:
    def __init__(self, items):
        self.items, self.sent = list(items), []

    def poll(self):
        return bool(self.items)

    def recv(self):
        return self.items.pop(0)

    def send(self, msg):
        self.sent.append(msg)


def test_drain_keeps_latest_scan_and_answers_dropped_ones():
    conn = FakeConn([{"cmd": "chunk_scan", "session": 1, "seq": 2}, {"cmd": "chunk_scan", "session": 1, "seq": 3}])
    out = W._drain(conn, {"cmd": "chunk_scan", "session": 1, "seq": 1})
    assert [m["seq"] for m in out] == [3]
    assert [(m["event"], m["seq"], m["dropped"]) for m in conn.sent] == [("chunk", 1, True), ("chunk", 2, True)]


def test_drain_drops_scans_before_transcribe_but_keeps_newer_session_scan():
    conn = FakeConn([{"cmd": "transcribe", "audio": [0.0]}, {"cmd": "chunk_scan", "session": 2, "seq": 1}])
    out = W._drain(conn, {"cmd": "chunk_scan", "session": 1, "seq": 5})
    assert [(m["cmd"], m.get("session")) for m in out] == [("transcribe", None), ("chunk_scan", 2)]
    assert [(m["session"], m["seq"]) for m in conn.sent] == [(1, 5)]
    conn = FakeConn([{"cmd": "transcribe", "audio": [0.0]}])  # skan po limicie czasu, a za nim pełna ścieżka
    assert [m["cmd"] for m in W._drain(conn, {"cmd": "chunk_scan", "session": 1, "seq": 6})] == ["transcribe"]
    assert conn.sent[0]["dropped"] is True


def test_drain_partials_unchanged():
    conn = FakeConn([{"cmd": "partial", "seq": 2}, {"cmd": "partial", "seq": 3}])
    assert [m["seq"] for m in W._drain(conn, {"cmd": "partial", "seq": 1})] == [3]
    conn = FakeConn([{"cmd": "transcribe"}])
    assert [m["cmd"] for m in W._drain(conn, {"cmd": "partial", "seq": 1})] == ["transcribe"]
    assert conn.sent == []


# ----------------------------------------------------------------------------- sesja w procesie głównym


def chunk(sess, until, text="Tekst kawałka.", **kw):
    return {"event": "chunk", "session": sess.id, "seq": sess.inflight, "base": sess.until, "until": until, "text": text, **kw}


def test_session_scans_only_after_min_chunk_plus_pause_and_one_in_flight():
    s = L.ChunkSession(1, "auto", ["pl", "en"], SR, 1.0, 10.0, 0.7)
    assert s.on_tick(10 * SR) is None  # przed 10,7 s kawałek i tak by się nie zamknął
    req = s.on_tick(11 * SR)
    assert req["cmd"] == "chunk_scan" and req["base"] == 0 and req["end"] == 11 * SR and req["language"] is None
    assert "final" not in req
    assert s.on_tick(13 * SR) is None  # poprzedni skan w locie
    s.on_chunk({"event": "chunk", "session": 1, "seq": req["seq"], "base": 0, "until": None, "text": None})
    assert s.on_tick(13 * SR)["seq"] == req["seq"] + 1


def test_session_locks_detected_language_and_keeps_it():
    s = L.ChunkSession(1, "auto", ["pl", "en"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, 11 * SR, language="en", language_locked=True, language_probability=0.95, forced_language=True))
    req = s.on_tick(25 * SR)
    assert req["base"] == 11 * SR and req["language"] == "en"
    s.on_chunk(chunk(s, 22 * SR, language="pl", language_locked=True))
    assert s.language == "en" and s.text == "Tekst kawałka. Tekst kawałka."
    plan = s.on_stop()
    assert plan["detected"] and plan["language_probability"] == 0.95 and plan["forced_language"] is True


def test_session_forced_language_is_not_detected():
    s = L.ChunkSession(1, "pl", ["pl", "en"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, 11 * SR, language="en", language_locked=True))
    assert s.language == "pl" and s.detected is False


def test_stop_waits_for_scan_in_flight_then_sends_tail_with_chunks():
    s = L.ChunkSession(1, "pl", ["pl", "en"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, 11 * SR, text="Pierwszy.", seconds=4.0))
    s.on_tick(25 * SR)
    assert s.on_stop() is None  # skan w locie mógł właśnie zamknąć kawałek
    assert s.wait_seconds == 12.0  # 3 × czas ostatniego kawałka, nie mniej niż 10 s
    plan = s.on_chunk(chunk(s, 24 * SR, text="Drugi."))
    assert plan["mode"] == "chunks" and plan["base"] == 24 * SR and plan["chunks_text"] == ["Pierwszy.", "Drugi."]
    assert s.on_chunk(chunk(s, 30 * SR)) is None  # po rozstrzygnięciu nic się nie zmienia


def test_stop_without_chunks_goes_full_path():
    s = L.ChunkSession(1, "auto", ["pl", "en"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, None, text=None))
    assert s.on_stop()["mode"] == "full"


def test_error_timeout_and_stale_replies_fall_back_to_full_path():
    s = L.ChunkSession(1, "pl", ["pl"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, 11 * SR))
    s.on_tick(25 * SR)
    s.on_chunk({"event": "chunk", "session": 1, "seq": s.inflight, "error": "CUDA out of memory"})
    assert s.on_tick(40 * SR) is None and s.on_stop()["mode"] == "full"

    s = L.ChunkSession(2, "pl", ["pl"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, 11 * SR))
    s.on_tick(25 * SR)
    assert s.on_chunk({"event": "chunk", "session": 1, "seq": s.inflight, "until": 19 * SR, "text": "x"}) is None
    assert s.on_stop() is None
    assert s.on_timeout()["mode"] == "full"
    assert s.on_chunk(chunk(s, 19 * SR)) is None  # spóźniona odpowiedź po limicie czasu


def test_live_mode_and_unknown_mode_warns_once(caplog):
    cfg = C._merge(C.DEFAULTS, {})
    assert L.live_mode(cfg, {"live_preview": True}) == "chunks"
    assert L.live_mode(cfg, {"live_preview": False}) == "off"
    assert L.live_mode(C._merge(cfg, {"live": {"mode": "draft"}}), {"live_preview": True}) == "draft"
    bad = C._merge(cfg, {"live": {"mode": "bzdura"}})
    with caplog.at_level(logging.WARNING, logger="cts.live"):
        assert L.normalize_mode(bad) == "chunks"
        for _ in range(3):
            assert L.live_mode(bad, {"live_preview": True}) == "chunks"
    assert len([r for r in caplog.records if "bzdura" in r.getMessage()]) == 1


def test_config_keys_in_defaults_and_example():
    import tomllib

    live = C.DEFAULTS["live"]
    assert live["mode"] == "chunks" and live["min_chunk_seconds"] == 10.0 and live["chunk_pause_seconds"] == 0.7
    example = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
    assert set(example["live"]) == set(live)


# ----------------------------------------------------------------------------- całość: symulacja z bench\


def load_sim():
    spec = importlib.util.spec_from_file_location("live_chunks_sim", ROOT / "bench" / "live_chunks_sim.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("language", ["pl", "auto"])
def test_simulated_recording_calls_model_only_on_closed_chunks(language):
    sim = load_sim()
    audio = build(phrases(24))  # ok. 82 s
    full = W._transcribe(FakeModel(), {"audio": audio, "language": language, "allowed": ["pl", "en"]}, WCFG, log)
    out = sim.simulate(FakeModel(), audio, WCFG, log, language=language, allowed=["pl", "en"], tick=1.5)
    assert out["plan"] == "chunks" and out["chunks"] >= 4 and out["text"].count("slowo") == 24 * 6
    assert out["idle_calls"] == 0 and out["model_scans"] == out["chunks"]
    assert out["calls"] == out["chunks"] + 1  # kawałki + ogon (pewny detektor: bez kontroli krzyżowej)
    assert all(10.0 <= b - a <= 28.0 for a, b in zip([0.0] + out["cuts"], out["cuts"]))
    assert not [d for d in sim.word_diff(full["text"], out["text"])
                if not sim.cut_effect(d[4], d[5], d[2], d[3], out["boundaries"])]


def test_wer_and_boundary_helpers():
    sim = load_sim()
    assert sim.wer("Ala ma kota.", "ala ma, kota") == 0.0
    assert sim.wer("ala ma kota", "ala kota") == pytest.approx(1 / 3)
    assert sim.p95([1.0, 2.0, 3.0, 4.0, 10.0]) == 10.0


def test_short_recording_works_exactly_as_today():
    sim = load_sim()
    audio = build(phrases(2))  # ok. 6 s < min_chunk_seconds
    out = sim.simulate(FakeModel(), audio, WCFG, log, language="auto", allowed=["pl", "en"], tick=1.5)
    full = W._transcribe(FakeModel(), {"audio": audio, "language": "auto", "allowed": ["pl", "en"]}, WCFG, log)
    assert out["plan"] == "full" and out["scans"] == 0 and out["text"] == full["text"]
    assert "chunks" not in out["result"]


# ----------------------------------------------------------------------------- proces główny bez Tk


class FakeRoot:
    def __init__(self):
        self.later = []

    def after(self, ms, fn):
        self.later.append((ms, fn))


class FakeLive:
    def __init__(self):
        self.text, self.meta, self.hidden = "", "", False

    def show(self, meta=""):
        self.meta = meta

    def set_text(self, committed, tail):
        self.text = committed

    def set_meta(self, meta):
        self.meta = meta

    def hide(self, *_):
        self.hidden = True


class FakeRecorder:
    """Rekorder: `audio` to nagranie do tej pory; liczy kopie (snapshot), żeby sprawdzić, że tick bez skanu nie kopiuje."""

    def __init__(self):
        self.sr, self.audio, self.snapshots = SR, np.zeros(0, dtype=np.float32), 0

    def samples(self):
        return len(self.audio)

    def snapshot(self):
        self.snapshots += 1
        return self.audio


def make_app():
    app = A.App.__new__(A.App)  # bez Tk, traya i hooka: tylko logika
    app.cfg = C._merge(C.DEFAULTS, {})
    app.state = {"live_preview": True, "language_mode": "auto", "correction": False, "correction_cloud": False,
                 "model": "large-v3"}
    app.persist_state = False
    app.root, app.live, app.icon = FakeRoot(), FakeLive(), None
    app.events = queue.Queue()
    wm = A.WorkerManager.__new__(A.WorkerManager)
    wm._send_q, wm.state, wm.info, wm.proc, wm.conn = queue.Queue(), "ready", {"device": "cuda", "model": "large-v3"}, None, None
    app.worker = wm
    app.recorder = FakeRecorder()
    app.mediapause = FakeMediaPause()
    app.pending, app.inflight = A.deque(), 0
    app.recording, app.recording_language, app._quitting = True, "auto", False
    app._live, app._chunks, app._chunk_stop, app._live_sessions = None, None, None, 0
    app._fatal_pids, app._ready_pids, app._start_failures = set(), set(), 0
    app.watch = cts_watchdog.Watchdog(45, SR)  # strażnik procesu modelu (App.__init__)
    return app


def sent(app):
    out = []
    while app.worker._send_q is not None and not app.worker._send_q.empty():
        out.append(app.worker._send_q.get())
    return out


def start_with_chunk(app, audio, text="Gotowy kawałek."):
    app._live_start()
    app.recorder.audio = audio[: 13 * SR]
    app._chunks_tick(app._chunks)
    scan_msg = sent(app)[0]
    app._on_worker({"_pid": None, "event": "chunk", "session": scan_msg["session"], "seq": scan_msg["seq"],
                    "base": 0, "until": 12 * SR, "text": text, "language": "pl", "language_locked": True,
                    "language_probability": 0.97, "forced_language": False, "seconds": 2.0})
    return scan_msg


def test_app_sends_tail_with_chunks_after_waiting_for_last_scan(ui_lang):
    app = make_app()
    audio = np.arange(30 * SR, dtype=np.float32)
    scan_msg = start_with_chunk(app, audio)
    assert "end" not in scan_msg and "final" not in scan_msg and len(scan_msg["audio"]) == 13 * SR
    ready = {"en": "recording… chunks ready: 1", "pl": "nagrywanie… gotowe kawałki: 1"}[ui_lang]
    assert app.live.text == "Gotowy kawałek." and app.live.meta == ready
    app.recorder.audio = audio[: 25 * SR]
    app._chunks_tick(app._chunks)
    scan2 = sent(app)[0]
    assert scan2["base"] == 12 * SR and scan2["language"] == "pl"
    app.recording = False
    app._chunks_stop(audio, "auto")  # puszczony klawisz, skan w locie
    finishing = {"en": "finishing the last chunk…", "pl": "kończę ostatni kawałek…"}[ui_lang]
    assert app.live.meta == finishing and sent(app) == [] and app._icon_state() == "processing"
    assert app.root.later[-1][0] == 10000  # max(10 s, 3 × 2 s)
    app._on_worker({"_pid": None, "event": "chunk", "session": scan2["session"], "seq": scan2["seq"],
                    "base": 12 * SR, "until": None, "text": None})
    msg = sent(app)[0]
    assert msg["cmd"] == "transcribe" and msg["language"] == "pl" and len(msg["audio"]) == 18 * SR
    assert msg["chunks_text"] == ["Gotowy kawałek."] and msg["audio_seconds_total"] == 30.0
    assert msg["detected"] is True and msg["language_probability"] == 0.97 and msg["session"] == scan2["session"]
    assert msg["correction"] == {"enabled": False, "cloud": False} and app._chunk_stop is None


def test_app_without_chunks_sends_exactly_todays_message():
    app = make_app()
    audio = np.ones(6 * SR, dtype=np.float32)
    app._live_start()
    app.recording = False
    app._chunks_stop(audio, "auto")
    msg = sent(app)[0]
    today = {"cmd": "transcribe", "language": "auto", "allowed": ["pl", "en"],
             "correction": {"enabled": False, "cloud": False}, "audio": audio}
    assert msg.keys() == today.keys() and all(msg[k] is today[k] or msg[k] == today[k] for k in today)


def test_app_timeout_sends_whole_recording():
    app = make_app()
    audio = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, audio)
    app.recorder.audio = audio[: 25 * SR]
    app._chunks_tick(app._chunks)
    sent(app)
    app.recording = False
    app._chunks_stop(audio, "auto")
    _ms, timeout = app.root.later[-1]
    timeout()
    msg = sent(app)[0]
    assert len(msg["audio"]) == len(audio) and "chunks_text" not in msg


def test_app_unload_gpu_while_waiting_aborts_session():
    app = make_app()
    audio = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, audio)
    app.recorder.audio = audio[: 25 * SR]
    app._chunks_tick(app._chunks)
    app.recording = False
    app._chunks_stop(audio, "auto")
    app.toggle_gpu()  # „Zwolnij GPU”: proces kończy się, jego 'exited' przyjdzie ze starego pid
    assert app._chunk_stop is None and not app.pending and app.worker.state == "off"


def test_app_one_tick_loop_per_session():
    app = make_app()
    app._live_start()
    first = app._chunks
    app._chunks = None  # puszczony klawisz…
    app._live_start()  # …i od razu nowe nagranie
    app.recorder.audio = np.ones(13 * SR, dtype=np.float32)
    for _ms, fn in list(app.root.later):
        fn()
    scans = sent(app)
    assert len(scans) == 1 and scans[0]["session"] == app._chunks.id != first.id


def test_app_cpu_fallback_sends_whole_recording():
    app = make_app()
    audio = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, audio, text="A.")
    app._on_worker({"_pid": None, "event": "fallback", "message": "brak CUDA"})
    app.recording = False
    app._chunks_stop(audio, "auto")
    msg = sent(app)[0]
    assert len(msg["audio"]) == len(audio) and "chunks_text" not in msg  # całe nagranie starą ścieżką


def test_app_failed_scan_send_is_not_queued_as_recording():
    app = make_app()
    app._live_start()
    app.recorder.audio = np.ones(13 * SR, dtype=np.float32)
    app._chunks_tick(app._chunks)
    app._on_worker({"_pid": None, "event": "send_failed", "msg": sent(app)[0]})
    assert not app.pending and app._chunks.failed


def test_app_failed_draft_partial_send_is_not_queued_as_recording():
    app = make_app()
    app._on_worker({"_pid": None, "event": "send_failed", "msg": {"cmd": "partial", "audio": np.ones(SR), "seq": 1}})
    assert not app.pending


def test_app_failed_file_transcribe_send_decrements_inflight():
    app = make_app()
    app.inflight = 1
    app._on_worker({"_pid": None, "event": "send_failed", "msg": {"cmd": "transcribe", "file": "x.wav", "language": "pl"}})
    assert app.inflight == 0 and not app.pending


def test_app_failed_tail_send_keeps_chunks_for_retry():
    app = make_app()
    app.worker.transcribe(np.ones(SR, dtype=np.float32), "pl", ["pl", "en"], correction={"enabled": False},
                          chunks={"chunks_text": ["A."], "audio_seconds_total": 40.0, "detected": False, "x": 1})
    msg = sent(app)[0]
    assert {"cmd", "language", "allowed", "correction", "audio"} <= set(msg) and "x" not in msg
    app.inflight = 1
    app._on_worker({"_pid": None, "event": "send_failed", "msg": msg})
    _audio, lang, chunks, _restarts = app.pending[0]
    assert lang == "pl" and chunks["chunks_text"] == ["A."] and chunks["audio_seconds_total"] == 40.0


# ----------------------------------------------------------------------------- runda 2 recenzji


def test_tail_with_vad_failure_goes_to_model(monkeypatch):
    model = FakeModel()
    monkeypatch.setattr(W, "_speech_timestamps", lambda audio: None)  # VAD zawiódł: to nie znaczy „cisza”
    msg = {"audio": build(phrases(1)), "language": "pl", "allowed": ["pl"], "chunks_text": ["Gotowy tekst."], "session": 9}
    res = W._handle_transcribe(model, msg, WCFG, log)
    assert model.calls and res["tail_skipped"] is None and res["text"].startswith("Gotowy tekst. slowo1")


def test_speech_timestamps_do_not_depend_on_split_on_pauses(monkeypatch):
    monkeypatch.setitem(W.SPLIT, "enabled", False)
    audio = build(phrases(2))
    assert W._speech_timestamps(audio)  # tryb kawałków działa także przy split_on_pauses = false


def test_main_process_guard_rejects_chunk_with_other_base():
    s = L.ChunkSession(1, "pl", ["pl"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, 11 * SR, base=0))
    s.on_tick(25 * SR)
    s.on_chunk(chunk(s, 24 * SR, base=12 * SR))  # worker dociął do innego miejsca niż nasze until (11 s)
    assert s.failed and s.on_stop()["mode"] == "full"


def test_pause_beyond_limit_is_ignored_and_limit_rule_cuts():
    t = ts((0.2, 34.9), (36.0, 40.0))  # jedyna pauza dopiero w 35 s, za oknem 30 s
    cut = W._chunk_cut(t, int(40 * SR))
    assert cut == W._limit_cut(t, 0) and cut <= int(30 * SR)


def test_tick_without_scan_does_not_copy_recording():
    app = make_app()
    app._live_start()
    app.recorder.audio = np.ones(5 * SR, dtype=np.float32)  # przed progiem min_chunk + pauza
    app._chunks_tick(app._chunks)
    assert app.recorder.snapshots == 0 and sent(app) == []
    app.recorder.audio = np.ones(13 * SR, dtype=np.float32)
    app._chunks_tick(app._chunks)
    assert app.recorder.snapshots == 1
    app._chunks_tick(app._chunks)  # skan w locie
    assert app.recorder.snapshots == 1


def test_worker_keeps_two_sessions_and_pops_after_success(monkeypatch):
    model = FakeModel()
    scan(model, build(phrases(4)), session=1)
    scan(model, build(phrases(4)), session=2)
    assert set(W._CHUNK_SESSIONS) == {1, 2}  # poprzednie nagranie jeszcze bez transcribe
    scan(model, build(phrases(4)), session=3)
    assert set(W._CHUNK_SESSIONS) == {2, 3}
    msg = {"audio": build(phrases(1)), "language": "pl", "allowed": ["pl"], "chunks_text": ["A."], "session": 2}
    monkeypatch.setattr(W, "_correct", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("CUDA error")))
    with pytest.raises(RuntimeError):
        W._handle_transcribe(model, {**msg, "correction": {"enabled": True}}, WCFG, log)
    assert 2 in W._CHUNK_SESSIONS  # nieudany wynik: stan zostaje na ponowienie (CPU)
    monkeypatch.setattr(W, "_correct", lambda *a, **k: None)
    W._handle_transcribe(model, msg, WCFG, log)
    assert 2 not in W._CHUNK_SESSIONS


def test_silent_tail_with_unlocked_auto_language_takes_last_chunk_language():
    msg = {"audio": np.zeros(2 * SR, dtype=np.float32), "language": "auto", "allowed": ["pl", "en"],
           "chunks_text": ["Some text."], "last_language": "en"}
    res = W._handle_transcribe(FakeModel(), msg, WCFG, log)
    assert res["language"] == "en" and res["tail_skipped"] == "bez mowy"
    s = L.ChunkSession(1, "auto", ["pl", "en"], SR)
    s.on_tick(12 * SR)
    s.on_chunk(chunk(s, 11 * SR, language="en", language_locked=False))
    plan = s.on_stop()
    assert plan["language"] is None and plan["last_language"] == "en"


def test_sample_rate_constant_matches_worker():
    assert L.SAMPLE_RATE == W.SAMPLE_RATE


def test_app_set_model_while_waiting_sends_whole_recording_after_reload():
    app = make_app()
    audio = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, audio)
    app.recorder.audio = audio[: 25 * SR]
    app._chunks_tick(app._chunks)
    sent(app)
    app.recording = False
    app._chunks_stop(audio, "auto")
    starts = []
    app.worker.stop = lambda: setattr(app.worker, "state", "off")
    app._start_worker = lambda manual=False: starts.append(manual)
    app._refresh_icon = lambda: None
    app.state["model"] = "large-v3"
    app.set_model("large-v3-turbo")
    assert app._chunk_stop is None and starts == [True]
    queued_audio, lang, chunks, _restarts = app.pending[0]
    assert queued_audio is audio and chunks is None  # całe nagranie, pełna ścieżka po załadowaniu


def test_app_unexpected_exit_during_recording_fails_session():
    app = make_app()
    audio = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, audio)
    app._start_worker = lambda manual=False: None
    app._notify = lambda message: None
    app._on_worker({"_pid": None, "event": "exited", "exitcode": 3})
    assert app._chunks.failed
    app.recording = False
    app._chunks_stop(audio, "auto")
    queued_audio, _lang, chunks, _restarts = app.pending[-1]
    assert queued_audio is audio and chunks is None


def _chunk_bounds_reference(n, ts):
    """Kopia pętli _chunk_bounds sprzed wydzielenia _limit_cut (fe560aa) — charakteryzacja."""
    max_n = int(W.SPLIT["max_seconds"] * SR)
    slack_n = int(W.SPLIT["slack_seconds"] * SR)
    if n <= max_n + slack_n:
        return [(0, n)]
    late_n = int(W.SPLIT["late_window_seconds"] * SR)
    bounds, start = [], 0
    while True:
        if n - start <= max_n + slack_n:
            bounds.append((start, n))
            break
        limit = start + max_n
        cands = [
            (ts[k + 1]["start"] - ts[k]["end"], min((ts[k]["end"] + ts[k + 1]["start"]) // 2, limit))
            for k in range(len(ts) - 1)
            if start < ts[k]["end"] <= limit and ts[k + 1]["start"] > ts[k]["end"]
        ]
        late = [c for c in cands if c[1] >= limit - late_n]
        early = [c for c in cands if c[1] >= start + max_n // 2]
        cut = max(late, key=lambda c: c[0])[1] if late else (max(early, key=lambda c: c[0])[1] if early else limit)
        bounds.append((start, cut))
        start = cut
    return bounds


def test_chunk_bounds_unchanged_after_extracting_limit_cut(monkeypatch):
    rng = random.Random(11)
    for _layout in range(80):
        segs, t = [], rng.uniform(0, 1)
        total = rng.uniform(31, 120)
        while t < total:
            dur = rng.uniform(0.5, 9.0)
            segs.append((t, min(t + dur, total)))
            t += dur + rng.choice([rng.uniform(0.3, 0.6), rng.uniform(0.6, 2.5), rng.uniform(0.05, 0.3)])
        layout = [{"start": int(a * SR), "end": int(b * SR)} for a, b in segs]
        audio = np.zeros(int(total * SR) + SR, dtype=np.float32)
        W._reset_caches()
        monkeypatch.setattr(W, "_speech_timestamps", lambda a, layout=layout: layout)
        assert W._chunk_bounds(audio) == _chunk_bounds_reference(len(audio), layout)


def test_sim_helpers_boundary_neutral_wer_and_call_count():
    sim = load_sim()
    full, chunked = "a b the 24th of c d", "a b 24 c d"
    assert sim.boundary_neutral(full, chunked, boundaries=[2]) == full  # różnica tuż przy granicy: ignorowana
    assert sim.boundary_neutral(full, chunked, boundaries=[40]) == chunked
    base = {"model_scans": 3, "chunk_calls": 3, "tail_calls": 1, "idle_calls": 0, "tail_skipped": None, "plan": "chunks"}
    assert sim.calls_ok(base, forced=True, allowed=["pl", "en"])
    assert not sim.calls_ok({**base, "tail_calls": 2}, forced=True, allowed=["pl", "en"])
    assert sim.calls_ok({**base, "chunk_calls": 5}, forced=False, allowed=["pl", "en"])  # kontrola krzyżowa
    assert sim.calls_ok({**base, "tail_calls": 0, "tail_skipped": "bez mowy"}, forced=True, allowed=["pl"])


# ----------------------------------------------------------------------------- runda 3 recenzji


def test_boundary_meter_accepts_only_short_diffs_inside_window():
    sim = load_sim()
    words = [f"w{i}" for i in range(40)]
    full = " ".join(words)
    lost = " ".join(words[:20] + words[28:])  # zgubione 8 słów tuż przy granicy (20)
    dub = " ".join(words[:20] + words[14:20] + words[20:])  # 6 słów zdublowanych na granicy
    for chunked in (lost, dub):
        diffs = sim.word_diff(full, chunked)
        assert diffs and not any(sim.cut_effect(d[4], d[5], d[2], d[3], [20]) for d in diffs)
        assert sim.boundary_neutral(full, chunked, [20]) == chunked  # liczy się do WER
    short = " ".join(words[:20] + ["x"] + words[22:])  # 2 słowa -> 1 na granicy: efekt cięcia
    d = sim.word_diff(full, short)
    assert len(d) == 1 and sim.cut_effect(d[0][4], d[0][5], d[0][2], d[0][3], [20])
    far = " ".join(words[:30] + ["x"] + words[31:])  # krótka zmiana, ale 10 słów od granicy
    d = sim.word_diff(full, far)
    assert not sim.cut_effect(d[0][4], d[0][5], d[0][2], d[0][3], [20])


def test_app_recording_without_chunks_waits_for_previous_waiting_one():
    app = make_app()
    first = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, first)
    app.recorder.audio = first[: 25 * SR]
    app._chunks_tick(app._chunks)
    sent(app)
    app.recording = False
    app._chunks_stop(first, "auto")  # czeka na ostatni skan
    app.state["live_preview"] = False  # drugie nagranie bez podglądu
    second = np.ones(5 * SR, dtype=np.float32)
    app.recorder.stop = lambda: second
    app.recording = True
    app._stop_and_transcribe()
    msgs = sent(app)
    assert [len(m["audio"]) for m in msgs] == [len(first), len(second)]  # pierwsze (całe, pełna ścieżka) przed drugim


def test_fatal_error_while_waiting_drops_waiting_recording():
    app = make_app()
    app.window = SimpleNamespace(show=lambda *a, **k: None)
    audio = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, audio)
    app.recorder.audio = audio[: 25 * SR]
    app._chunks_tick(app._chunks)
    sent(app)
    app.recording = False
    app._chunks_stop(audio, "auto")
    app._on_worker({"_pid": None, "event": "error", "fatal": True, "message": "model się nie ładuje"})
    assert app._chunk_stop is None and not app.pending  # jak opisano w README: przepada razem z kolejką


def test_release_time_travels_to_result_for_measurement():
    app = make_app()
    audio = np.arange(30 * SR, dtype=np.float32)
    start_with_chunk(app, audio)
    app.recording = False
    app._chunks_stop(audio, "auto")
    msg = sent(app)[0]
    assert isinstance(msg["t_release"], float)
    res = W._handle_transcribe(FakeModel(), {**msg, "audio": build(phrases(1)), "language": "pl"}, WCFG, log)
    assert res["t_release"] == msg["t_release"]


def test_recorder_snapshot_is_prefix_of_stop(monkeypatch):
    sd = ModuleType("sounddevice")
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    # Po teście sys.modules["cts_audio"] wraca do stanu sprzed testu: setitem zapamiętuje poprzednią wartość (także
    # jej brak), więc moduł zaimportowany tu z atrapą sounddevice nie zostaje dla innych testów.
    monkeypatch.setitem(sys.modules, "cts_audio", None)
    del sys.modules["cts_audio"]
    import cts_audio

    rec = cts_audio.Recorder(SR)
    rec._stream = SimpleNamespace(stop=lambda: None, close=lambda: None)
    rng = np.random.default_rng(3)
    blocks = [rng.normal(0, 0.1, (160, 1)).astype(np.float32) for _ in range(50)]
    for b in blocks[:30]:
        rec._cb(b, len(b), None, None)
    snap = rec.snapshot()
    assert rec.samples() == len(snap)
    for b in blocks[30:]:
        rec._cb(b, len(b), None, None)
    full = rec.stop()
    assert np.array_equal(full[: len(snap)], snap) and len(full) == 50 * 160  # stop() niczego nie przycina
