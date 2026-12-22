"""Sesja kawałków podglądu na żywo (proces główny), bez Tk i bez modelu — czysta logika, testowalna w pytest.

Tryb `chunks`: w trakcie nagrywania proces główny co tick wysyła do procesu modelu bufor od ostatniego
zamkniętego miejsca (`chunk_scan`). Proces modelu sam decyduje (VAD), czy da się zamknąć kawałek, i jeśli tak,
przepisuje go na czysto. Po puszczeniu klawisza do przepisania zostaje tylko ogon od ostatniego zamknięcia,
a teksty kawałków jadą razem z nim (`transcribe` z `chunks_text`).

Zasada odporności: cokolwiek pójdzie nie tak (błąd kawałka, przejście na CPU, koniec procesu modelu, brak
odpowiedzi w limicie czasu), sesja przechodzi w stan `failed` i na końcu CAŁE nagranie idzie starą ścieżką.
Proces główny i tak trzyma cały bufor audio, więc nic nie ginie — najwyżej nie ma przyspieszenia.
"""
from __future__ import annotations

import logging

log = logging.getLogger("cts.live")

MODES = ("chunks", "draft", "off")
# Granice kawałków liczy proces modelu w próbkach tej częstotliwości (cts_worker.SAMPLE_RATE; zgodność pilnuje test).
# Stała tutaj, żeby proces główny nie importował modułu procesu modelu.
SAMPLE_RATE = 16000
# Po puszczeniu klawisza czekamy na odpowiedź do ostatniego wysłanego skanu (mógł właśnie zamknąć kawałek).
# Zamknięcie kawałka 28 s na GPU to ok. 2–4 s; gdy proces modelu jest zajęty poprzednim nagraniem, może to
# trwać dłużej. Czekamy co najmniej tyle, a dłużej, gdy kawałki w tej sesji szły wolniej; potem pełna ścieżka.
STOP_WAIT_SECONDS = 10.0
STOP_WAIT_FACTOR = 3.0  # ...albo tyle razy czas ostatniego kawałka


def normalize_mode(cfg: dict) -> str:
    """Sprawdza [live] mode raz, przy starcie: nieznana wartość -> "chunks" z jednym ostrzeżeniem w logu."""
    live = cfg.setdefault("live", {})
    mode = str(live.get("mode", "chunks")).strip().lower()
    if mode not in MODES:
        log.warning("[live] mode = %r nieznany (dozwolone: %s), używam 'chunks'", live.get("mode"), ", ".join(MODES))
        mode = "chunks"
    live["mode"] = mode
    return mode


def live_mode(cfg: dict, state: dict) -> str:
    """Tryb podglądu dla bieżącego nagrania: przełącznik w trayu włącza/wyłącza, tryb pochodzi z config."""
    if not state.get("live_preview"):
        return "off"
    mode = (cfg.get("live") or {}).get("mode", "chunks")
    return mode if mode in MODES else "chunks"


class ChunkSession:
    """Stan jednej sesji kawałków: ile nagrania jest już zamknięte (`until`, w próbkach), teksty kawałków,
    język i jeden skan w locie. Metody zwracają, co wysłać do procesu modelu (bez audio — wycina je wołający).

    Plan końca nagrania (`on_stop`, `on_chunk` w trakcie kończenia, `abort`, `on_timeout`):
      {"mode": "chunks", "base", "chunks_text", "language", "detected", "language_probability", "forced_language",
       "last_language"}
      {"mode": "full", "reason"}  — całe nagranie zwykłą ścieżką (także przy 0 kawałków: krótkie nagranie
                                    działa wtedy dokładnie jak bez podglądu).
    None = trzeba poczekać na odpowiedź skanu w locie.
    """

    def __init__(self, session_id: int, language, allowed, sample_rate: int = 16000, min_audio_seconds: float = 1.0,
                 min_chunk_seconds: float = 10.0, pause_seconds: float = 0.7):
        self.id = session_id
        self.allowed = [str(lang) for lang in allowed]
        self.language = language if language in self.allowed else None
        self.detected = False  # język ustalony detekcją na kawałku (nie wymuszony przez użytkownika)
        self.language_probability = None
        self.forced_language = False
        self.last_language = None  # język ostatniego kawałka z mową (gdy auto bez blokady)
        self.sr = int(sample_rate)
        self.min_samples = int(float(min_audio_seconds) * self.sr)
        # Kawałek nie zamknie się przed min_chunk + pauza od ostatniego zamknięcia, więc wcześniejsze skany to
        # tylko koszt VAD na coraz to tym samym buforze.
        self.first_cut_samples = int((float(min_chunk_seconds) + float(pause_seconds)) * self.sr)
        self.until = 0
        self.chunks: list[str] = []
        self.closed = 0  # zamknięte kawałki łącznie z pustymi (cisza, tło)
        self.last_seconds = 0.0  # czas przepisania ostatniego kawałka (limit czekania po puszczeniu klawisza)
        self.seq = 0
        self.inflight = None
        self.failed: str | None = None
        self.stopping = False
        self.done = False

    @property
    def text(self) -> str:
        return " ".join(t for t in self.chunks if t)

    @property
    def wait_seconds(self) -> float:
        return max(STOP_WAIT_SECONDS, STOP_WAIT_FACTOR * self.last_seconds)

    def fail(self, reason: str) -> None:
        if self.failed is None and not self.done:
            self.failed = reason
            log.warning("sesja kawałków %s przerwana: %s (całe nagranie pójdzie pełną ścieżką)", self.id, reason)

    def on_tick(self, audio_len: int) -> dict | None:
        """Co tick: skan bufora od `until` do `audio_len`, jeśli żaden nie jest w locie i jest co sprawdzać."""
        if self.failed or self.stopping or self.done or self.inflight is not None:
            return None
        if audio_len - self.until < max(self.min_samples, self.first_cut_samples):
            return None
        self.seq += 1
        self.inflight = self.seq
        return {
            "cmd": "chunk_scan", "session": self.id, "seq": self.seq, "base": self.until, "end": int(audio_len),
            "language": self.language, "allowed": list(self.allowed),
        }

    def on_chunk(self, msg: dict) -> dict | None:
        """Odpowiedź na skan. W trakcie nagrywania zwraca None; w trakcie kończenia — plan, gdy już wiadomo."""
        if self.done or msg.get("session") != self.id:
            return None  # ze starej sesji albo po rozstrzygnięciu (np. po limicie czasu)
        if msg.get("seq") != self.inflight:
            return None
        self.inflight = None
        if msg.get("error"):
            self.fail(f"błąd kawałka: {str(msg['error'])[:120]}")
        elif not self.failed and msg.get("until") is not None:
            until = int(msg["until"])
            if until <= self.until:
                self.fail("granica kawałka się cofa")
            elif msg.get("base") != self.until:
                # worker dociął skan do innego miejsca niż nasze `until`: dalsze sklejanie groziłoby dziurą albo
                # dublem w tekście, więc całe nagranie pójdzie pełną ścieżką
                self.fail(f"kawałek zaczyna się w {msg.get('base')}, a zamknięte jest do {self.until}")
            else:
                self.until = until
                self.closed += 1
                self.last_seconds = float(msg.get("seconds") or 0.0)
                text = (msg.get("text") or "").strip()
                if text:
                    self.chunks.append(text)
                    if msg.get("language") in self.allowed:
                        self.last_language = msg["language"]
                if self.language is None and msg.get("language_locked") and msg.get("language") in self.allowed:
                    # zasada: jedno nagranie = jeden język; blokada dopiero przy pewnym detektorze albo po kontroli
                    # krzyżowej — niepewna detekcja na pierwszym kawałku nie przesądza o reszcie nagrania
                    self.language = msg["language"]
                    self.detected = True
                    self.language_probability = msg.get("language_probability")
                    self.forced_language = bool(msg.get("forced_language"))
        return self._resolve() if self.stopping else None

    def on_stop(self) -> dict | None:
        self.stopping = True
        return self._resolve()

    def abort(self, reason: str) -> dict | None:
        """Przerwanie z zewnątrz (CPU, koniec procesu modelu, nieudana wysyłka, limit czasu): odpowiedzi skanu
        w locie już nie czekamy. W trakcie kończenia zwraca plan pełnej ścieżki."""
        if self.done:
            return None
        self.inflight = None
        self.fail(reason)
        return self._resolve()

    def on_timeout(self) -> dict | None:
        return self.abort(f"brak odpowiedzi skanu w {self.wait_seconds:.0f} s")

    def _resolve(self) -> dict | None:
        if not self.stopping or self.done:
            return None
        if self.inflight is not None and not self.failed:
            return None
        self.done = True
        if self.failed:
            return {"mode": "full", "reason": self.failed}
        if not self.chunks:
            return {"mode": "full", "reason": "brak zamkniętych kawałków z mową"}
        return {
            "mode": "chunks", "base": self.until, "chunks_text": list(self.chunks), "language": self.language,
            "detected": self.detected, "language_probability": self.language_probability,
            "forced_language": self.forced_language, "last_language": self.last_language,
        }
