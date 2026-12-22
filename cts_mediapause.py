"""Pauza muzyki i wideo, gdy mikrofon jest w użyciu (rozmowa, dyktowanie w innym programie albo, na życzenie,
dyktowanie w samym ClicktoSpeak); po zwolnieniu mikrofonu wznawia tylko to, co sam zapauzował.

Dotąd robiło to osobne narzędzie uruchamiane własnym zadaniem Harmonogramu, a ClicktoSpeak wysyłał mu tylko sygnał.
Wbudowane w aplikację działa u każdego użytkownika bez dodatkowej instalacji.

Dwie warstwy (jak cts_micguard.py):
- czysta logika (`MediaPauseCore`, `MediaPause`) bez Windowsa, testowana atrapami źródła „kto trzyma mikrofon”,
  sterowania odtwarzaniem i zegara;
- warstwa Windows z leniwymi importami: aktywne sesje nagrywania WASAPI w czystym ctypes (`WasapiMicSource`)
  i systemowe sesje multimediów przez pakiety PyWinRT (`WinrtMediaController`).

Dlaczego sesje WASAPI, a nie rejestr zgód na mikrofon: Windows 11 przestał aktualizować w rejestrze użycie
mikrofonu (dla wszystkich aplikacji), a silnik audio i tak wie, kto ma otwarty strumień nagrywania.
Dlaczego systemowe sesje multimediów, a nie klawisz „play/pause”: klawisz przełącza na ślepo bieżącą sesję i potrafi
włączyć odtwarzanie zamiast je zatrzymać; sesje mają jawne „pauza” i „odtwarzaj” oraz status.

Drugi, niezależny wyzwalacz (`[audio] media_pause_other`, domyślnie wyłączony): aplikacja A odtwarza, a inna
aplikacja B zaczyna grać, więc pauzujemy A i wznawiamy A, gdy B skończy. B rozpoznajemy dwiema drogami:
- druga systemowa sesja multimediów przechodzi w „playing” (te same wywołania co przy pauzie dla mikrofonu);
- aplikacja bez takiej sesji (np. wiadomość głosowa w komunikatorze) faktycznie gra: sesja wyjściowa WASAPI innego
  procesu ma niezerowy poziom (miernik sesji) stabilnie przez LEVEL_START_S, więc krótkie dźwięki powiadomień nic
  nie pauzują.
Oba wyzwalacze dzielą jeden rejestr własnych pauz: źródło wraca dopiero, gdy nie trzyma go żaden z nich.

Płynne wyciszanie (`[audio] media_pause_fade`, domyślnie włączone): głośność sesji aplikacji w mikserze systemu
(ISimpleAudioVolume), nie głośność główna. Drugi wyzwalacz ścisza A już przy pierwszym odczycie, w którym B gra,
a pauzuje dopiero po progu potwierdzenia (i po ściszeniu); przy fałszywym alarmie głośność wraca bez pauzy.
Wznowione źródło startuje ciche i płynnie wraca do swojej głośności. Głośność sesji system pamięta między
uruchomieniami aplikacji, więc wartość sprzed ściszenia trafia najpierw do pliku stanu (callback `persist`), a po
przywróceniu znika; niedokończone ściszenie z poprzedniego uruchomienia przywracamy przy starcie.
Pauza przy mikrofonie zostaje natychmiastowa (bez ściszania przed pauzą: muzyka grałaby dłużej w trakcie rozmowy
albo dyktowania), ale wznowienie po niej też wraca płynnie.
Ograniczenie: dwa źródła w jednej aplikacji (np. dwie karty tej samej przeglądarki) system pokazuje jako jedną sesję,
więc nie da się zapauzować jednego z nich na rzecz drugiego. Zapauzować umiemy tylko aplikacje z sesją multimediów.

W logu tylko nazwy procesów trzymających mikrofon albo grających, identyfikatory aplikacji źródeł odtwarzania, czasy
i liczby. Tytułów utworów i filmów moduł w ogóle nie pobiera.
"""
from __future__ import annotations

import logging
import re
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field

log = logging.getLogger("cts.mediapause")

# ----------------------------------------------------------------------------- stałe (wartości z dawnego narzędzia)

POLL_S = 0.3  # co tyle sekund odczyt mikrofonu: pauza w mniej niż sekundę od zajęcia mikrofonu
RESUME_DEBOUNCE_S = 2.0  # tyle ciągłej ciszy mikrofonu przed wznowieniem: push-to-talk nie miga muzyką
RESUME_MAX_ATTEMPTS = 5  # po tylu nieudanych wznowieniach (co RESUME_DEBOUNCE_S) porzucamy źródło, np. zamkniętą kartę
MAX_PAUSE_HOLD_S = 4 * 3600.0  # bezpiecznik: mikrofon „zajęty” dłużej niż 4 h to martwy uchwyt, nie rozmowa
ASYNC_TIMEOUT_S = 2.0  # limit każdego wywołania WinRT i wyliczenia sesji WASAPI: zawieszone wywołanie nie zamrozi pętli
MANAGER_TIMEOUT_S = 3.0  # pierwsze pozyskanie menedżera sesji multimediów bywa wolniejsze niż zwykłe wywołanie
SOURCE_ERR_LOG_S = 60.0  # ten sam błąd źródła najwyżej raz na minutę, żeby pętla co 0,3 s nie zalała logu
DICTATION_MAX_S = 600.0  # zgubione dictation_stopped() nie trzyma muzyki zapauzowanej dłużej niż 10 minut
STOP_JOIN_S = 3.0  # zamknięcie programu czeka najwyżej tyle na wątek (wznowienie to do dwóch wywołań WinRT)

# Drugi wyzwalacz („inna aplikacja zaczyna grać”).
# Droga sesji multimediów: B musi grać tyle bez przerwy ([audio] media_pause_other_delay), więc chwilowe „playing”
# przy przełączaniu utworu nic nie robi. Dawniej 1,0 s przy obiegu co 0,3 s (pauza ok. 1,3 s od startu B); teraz próg
# 0,3 s, a od pierwszego „playing” kandydata do decyzji obieg co CONFIRM_POLL_S: pauza ok. 0,3–0,6 s od startu B.
OTHER_START_S = 0.3
OTHER_DELAY_MIN_S = 0.2  # dolne ograniczenie ustawienia: krócej nie odróżnimy B od mignięcia przy przełączaniu
OTHER_DELAY_MAX_S = 5.0
CONFIRM_POLL_S = 0.1  # obieg w trakcie potwierdzania kandydata na B (tylko wtedy; poza tym POLL_S)
LEVEL_MIN = 0.005  # szczyt poziomu sesji wyjściowej (0–1, ok. -46 dBFS): poniżej to cisza albo szum cyfrowy
LEVEL_START_S = 2.0  # tyle stabilnego dźwięku z procesu bez sesji multimediów, zanim uznamy go za B; dźwięki
                     # powiadomień Windows i komunikatorów trwają zwykle poniżej 1,5 s
LEVEL_GAP_S = 0.7  # przerwa w dźwięku, która jeszcze nie zrywa rozbiegu (pauzy między sylabami w mowie)
SILENCE_END_S = 3.0  # B bez sesji multimediów „skończył”, gdy milczy tyle (pauzy w wiadomości głosowej nie wznawiają A)
OTHER_RESUME_S = 1.5  # krótkie opóźnienie po końcu B, zanim wznowimy A (szybkie „następne wideo” nie miga muzyką)
OTHER_GRACE_S = 1.0  # tyle po naszej pauzie status A może jeszcze pokazywać „playing”, zanim uznamy, że wznowił użytkownik
OTHER_QUIET_S = 3.0  # tyle po naszym wznowieniu A nie reagujemy na nowe źródła: wznowienie A nie pauzuje B (bez pętli)

# Płynne wyciszanie ([audio] media_pause_fade).
FADE_OUT_S = 0.4  # od bieżącej głośności A do ciszy; zaczyna się przy pierwszym odczycie, w którym B gra
FADE_IN_S = 0.6  # powrót po wznowieniu albo po fałszywym alarmie (wolniej niż ściszanie: nagły powrót razi bardziej)
FADE_STEP_S = 0.04  # krok zmiany głośności w trakcie ściszania i powrotu: ok. 10–15 kroków, bez słyszalnych schodków
FADE_RESTORE_AFTER_PAUSE_S = 0.3  # po pauzie aplikacja oddaje jeszcze bufor dźwięku: dopiero potem przywracamy głośność
VOLUME_EPS = 0.02  # różnica głośności, od której uznajemy, że zmienił ją ktoś inny (użytkownik w mikserze)
FADE_RECOVER_S = 5.0  # co tyle ponawiamy przywrócenie zapisanej głośności, gdy sesji aplikacji chwilowo nie ma
FADE_OUT, FADE_SILENT, FADE_PAUSED, FADE_IN = "out", "silent", "paused", "in"  # fazy jednego ściszenia

# Pauzujemy tylko źródła, których identyfikator aplikacji zawiera któryś fragment (bez względu na wielkość liter):
# dzięki temu nie zatrzymamy dźwięku samego komunikatora, w którym trwa rozmowa.
SOURCE_ALLOWLIST = ("Chrome", "Msedge", "Edge", "Opera", "Brave", "Firefox", "Spotify", "Chromium", "Vivaldi",
                    "Yandex")
# Aplikacje trzymające mikrofon, które nie oznaczają rozmowy (dopasowanie fragmentu nazwy procesu): wirtualne
# miksery i nagrywanie ekranu, a usługa Intel Smart Sound trzyma własną sesję nagrywania, choć nikt nie mówi.
DEFAULT_IGNORED_APPS = ("NVIDIA Broadcast", "VoiceMeeter", "obs", "IntelAudioService")
OWN_HOLDER = "ClicktoSpeak"  # nazwa w logu dla dyktowania w samym programie

PLAYING = "playing"
PAUSED = "paused"
OTHER = "other"

# Stany automatu (jak w dawnym narzędziu, plus „suppressed” po bezpieczniku MAX_PAUSE_HOLD_S).
IDLE, ACTIVE, PENDING, SUPPRESSED = "idle", "active", "pending_resume", "suppressed"


@dataclass
class MediaSession:
    """Jedna systemowa sesja multimediów: identyfikator aplikacji (AUMID), status i uchwyt dla sterownika."""
    app_id: str
    status: str
    handle: object = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class MediaPauseStatus:
    """Stan do pokazania w menu. state: disabled | unavailable | watching | paused."""
    state: str
    paused: int = 0
    reason: str | None = None
    holders: tuple[str, ...] = ()

    def text(self) -> str:
        if self.state == "disabled":
            return "wyłączone"
        if self.state == "unavailable":
            return f"niedostępne: {self.reason}" if self.reason else "niedostępne"
        if self.state == "paused":
            return f"zapauzowano {self.paused} {_sources_word(self.paused)}"
        return "czuwa"


def clamp_other_delay(value) -> float:
    """Próg drogi sesji w granicach OTHER_DELAY_MIN_S–OTHER_DELAY_MAX_S (walidację pliku robi cts_config)."""
    return min(max(float(value), OTHER_DELAY_MIN_S), OTHER_DELAY_MAX_S)


def normalize_saved_volumes(data) -> dict[str, dict]:
    """Zapis „głośność sprzed ściszenia” z pliku stanu: {identyfikator aplikacji: {"target": proces, "volume": 0–1}};
    niepoprawne wpisy pomijane (uszkodzony plik stanu nie może wywrócić startu)."""
    out: dict[str, dict] = {}
    if not isinstance(data, dict):
        return out
    for app_id, rec in data.items():
        if not isinstance(app_id, str) or not app_id or not isinstance(rec, dict):
            continue
        target, vol = rec.get("target"), rec.get("volume")
        if not isinstance(target, str) or not target or isinstance(vol, bool) or not isinstance(vol, (int, float)):
            continue
        if vol != vol:  # NaN
            continue
        out[app_id] = {"target": target.lower(), "volume": min(max(float(vol), 0.0), 1.0)}
    return out


def _sources_word(n: int) -> str:
    if n == 1:
        return "źródło"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "źródła"
    return "źródeł"


def normalize_apps(apps) -> tuple[str, ...]:
    """Lista fragmentów nazw z ustawień: napisy bez pustych; pojedynczy napis = jeden fragment."""
    if apps is None:
        return ()
    if isinstance(apps, str):
        apps = [apps]
    out = []
    for a in apps:
        if isinstance(a, str) and a.strip():
            out.append(a.strip())
    return tuple(out)


def _matches(name: str, fragments) -> bool:
    low = (name or "").lower()
    return any(f.lower() in low for f in fragments)


def _same_app(process: str, app_id: str) -> bool:
    """Czy proces (nazwa bez .exe) to ta sama aplikacja co sesja multimediów (identyfikator AUMID), np. „Spotify”
    i „Spotify.exe”. Wtedy jej dźwięk liczymy drogą sesji multimediów, a nie miernikiem."""
    p = (process or "").lower().removesuffix(".exe")
    a = (app_id or "").lower()
    return bool(p and a) and (p in a or a.removesuffix(".exe") in p)


# ----------------------------------------------------------------------------- czysta logika: kto gra (drugi wyzwalacz)


@dataclass(frozen=True)
class ActiveSource:
    """Źródło, które teraz gra. start = chwila, od której gra (zegar monotoniczny); None = grało już, gdy zaczęliśmy
    patrzeć, albo to nasze wznowienie: takie źródło nigdy nie jest „nowym” B."""
    key: str  # "app:<identyfikator aplikacji>" albo "proc:<nazwa procesu małymi literami>"
    name: str  # do logu: identyfikator aplikacji albo nazwa procesu
    start: float | None
    app_id: str | None = None  # tylko dla sesji multimediów


@dataclass
class _Fade:
    """Jedno trwające ściszanie albo powrót głośności sesji aplikacji. Wartość sprzed ściszenia nie jest tu, tylko
    w zapisie trwałym (`MediaPauseCore._vol_saved`): jedno źródło prawdy także po awarii programu."""
    app_id: str
    target: str  # klucz sesji wyjściowej: nazwa procesu małymi literami
    phase: str  # FADE_OUT | FADE_SILENT | FADE_PAUSED | FADE_IN
    t0: float  # początek bieżącej fazy
    v0: float  # głośność na początku bieżącej fazy
    last: float  # ostatnia głośność ustawiona przez nas (inna odczytana = zmienił ją użytkownik)
    cause: str | None = None  # kandydat na B, który wywołał ściszanie (None = powrót po wznowieniu)


@dataclass
class _LevelRun:
    name: str
    start: float | None
    last: float  # ostatni odczyt powyżej LEVEL_MIN
    stable: bool


class PlaybackTracker:
    """Rozpoznawanie „B zaczął / B skończył” bez sterowania czymkolwiek (używa go automat i bench/).

    observe() dostaje listę sesji multimediów i listę poziomów sesji wyjściowych WASAPI (pid, nazwa procesu, szczyt
    0–1) i zwraca słownik źródeł, które teraz grają stabilnie. Proces, który ma własną sesję multimediów albo pasuje
    do listy źródeł pauzowalnych (przeglądarki, Spotify), liczy się tylko drogą sesji: inaczej wznowione A
    słyszane miernikiem wyglądałoby jak nowe B.
    """

    def __init__(self, start_s: float = OTHER_START_S):
        self.start_s = float(start_s)  # próg drogi sesji multimediów (droga miernika ma własny, LEVEL_START_S)
        self.reset()

    def reset(self) -> None:
        self._smtc: dict[str, float | None] = {}  # identyfikator aplikacji w stanie playing -> od kiedy
        self._levels: dict[str, _LevelRun] = {}
        self._exempt: dict[str, float] = {}  # nasze wznowienia: identyfikator -> do kiedy ich start nie jest „nowy”
        self._first = True

    def exempt(self, app_id: str, until: float) -> None:
        self._exempt[app_id] = until

    def since(self, app_id: str) -> float | None:
        return self._smtc.get(app_id)

    def confirming(self, now: float) -> bool:
        """Czy jakaś sesja multimediów gra krócej niż próg: kandydat na B czeka na potwierdzenie."""
        return any(since is not None and now - since < self.start_s for since in self._smtc.values())

    def candidates(self, now: float) -> list[tuple[str, float]]:
        """Kandydaci na B (identyfikator aplikacji, od kiedy gra): sesje multimediów grające krócej niż próg.
        Płynne wyciszanie reaguje na nich od razu, pauza czeka na potwierdzenie."""
        return [(a, since) for a, since in self._smtc.items() if since is not None and now - since < self.start_s]

    def playing(self, app_id: str) -> bool:
        return app_id in self._smtc

    def mark_old(self, app_id: str) -> None:
        """Źródło grające od teraz traktujemy jak grające od zawsze (ręczne wznowienie przez użytkownika)."""
        if app_id in self._smtc:
            self._smtc[app_id] = None

    def observe(self, now: float, sessions, levels, own_pids=frozenset(),
                allowlist=SOURCE_ALLOWLIST) -> dict[str, ActiveSource]:
        first, self._first = self._first, False
        playing = []
        for s in sessions:
            if s.status == PLAYING and s.app_id and not _matches(s.app_id, (OWN_HOLDER,)) and s.app_id not in playing:
                playing.append(s.app_id)
        for app_id in list(self._smtc):
            if app_id not in playing:
                del self._smtc[app_id]
        for app_id in playing:
            if app_id not in self._smtc:
                old = first or self._exempt.get(app_id, float("-inf")) > now
                self._smtc[app_id] = None if old else now
        self._exempt = {a: u for a, u in self._exempt.items() if u > now}

        app_ids = [s.app_id for s in sessions if s.app_id]
        peaks: dict[str, tuple[str, float]] = {}
        for pid, name, peak in levels:
            if pid in own_pids or not name or _matches(name, (OWN_HOLDER,)):
                continue  # sam ClicktoSpeak (dźwięki programu) nigdy nie jest źródłem B
            if _matches(name, allowlist) or any(_same_app(name, a) for a in app_ids):
                continue
            key = name.lower()
            if key not in peaks or peak > peaks[key][1]:
                peaks[key] = (name, float(peak))
        for key, (name, peak) in peaks.items():
            if peak < LEVEL_MIN:
                continue
            run = self._levels.get(key)
            if run is not None and now - run.last <= (SILENCE_END_S if run.stable else LEVEL_GAP_S):
                run.last = now
            else:
                self._levels[key] = _LevelRun(name, None if first else now, now, first)
        for key, run in list(self._levels.items()):
            # Stabilny = dźwięk słyszany przez LEVEL_START_S (od pierwszego do ostatniego głośnego odczytu), a nie
            # tylko upływ czasu od początku rozbiegu: cichnące powiadomienie nie staje się B.
            if not run.stable and run.start is not None and run.last - run.start >= LEVEL_START_S:
                run.stable = True
            if now - run.last > (SILENCE_END_S if run.stable else LEVEL_GAP_S):
                del self._levels[key]

        out: dict[str, ActiveSource] = {}
        for app_id, since in self._smtc.items():
            if since is None or now - since >= self.start_s:
                out["app:" + app_id] = ActiveSource("app:" + app_id, app_id, since, app_id)
        for key, run in self._levels.items():
            if run.stable:
                out["proc:" + key] = ActiveSource("proc:" + key, run.name, run.start)
        return out


# ----------------------------------------------------------------------------- czysta logika


class MediaPauseCore:
    """Automat jednego obiegu na wywołanie `step()`.

    mic_source() -> lista (pid, nazwa procesu) z aktywnymi sesjami nagrywania; controller: probe() -> powód
    niedostępności albo None (bez wywołań WinRT), open(), sessions() -> lista MediaSession, pause(s) / play(s) -> bool
    (TimeoutError = wynik nieznany), opcjonalnie close(); clock() to zegar monotoniczny w sekundach.
    Ustawienia zmieniane z innych wątków (configure, set_own_pids, dictation_*) są chronione blokadą; wywołania
    źródła i sterownika robi tylko wątek, który woła step().

    Drugi wyzwalacz (other=True): render_source() -> lista (pid, nazwa procesu, szczyt 0–1) sesji wyjściowych WASAPI
    (None = tylko droga sesji multimediów). Rejestr własnych pauz jest wspólny: `paused` trzyma pauza przy mikrofonie,
    `other_paused` drugi wyzwalacz; źródło z obu list wznawia dopiero ten, który puszcza je jako ostatni.

    Płynne wyciszanie (fade=True): volume ma probe() -> powód albo None (opcjonalnie), target(app_id) -> klucz sesji
    wyjściowej albo None (brak sesji z głośnością albo dopasowanie niepewne: wtedy bez wyciszania), get(klucz) -> 0–1
    albo None (sesji teraz nie ma), set(klucz, wartość). saved_volumes: zapis z pliku stanu z poprzedniego
    uruchomienia (niedokończone ściszenie); persist(słownik) zapisuje bieżący zapis trwale przy każdej zmianie.
    """

    def __init__(self, mic_source, controller, clock=time.monotonic, enabled: bool = False,
                 during_dictation: bool = False, ignored_apps=DEFAULT_IGNORED_APPS,
                 allowlist=SOURCE_ALLOWLIST, other: bool = False, render_source=None,
                 other_delay: float = OTHER_START_S, volume=None, fade: bool = False, saved_volumes=None,
                 persist=None):
        self._mic = mic_source
        self._ctl = controller
        self._render = render_source
        self._clock = clock
        self._lock = threading.Lock()
        self.enabled = bool(enabled)
        self.other_enabled = bool(other)
        self.fade_enabled = bool(fade)
        self._vol = volume
        self._vol_probed = False
        self._vol_reason: str | None = None
        self._persist = persist
        self._fades: dict[str, _Fade] = {}
        self._fade_noted: set[tuple[str, str]] = set()  # pominięte ściszenia już zapisane w logu (bez zalewania)
        self._vol_saved = normalize_saved_volumes(saved_volumes)  # głośność sprzed ściszenia, też w pliku stanu
        self._recover_at = float("-inf")
        if self._vol_saved:
            log.info("media-pause: w stanie jest niedokończone ściszenie (%s), przywrócę głośność",
                     ", ".join(f"app={a}" for a in self._vol_saved))
        self.other_paused: list[str] = []  # nasze pauzy z drugiego wyzwalacza (identyfikatory aplikacji)
        self._other_paused_at: dict[str, float] = {}
        self._other_since: float | None = None  # start B, który wywołał pauzę; None = nic nie trzymamy
        self._other_free_since: float | None = None
        self._other_quiet_until = float("-inf")
        self._other_attempts = 0
        self._tracker = PlaybackTracker(clamp_other_delay(other_delay))
        self.during_dictation = bool(during_dictation)
        self.ignored_apps = normalize_apps(ignored_apps)
        self.allowlist = normalize_apps(allowlist)
        self._own_pids: frozenset[int] = frozenset()
        self._dictating_since: float | None = None
        self._unavailable: str | None = None
        self._probed = False
        self._opened = False
        self.state = IDLE
        self.paused: list[str] = []  # identyfikatory aplikacji źródeł, które zapauzowaliśmy sami
        self.holders: tuple[str, ...] = ()
        self._active_since = 0.0
        self._pending_since = 0.0
        self._attempts = 0
        self._err_last: dict[str, float] = {}

    # --- ustawienia (dowolny wątek)

    def configure(self, enabled=None, during_dictation=None, ignored_apps=None, other=None,
                  other_delay=None, fade=None) -> None:
        """Zmiana z panelu: działa od następnego obiegu, bez restartu. Wyłączenie wznawia to, co zapauzowaliśmy
        (a wyłączenie płynnego wyciszania przywraca głośność)."""
        with self._lock:
            if fade is not None:
                self.fade_enabled = bool(fade)
            if other_delay is not None:
                self._tracker.start_s = clamp_other_delay(other_delay)
            if enabled is not None:
                self.enabled = bool(enabled)
            if other is not None:
                self.other_enabled = bool(other)
            if during_dictation is not None:
                self.during_dictation = bool(during_dictation)
            if ignored_apps is not None:
                self.ignored_apps = normalize_apps(ignored_apps)

    def set_own_pids(self, pids) -> None:
        """PID procesów samego ClicktoSpeak (proces główny, proces modelu): ich nagrywanie to nie „inna aplikacja”."""
        own = set()
        for p in pids or ():
            try:
                own.add(int(p))
            except (TypeError, ValueError):
                continue
        with self._lock:
            self._own_pids = frozenset(own)

    def dictation_started(self) -> None:
        with self._lock:
            self._dictating_since = self._clock()

    def dictation_stopped(self) -> None:
        with self._lock:
            self._dictating_since = None

    # --- dostępność i stan

    def available(self) -> bool:
        return self.unavailable_reason() is None

    def unavailable_reason(self) -> str | None:
        if not self._probed:
            self._probed = True
            try:
                reason = self._ctl.probe()
            except Exception as e:  # sprawdzenie pakietów nie może wywrócić programu
                reason = f"błąd sprawdzania ({e})"
            if reason:
                self._mark_unavailable(reason)
        return self._unavailable

    def _mark_unavailable(self, reason: str) -> None:
        if self._unavailable is None:
            log.warning("media-pause: niedostępne (%s), funkcja nic nie robi", reason)  # jedna linia
        self._unavailable = reason

    def status(self) -> MediaPauseStatus:
        reason = self.unavailable_reason()
        with self._lock:
            enabled = self.enabled or self.other_enabled
        if reason is not None:
            return MediaPauseStatus("unavailable", reason=reason)
        if not enabled:
            return MediaPauseStatus("disabled")
        held = self._held()
        if held:
            return MediaPauseStatus("paused", paused=len(held), holders=self.holders)
        return MediaPauseStatus("watching", holders=self.holders)

    def _held(self) -> list[str]:
        """Wspólny rejestr własnych pauz: źródła trzymane przez którykolwiek wyzwalacz, bez powtórzeń."""
        return self.paused + [a for a in self.other_paused if a not in self.paused]

    def needs_step(self) -> bool:
        """Czy wątek ma odpytywać: włączony i dostępny albo zostało coś do wznowienia po wyłączeniu."""
        with self._lock:
            enabled = self.enabled or self.other_enabled
        if self.unavailable_reason() is not None:
            return False
        return (enabled or bool(self.paused) or self.state != IDLE or bool(self.other_paused)
                or self._other_since is not None or bool(self._fades)
                or (bool(self._vol_saved) and self._volume_ok()))

    def confirming(self) -> bool:
        """Czy szybszy obieg (CONFIRM_POLL_S) ma sens: drugi wyzwalacz włączony, nic nie trzymamy, a nowa sesja
        multimediów gra krócej niż próg albo A jeszcze cichnie przed pauzą. Poza tym obieg zostaje co POLL_S (bez
        dodatkowych wywołań WinRT)."""
        with self._lock:
            other = self.other_enabled
        if not other or self._other_since is not None:
            return False
        return (self._tracker.confirming(self._clock())
                or any(f.phase in (FADE_OUT, FADE_SILENT) for f in self._fades.values()))

    def fading(self) -> bool:
        """Czy głośność zmienia się w czasie (ściszanie, powrót, przywrócenie po pauzie): wątek woła wtedy fade_tick()
        co FADE_STEP_S między obiegami."""
        return any(f.phase in (FADE_OUT, FADE_PAUSED, FADE_IN) for f in self._fades.values())

    # --- obieg

    def step(self) -> None:
        if self.unavailable_reason() is not None:
            return
        self._recover_volumes()
        with self._lock:
            enabled, other, fade = self.enabled, self.other_enabled, self.fade_enabled
        if not fade and self._fades:
            self._restore_all_volumes("płynne wyciszanie wyłączone w ustawieniach")
        if not enabled and (self.paused or self.state != IDLE):
            self._release_all("wyłączone w ustawieniach")
        if not other and (self.other_paused or self._other_since is not None
                          or any(f.cause is not None for f in self._fades.values())):
            self._release_other("drugi wyzwalacz wyłączony w ustawieniach")
        if not enabled and not other:
            self.fade_tick()  # powrót głośności po wznowieniu dobiega końca także po wyłączeniu
            return
        if not self._opened:
            try:
                self._ctl.open()
            except Exception as e:
                self._mark_unavailable(f"system nie udostępnia sesji multimediów ({e})")
                return
            self._opened = True
        now = self._clock()
        if enabled:
            self._step_mic(now)
        if other:
            self._step_other(now)
        self.fade_tick()

    def _step_mic(self, now: float) -> None:
        holders = self._holders(now)
        mic = bool(holders)
        if holders != self.holders:
            self.holders = holders

        if self.state == IDLE:
            if mic:
                log.info("media-pause: mikrofon zajęty przez %s", ",".join(holders))
                self.paused = self._pause_playing()
                self._claim_from_other()
                self._active_since = now
                self.state = ACTIVE
        elif self.state == ACTIVE:
            if not mic:
                self.state = PENDING
                self._pending_since = now
            else:
                # Pauzujemy też odtwarzanie, które ruszyło w trakcie rozmowy (nowa karta, następne wideo).
                for app_id in self._pause_playing():
                    if app_id not in self.paused:
                        self.paused.append(app_id)
                self._claim_from_other()
                if now - self._active_since >= MAX_PAUSE_HOLD_S:
                    log.warning("media-pause: mikrofon zajęty dłużej niż %d s, zakładam martwy uchwyt i wznawiam",
                                int(MAX_PAUSE_HOLD_S))
                    # Jedna próba wznowienia, potem czekamy, aż mikrofon się zwolni: bez tego stan IDLE od razu
                    # zapauzowałby wszystko znowu, bo martwy uchwyt dalej wygląda jak zajęty mikrofon.
                    self._resume_shared(self.paused, self.other_paused)
                    self.paused, self._attempts, self.state = [], 0, SUPPRESSED
        elif self.state == PENDING:
            if mic:
                self.state = ACTIVE  # mikrofon wrócił w oknie debounce: zostajemy zapauzowani, bez ponownej pauzy
            elif now - self._pending_since >= RESUME_DEBOUNCE_S:
                log.info("media-pause: mikrofon wolny od %.1f s, wznawiam (próba %d)", now - self._pending_since,
                         self._attempts + 1)
                self.paused = self._resume_shared(self.paused, self.other_paused)
                if not self.paused:
                    self.state, self._attempts = IDLE, 0
                else:
                    self._attempts += 1
                    if self._attempts >= RESUME_MAX_ATTEMPTS:
                        log.info("media-pause: po %d próbach porzucam %d źródeł", self._attempts, len(self.paused))
                        self.paused, self.state, self._attempts = [], IDLE, 0
                    else:
                        self._pending_since = now  # ponowienie po kolejnym oknie debounce
        elif self.state == SUPPRESSED:
            if not mic:
                self.state = IDLE  # martwy uchwyt zniknął: od teraz znowu reagujemy

    def shutdown(self) -> None:
        """Zamknięcie programu: przywróć głośność, wznów to, co zapauzowaliśmy, i zwolnij sterownik (na wątku
        obiegu). Głośność najpierw: system ją pamięta, więc nie może zostać ściszona po wyjściu."""
        if self._fades or self._vol_saved:
            self._restore_all_volumes("zamknięcie")
        if self.paused:
            self._release_all("zamknięcie")
        if self.other_paused:
            self._release_other("zamknięcie")
        if self._opened and hasattr(self._ctl, "close"):
            try:
                self._ctl.close()
            except Exception:
                log.debug("media-pause: zamknięcie sterownika", exc_info=True)
        self._opened = False

    def _release_all(self, why: str) -> None:
        # Jedna próba: po wyłączeniu nie wolno już dotykać sesji, więc nie ponawiamy.
        count = len(self.paused)
        left = self._resume_shared(self.paused, self.other_paused, fade=False) if self.paused else []
        if count:
            log.info("media-pause: %s, wznowiono %d z %d źródeł", why, count - len(left), count)
        self.paused, self.state, self._attempts, self.holders = [], IDLE, 0, ()

    def _claim_from_other(self) -> None:
        """Mikrofon zajęty: przejmujemy też źródła zapauzowane przez drugi wyzwalacz, żeby koniec B nie wznowił ich
        w trakcie rozmowy albo dyktowania (wspólny rejestr, bez ponownej pauzy)."""
        for app_id in self.other_paused:
            if app_id not in self.paused:
                self.paused.append(app_id)

    def _resume_shared(self, entries: list[str], others: list[str], fade: bool = True) -> list[str]:
        """Wznowienie przez jeden wyzwalacz: źródła, które trzyma jeszcze drugi, tylko zwalniamy (bez wywołania);
        resztę wznawiamy. Zwraca te, których nie wznowiono (do ponowienia)."""
        shared = [a for a in entries if a in others]
        for app_id in shared:
            log.info("media-pause: app=%s trzyma jeszcze drugi wyzwalacz, nie wznawiam", app_id)
        return self._resume([a for a in entries if a not in others], fade=fade)

    # --- drugi wyzwalacz: inna aplikacja zaczyna grać

    def _step_other(self, now: float) -> None:
        try:
            sessions = list(self._ctl.sessions() or ())
        except Exception as e:  # bez listy sesji nie wiemy nic: ten obieg pomijamy (bez zapominania pauz)
            self._source_error("odtwarzanie", e)
            return
        levels = []
        if self._render is not None:
            try:
                levels = list(self._render() or ())
            except Exception as e:
                self._source_error("wyjście audio", e)
        with self._lock:
            own = self._own_pids
        active = self._tracker.observe(now, sessions, levels, own, self.allowlist)

        if self._other_since is None:
            if now < self._other_quiet_until:
                return  # tuż po naszym wznowieniu: wznowione A nie może być „nowym źródłem”, które pauzuje B
            self._fade_candidates(now, sessions)
            self._other_decide(now, sessions, active)
            self._fade_reconcile(now)
            return
        self._other_hold(now, sessions, active)
        self._fade_reconcile(now)

    def _earlier_targets(self, sessions, b_app_id: str | None, b_start: float) -> list[MediaSession]:
        """Źródła do pauzy (i ściszenia) przy starcie B: grające, pauzowalne, inne niż B, grające wcześniej niż B.
        Każda sesja osobno: dwie grające sesje tej samej aplikacji (np. dwie karty przeglądarki) są pauzowane obie."""
        targets: list[MediaSession] = []
        for s in sessions:
            if (s.status != PLAYING or not s.app_id or s.app_id == b_app_id
                    or not _matches(s.app_id, self.allowlist) or _matches(s.app_id, (OWN_HOLDER,))):
                continue
            since = self._tracker.since(s.app_id)
            if since is None or since < b_start:  # tylko źródło, które grało wcześniej niż B
                targets.append(s)
        return targets

    def _other_decide(self, now: float, sessions, active) -> None:
        new = [s for s in active.values() if s.start is not None]
        if not new:
            return
        b = max(new, key=lambda s: s.start)
        targets = self._earlier_targets(sessions, b.app_id, b.start)
        claimed = [a for a in self.paused if a not in self.other_paused]
        if not targets and not claimed:
            return
        if any(self._fades.get(s.app_id) is not None and self._fades[s.app_id].phase == FADE_OUT for s in targets):
            return  # B potwierdzone, ale A jeszcze cichnie: pauza w ciszy, bez ucięcia w połowie ściszania
        log.info("media-pause: inna aplikacja zaczęła grać (%s), pauzuję wcześniejsze źródła", b.name)
        for app_id in self._pause_each(targets) + claimed:
            if app_id not in self.other_paused:
                self.other_paused.append(app_id)
                self._other_paused_at[app_id] = now
        # Zapamiętujemy start B także wtedy, gdy pauza się nie udała: bez tego obieg co 0,3 s ponawiałby pauzę.
        self._other_since, self._other_free_since, self._other_attempts = b.start, None, 0

    def _other_hold(self, now: float, sessions, active) -> None:
        # Źródła przejęte przez użytkownika zapominamy, ale zostajemy przy tym samym B aż do jego końca: bez tego
        # wciąż grające B po chwili znowu zapauzowałoby ręcznie wznowione A.
        self._forget_user_changes(now, sessions)
        if any(s.start is not None and s.start >= self._other_since for s in active.values()):
            self._other_free_since = None  # B (albo źródło, które ruszyło po nim) nadal gra
            return
        if self._other_free_since is None:
            self._other_free_since = now
            log.info("media-pause: inna aplikacja przestała grać")
        if not self.other_paused:
            self._other_done(now)
            return
        if now - self._other_free_since < OTHER_RESUME_S:
            return
        log.info("media-pause: wznawiam po drugim wyzwalaczu (próba %d)", self._other_attempts + 1)
        to_play = [a for a in self.other_paused if a not in self.paused]
        left = self._resume_shared(self.other_paused, self.paused)
        for app_id in to_play:
            if app_id not in left:
                self._tracker.exempt(app_id, now + OTHER_QUIET_S)
        if not left:
            self._other_done(now)
            return
        self._other_attempts += 1
        if self._other_attempts >= RESUME_MAX_ATTEMPTS:
            log.info("media-pause: po %d próbach porzucam %d źródeł", self._other_attempts, len(left))
            self._other_done(now)
            return
        self.other_paused = left
        self._other_free_since = now  # ponowienie po kolejnym opóźnieniu

    def _other_done(self, now: float) -> None:
        self._fade_noted.clear()
        self.other_paused, self._other_paused_at = [], {}
        self._other_since, self._other_free_since, self._other_attempts = None, None, 0
        self._other_quiet_until = now + OTHER_QUIET_S

    def _forget_user_changes(self, now: float, sessions) -> None:
        """Wznawiamy tylko własne pauzy: źródło wznowione albo zatrzymane przez użytkownika (albo zamknięte) w trakcie
        pauzy zapominamy i potem go nie ruszamy."""
        keep = []
        for app_id in self.other_paused:
            mine = [s for s in sessions if s.app_id == app_id]
            if any(s.status == PAUSED for s in mine):
                keep.append(app_id)
                continue
            if any(s.status == PLAYING for s in mine):
                if now - self._other_paused_at.get(app_id, now) < OTHER_GRACE_S:
                    keep.append(app_id)  # status po naszej pauzie mógł się jeszcze nie odświeżyć
                    continue
                why = "użytkownik sam wznowił"
                self._tracker.mark_old(app_id)  # wznowione ręcznie A nie jest „nowym źródłem”, które pauzuje B
            else:
                why = "zatrzymane albo zamknięte"
            log.info("media-pause: app=%s %s, zapominam pauzę", app_id, why)
            self._other_paused_at.pop(app_id, None)
        self.other_paused = keep

    def _release_other(self, why: str) -> None:
        """Wyłączenie drugiego wyzwalacza albo zamknięcie: jedna próba wznowienia tego, czego nie trzyma mikrofon."""
        for f in [f for f in self._fades.values() if f.cause is not None or f.app_id in self.other_paused]:
            self._fades.pop(f.app_id, None)
            self._restore_saved(f.app_id, why, last=f.last)
        count = len(self.other_paused)
        left = self._resume_shared(self.other_paused, self.paused, fade=False) if self.other_paused else []
        if count:
            log.info("media-pause: %s, zwolniono %d z %d źródeł", why, count - len(left), count)
        self._other_done(self._clock())
        self._other_quiet_until = float("-inf")
        self._tracker.reset()  # po ponownym włączeniu to, co już gra, jest punktem wyjścia, a nie „nowym” B

    # --- źródła

    def _source_error(self, name: str, e: Exception) -> None:
        now = self._clock()
        last = self._err_last.get(name)
        if last is None or now - last >= SOURCE_ERR_LOG_S:
            self._err_last[name] = now
            log.warning("media-pause: błąd źródła %s (%s)", name, e)

    def _holders(self, now: float) -> tuple[str, ...]:
        with self._lock:
            own, ignored = self._own_pids, self.ignored_apps
            dictating, during = self._dictating_since, self.during_dictation
        names: list[str] = []
        try:
            raw = list(self._mic() or ())
        except Exception as e:  # błąd źródła = brak holderów w tym obiegu, wątek żyje dalej
            self._source_error("mikrofon", e)
            raw = []
        for pid, name in raw:
            if pid in own or not name or _matches(name, ignored):
                continue
            names.append(name)
        if during and dictating is not None and now - dictating < DICTATION_MAX_S:
            names.append(OWN_HOLDER)
        seen, out = set(), []
        for n in names:  # bez powtórzeń i bez względu na wielkość liter, kolejność zachowana
            if n.lower() not in seen:
                seen.add(n.lower())
                out.append(n)
        return tuple(out)

    def _sessions(self) -> list[MediaSession]:
        try:
            return list(self._ctl.sessions() or ())
        except Exception as e:
            self._source_error("odtwarzanie", e)
            return []

    def _pause_playing(self) -> list[str]:
        return self._pause_each([s for s in self._sessions()
                                 if s.status == PLAYING and s.app_id and _matches(s.app_id, self.allowlist)])

    def _pause_each(self, sessions) -> list[str]:
        paused = []
        for s in sessions:
            try:
                ok = bool(self._ctl.pause(s))
            except TimeoutError:
                # Operacja WinRT nie jest anulowana i może się jeszcze udać: śledzimy ją, a wznowienie i tak
                # dotknie tylko źródła, które naprawdę jest zapauzowane.
                log.info("media-pause: pauza bez potwierdzenia (limit czasu), śledzę app=%s", s.app_id)
                paused.append(s.app_id)
                continue
            except Exception as e:
                log.info("media-pause: pauza nieudana app=%s (%s)", s.app_id, e)
                continue
            if ok:
                log.info("media-pause: pauza app=%s", s.app_id)
                paused.append(s.app_id)
            else:
                log.info("media-pause: źródło nie obsługuje pauzy app=%s", s.app_id)
        for app_id in paused:
            self._fade_paused(app_id)
        return paused

    def _resume(self, entries: list[str], fade: bool = True) -> list[str]:
        """Wznawia nasze źródła; zwraca te, których nie wznowiono (do ponowienia)."""
        if not entries:
            return []
        current = self._sessions()
        used: set[int] = set()
        remaining = []
        for app_id in entries:
            match = None
            for i, s in enumerate(current):
                if i not in used and s.app_id == app_id and s.status == PAUSED:
                    match = i
                    break
            if match is None:
                if any(s.app_id == app_id and s.status == PLAYING for s in current):
                    # Użytkownik wznowił je sam: nic do zrobienia i nie wolno go potem przypadkiem „wznowić” ponownie.
                    log.info("media-pause: app=%s już odtwarza, pomijam", app_id)
                    continue
                log.info("media-pause: brak zapauzowanej sesji app=%s, ponowię", app_id)
                remaining.append(app_id)  # sesja mogła chwilowo zniknąć z listy
                continue
            used.add(match)
            quiet = fade and self._fade_on() and self._fade_prepare_resume(app_id)
            try:
                ok = bool(self._ctl.play(current[match]))
            except Exception as e:  # także limit czasu: sprawdzimy przy następnej próbie, czy gra
                log.info("media-pause: wznowienie nieudane app=%s (%s)", app_id, e)
                ok = False
            log.info("media-pause: wznowienie app=%s ok=%s", app_id, ok)
            if quiet:
                self._fade_after_play(app_id, ok)
            if not ok:
                remaining.append(app_id)
        return remaining

    # --- płynne wyciszanie (głośność sesji aplikacji)

    def _volume_ok(self) -> bool:
        """Czy sterowanie głośnością sesji jest dostępne (sprawdzenie raz, bez wywołań COM)."""
        if self._vol is None:
            return False
        if not self._vol_probed:
            self._vol_probed = True
            probe = getattr(self._vol, "probe", None)
            try:
                self._vol_reason = probe() if probe is not None else None
            except Exception as e:
                self._vol_reason = f"błąd sprawdzania ({e})"
            if self._vol_reason:
                log.info("media-pause: płynne wyciszanie niedostępne (%s), pauza bez wyciszania", self._vol_reason)
        return self._vol_reason is None

    def _fade_on(self) -> bool:
        with self._lock:
            fade = self.fade_enabled
        return fade and self._volume_ok()

    def _orig(self, f: _Fade) -> float:
        saved = self._vol_saved.get(f.app_id)
        return saved["volume"] if saved else f.v0

    def _save_volume(self, app_id: str, target: str, volume: float) -> None:
        self._vol_saved[app_id] = {"target": target, "volume": min(max(float(volume), 0.0), 1.0)}
        self._persist_saved()

    def _drop_saved(self, app_id: str) -> None:
        if self._vol_saved.pop(app_id, None) is not None:
            self._persist_saved()

    def _persist_saved(self) -> None:
        if self._persist is None:
            return
        try:
            self._persist({a: dict(r) for a, r in self._vol_saved.items()})
        except Exception as e:  # zapis do pliku stanu nie może zatrzymać pauzy; przywrócenie i tak idzie z pamięci
            log.warning("media-pause: nie mogę zapisać głośności w pliku stanu (%s)", e)

    def _set_volume(self, f: _Fade, value: float) -> None:
        if value == f.last:
            return  # ten sam krok (obieg i fade_tick w jednej chwili): bez zbędnego wywołania COM
        self._vol.set(f.target, value)
        f.last = value

    def _fade_candidates(self, now: float, sessions) -> None:
        """Natychmiastowa reakcja: kandydat na B gra (jeszcze przed progiem potwierdzenia), więc wcześniejsze źródła
        zaczynają cichnąć od razu. Tylko droga sesji multimediów: dźwięk bez sesji (droga miernika) ma próg 2 s
        przeciw powiadomieniom, a ściszanie muzyki na każde powiadomienie byłoby gorsze niż dzisiejsza pauza."""
        if not self._fade_on():
            return
        cands = self._tracker.candidates(now)
        if not cands:
            self._fade_noted.clear()
            return
        for b_id, since in cands:
            for s in self._earlier_targets(sessions, b_id, since):
                if s.app_id in self.paused or s.app_id in self.other_paused or (s.app_id, b_id) in self._fade_noted:
                    continue  # pominięte albo nieudane dla tego kandydata: bez ponawiania co obieg
                f = self._fades.get(s.app_id)
                if f is not None and f.phase != FADE_IN:
                    continue
                try:
                    self._fade_out(s.app_id, b_id, now)
                except Exception as e:
                    self._fade_noted.add((s.app_id, b_id))
                    self._fades.pop(s.app_id, None)
                    log.warning("media-pause: ściszanie app=%s nieudane (%s), przywracam głośność", s.app_id, e)
                    self._restore_saved(s.app_id, "błąd ściszania")

    def _fade_out(self, app_id: str, cause: str, now: float) -> None:
        f = self._fades.get(app_id)
        if f is not None:  # znowu ściszamy w trakcie powrotu: od bieżącej wartości, zapis sprzed ściszenia ten sam
            f.phase, f.t0, f.v0, f.cause = FADE_OUT, now, f.last, cause
            log.info("media-pause: ściszam app=%s ponownie (od %.2f), kandydat %s", app_id, f.last, cause)
            return
        target = self._vol.target(app_id)
        why = None
        if target is None:
            why = "brak pewnej sesji wyjściowej z głośnością"
        elif _same_app(target, cause):
            why = "kandydat gra z tego samego procesu"  # ściszenie A ściszyłoby też B
        cur = None if why else self._vol.get(target)
        if why is None and cur is None:
            why = "sesja wyjściowa zniknęła"
        if why is not None:
            self._fade_noted.add((app_id, cause))
            log.info("media-pause: app=%s bez wyciszania (%s), pauza jak dotąd", app_id, why)
            return
        saved = self._vol_saved.get(app_id)
        if saved is None:
            self._save_volume(app_id, target, cur)  # zapis trwały przed pierwszą zmianą głośności
        elif cur > saved["volume"] + VOLUME_EPS:
            self._save_volume(app_id, target, cur)  # stary zapis jest niższy niż to, co gra: wygrywa bieżąca wartość
        self._fades[app_id] = _Fade(app_id, target, FADE_OUT, now, cur, cur, cause)
        log.info("media-pause: kandydat %s gra, ściszam app=%s (%.2f -> 0 w %.1f s)", cause, app_id, cur, FADE_OUT_S)

    def _fade_paused(self, app_id: str) -> None:
        """Źródło w trakcie ściszania zostało zapauzowane: głośność wraca do zapisanej po krótkiej chwili (A milczy)."""
        f = self._fades.get(app_id)
        if f is not None and f.phase in (FADE_OUT, FADE_SILENT):
            f.phase, f.t0, f.v0 = FADE_PAUSED, self._clock(), f.last

    def _fade_reconcile(self, now: float) -> None:
        """Fałszywy alarm: kandydat na B przestał grać przed progiem (albo decyzja zapadła bez pauzy tego źródła),
        więc głośność A płynnie wraca, bez pauzy."""
        for f in list(self._fades.values()):
            if f.phase not in (FADE_OUT, FADE_SILENT):
                continue
            if f.cause is not None and self._other_since is None and self._tracker.playing(f.cause):
                continue  # kandydat nadal gra: czekamy na potwierdzenie
            log.info("media-pause: app=%s fałszywy alarm (%s już nie gra), przywracam głośność bez pauzy",
                     f.app_id, f.cause)
            f.phase, f.t0, f.v0 = FADE_IN, now, f.last

    def _fade_prepare_resume(self, app_id: str) -> bool:
        """Przed wznowieniem: zapis głośności i cisza, żeby źródło ruszyło ciche. False = wznowienie zwykłe."""
        now = self._clock()
        f = self._fades.get(app_id)
        try:
            if f is not None:
                cur = self._vol.get(f.target)
                if cur is None or abs(cur - f.last) > VOLUME_EPS:
                    self._fades.pop(app_id, None)
                    if cur is not None:  # użytkownik zmienił głośność w trakcie naszej pauzy: jego wartość wygrywa
                        log.info("media-pause: app=%s głośność zmieniona przez użytkownika (%.2f), wznawiam bez "
                                 "wyciszania", app_id, cur)
                        self._drop_saved(app_id)
                    return False
                target = f.target
            else:
                target = self._vol.target(app_id)
                cur = None if target is None else self._vol.get(target)
                if cur is None:
                    if (app_id, "wznowienie") not in self._fade_noted:
                        self._fade_noted.add((app_id, "wznowienie"))
                        log.info("media-pause: app=%s bez pewnej sesji wyjściowej z głośnością, wznowienie zwykłe",
                                 app_id)
                    return False
                if app_id not in self._vol_saved:
                    self._save_volume(app_id, target, cur)
                f = _Fade(app_id, target, FADE_IN, now, cur, cur)
            if self._orig(f) < VOLUME_EPS:  # aplikacja wyciszona przez użytkownika: nie ma czego przywracać
                self._fades.pop(app_id, None)
                self._drop_saved(app_id)
                return False
            self._fades[app_id] = f
            self._set_volume(f, 0.0)
            f.phase, f.t0, f.v0 = FADE_IN, now, 0.0
            return True
        except Exception as e:  # nie da się ustawić głośności przed wznowieniem: wznowienie zwykłe
            self._fades.pop(app_id, None)
            log.warning("media-pause: głośność przed wznowieniem app=%s nieudana (%s), wznowienie zwykłe", app_id, e)
            self._restore_saved(app_id, "błąd przed wznowieniem")
            return False

    def _fade_after_play(self, app_id: str, ok: bool) -> None:
        f = self._fades.get(app_id)
        if f is None:
            return
        if ok:
            f.phase, f.t0, f.v0 = FADE_IN, self._clock(), f.last
            log.info("media-pause: app=%s rusza cicho, powrót do %.2f w %.1f s", app_id, self._orig(f), FADE_IN_S)
            return
        self._fades.pop(app_id, None)  # wznowienie nieudane: źródło dalej stoi, głośność od razu z powrotem
        self._restore_saved(app_id, "wznowienie nieudane", last=f.last)

    def fade_tick(self) -> None:
        """Krok ściszania i powrotu dla wszystkich trwających zmian głośności (wątek obiegu, co FADE_STEP_S)."""
        if not self._fades:
            return
        now = self._clock()
        for f in list(self._fades.values()):
            try:
                self._fade_advance(f, now)
            except Exception as e:  # błąd w trakcie: głośność od razu do zapisanej, bez dalszego ściszania
                self._fades.pop(f.app_id, None)
                if f.cause is not None:
                    self._fade_noted.add((f.app_id, f.cause))  # ten sam kandydat nie ścisza ponownie
                log.warning("media-pause: zmiana głośności app=%s nieudana (%s), przywracam", f.app_id, e)
                self._restore_saved(f.app_id, "błąd w trakcie ściszania")

    def _fade_advance(self, f: _Fade, now: float) -> None:
        cur = self._vol.get(f.target)
        if f.cause is not None and (cur is None or abs(cur - f.last) > VOLUME_EPS):
            self._fade_noted.add((f.app_id, f.cause))  # ten sam kandydat nie ścisza ponownie
        if cur is None:  # aplikacja zamknięta: zapis zostaje, przywrócimy, gdy sesja wróci (_recover_volumes)
            self._fades.pop(f.app_id, None)
            log.info("media-pause: app=%s sesja wyjściowa zniknęła, przywrócę głośność, gdy wróci", f.app_id)
            return
        if abs(cur - f.last) > VOLUME_EPS:
            # Ktoś inny (użytkownik w mikserze) ustawił głośność po naszym ostatnim kroku: jego wartość wygrywa.
            self._fades.pop(f.app_id, None)
            self._drop_saved(f.app_id)
            log.info("media-pause: app=%s głośność zmieniona przez użytkownika (%.2f, nasza %.2f), nie nadpisuję",
                     f.app_id, cur, f.last)
            return
        orig = self._orig(f)
        if f.phase == FADE_OUT:
            k = min(1.0, (now - f.t0) / FADE_OUT_S)
            self._set_volume(f, 0.0 if k >= 1.0 else f.v0 * (1.0 - k))
            if k >= 1.0:
                f.phase = FADE_SILENT
                log.info("media-pause: app=%s wyciszone po %.2f s", f.app_id, now - f.t0)
        elif f.phase == FADE_PAUSED:
            if now - f.t0 >= FADE_RESTORE_AFTER_PAUSE_S:
                self._set_volume(f, orig)
                self._fades.pop(f.app_id, None)
                self._drop_saved(f.app_id)
                log.info("media-pause: app=%s zapauzowane, głośność przywrócona do %.2f", f.app_id, orig)
        elif f.phase == FADE_IN:
            k = min(1.0, (now - f.t0) / FADE_IN_S)
            self._set_volume(f, orig if k >= 1.0 else f.v0 + (orig - f.v0) * k)
            if k >= 1.0:
                self._fades.pop(f.app_id, None)
                self._drop_saved(f.app_id)
                log.info("media-pause: app=%s głośność wróciła do %.2f", f.app_id, orig)

    def _restore_saved(self, app_id: str, why: str, last: float | None = None) -> bool:
        """Przywraca zapisaną głośność od razu. last = nasza ostatnia wartość (inna odczytana = zmiana użytkownika,
        wtedy zostaje jego); bez last (przerwane ściszenie, start programu) przywracamy tylko, gdy jest ciszej niż
        zapis: głośniej znaczy, że ktoś już ją podniósł. False = zapis zostaje do ponowienia."""
        saved = self._vol_saved.get(app_id)
        if saved is None:
            return True
        if not self._volume_ok():
            return False
        target, vol = saved["target"], saved["volume"]
        try:
            cur = self._vol.get(target)
            if cur is None:
                return False  # sesji teraz nie ma (aplikacja zamknięta): spróbujemy później
            if last is not None and abs(cur - last) > VOLUME_EPS:
                log.info("media-pause: app=%s %s, głośność zmieniona przez użytkownika (%.2f), nie nadpisuję",
                         app_id, why, cur)
            elif last is None and cur >= vol - VOLUME_EPS:
                log.info("media-pause: app=%s %s, głośność już %.2f (zapis %.2f), nic do zrobienia", app_id, why, cur,
                         vol)
            else:
                self._vol.set(target, vol)
                log.info("media-pause: app=%s %s, głośność przywrócona z %.2f do %.2f", app_id, why, cur, vol)
        except Exception as e:
            self._recover_at = self._clock() + FADE_RECOVER_S
            log.warning("media-pause: przywrócenie głośności app=%s nieudane (%s), ponowię", app_id, e)
            return False
        self._drop_saved(app_id)
        return True

    def _restore_all_volumes(self, why: str) -> None:
        for f in list(self._fades.values()):
            self._fades.pop(f.app_id, None)
            self._restore_saved(f.app_id, why, last=f.last)
        for app_id in list(self._vol_saved):
            self._restore_saved(app_id, why)

    def _recover_volumes(self) -> None:
        """Zapis bez trwającego ściszania = przerwane ściszenie (awaria, zamknięta aplikacja, poprzednie uruchomienie):
        przywracamy, gdy sesja aplikacji istnieje; inaczej ponawiamy co FADE_RECOVER_S."""
        pending = [a for a in self._vol_saved if a not in self._fades]
        if not pending:
            return
        now = self._clock()
        if now < self._recover_at or not self._volume_ok():
            return
        self._recover_at = now + FADE_RECOVER_S
        for app_id in pending:
            self._restore_saved(app_id, "przerwane ściszenie")


class MediaPause:
    """Wątek-demon z pętlą odpytywania; API dla aplikacji.

    Wyłączona funkcja albo niedostępna (brak pakietów PyWinRT) śpi na zdarzeniu: zero wywołań COM i WinRT.
    `configure()` i pozostałe metody budzą wątek, więc zmiana ustawień działa bez restartu.
    Domyślnie źródło to sesje nagrywania WASAPI, a sterownik to systemowe sesje multimediów; w testach atrapy.
    """

    def __init__(self, mic_source=None, controller=None, clock=time.monotonic, com_scope=None,
                 poll_s: float = POLL_S, enabled: bool = False, during_dictation: bool = False,
                 ignored_apps=DEFAULT_IGNORED_APPS, allowlist=SOURCE_ALLOWLIST, other: bool = False,
                 render_source=None, other_delay: float = OTHER_START_S, volume=None, fade: bool = False,
                 saved_volumes=None, persist=None):
        # allowlist: lista źródeł pauzowalnych z config.toml ([audio] media_pause_sources); bez tego parametru
        # aplikacja nie miała jak przekazać jej do automatu. other: drugi wyzwalacz ([audio] media_pause_other).
        # fade: płynne wyciszanie ([audio] media_pause_fade); saved_volumes/persist: zapis głośności w pliku stanu.
        self.core = MediaPauseCore(mic_source if mic_source is not None else WasapiMicSource(),
                                   controller if controller is not None else WinrtMediaController(),
                                   clock=clock, enabled=enabled, during_dictation=during_dictation,
                                   ignored_apps=ignored_apps, allowlist=allowlist, other=other,
                                   render_source=render_source if render_source is not None else WasapiRenderSource(),
                                   other_delay=other_delay, volume=volume if volume is not None else WasapiVolume(),
                                   fade=fade, saved_volumes=saved_volumes, persist=persist)
        if com_scope is None:
            com_scope = com_mta if sys.platform == "win32" else nullcontext
        self._com_scope = com_scope
        self.poll_s = poll_s
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="media-pause", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = STOP_JOIN_S) -> None:
        """Zatrzymuje wątek; przed wyjściem wątek wznawia to, co sam zapauzował."""
        self._stop.set()
        self._wake.set()
        t, self._thread = self._thread, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout)

    def configure(self, enabled=None, during_dictation=None, ignored_apps=None, other=None,
                  other_delay=None, fade=None) -> None:
        self.core.configure(enabled=enabled, during_dictation=during_dictation, ignored_apps=ignored_apps, other=other,
                            other_delay=other_delay, fade=fade)
        self._wake.set()

    def set_own_pids(self, pids) -> None:
        self.core.set_own_pids(pids)

    def dictation_started(self) -> None:
        self.core.dictation_started()
        self._wake.set()

    def dictation_stopped(self) -> None:
        self.core.dictation_stopped()
        self._wake.set()

    def available(self) -> bool:
        return self.core.available()

    def status(self) -> MediaPauseStatus:
        return self.core.status()

    def _run(self) -> None:
        try:
            with self._com_scope():
                log.info("media-pause: start (%s, podczas dyktowania: %s, inna aplikacja gra: %s, płynnie: %s)",
                         "włączone" if self.core.enabled else "wyłączone",
                         "tak" if self.core.during_dictation else "nie",
                         "tak" if self.core.other_enabled else "nie",
                         "tak" if self.core.fade_enabled else "nie")
                try:
                    self._loop()
                finally:
                    self.core.shutdown()  # wznowienie i zwolnienie sesji na tym samym wątku, który ich używał
        except Exception:
            log.exception("media-pause: wątek zakończony błędem")
        log.info("media-pause: stop")

    def _loop(self) -> None:
        next_step = float("-inf")
        while not self._stop.is_set():
            if self.core.needs_step():
                now = time.monotonic()
                if now >= next_step:
                    try:
                        self.core.step()
                    except Exception:  # step łapie błędy źródeł; to ostatnia siatka, żeby wątek nie zginął po cichu
                        log.exception("media-pause: nieoczekiwany błąd obiegu")
                    # kandydat na B czeka na potwierdzenie: krótszy obieg tylko na ten czas (próg mierzony dokładniej)
                    next_step = now + (min(self.poll_s, CONFIRM_POLL_S) if self.core.confirming() else self.poll_s)
                else:
                    try:  # między obiegami tylko kroki głośności: bez wywołań WinRT co FADE_STEP_S
                        self.core.fade_tick()
                    except Exception:
                        log.exception("media-pause: nieoczekiwany błąd zmiany głośności")
                wait = max(0.0, next_step - time.monotonic())
                if self.core.fading():
                    wait = min(wait, FADE_STEP_S)
                if self._wake.wait(wait):
                    next_step = float("-inf")  # zmiana ustawień albo dyktowanie: obieg od razu, jak dotąd
            else:
                self._wake.wait()
            self._wake.clear()


# ----------------------------------------------------------------------------- warstwa Windows: sesje multimediów

# Nazwy dystrybucji PyWinRT sprawdzane bez importu (import pakietu WinRT to już dotknięcie środowiska WinRT).
WINRT_PACKAGES = ("winrt-runtime", "winrt-Windows.Foundation", "winrt-Windows.Media.Control")
_STATUS_PLAYING = 4  # GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing
_STATUS_PAUSED = 5  # GlobalSystemMediaTransportControlsSessionPlaybackStatus.Paused


class WinrtMediaController:
    """Systemowe sesje multimediów Windows (GlobalSystemMediaTransportControlsSessionManager) przez PyWinRT.

    Wszystkie wywołania na wątku obiegu; operacje asynchroniczne WinRT czekają we własnej pętli asyncio z limitem
    czasu. Metadanych sesji (tytuł, wykonawca) nie pobieramy: do pauzy i wznowienia wystarczą identyfikator aplikacji
    i status, a log nie ma zawierać treści.
    """

    def __init__(self, timeout_s: float = ASYNC_TIMEOUT_S):
        self.timeout_s = timeout_s
        self._mgr = None
        self._loop = None
        self._manager_type = None

    def probe(self) -> str | None:
        if sys.platform != "win32":
            return "tylko Windows"
        from importlib import metadata

        for dist in WINRT_PACKAGES:
            try:
                metadata.version(dist)
            except metadata.PackageNotFoundError:
                return f"brak pakietu {dist}"
        return None

    def open(self) -> None:
        import asyncio

        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

        self._manager_type = Manager
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
        self._acquire(MANAGER_TIMEOUT_S)

    def _acquire(self, timeout: float) -> None:
        mgr = self._await(self._manager_type.request_async(), timeout)
        if mgr is None:
            raise OSError("menedżer sesji multimediów niedostępny")
        self._mgr = mgr

    def _await(self, op, timeout: float):
        import asyncio

        async def wait():
            return await asyncio.wait_for(op, timeout)

        return self._loop.run_until_complete(wait())  # asyncio.TimeoutError to TimeoutError (Python 3.11+)

    def sessions(self) -> list[MediaSession]:
        if self._mgr is None:
            self._acquire(self.timeout_s)  # zgubiony menedżer: ponowne pozyskanie w kolejnym obiegu
        try:
            raw = list(self._mgr.get_sessions())
        except Exception:
            self._mgr = None
            raise
        out = []
        for s in raw:
            try:
                app_id = str(s.source_app_user_model_id or "")
            except Exception:
                app_id = ""
            try:
                code = int(s.get_playback_info().playback_status)
            except Exception:
                code = -1
            status = PLAYING if code == _STATUS_PLAYING else PAUSED if code == _STATUS_PAUSED else OTHER
            out.append(MediaSession(app_id, status, s))
        return out

    def pause(self, session: MediaSession) -> bool:
        return bool(self._await(session.handle.try_pause_async(), self.timeout_s))

    def play(self, session: MediaSession) -> bool:
        return bool(self._await(session.handle.try_play_async(), self.timeout_s))

    def close(self) -> None:
        self._mgr = None
        loop, self._loop = self._loop, None
        if loop is not None:
            loop.close()


# ----------------------------------------------------------------------------- warstwa Windows: sesje nagrywania WASAPI

_E_RENDER = 0  # EDataFlow.eRender
_E_CAPTURE = 1  # EDataFlow.eCapture
_DEVICE_STATE_ACTIVE = 0x1
_CLSCTX_INPROC_SERVER = 0x1
_CLSCTX_ALL = 23
_COINIT_MULTITHREADED = 0x0
_SESSION_STATE_ACTIVE = 1  # AudioSessionStateActive
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_ACCESS_DENIED = 5
_CLSID_MMDEVICE_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_IMMDEVICE_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IID_IAUDIO_SESSION_MANAGER2 = "77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"
_IID_IAUDIO_SESSION_CONTROL2 = "BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"
_IID_IAUDIO_METER_INFORMATION = "C02216F6-8C67-4B5B-9D00-D008E73E0064"
# Indeksy w tablicy metod (vtable), wg kolejności deklaracji w mmdeviceapi.h i audiopolicy.h; interfejs pochodny
# zaczyna się metodami bazowymi (IUnknown: 0–2, IAudioSessionControl: 3–11, IAudioSessionControl2: 12–16).
_QUERY_INTERFACE = 0
_RELEASE = 2
_ENUM_ENUM_AUDIO_ENDPOINTS = 3
_COLL_GET_COUNT = 3
_COLL_ITEM = 4
_DEVICE_ACTIVATE = 3
_MGR2_GET_SESSION_ENUMERATOR = 5
_SENUM_GET_COUNT = 3
_SENUM_GET_SESSION = 4
_CTL_GET_STATE = 3
_CTL2_GET_PROCESS_ID = 14
_CTL2_IS_SYSTEM_SOUNDS = 15
_METER_GET_PEAK_VALUE = 3  # IAudioMeterInformation: IUnknown 0–2, GetPeakValue 3
_IID_ISIMPLE_AUDIO_VOLUME = "87CE5498-68D6-44E5-9215-6DA47EF883D8"
_SAV_SET_MASTER_VOLUME = 3  # ISimpleAudioVolume: IUnknown 0–2, SetMasterVolume 3, GetMasterVolume 4
_SAV_GET_MASTER_VOLUME = 4
_SESSION_STATE_EXPIRED = 2

# Aplikacja z pakietu MSIX: nazwa pakietu z folderu WindowsApps\<Nazwa>_<wersja>_<arch>__<wydawca>, czytelniejsza
# niż nazwa exe (która w pakietach bywa ogólna, np. „app”).
_MSIX_RE = re.compile(r"\\WindowsApps\\([^\\_]+)_[^\\]*\\", re.I)


@dataclass(frozen=True)
class CaptureSession:
    pid: int
    state: int  # 0 = nieaktywna, 1 = aktywna, 2 = wygasła
    system: bool


@dataclass(frozen=True)
class RenderLevel:
    """Aktywna sesja odtwarzania WASAPI z bieżącym szczytem poziomu (0–1) z miernika sesji."""
    pid: int
    peak: float


def holder_name_from_path(path: str) -> str:
    """Nazwa „kto trzyma mikrofon” ze ścieżki exe: pakiet MSIX albo nazwa pliku bez .exe."""
    m = _MSIX_RE.search(path or "")
    if m:
        return m.group(1)
    base = re.split(r"[\\/]", path or "")[-1]
    return base[:-4] if base.lower().endswith(".exe") else base


def _guid(text: str):
    import ctypes
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                    ("Data4", ctypes.c_ubyte * 8)]

    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def _method(ptr, index: int, restype, *argtypes):
    """Metoda COM nr `index` obiektu `ptr` (c_void_p); HRESULT jako restype zamienia błąd w OSError."""
    import ctypes

    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])


def _release(ptr) -> None:
    import ctypes

    if ptr:
        _method(ptr, _RELEASE, ctypes.c_ulong)(ptr)


def _read_session(ctl2) -> CaptureSession | None:
    """Stan, „dźwięki systemowe” i PID z IAudioSessionControl2; None, gdy sesji nie da się odczytać."""
    import ctypes

    state = ctypes.c_int()
    try:
        _method(ctl2, _CTL_GET_STATE, ctypes.HRESULT, ctypes.POINTER(ctypes.c_int))(ctl2, ctypes.byref(state))
    except OSError:
        return None
    # IsSystemSoundsSession: S_OK (0) = sesja dźwięków systemowych, S_FALSE (1) = zwykła; dlatego c_long, nie HRESULT.
    system = _method(ctl2, _CTL2_IS_SYSTEM_SOUNDS, ctypes.c_long)(ctl2) == 0
    pid = ctypes.c_uint32()
    # Sesja wieloprocesowa zwraca kod sukcesu AUDCLNT_S_NO_SINGLE_PROCESS i też podaje PID.
    hr = _method(ctl2, _CTL2_GET_PROCESS_ID, ctypes.c_long, ctypes.POINTER(ctypes.c_uint32))(ctl2, ctypes.byref(pid))
    return CaptureSession(pid.value if hr >= 0 else 0, state.value, system)


def _read_peak(ctl) -> float | None:
    """Szczyt poziomu z IAudioMeterInformation sesji; None, gdy miernika nie da się odczytać."""
    import ctypes

    vp = ctypes.c_void_p
    iid = _guid(_IID_IAUDIO_METER_INFORMATION)
    meter = vp()
    try:
        _method(ctl, _QUERY_INTERFACE, ctypes.HRESULT, vp, ctypes.POINTER(vp))(ctl, ctypes.byref(iid),
                                                                             ctypes.byref(meter))
    except OSError:
        return None
    try:
        peak = ctypes.c_float()
        _method(meter, _METER_GET_PEAK_VALUE, ctypes.HRESULT, ctypes.POINTER(ctypes.c_float))(meter,
                                                                                            ctypes.byref(peak))
        return float(peak.value)
    except OSError:
        return None
    finally:
        _release(meter)


@contextmanager
def _simple_volume(ctl):
    """ISimpleAudioVolume sesji (głośność aplikacji w mikserze) albo None, gdy sesja go nie udostępnia."""
    import ctypes

    vp = ctypes.c_void_p
    iid = _guid(_IID_ISIMPLE_AUDIO_VOLUME)
    vol = vp()
    try:
        _method(ctl, _QUERY_INTERFACE, ctypes.HRESULT, vp, ctypes.POINTER(vp))(ctl, ctypes.byref(iid), ctypes.byref(vol))
    except OSError:
        yield None
        return
    try:
        yield vol
    finally:
        _release(vol)


def _read_volume(vol) -> float | None:
    import ctypes

    level = ctypes.c_float()
    try:
        _method(vol, _SAV_GET_MASTER_VOLUME, ctypes.HRESULT, ctypes.POINTER(ctypes.c_float))(vol, ctypes.byref(level))
    except OSError:
        return None
    return float(level.value)


def _write_volume(vol, value: float) -> None:
    """SetMasterVolume; błąd jako OSError (automat przywraca wtedy zapisaną głośność)."""
    import ctypes

    _method(vol, _SAV_SET_MASTER_VOLUME, ctypes.HRESULT, ctypes.c_float, ctypes.c_void_p)(vol, float(value), None)


def _collect_sessions(dev, active_only: bool, out: list, with_peak: bool = False, visit=None) -> None:
    import ctypes

    vp = ctypes.c_void_p
    iid_mgr, iid_ctl2 = _guid(_IID_IAUDIO_SESSION_MANAGER2), _guid(_IID_IAUDIO_SESSION_CONTROL2)
    mgr = vp()
    _method(dev, _DEVICE_ACTIVATE, ctypes.HRESULT, vp, ctypes.c_uint32, vp, ctypes.POINTER(vp))(
        dev, ctypes.byref(iid_mgr), _CLSCTX_ALL, None, ctypes.byref(mgr))
    try:
        en = vp()
        _method(mgr, _MGR2_GET_SESSION_ENUMERATOR, ctypes.HRESULT, ctypes.POINTER(vp))(mgr, ctypes.byref(en))
        try:
            n = ctypes.c_int()
            _method(en, _SENUM_GET_COUNT, ctypes.HRESULT, ctypes.POINTER(ctypes.c_int))(en, ctypes.byref(n))
            for i in range(n.value):
                ctl = vp()
                try:
                    _method(en, _SENUM_GET_SESSION, ctypes.HRESULT, ctypes.c_int, ctypes.POINTER(vp))(
                        en, i, ctypes.byref(ctl))
                except OSError:
                    continue
                try:
                    ctl2 = vp()
                    try:
                        _method(ctl, _QUERY_INTERFACE, ctypes.HRESULT, vp, ctypes.POINTER(vp))(
                            ctl, ctypes.byref(iid_ctl2), ctypes.byref(ctl2))
                    except OSError:
                        continue
                    try:
                        s = _read_session(ctl2)
                    finally:
                        _release(ctl2)
                    if s is None or (active_only and (s.state != _SESSION_STATE_ACTIVE or s.system)):
                        continue
                    if visit is not None:
                        visit(ctl, s, out)  # np. głośność sesji: obiekt sesji żyje tylko w tym wywołaniu
                    elif with_peak:
                        peak = _read_peak(ctl)
                        if peak is not None:
                            out.append(RenderLevel(s.pid, peak))
                    else:
                        out.append(s)
                finally:
                    _release(ctl)
        finally:
            _release(en)
    finally:
        _release(mgr)


def enumerate_capture_sessions(active_only: bool = True) -> list[CaptureSession]:
    """Sesje nagrywania na wszystkich aktywnych urządzeniach wejściowych. Wymaga COM na bieżącym wątku.
    active_only=True: tylko aktywne i bez dźwięków systemowych (ścieżka obiegu); False: wszystkie (diagnostyka)."""
    return _enumerate_sessions(_E_CAPTURE, active_only, False)


def enumerate_render_levels() -> list[RenderLevel]:
    """Aktywne sesje odtwarzania (bez dźwięków systemowych) na wszystkich aktywnych urządzeniach wyjściowych, ze
    szczytem poziomu z miernika sesji. Wymaga COM na bieżącym wątku."""
    return _enumerate_sessions(_E_RENDER, True, True)


@dataclass(frozen=True)
class VolumeSession:
    """Sesja odtwarzania WASAPI z głośnością aplikacji (0–1, mikser głośności)."""
    pid: int
    name: str
    volume: float


def enumerate_render_volumes(name_fn, set_name: str | None = None, value: float | None = None) -> list[VolumeSession]:
    """Sesje odtwarzania (aktywne i nieaktywne, bez dźwięków systemowych i wygasłych) z głośnością; set_name = nazwa
    procesu małymi literami, którego sesjom ustawiamy `value` w tym samym przejściu (obiekty COM sesji żyją tylko
    w jednym wyliczeniu). Nieaktywne też: zapauzowana aplikacja ma sesję nieaktywną, a głośność trzeba jej przywrócić.
    Wymaga COM na bieżącym wątku."""
    names: dict[int, str | None] = {}

    def visit(ctl, s: CaptureSession, out: list) -> None:
        if s.system or not s.pid or s.state == _SESSION_STATE_EXPIRED:
            return
        if s.pid not in names:
            names[s.pid] = name_fn(s.pid)
        name = names[s.pid]
        if not name:
            return
        with _simple_volume(ctl) as vol:
            if vol is None:
                return
            if set_name is not None and name.lower() == set_name:
                _write_volume(vol, value)
            level = _read_volume(vol)
        if level is not None:
            out.append(VolumeSession(s.pid, name, level))

    return _enumerate_sessions(_E_RENDER, False, False, visit)


def _enumerate_sessions(flow: int, active_only: bool, with_peak: bool, visit=None) -> list:
    import ctypes

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.c_void_p)]
    clsid, iid_enum = _guid(_CLSID_MMDEVICE_ENUMERATOR), _guid(_IID_IMMDEVICE_ENUMERATOR)
    enum = ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(clsid), None, _CLSCTX_INPROC_SERVER, ctypes.byref(iid_enum),
                           ctypes.byref(enum))
    out: list = []
    try:
        coll = ctypes.c_void_p()
        _method(enum, _ENUM_ENUM_AUDIO_ENDPOINTS, ctypes.HRESULT, ctypes.c_int, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p))(enum, flow, _DEVICE_STATE_ACTIVE, ctypes.byref(coll))
        try:
            count = ctypes.c_uint32()
            _method(coll, _COLL_GET_COUNT, ctypes.HRESULT, ctypes.POINTER(ctypes.c_uint32))(coll, ctypes.byref(count))
            for i in range(count.value):
                dev = ctypes.c_void_p()
                try:
                    _method(coll, _COLL_ITEM, ctypes.HRESULT, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(
                        coll, i, ctypes.byref(dev))
                except OSError:
                    continue
                try:
                    _collect_sessions(dev, active_only, out, with_peak, visit)
                finally:
                    _release(dev)
        finally:
            _release(coll)
    finally:
        _release(enum)
    return out


def process_holder_name(pid: int) -> str | None:
    """Nazwa procesu dla PID sesji; None, gdy proces już nie żyje. Proces, do którego nie mamy dostępu (np. usługa
    z wyższymi uprawnieniami), nadal trzyma mikrofon, więc dostaje nazwę zastępczą „pid N” zamiast zniknąć."""
    import ctypes
    from ctypes import wintypes

    if not pid:
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return f"pid {pid}" if ctypes.get_last_error() == _ERROR_ACCESS_DENIED else None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return f"pid {pid}"
        return holder_name_from_path(buf.value) or f"pid {pid}"
    finally:
        k32.CloseHandle(h)


class _Job:
    def __init__(self):
        self.done = threading.Event()
        self.result: list = []
        self.error: Exception | None = None


class WasapiMicSource:
    """Źródło „kto trzyma mikrofon”: wywołanie zwraca listę (pid, nazwa procesu) z aktywnymi sesjami nagrywania.

    Wyliczenie idzie w osobnym wątku z limitem czasu: zawieszone wywołanie COM nie zamrozi obiegu co 0,3 s (wtedy
    TimeoutError, który automat liczy jako błąd źródła). Gdy poprzednie wyliczenie jeszcze wisi, czekamy na nie
    zamiast mnożyć wątki. Dawne narzędzie zmierzyło ok. 6 ms na wyliczenie wszystkich urządzeń.
    """

    THREAD_NAME = "media-pause-wasapi"

    def __init__(self, timeout_s: float = ASYNC_TIMEOUT_S, enumerate_fn=None, name_fn=None, com_scope=None):
        self.timeout_s = timeout_s
        self._enumerate = enumerate_fn or self._default_enumerate()
        self._name = name_fn or process_holder_name
        self._com_scope = com_scope or com_mta
        self._gate = threading.Lock()
        self._job: _Job | None = None

    @staticmethod
    def _default_enumerate():
        return enumerate_capture_sessions

    def __call__(self) -> list[tuple[int, str]]:
        with self._gate:
            job = self._job
            if job is None or job.done.is_set():
                job = self._job = _Job()
                threading.Thread(target=self._run, args=(job,), name=self.THREAD_NAME, daemon=True).start()
        if not job.done.wait(self.timeout_s):
            raise TimeoutError(f"wyliczanie sesji audio dłuższe niż {self.timeout_s:.1f} s")
        if job.error is not None:
            raise job.error
        return list(job.result)

    def _run(self, job: _Job) -> None:
        try:
            with self._com_scope():
                job.result = self._collect()
        except Exception as e:
            job.error = e
        finally:
            job.done.set()

    def _collect(self) -> list:
        out = []
        for s in self._enumerate(True):
            name = self._name(s.pid)
            if name:
                out.append((s.pid, name))
        return out


class WasapiRenderSource(WasapiMicSource):
    """Źródło „kto gra” dla drugiego wyzwalacza: wywołanie zwraca listę (pid, nazwa procesu, szczyt 0–1) aktywnych
    sesji odtwarzania. Ten sam wątek z limitem czasu co przy mikrofonie; enumerate_fn() bez argumentów."""

    THREAD_NAME = "media-pause-wasapi-out"

    @staticmethod
    def _default_enumerate():
        return enumerate_render_levels

    def _collect(self) -> list:
        out = []
        names: dict[int, str | None] = {}
        for s in self._enumerate():
            if s.pid not in names:
                names[s.pid] = self._name(s.pid)
            if names[s.pid]:
                out.append((s.pid, names[s.pid], s.peak))
        return out


class WasapiVolume:
    """Głośność sesji aplikacji w mikserze systemu dla płynnego wyciszania (czysty ctypes, ISimpleAudioVolume).

    Dopasowanie sesji multimediów (identyfikator aplikacji, AUMID) do sesji wyjściowej: proces sesji wyjściowej
    pasuje tą samą regułą co w PlaybackTracker (`_same_app`: nazwa procesu bez .exe zawarta w identyfikatorze albo
    odwrotnie, np. „Spotify” i „Spotify.exe”, „chrome” i „Chrome”, pakiet MSIX i jego AUMID). Dopasowanie jest pewne
    tylko wtedy, gdy pasuje dokładnie jedna nazwa procesu, a wszystkie jej sesje mają tę samą głośność; inaczej
    target() zwraca None i automat pauzuje bez wyciszania (jak dotąd). Każde wywołanie to świeże wyliczenie w osobnym
    wątku z limitem czasu (jak WasapiMicSource): zawieszone COM nie zamrozi obiegu.
    """

    THREAD_NAME = "media-pause-volume"

    def __init__(self, timeout_s: float = ASYNC_TIMEOUT_S, enumerate_fn=None, name_fn=None, com_scope=None):
        self.timeout_s = timeout_s
        self._real = enumerate_fn is None
        self._enumerate = enumerate_fn or enumerate_render_volumes
        self._name = name_fn or process_holder_name
        self._com_scope = com_scope or com_mta
        self._gate = threading.Lock()
        self._job: _Job | None = None

    def probe(self) -> str | None:
        return "tylko Windows" if self._real and sys.platform != "win32" else None

    def sessions(self) -> list[VolumeSession]:
        return self._call(None, None)

    def target(self, app_id: str) -> str | None:
        groups: dict[str, list[float]] = {}
        for s in self.sessions():
            if _same_app(s.name, app_id):
                groups.setdefault(s.name.lower(), []).append(s.volume)
        if len(groups) != 1:
            return None  # brak sesji albo kilka procesów pasuje do jednego identyfikatora: niepewne
        name, vols = next(iter(groups.items()))
        if max(vols) - min(vols) > VOLUME_EPS:
            return None  # sesje procesu mają różne głośności: jedna zapisana wartość nie przywróci każdej
        return name

    def get(self, target: str) -> float | None:
        """Najniższa głośność sesji procesu: nowa sesja tej samej aplikacji (pełna głośność) w trakcie ściszania
        nie wygląda jak zmiana użytkownika, a set() i tak ustawia wszystkie."""
        vols = [s.volume for s in self.sessions() if s.name.lower() == target]
        return min(vols) if vols else None

    def set(self, target: str, value: float) -> int:
        value = min(max(float(value), 0.0), 1.0)
        done = [s for s in self._call(target, value) if s.name.lower() == target]
        if not done:
            raise OSError(f"brak sesji wyjściowej procesu {target}")
        return len(done)

    def _call(self, target, value) -> list[VolumeSession]:
        with self._gate:
            job = self._job
            if job is not None and not job.done.is_set():
                raise TimeoutError("poprzednie wywołanie głośności jeszcze trwa")
            job = self._job = _Job()
            threading.Thread(target=self._run, args=(job, target, value), name=self.THREAD_NAME, daemon=True).start()
        if not job.done.wait(self.timeout_s):
            raise TimeoutError(f"głośność sesji: wywołanie dłuższe niż {self.timeout_s:.1f} s")
        if job.error is not None:
            raise job.error
        return list(job.result)

    def _run(self, job: _Job, target, value) -> None:
        try:
            with self._com_scope():
                job.result = list(self._enumerate(self._name, target, value))
        except Exception as e:
            job.error = e
        finally:
            job.done.set()


@contextmanager
def com_mta():
    """COM w trybie MTA na bieżącym wątku (wątek obiegu nie ma pętli komunikatów, więc STA nie wchodzi w grę)."""
    import ctypes

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.restype = ctypes.HRESULT
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoUninitialize.restype = None
    ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
    try:
        yield
    finally:
        ole32.CoUninitialize()
