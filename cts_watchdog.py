"""Strażnik procesu modelu (proces główny), bez Tk i bez modelu — czysta logika, testowalna w pytest.

14.10.2026 proces modelu przestał odbierać polecenia po jednym pustym wyniku: cztery kolejne nagrania czekały bez
odpowiedzi, aż użytkownik kliknął „Zwolnij GPU” i zrestartował program. Strażnik pamięta każde wysłane `transcribe`
(razem z audio, żeby dało się je wysłać jeszcze raz) i zgłasza, gdy odpowiedź nie przychodzi w limicie; restart
procesu i ponowna wysyłka należą do App.

Proces modelu przepisuje polecenia po kolei (jedna kolejka), więc odpowiedzi (`result`, `error`) przychodzą w
kolejności wysłania: zegar biegnie tylko dla pierwszego czekającego nagrania, kolejne czekają w kolejce.
"""
from __future__ import annotations

import math
from collections import deque

WATCHDOG_FACTOR = 3.0  # limit = max(podstawa, 3 x długość audio): 60 s audio na GPU to ok. 12 s, z korektą AI ok. 15 s
# Na CPU (GPU niedostępne) large-v3 przepisuje wolniej niż w czasie rzeczywistym; bez zapasu strażnik restartowałby
# zdrowy proces w trakcie pracy i nagranie nigdy by się nie przepisało.
WATCHDOG_CPU_FACTOR = 4.0
LIVE_SILENCE_SECONDS = 30.0  # podgląd bez odpowiedzi przez tyle sekund: tylko ostrzeżenie w logu, bez restartu
WATCHDOG_MIN_SECONDS = 15.0  # niższa podstawa restartowałaby zdrowy proces przy pierwszym nagraniu (rozgrzewka CUDA)
WATCHDOG_MAX_SECONDS = 3600.0  # wyżej faulthandler.dump_traceback_later przepełnia się (OverflowError zabija
                               # proces modelu), a godzina bez odpowiedzi i tak jest zawieszeniem
# Korekta AI dokłada czas poza Whisperem: pierwsze użycie ładuje GGUF (2–3 s, przy zimnym dysku i próbach n_gpu_layers
# -1 → 20 → CPU nawet trzy ładowania), a chmura ma limit 8 s na każdą porcję ~160 słów. Bez zapasu długie dyktowanie
# z korektą w chmurze przy wolnej sieci przekroczyłoby 45 s i strażnik zabiłby zdrowy proces.
CORRECTION_EXTRA_SECONDS = 45.0
MAX_RESTARTS_PER_RECORDING = 1  # za drugim zawieszeniem na tym samym nagraniu: błąd dla użytkownika, bez pętli
# Plik z menu: jego długość znamy dopiero po odczytaniu w procesie modelu (zdarzenie `file_info`). Do tego czasu limit
# liczy się od tej wartości (3 x 200 s = 10 minut na samo odczytanie długiego pliku z wolnego dysku).
FILE_DECODE_SECONDS = 200.0


def parse_seconds(value, default: float = 45.0) -> float:
    """[model] watchdog_seconds z config.toml: skończona liczba >= 0, najwyżej WATCHDOG_MAX_SECONDS; cokolwiek innego
    -> wartość domyślna (bez błędu startu). `inf`/`nan` to poprawny TOML, a w procesie modelu kończyły się wyjątkiem."""
    if isinstance(value, bool):
        return default
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(seconds) or seconds < 0:
        return default
    return min(seconds, WATCHDOG_MAX_SECONDS)


def effective_base(seconds: float) -> float | None:
    """Podstawa limitu po normalizacji: 0 = strażnik wyłączony (None), inaczej co najmniej WATCHDOG_MIN_SECONDS.
    Wspólne dla procesu głównego (restart) i procesu modelu (zrzut stosu musi przyjść PRZED restartem)."""
    return None if seconds <= 0 else max(WATCHDOG_MIN_SECONDS, float(seconds))


def hang_limit(audio_seconds: float, base_seconds: float, cpu: bool = False, extra: float = 0.0) -> float:
    limit = max(float(base_seconds), WATCHDOG_FACTOR * float(audio_seconds))
    return (limit * WATCHDOG_CPU_FACTOR if cpu else limit) + float(extra)


class Watchdog:
    def __init__(self, base_seconds: float = 45.0, sample_rate: int = 16000):
        # [model] watchdog_seconds = 0 wyłącza restarty (zostaje tylko ostrzeżenie o podglądzie)
        base = effective_base(parse_seconds(base_seconds))
        self.enabled = base is not None
        self.base = base if base is not None else WATCHDOG_MIN_SECONDS
        self.sr = int(sample_rate)
        self.items: deque = deque()  # {"audio", "language", "t", "seconds", "restarts"} w kolejności wysłania
        self.live_since: float | None = None
        self.live_warned = False

    def sent(self, audio, language: str, now: float, restarts: int = 0, extra: float = 0.0, chunks=None) -> None:
        """extra: dodatkowe sekundy limitu (korekta AI włączona dla tego nagrania). chunks: pola przepisanych już
        kawałków (audio jest wtedy ogonem) — po restarcie ogon idzie jeszcze raz razem z nimi, bez ponownej pracy."""
        self.items.append({"audio": audio, "language": language, "t": now, "seconds": len(audio) / self.sr,
                           "restarts": int(restarts), "extra": float(extra), "chunks": chunks})

    def sent_file(self, path: str, language: str, now: float) -> None:
        """Plik z menu: bez audio w pamięci procesu głównego, więc po zawieszeniu nie jest wysyłany ponownie
        (decyduje App). Stoi w tej samej kolejce co nagrania, bo proces modelu odpowiada po kolei."""
        self.items.append({"audio": None, "file": str(path), "language": language, "t": now,
                           "seconds": FILE_DECODE_SECONDS, "restarts": 0, "extra": 0.0, "chunks": None})

    def file_info(self, seconds: float, now: float) -> None:
        """Proces modelu odczytał plik i podał jego długość: limit liczy się od niej, a zegar rusza od nowa."""
        if self.items and self.items[0].get("file"):
            self.items[0]["seconds"] = max(0.0, float(seconds))
            self.items[0]["t"] = now

    def discard_file(self) -> None:
        """Plik wraca do App (proces modelu zatrzymany albo wysyłka nieudana) i zostanie wysłany jeszcze raz."""
        self.items = deque(it for it in self.items if not it.get("file"))

    def answered(self, kind: str, now: float) -> None:
        """Odpowiedź procesu modelu: `result`/`error` zamyka pierwsze nagranie; `fallback` (przejście na CPU) to
        znak życia — model przeładowuje się i przepisuje to samo nagranie od nowa, więc zegar startuje od zera."""
        if not self.items:
            return
        if kind == "fallback":
            self.items[0]["t"] = now
            return
        self.items.popleft()
        if self.items:
            # następne nagranie dopiero teraz trafia do modelu; wcześniej czekało w kolejce
            self.items[0]["t"] = max(self.items[0]["t"], now)

    def discard(self, audio) -> None:
        """Nagranie, którego nie udało się wysłać (wraca do kolejki App i zostanie wysłane jeszcze raz)."""
        self.items = deque(it for it in self.items if it["audio"] is not audio)

    def clear(self) -> None:
        self.items.clear()
        self.live_answered()

    def overdue(self, now: float, cpu: bool = False) -> dict | None:
        if not self.enabled or not self.items:
            return None
        head = self.items[0]
        return head if now - head["t"] > hang_limit(head["seconds"], self.base, cpu, head.get("extra", 0.0)) else None

    def take_all(self) -> list:
        items, self.items = list(self.items), deque()
        return items

    # --- podgląd na żywo: tylko ostrzeżenie ---
    def live_sent(self, now: float) -> None:
        if self.live_since is None:
            self.live_since = now

    def live_answered(self) -> None:
        self.live_since, self.live_warned = None, False

    def live_overdue(self, now: float) -> float | None:
        """Sekundy bez odpowiedzi na podgląd, raz na przerwę (potem None aż do odpowiedzi)."""
        if self.live_since is None or self.live_warned or now - self.live_since <= LIVE_SILENCE_SECONDS:
            return None
        self.live_warned = True
        return now - self.live_since
