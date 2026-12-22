"""Proces roboczy ClicktoSpeak: trzyma model Whisper (faster-whisper / CTranslate2) i transkrybuje audio z RAM.

Dlaczego osobny proces: zwalnianie modelu CTranslate2 na GPU bywa na Windows niestabilne, a "Zwolnij GPU"
ma być bezpieczne, więc zamiast usuwać model kończymy cały proces. Komunikacja z procesem głównym idzie
przez multiprocessing.Pipe (nazwany potok Windows, bez gniazd sieciowych).

Do tego procesu trafiają tylko próbki audio i ustawienia; wraca tekst. Nic nie jest zapisywane na dysk
poza logiem operacyjnym (czasy, długości, błędy; bez treści).
"""
from __future__ import annotations

import copy
import ctypes
import dataclasses
import faulthandler
import logging
import logging.handlers
import os
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import cts_logs  # tylko biblioteka standardowa — bez kosztu przy starcie procesu modelu

OFFLINE_ENV = {
    "HF_HUB_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "DO_NOT_TRACK": "1",
}
CUDA_DLL_ORDER = ("cudart64_12.dll", "cublasLt64_12.dll", "cublas64_12.dll")
CUDA_ERROR_MARKERS = ("cuda", "cublas", "cudnn", "out of memory", "device-side")
# compute_type = "auto": próby po kolei, pierwszy działający wygrywa. int8_float16 to ok. 1,6 GB VRAM dla large-v3
# (zmierzone na karcie NVIDIA 6 GB); starsze karty bez wydajnego int8/float16 odrzucają pierwsze typy i dostają int8
# albo float32 na GPU zamiast od razu CPU. Jawna wartość w konfiguracji = tylko ona (bez prób).
AUTO_COMPUTE_TYPES = {"cuda": ("int8_float16", "float16", "int8", "float32"), "cpu": ("int8", "float32")}
# Błąd ładowania, po którym ma sens kolejny typ obliczeń na tym samym urządzeniu (typ nieobsługiwany albo brak
# pamięci). Inny błąd (brak biblioteki, sterownika) i tak powtórzyłby się dla każdego typu: od razu następne urządzenie.
CTYPE_RETRY_MARKERS = ("compute type", "compute_type", "out of memory", "not support")
SAMPLE_RATE = 16000
# Backendy, które wolno załadować zwykłym przełącznikiem korekty (to samo co cts_correct.LOCAL_BACKENDS; kopia, bo
# cts_correct importujemy dopiero przy pierwszym użyciu korekty). Chmura ma osobny przełącznik.
LOCAL_CORRECTION_BACKENDS = ("llama_cpp", "ollama")
LID_WINDOWS_MIN_SECONDS = 8.0  # od tej długości nagrania język sprawdzamy w trzech oknach, nie tylko na początku
LID_OVERRIDE_MARGIN = 0.3  # o tyle średnie prawdopodobieństwo drugiego języka musi przebić pierwszy, żeby go zastąpić
LID_SURE_BEST = 0.90  # powyżej tego detektor uznajemy za pewny (bez kontroli krzyżowej)
LID_SURE_SECOND = 0.10  # ...pod warunkiem, że drugi język ma mniej niż tyle
XCHECK_MARGIN = 0.05  # o tyle lepsza musi być ocena drugiego języka, żeby zmienić decyzję detektora
COVERAGE_TOLERANCE = 0.2  # wersja pomijająca o tyle więcej nagrania niż najlepsza odpada bez patrzenia na pewność
MISMATCH_FORCED_MAX = 0.20  # wymuszony język poniżej tego prawdopodobieństwa...
MISMATCH_OTHER_MIN = 0.60  # ...a inny dozwolony powyżej tego = ostrzeżenie o niezgodności
VRAM_QUERY_TIMEOUT = 1.5  # s; nvidia-smi zwykle odpowiada w 0,1–0,3 s, a log VRAM to tylko diagnostyka — dłużej
                          # nie wstrzymujemy kolejki poleceń
# Cięcie po pauzach: Whisper dekoduje sztywne okna 30 s i po pierwszym oknie potrafi „przeskoczyć” całe minuty
# (zmierzone 2026-10-20 na bench\: 112 z 197 słów zgubione przy 100 s, 75 z 238 przy 93 s). Dlatego nagranie dłuższe
# niż limit tniemy w środku najdłuższej pauzy wykrytej przez VAD i każdy kawałek przepisujemy osobno tym samym torem.
# Wartości nadpisuje main() z konfiguracji ([model] split_*).
SPLIT = {
    "enabled": True,
    "max_seconds": 28.0,       # limit kawałka (okno Whispera ma 30 s)
    "slack_seconds": 2.0,      # ostatni kawałek może mieć do max+slack (30 s): lepiej niż ogon 0,5 s = halucynacja
    "min_pause_ms": 300,
    "late_window_seconds": 12.0,
    "quiet_ratio": 0.3,        # kawałek o RMS poniżej 30% najgłośniejszego kawałka (ok. -10 dB) = tło, nie dyktujący: pomijany
}
# Cache trzyma REFERENCJĘ do tablicy (porównanie przez `is`), nie id(): zwolniona tablica numpy zwalnia adres,
# a następne nagranie o tej samej długości dostałoby cudze odcinki mowy. Kontrola krzyżowa woła _run dwa razy
# na tym samym audio, stąd w ogóle cache. Czyszczony na początku każdej transkrypcji (_reset_caches).
_SPLIT_CACHE: dict = {"audio": None, "bounds": None}
# Filtry halucynacji (2026-10-22): gdy dyktujący przestaje mówić, w nagraniu bywa tło (teledysk, TV, oddech), które
# detektor mowy bierze za mowę. Whisper buduje wtedy na nim echo podpowiedzi (wzorca stylu i słownika), zapchajdziury
# w stylu „Thank you”/„Dziękuję” albo śmieci w obcym alfabecie. Wartości nadpisuje main() z cfg.
FILTER = {
    "enabled": True,          # [model] hallucination_filter
    "trim_tail": True,        # [model] trim_tail — ucięcie ogona nagrania po ostatnim odcinku mowy
    "tail_margin_s": 0.3,
    "min_logprob": -1.0,      # segment „niepewny” (próg, którego sam Whisper używa do ponownego dekodowania)
    "no_speech": 0.3,         # ...i zarazem „raczej bez mowy” -> odrzucany
    "no_speech_hard": 0.6,    # model sam uznaje, że to raczej nie mowa — ale no_speech_prob jest liczone RAZ NA OKNO
                              # i kopiowane do wszystkich jego segmentów, więc sam próg odrzuciłby cały kawałek mowy
                              # zaczynający się ciszą; wymagamy jeszcze słabej pewności albo bardzo krótkiego tekstu
    "max_compression": 2.6,   # zapętlenie (powtarzane frazy)
    "vocab_echo_share": 0.8,  # segment z >=4 słów, z których >=80% to nazwy ze słownika w kolejności listy -> echo
    "hotwords": False,        # podpowiedź tylko przez initial_prompt (kawałki <=28 s = jedno okno; druga kopia = więcej echa)
}
_TS_CACHE: dict = {"audio": None, "ts": None}  # odcinki mowy Silero dla tej samej tablicy (zob. _SPLIT_CACHE)
# Podgląd w trybie kawałków: w trakcie nagrywania zamykamy skończone kawałki mowy i od razu przepisujemy je pełnym
# torem, więc po puszczeniu klawisza zostaje tylko ogon. Dotychczasowy brudnopis (beam 1 na całym rosnącym buforze
# co 1,5 s) trzymał GPU na 50–80 W przez cały czas mówienia, a końcowe czekanie i tak się nie skracało.
# Wartości nadpisuje main() z cfg ([live] chunk_pause_seconds, min_chunk_seconds).
CHUNKS = {
    "pause_seconds": 0.7,       # pauza, po której wolno zamknąć kawałek; krótsza tnie w środku myśli
    "min_chunk_seconds": 10.0,  # krótsze kawałki = więcej granic, a każda granica to ryzyko zmiany interpunkcji
    "margin_seconds": 0.12,     # cięcie tyle ZA końcem mowy (jak w podglądzie), żeby nie uciąć wybrzmienia słowa
}
# Stan sesji kawałków w procesie modelu: dokąd nagranie jest już zamknięte (strażnik przed skanem, który dotarł
# po zamknięciu i zaczyna się wcześniej — tekst by się zdublował) i poziom najgłośniejszego kawałka (odniesienie
# dla cichych kawałków, jak SPLIT["quiet_ratio"] w _run). Trzymamy dwie ostatnie sesje: następne nagranie może
# zacząć skanować, zanim `transcribe` poprzedniego dotrze, a ponowienie ogona na CPU potrzebuje jego `loudest`.
_CHUNK_SESSIONS: dict = {}
CHUNK_SESSIONS_KEPT = 2
# Zrzut stosu przy zawieszeniu (14.10.2026 proces przestał odbierać polecenia po pustym wyniku, a log nie pokazał
# gdzie): faulthandler wypisuje stos wszystkich wątków, gdy polecenie trwa dłużej niż limit. Tylko stos wywołań,
# żadnych danych — treść dyktowania do pliku nie trafia. Wartości nadpisuje main() z cfg ([model] hang_dump).
# Limit zrzutu dla transkrypcji to ułamek limitu strażnika z procesu głównego (ta sama funkcja, cts_watchdog.hang_limit):
# strażnik po swoim limicie zabija proces, więc zrzut liczony osobno i dłużej nigdy by się nie zapisał.
HANG = {
    "enabled": True,
    "min_seconds": 60.0,       # podgląd (strażnik go nie restartuje) i podstawa, gdy strażnik jest wyłączony
    "file_seconds": 600.0,     # plik z wiersza poleceń (--transcribe-file): długości nie znamy przed dekodowaniem
    "watchdog_seconds": 45.0,  # [model] watchdog_seconds (0 = strażnik wyłączony)
    "dump_fraction": 0.75,     # zrzut po 3/4 limitu strażnika: zostaje czas na zapis stosu przed terminate()
                               # (zegar zrzutu startuje, gdy worker zdejmie polecenie z kolejki; trwające wcześniej
                               # polecenie, np. podgląd, przesuwa go względem zegara strażnika)
}
HANG_LOG_NAME = "worker-hang.log"
PARTIAL_SLOW_SECONDS = 5.0  # podgląd wolniejszy niż to trafia do logu (INFO); szybszych nie logujemy, bo co 1,5 s
                            # zapchałyby log, a wolny podgląd to pierwszy objaw zbliżającego się zawieszenia
NONLATIN_RE = re.compile(
    r"[\u0370-\u03FF\u0400-\u052F\u0530-\u058F\u0590-\u08FF\u0900-\u0DFF\u0E00-\u0E7F\u1100-\u11FF\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7AF]"
)
TAIL_PHRASES = {
    "thank you", "thanks for watching", "thank you for watching", "thank you very much", "bye", "goodbye", "see you",
    "dziękuję", "dziękuję za uwagę", "dziękuję bardzo", "do zobaczenia", "dziękuję za obejrzenie", "do widzenia",
    "napisy stworzone przez społeczność amara org", "subtitles by the amara org community",
}


def _setup_logging(cfg: dict) -> logging.Logger:
    log_dir = Path(cfg.get("log_dir", "logs"))
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("cts.worker")
    logger.setLevel(getattr(logging, str(cfg.get("log_level", "INFO")).upper(), logging.INFO))
    logger.propagate = False
    if not logger.handlers:
        fh = cts_logs.rotating_handler(log_dir / "worker.log")  # ten sam schemat rotacji co worker-hang.log
        logger.addHandler(fh)
        # Logger warstwy korekty (cts_correct) pisze do tego samego pliku — inaczej jego wpisy
        # („model korekty załadowany", „korekta ODRZUCONA") ginęłyby, bo pythonw nie ma konsoli.
        clog = logging.getLogger("cts.correct")
        clog.setLevel(logger.level)
        clog.propagate = False
        clog.addHandler(fh)
    # pythonw nie ma konsoli: biblioteki piszące na stdout/stderr nie mogą przez to wywalić procesu
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    return logger


def _preload_cuda_dlls(log: logging.Logger) -> list[str]:
    """Wczytuje cuBLAS (i cuDNN, jeśli jest) z pakietów pip nvidia-* zainstalowanych w venv.

    CTranslate2 ładuje cublas64_12.dll przez LoadLibrary po samej nazwie, więc os.add_dll_directory
    nie wystarcza: biblioteki wczytujemy wcześniej po pełnej ścieżce i dokładamy ich katalog do PATH
    tego procesu (zmienna środowiskowa procesu, nie systemu).
    """
    import sysconfig

    site = Path(sysconfig.get_paths()["purelib"])
    dirs = [site / "nvidia" / "cuda_runtime" / "bin", site / "nvidia" / "cublas" / "bin", site / "nvidia" / "cudnn" / "bin"]
    dirs = [d for d in dirs if d.is_dir()]
    for d in dirs:
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
        try:
            os.add_dll_directory(str(d))
        except (AttributeError, OSError):
            pass
    loaded: list[str] = []
    for name in CUDA_DLL_ORDER:
        for d in dirs:
            p = d / name
            if p.exists():
                try:
                    ctypes.CDLL(str(p))
                    loaded.append(name)
                except OSError as e:
                    log.warning("nie wczytano %s: %s", p, e)
                break
    for d in dirs:
        if d.parent.name == "cudnn":
            for p in sorted(d.glob("cudnn*64_9.dll")):
                try:
                    ctypes.CDLL(str(p))
                    loaded.append(p.name)
                except OSError as e:
                    log.warning("nie wczytano %s: %s", p, e)
    log.info("CUDA DLL: %s", ", ".join(loaded) if loaded else "brak (praca na CPU)")
    return loaded


def _is_cuda_error(exc: BaseException) -> bool:
    s = str(exc).lower()
    return any(m in s for m in CUDA_ERROR_MARKERS)


def _compute_types(cfg: dict, device: str) -> list[str]:
    """Typy obliczeń do prób na danym urządzeniu: "auto" (albo brak) = lista AUTO_COMPUTE_TYPES, jawna wartość
    (napis albo lista napisów) = dokładnie ona."""
    raw = cfg.get("compute_type_cuda" if device == "cuda" else "compute_type_cpu", "auto")
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    out = [str(x).strip() for x in items if str(x or "").strip() and str(x).strip().lower() != "auto"]
    return out or list(AUTO_COMPUTE_TYPES["cuda" if device == "cuda" else "cpu"])


def cpu_threads(value) -> int:
    """Liczba wątków CPU: wartość > 0 = dokładnie ona; 0 (albo zła wartość) = auto, czyli połowa wątków logicznych
    (przy Hyper-Threading/SMT zwykle liczba rdzeni fizycznych), co najmniej 1."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else max(1, (os.cpu_count() or 2) // 2)


def _cuda_device_count() -> int:
    import ctranslate2

    return int(ctranslate2.get_cuda_device_count())


def _dll_loadable(name: str) -> bool:
    try:
        ctypes.CDLL(name)
        return True
    except OSError:
        return False


def _cuda_usable(loaded, log: logging.Logger, count_devices=_cuda_device_count, dll_loadable=_dll_loadable) -> bool:
    """device = "auto": czy próbować CUDA. Wymaga cuBLAS (z pakietów pip albo z systemu) i co najmniej jednej karty
    widocznej dla CTranslate2. Bez tego od razu CPU, bez nieudanej próby CUDA przy każdym starcie."""
    if not any(str(n).lower().startswith("cublas64_") for n in loaded) and not dll_loadable(CUDA_DLL_ORDER[-1]):
        log.info("device auto: brak bibliotek CUDA (cuBLAS), praca na CPU")
        return False
    try:
        n = count_devices()
    except Exception as e:
        log.info("device auto: nie da się sprawdzić kart CUDA (%s), praca na CPU", str(e)[:200])
        return False
    if n < 1:
        log.info("device auto: brak karty NVIDIA z CUDA, praca na CPU")
        return False
    log.info("device auto: karty CUDA: %d, próba GPU", n)
    return True


def _devices(cfg: dict, loaded, log: logging.Logger, count_devices=_cuda_device_count, dll_loadable=_dll_loadable) -> list[str]:
    """Kolejność urządzeń do prób. Jawne "cpu" = tylko CPU; jawne inne (np. "cuda") = ono, potem CPU (jak dotąd);
    "auto" = CUDA i CPU, gdy CUDA jest użyteczna, inaczej samo CPU."""
    dev = str(cfg.get("device", "auto")).strip()
    if dev.lower() == "auto":
        return ["cuda", "cpu"] if _cuda_usable(loaded, log, count_devices, dll_loadable) else ["cpu"]
    return [dev] if dev == "cpu" else [dev, "cpu"]


def _use_cpu_model(cfg: dict, log: logging.Logger) -> None:
    """device = "auto" i praca na CPU: lżejszy model z [model] default_cpu (cpu_model od procesu głównego, tylko gdy
    w użyciu jest model domyślny i lżejszy jest w cache). Zmienia cfg tego procesu, więc zdarzenie „ready” i powtórne
    ładowanie na CPU po błędzie CUDA widzą już ten model."""
    alt = cfg.get("cpu_model") or None
    if str(cfg.get("device", "auto")).strip().lower() != "auto" or not alt or alt.get("key") == cfg.get("model_key"):
        return
    log.info("tryb awaryjny na CPU: model %s zamiast %s", alt.get("key"), cfg.get("model_key"))
    cfg["model_key"], cfg["model_dir"] = alt.get("key"), alt.get("dir")


def _load_device(WhisperModel, cfg: dict, device: str, log: logging.Logger):
    """Model na danym urządzeniu: kolejne typy obliczeń z _compute_types, pierwszy działający wygrywa."""
    types = _compute_types(cfg, device)
    for i, ctype in enumerate(types):
        try:
            return _load_model(WhisperModel, cfg, device, log, ctype)
        except Exception as e:
            more = i < len(types) - 1 and any(m in str(e).lower() for m in CTYPE_RETRY_MARKERS)
            if not more:
                raise
            log.warning("typ obliczeń %s na %s nie działa (%s), próbuję %s", ctype, device, str(e)[:200], types[i + 1])
    raise RuntimeError(f"brak typów obliczeń dla {device}")  # nieosiągalne: lista nigdy nie jest pusta


def _load_model(WhisperModel, cfg: dict, device: str, log: logging.Logger, ctype: str | None = None):
    if ctype is None:
        ctype = _compute_types(cfg, device)[0]
    t0 = time.perf_counter()
    kwargs = dict(device=device, compute_type=ctype)
    if device == "cpu":
        kwargs["cpu_threads"] = cpu_threads(cfg.get("cpu_threads"))
    model = WhisperModel(cfg["model_dir"], **kwargs)
    # Rozgrzewka: CTranslate2 dociąga cuBLAS dopiero przy pierwszym mnożeniu macierzy, więc błąd CUDA
    # wyszedłby dopiero przy pierwszym dyktowaniu. Wolimy złapać go teraz i od razu przejść na CPU.
    import numpy as np

    segs, _ = model.transcribe(
        np.zeros(SAMPLE_RATE, dtype=np.float32), language="pl", beam_size=1, vad_filter=False, without_timestamps=True
    )
    list(segs)
    return model, device, ctype, time.perf_counter() - t0


def _load_with_fallback(WhisperModel, cfg: dict, conn, log: logging.Logger, loaded=(),
                        count_devices=_cuda_device_count, dll_loadable=_dll_loadable):
    devices = _devices(cfg, loaded, log, count_devices, dll_loadable)
    last: BaseException | None = None
    for dev in devices:
        if dev == "cpu":
            _use_cpu_model(cfg, log)
        try:
            model, device, ctype, secs = _load_device(WhisperModel, cfg, dev, log)
            log.info("model %s załadowany: %s/%s w %.1f s", cfg.get("model_key"), device, ctype, secs)
            return model, device, ctype, secs
        except Exception as e:
            last = e
            log.warning("ładowanie na %s nie powiodło się: %s", dev, str(e)[:300])
            if dev != devices[-1]:
                conn.send({"event": "fallback", "message": str(e)[:300]})
    # `message` zostaje dla logu i starszych odbiorców; okno błędu składa tekst w języku interfejsu z `error_kind`
    # i `detail` (proces modelu nie zna języka interfejsu).
    conn.send({"event": "error", "fatal": True, "message": f"nie udało się załadować modelu: {last}",
               "error_kind": "load_failed", "detail": str(last)[:300]})
    return None, None, None, 0.0


def _vocabulary_hint(cfg: dict) -> str:
    """Słownik nazw własnych (vocabulary.txt) jako jedna lista rozdzielana przecinkami, doklejana do wzorca."""
    names = [str(n).strip() for n in (cfg.get("vocabulary") or []) if str(n).strip()]
    return (", ".join(names) + ".") if names else ""


def _model_prompt(cfg: dict, language) -> str | None:
    """Podpowiedź dla modelu: wzorzec stylu danego języka + słownik nazw.

    Filtr echa (_join_without_echo) dostaje SAM wzorzec stylu, nie słownik — gdyby użytkownik naprawdę wyliczył
    kilka nazw z listy jedna po drugiej, nie wolno tego wziąć za echo podpowiedzi i wyciąć.
    Język bez własnego wzorca (np. "de" bez [language.prompt] de) dostaje sam słownik: wzorzec innego języka
    grozi echem albo „tłumaczeniem” na tamten język. Tylko bez języka (detekcja zawiodła, język wybiera Whisper)
    zostaje wzorzec pierwszego z listy, jak dotąd.
    """
    prompts = cfg.get("prompts") or {}
    style = prompts.get(language) if language else next(iter(prompts.values()), None)
    # Słownik PRZED wzorcem: faster-whisper zachowuje OSTATNIE ~223 tokeny podpowiedzi, więc przy długim słowniku
    # obcięty byłby wzorzec stylu, a bez niego wraca zmierzony brak interpunkcji.
    parts = [p for p in (_vocabulary_hint(cfg), style) if p]
    return " ".join(parts) or None


def _reset_caches() -> None:
    _TS_CACHE["audio"] = _TS_CACHE["ts"] = None
    _SPLIT_CACHE["audio"] = _SPLIT_CACHE["bounds"] = None


def _replace(obj, **changes):
    """dataclasses.replace także dla NamedTuple (starsze faster-whisper) i SimpleNamespace (atrapy w testach)."""
    if dataclasses.is_dataclass(obj):
        return dataclasses.replace(obj, **changes)
    if hasattr(obj, "_replace"):
        return obj._replace(**changes)
    clone = copy.copy(obj)
    for k, v in changes.items():
        setattr(clone, k, v)
    return clone


def _speech_timestamps(audio):
    """Odcinki mowy wg Silero (w próbkach), liczone raz na tablicę audio (cache przez `is`). None = VAD zawiódł."""
    if _TS_CACHE["audio"] is audio:
        return _TS_CACHE["ts"]
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        opts = VadOptions(
            min_silence_duration_ms=int(SPLIT["min_pause_ms"]), speech_pad_ms=0, max_speech_duration_s=float("inf")
        )
        ts = get_speech_timestamps(audio, opts)
    except Exception:
        logging.getLogger("cts.worker").exception("detektor mowy (VAD) nie powiódł się")
        ts = None
    _TS_CACHE["audio"], _TS_CACHE["ts"] = audio, ts
    return ts


def _trim_tail(audio, log):
    """Ucina ogon nagrania po ostatnim odcinku mowy (z marginesem). Ogon bez mowy to głównie okazja do halucynacji."""
    if not (FILTER["enabled"] and FILTER["trim_tail"]):
        return audio
    ts = _speech_timestamps(audio)
    if not ts:
        return audio
    last_end = int(ts[-1]["end"] + FILTER["tail_margin_s"] * SAMPLE_RATE)
    if last_end < len(audio) - int(0.5 * SAMPLE_RATE):
        log.info("ucięto ogon bez mowy: %.1f s", (len(audio) - last_end) / SAMPLE_RATE)
        return audio[:last_end]
    return audio


def _vocab_entries(cfg: dict) -> list:
    """Pozycje słownika jako krotki słów (małe litery), w kolejności pliku."""
    out = []
    for n in cfg.get("vocabulary") or []:
        words = tuple(_WORD_RE.findall(str(n).lower()))
        if words:
            out.append(words)
    return out


def _vocab_echo(words: list, entries: list) -> tuple:
    """Jak bardzo segment wygląda na kopię listy słownika.

    Zwraca (udział słów pokrytych pozycjami listy, najdłuższy ciąg KOLEJNYCH pozycji listy w kolejności tekstu).
    Kopia podpowiedzi odtwarza listę pozycja po pozycji; prawdziwe wyliczenie osób rzadko trafia w kolejne pozycje.
    """
    if not words or not entries:
        return 0.0, 0
    by_len = sorted(range(len(entries)), key=lambda i: -len(entries[i]))
    idxs, covered, p = [], 0, 0
    while p < len(words):
        for i in by_len:
            e = entries[i]
            if tuple(words[p : p + len(e)]) == e:
                idxs.append(i)
                covered += len(e)
                p += len(e)
                break
        else:
            p += 1
    run = best = 1 if idxs else 0
    for a, b in zip(idxs, idxs[1:]):
        run = run + 1 if b == a + 1 else 1
        best = max(best, run)
    return covered / len(words), best


def _filter_segments(segments, language, cfg: dict, log, speech_end_s: float | None = None, final: bool = True) -> list:
    """Odrzuca segmenty, które są halucynacją, nie mową. Loguje liczby i powody, bez treści.

    speech_end_s — koniec ostatniego odcinka mowy wg VAD (s); zapchajdziura na końcu („Thank you”, „Dziękuję”) jest
    odrzucana, gdy segment zaczyna się już za mową albo ma bardzo słabe metryki. final=False (kawałek w trakcie
    nagrania) wyłącza regułę końcówki, bo „ostatni segment” kawałka leży w środku dyktowania.
    `language` zostaje w podpisie dla list fraz zależnych od języka.
    """
    if not FILTER["enabled"] or not segments:
        return segments
    entries = _vocab_entries(cfg)
    kept, dropped, dropped_s = [], [], 0.0
    last = len(segments) - 1
    for i, seg in enumerate(segments):
        text = (seg.text or "").strip()
        if not text:
            continue
        words = _WORD_RE.findall(text.lower())
        lp = seg.avg_logprob if seg.avg_logprob is not None else 0.0
        nsp = seg.no_speech_prob or 0.0
        cr = seg.compression_ratio or 0.0
        reason = None
        if cr > FILTER["max_compression"]:
            reason = f"zapętlenie (compression {cr:.1f})"
        elif nsp > FILTER["no_speech_hard"] and (lp < -0.5 or len(words) <= 3):
            reason = f"bez mowy (no_speech {nsp:.2f}, logprob {lp:.2f}, {len(words)} słów)"
        elif lp < FILTER["min_logprob"] and nsp > FILTER["no_speech"]:
            reason = f"niepewny i bez mowy (logprob {lp:.2f}, no_speech {nsp:.2f})"
        elif entries and len(words) >= 4:
            share, run = _vocab_echo(words, entries)
            weak = lp < -0.5 or nsp > 0.2
            if share >= FILTER["vocab_echo_share"] and (run >= 4 or (run >= 3 and weak)):
                reason = f"echo słownika ({run} kolejnych pozycji listy, {share:.0%} słów, logprob {lp:.2f}, no_speech {nsp:.2f})"
        if reason is None and final and i == last and " ".join(words) in TAIL_PHRASES:
            after_speech = speech_end_s is not None and (seg.start or 0.0) >= speech_end_s - 0.3
            if after_speech or (nsp > 0.5 and lp < -0.8):
                reason = f"zapchajdziura na końcu (po mowie={after_speech}, no_speech {nsp:.2f}, logprob {lp:.2f})"
        if reason is None and NONLATIN_RE.search(text):
            # Słowo z >=2 literami spoza łaciny = śmieci; pojedynczy symbol (μ, α, Δ) zostaje.
            clean = [w for w in text.split() if len(NONLATIN_RE.findall(w)) < 2]
            removed = len(text.split()) - len(clean)
            if removed and (len(clean) < 2 or lp < -0.7):
                reason = f"obcy alfabet ({removed} słów, logprob {lp:.2f})"
            elif removed:
                log.info("usunięto %d słów w obcym alfabecie z segmentu", removed)
                seg = _replace(seg, text=" " + " ".join(clean))
        if reason:
            dropped.append(reason)
            dropped_s += max(0.0, (seg.end or 0.0) - (seg.start or 0.0))
            continue
        kept.append(seg)
    if dropped:
        log.warning("odrzucono %d segmentów (%.1f s) jako halucynacje: %s", len(dropped), dropped_s, "; ".join(dropped))
    return kept


def _chunk_bounds(audio) -> list:
    """Granice kawałków (w próbkach).

    Cięcie w środku najdłuższej pauzy w ostatnich `late_window_seconds` przed limitem. Pauza przecinająca limit
    też się liczy (cięcie najdalej na limicie). Gdy w tym oknie nie ma pauzy, bierzemy wcześniejszą tylko wtedy,
    gdy kawałek ma co najmniej pół limitu — inaczej cięcie twarde, bo kawałek 1–2 s to pewna halucynacja.
    Ostatni kawałek może mieć do max+slack (30 s), żeby nie zostawał ogon 0,5 s. Gdy VAD zawiódł, tniemy twardo
    co limit: lepsze to niż całe nagranie w jednym przebiegu (zmierzone: gubił 112 z 197 słów).
    """
    n = len(audio)
    max_n = int(SPLIT["max_seconds"] * SAMPLE_RATE)
    slack_n = int(SPLIT["slack_seconds"] * SAMPLE_RATE)
    if not SPLIT["enabled"] or n <= max_n + slack_n:
        return [(0, n)]
    if _SPLIT_CACHE["audio"] is audio:
        return _SPLIT_CACHE["bounds"]
    ts = _speech_timestamps(audio)
    if ts is None:
        logging.getLogger("cts.worker").warning("cięcie po pauzach: VAD niedostępny, cięcie twarde co %.0f s", SPLIT["max_seconds"])
        ts = []
    bounds, start = [], 0
    while True:
        if n - start <= max_n + slack_n:
            bounds.append((start, n))
            break
        cut = _limit_cut(ts, start)
        bounds.append((start, cut))
        start = cut
    _SPLIT_CACHE["audio"], _SPLIT_CACHE["bounds"] = audio, bounds
    return bounds


def _limit_cut(ts, start: int) -> int:
    """Cięcie kawałka zaczynającego się w `start`, który dochodzi do limitu (reguły w opisie _chunk_bounds).
    Wspólne dla pełnej ścieżki i trybu kawałków, żeby kawałek z nagrywania był tym, co dostałby model po końcu."""
    max_n = int(SPLIT["max_seconds"] * SAMPLE_RATE)
    late_n = int(SPLIT["late_window_seconds"] * SAMPLE_RATE)
    limit = start + max_n
    cands = [
        (ts[k + 1]["start"] - ts[k]["end"], min((ts[k]["end"] + ts[k + 1]["start"]) // 2, limit))
        for k in range(len(ts) - 1)
        if start < ts[k]["end"] <= limit and ts[k + 1]["start"] > ts[k]["end"]
    ]
    late = [c for c in cands if c[1] >= limit - late_n]
    early = [c for c in cands if c[1] >= start + max_n // 2]
    if late:
        return max(late, key=lambda c: c[0])[1]
    if early:
        return max(early, key=lambda c: c[0])[1]
    return limit


def _chunk_cut(ts, n: int) -> int | None:
    """Miejsce zamknięcia kawałka w buforze skanu (w próbkach) albo None, gdy jeszcze nie ma czego zamknąć.

    Działa także przy [model] split_on_pauses = false: kawałek nadal musi zmieścić się w oknie Whispera, więc reguła
    limitu (_limit_cut) obowiązuje zawsze, niezależnie od cięcia po pauzach w pełnej ścieżce.

    Pierwsza pauza >= `pause_seconds`, której początek leży co najmniej `min_chunk_seconds` od początku bufora;
    pauza trwająca jeszcze na końcu bufora też się liczy (mówiący właśnie przerwał). Cięcie = koniec mowy + margines,
    nie dalej niż środek pauzy, więc nigdy w słowie. Pauza liczy się tylko w granicach tego, co pełna ścieżka wzięłaby
    w jednym kawałku (max+slack, okno Whispera 30 s) — późniejsza dałaby kawałek dłuższy niż okno. Bez takiej pauzy,
    gdy bufor przekroczy ten limit, tniemy regułą limitu z _chunk_bounds.
    """
    min_n = int(CHUNKS["min_chunk_seconds"] * SAMPLE_RATE)
    pause_n = int(CHUNKS["pause_seconds"] * SAMPLE_RATE)
    margin_n = int(CHUNKS["margin_seconds"] * SAMPLE_RATE)
    limit_n = int((SPLIT["max_seconds"] + SPLIT["slack_seconds"]) * SAMPLE_RATE)
    for k, seg in enumerate(ts):
        end = int(seg["end"])
        nxt = int(ts[k + 1]["start"]) if k + 1 < len(ts) else n
        if end >= min_n and nxt - end >= pause_n:
            cut = min(end + margin_n, (end + nxt) // 2)
            if cut <= limit_n:
                return cut
    if n > limit_n:
        return _limit_cut(ts, 0)
    return None


def _speech_level(audio, ts) -> float:
    """Poziom (RMS) samych odcinków mowy. Pauzy obniżyłyby poziom krótkiej frazy z długą ciszą (ogon, kawałek
    z pauzą) i wzięlibyśmy dyktującego za tło."""
    if not ts:
        return 0.0
    import numpy as np

    return _rms(np.concatenate([audio[int(s["start"]):int(s["end"])] for s in ts]))


def _rms(samples) -> float:
    """Poziom sygnału fragmentu (RMS). Działa na tablicy numpy; dla atrap bez próbek zwraca 0."""
    try:
        import numpy as np

        arr = np.asarray(samples, dtype=np.float32)
        return float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
    except Exception:
        return 0.0


def _shift_segment(seg, offset: float):
    """Segment z czasami w skali całego nagrania (słowa też): potrzebne regule końcówki i przyszłemu trybowi kawałków."""
    words = seg.words
    if words:
        words = [_replace(w, start=w.start + offset, end=w.end + offset) for w in words]
    return _replace(seg, start=seg.start + offset, end=seg.end + offset, words=words)


# Postęp pliku z menu: funkcja wołana po każdym przepisanym kawałku (koniec kawałka w próbkach, długość całości,
# segmenty kawałka). Ustawiana tylko na czas przepisywania pliku; przy dyktowaniu zostaje None i nic się nie zmienia.
_PROGRESS = None


def _file_progress(notify):
    """Zdarzenia `file_progress` dla procesu głównego: ile nagrania jest już przepisane i tekst roboczy do tej pory
    (przed filtrami końcowymi). Gdy plik idzie drugi raz od początku (kontrola krzyżowa języka), tekst zaczyna się
    od nowa, żeby w oknie nie było dwóch wersji naraz."""
    state = {"last": -1, "text": []}

    def report(done: int, total: int, segments) -> None:
        if done <= state["last"]:
            state["text"] = []
        state["last"] = done
        piece = " ".join((getattr(seg, "text", "") or "").strip() for seg in segments).strip()
        if piece:
            state["text"].append(piece)
        notify({"event": "file_progress", "done_seconds": round(done / SAMPLE_RATE, 1),
                "total_seconds": round(total / SAMPLE_RATE, 1), "text": " ".join(state["text"])})

    return report


def _run(model, audio, language, kw, prompt: str | None = None):
    """Transkrypcja z podpowiedzią (wzorzec stylu + słownik), kawałkami ciętymi po pauzach.

    Historia: podpowiedź szła dwoma kanałami (initial_prompt = pierwsze okno, hotwords = każde okno), bo bez hotwords
    nagrania >30 s traciły interpunkcję w drugiej połowie (zmierzone na 49 s: 0 kropek wobec 6). Od cięcia po pauzach
    każdy kawałek (<=30 s) to JEDNO okno i initial_prompt wystarcza; druga kopia w oknie to tylko więcej echa
    (22.10.2026: echo słownika). hotwords wracają wyłącznie dla fragmentu dłuższego niż okno (cięcie wyłączone
    albo limit > 30 s).
    """
    bounds = _chunk_bounds(audio)
    one_window = 30 * SAMPLE_RATE

    def _call(frag, lang):
        hot = (prompt or None) if (FILTER["hotwords"] or len(frag) > one_window) else None
        return model.transcribe(frag, language=lang, initial_prompt=prompt or None, hotwords=hot, **kw)

    if len(bounds) == 1:
        segments, info = _call(audio, language)
        return list(segments), info
    # Poziom sygnału na kawałek: mikrofon przy ustach daje stały poziom, a tło (telewizor, rozmowa obok) po tym,
    # jak dyktujący przestał mówić, jest wyraźnie cichsze. Taki kawałek to cudza mowa albo szum — nie przepisujemy go,
    # bo filtry segmentów nie odróżnią jej od mowy dyktującego (zmierzone 22.10: 35 słów „tła” z dobrymi metrykami).
    levels = [_rms(audio[s_:e_]) for s_, e_ in bounds]
    loudest = max(levels) if levels else 0.0
    quiet = [lv < SPLIT["quiet_ratio"] * loudest for lv in levels] if loudest > 0 else [False] * len(bounds)
    if any(quiet):
        logging.getLogger("cts.worker").info(
            "pominięto %d cichych kawałków (tło): %s", sum(quiet), [round(e_ / SAMPLE_RATE, 1) for (s_, e_), q in zip(bounds, quiet) if q]
        )
    out, first_info, lang = [], None, language
    for (s_, e_), q in zip(bounds, quiet):
        if q:
            continue
        segments, info = _call(audio[s_:e_], lang)
        off = s_ / SAMPLE_RATE
        piece = [_shift_segment(seg, off) for seg in segments]
        out.extend(piece)
        if _PROGRESS is not None:
            _PROGRESS(e_, len(audio), piece)
        if first_info is None:
            first_info = info
            if lang is None:
                lang = info.language  # jedno nagranie = jeden język: kolejne kawałki nie wykrywają go osobno
    logging.getLogger("cts.worker").info(
        "cięcie po pauzach: %d kawałków, cięcia %s s", len(bounds), [round(e_ / SAMPLE_RATE, 1) for _, e_ in bounds[:-1]]
    )
    return out, first_info


_WORD_RE = re.compile(r"\w+", re.UNICODE)
ECHO_DISTINCT_WORDS = 4  # zdanie wzorca o tylu słowach uznajemy za „charakterystyczne”
ECHO_RUN_WORDS = 8  # ciąg zdań wzorca o tylu słowach łącznie ucinamy nawet bez charakterystycznego zdania


def _echo_patterns(prompt: str) -> list:
    """Zdania wzorca jako wyrażenia regularne tolerujące inną interpunkcję i wielkość liter."""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", prompt.strip()):
        words = _WORD_RE.findall(sent.lower())
        if not words:
            continue
        rx = re.compile(r"\W*" + r"\W+".join(re.escape(w) for w in words) + r"(?!\w)\W*", re.IGNORECASE)
        out.append((rx, len(words)))
    return out


def _strip_echo_run(text: str, patterns: list) -> tuple[str, int]:
    """Ucina z początku tekstu nieprzerwany ciąg zdań wzorca, jeśli wygląda na echo, a nie na mowę.

    Echo to: ciąg zawierający choć jedno charakterystyczne (dłuższe) zdanie wzorca ALBO ciąg łącznie
    długi (kilka zdań wzorca pod rząd). Pojedyncze zwyczajne zwroty („Okay.”, „No problem.”) zostają,
    bo równie dobrze mogły paść naprawdę. Zwraca (tekst, liczba uciętych zdań).
    """
    pos, cut, words, distinct = 0, 0, 0, False
    while True:
        for rx, n_words in patterns:
            m = rx.match(text, pos)
            if m and m.end() > pos:
                pos, cut, words = m.end(), cut + 1, words + n_words
                distinct = distinct or n_words >= ECHO_DISTINCT_WORDS
                break
        else:
            break
    if cut and (distinct or words >= ECHO_RUN_WORDS):
        return text[pos:].lstrip(), cut
    return text, 0


def _join_without_echo(segments, prompt: str | None, log: logging.Logger) -> str:
    """Skleja segmenty w tekst, usuwając echo wzorca.

    W oknach bez mowy (cisza, szum, oddech) Whisper potrafi „przepisać” podany mu wzorzec, i to kilka razy
    z rzędu, bo ma go w podpowiedzi każdego kawałka (w podglądzie: hotwords). Echo pojawia się jako osobne segmenty albo
    jako początek segmentu z prawdziwą mową, dlatego filtr działa na każdym segmencie osobno.
    """
    parts = [s.text.strip() for s in segments if s.text and s.text.strip()]
    if not prompt:
        return " ".join(parts)
    patterns = _echo_patterns(prompt)
    kept, removed = [], 0
    for part in parts:
        cleaned, cut = _strip_echo_run(part, patterns)
        removed += cut
        if cleaned:
            kept.append(cleaned)
    if removed:
        log.warning("usunięto echo wzorca: %d zdań (okna bez mowy?)", removed)
    return " ".join(kept)


def _pick_language(model, audio, allowed: list[str], log: logging.Logger):
    """Wybór języka spośród dozwolonych na podstawie kilku okien nagrania.

    Whisper wykrywa język wyłącznie z pierwszych 30 s, a z narzuconym złym językiem zaczyna tłumaczyć
    zamiast przepisywać. Dlatego dla dłuższych nagrań pytamy o język także od 1/3 i od 2/3 nagrania.
    Początek ma pierwszeństwo (jak dotąd), chyba że reszta nagrania wyraźnie wskazuje inny dozwolony język.
    Zwraca (język, prawdopodobieństwo, czy_zmieniono_wzgledem_poczatku).
    """
    n = len(audio)
    offsets = [0]
    if n >= int(LID_WINDOWS_MIN_SECONDS * SAMPLE_RATE):
        offsets += [n // 3, (2 * n) // 3]
    votes = []
    for off in offsets:
        lang, prob, all_probs = model.detect_language(audio=audio[off:])
        probs = dict(all_probs or [])
        votes.append((off / SAMPLE_RATE, lang, float(prob), {l: float(probs.get(l, 0.0)) for l in allowed}))
    avg = {l: sum(v[3][l] for v in votes) / len(votes) for l in allowed}
    start_lang, start_prob = votes[0][1], votes[0][2]
    adjusted = False
    if start_lang in allowed:
        chosen = start_lang
        others = [l for l in allowed if l != chosen]
        if others and len(votes) > 1:
            other = max(others, key=lambda l: avg[l])
            if avg[other] > avg[chosen] + LID_OVERRIDE_MARGIN:
                log.info(
                    "język: początek wskazuje %s, reszta nagrania %s (śr. %.2f vs %.2f), wybieram %s",
                    chosen, other, avg[other], avg[chosen], other,
                )
                chosen, adjusted = other, True
    else:
        chosen, adjusted = max(allowed, key=lambda l: avg[l]), True
        log.info("wykryto %r (p=%.2f) poza dozwolonymi, wybieram %r (śr. %.2f)", start_lang, start_prob, chosen, avg[chosen])
    log.info("detekcja języka: %s -> %s", "; ".join(f"{o:.0f}s:{l}({p:.2f})" for o, l, p, _ in votes), chosen)
    return chosen, avg, adjusted


def _quality(segments, audio_seconds: float) -> tuple:
    """Ocena wersji transkrypcji: (pewność, pokrycie).

    pewność  — średnia avg_logprob ważona długością tekstu. Gdy modelowi narzuci się zły język,
               zaczyna „tłumaczyć” zamiast przepisywać i sam jest wtedy wyraźnie mniej pewny.
    pokrycie — jaka część nagrania trafiła do segmentów. Sama pewność nie wystarcza: krótka,
               pewna siebie wersja (bo zgubiła połowę nagrania) wygrałaby z kompletną.
    """
    chars = sum(len(s.text or "") for s in segments)
    if not chars:
        return float("-inf"), 0.0
    conf = sum((s.avg_logprob or 0.0) * len(s.text or "") for s in segments) / chars
    covered = sum(max(0.0, (s.end or 0.0) - (s.start or 0.0)) for s in segments)
    return conf, min(1.0, covered / audio_seconds) if audio_seconds > 0 else 0.0


class FileDecodeError(Exception):
    """Pliku nie da się odczytać jako nagrania. Komunikat nie zawiera ścieżki: nazwy plików użytkownika nie trafiają
    do logu ani do okna błędu z surowym komunikatem biblioteki."""


def _decode_file(path: str):
    from faster_whisper import decode_audio

    try:
        audio = decode_audio(path, sampling_rate=SAMPLE_RATE)
    except Exception as e:
        # komunikat FFmpeg/PyAV zawiera pełną ścieżkę pliku, więc zostaje z niego tylko rodzaj błędu
        raise FileDecodeError(type(e).__name__) from None
    if len(audio) == 0:
        raise FileDecodeError("brak dźwięku w pliku")
    return audio


def _transcribe(model, msg: dict, cfg: dict, log: logging.Logger, notify=None) -> dict:
    import numpy as np

    if msg.get("file"):
        audio = _decode_file(msg["file"])
        if notify is not None:
            # długość pliku jest znana dopiero teraz: proces główny liczy od niej limit strażnika i opis w menu
            notify({"event": "file_info", "audio_seconds": round(len(audio) / SAMPLE_RATE, 2)})
    else:
        audio = np.asarray(msg["audio"], dtype=np.float32)
    global _PROGRESS
    if msg.get("file") and notify is not None:
        _PROGRESS = _file_progress(notify)
    try:
        res = _transcribe_audio(model, audio, msg, cfg, log)
    finally:
        _PROGRESS = None
    res.pop("language_locked")
    t0 = time.perf_counter()
    correction = _correct(res["text"], res["language"], msg.get("correction") or {}, cfg, log)
    secs = res["seconds"] + time.perf_counter() - t0
    log.info("transkrypcja: audio %.1f s, czas %.2f s, język %s (p=%.2f), %d znaków%s",
             res["audio_seconds"], secs, res["language"], res["language_probability"], len(res["text"]),
             " (język skorygowany)" if res["forced_language"] else "")
    res.update(
        seconds=round(secs, 2),
        corrected=(correction or {}).get("text") if (correction or {}).get("applied") else None,
        correction=correction,
    )
    if msg.get("file"):
        res["source"] = "file"  # proces główny pokazuje i zapisuje taki wynik inaczej niż dyktowanie
    return res


def _transcribe_audio(model, audio, msg: dict, cfg: dict, log: logging.Logger, final: bool = True, lid_audio=None) -> dict:
    """Pełny tor bez korekty AI: język (detekcja w oknach, kontrola krzyżowa), cięcie po pauzach, filtry, echo.

    final=False — kawałek w trakcie nagrania (tryb kawałków): bez ucięcia ogona i bez reguły końcówki w filtrze,
    bo koniec kawałka leży w środku dyktowania. lid_audio — audio do wyboru języka, gdy ma być inne niż
    przepisywane (tryb kawałków: cały bieżący bufor skanu, nie tylko zamykany kawałek).
    `language_locked` w wyniku: język jest pewny (wymuszony, pewny detektor albo rozstrzygnięty kontrolą krzyżową).
    """
    _reset_caches()
    speech_end_s = None
    if final:
        audio = _trim_tail(audio, log)
        _ts = _speech_timestamps(audio)
        speech_end_s = (_ts[-1]["end"] / SAMPLE_RATE) if _ts else None
    xaudio = audio if lid_audio is None else lid_audio
    filtered = False
    locked = False
    allowed = [str(l) for l in (msg.get("allowed") or ("pl", "en"))]
    mode = str(msg.get("language") or "auto")
    language = mode if mode in allowed else None
    locked = language is not None
    # without_timestamps MUSI zostać False: bez znaczników czasu faster-whisper przewija nagranie
    # o pełne 30 s niezależnie od tego, ile z okna model przepisał, więc urwana końcówka okna przepada
    # (zmierzone: 10/12 zdań zamiast 12/12). Ze znacznikami biblioteka cofa się do ostatniego znacznika.
    kw = dict(
        beam_size=int(cfg.get("beam_size", 5)),
        vad_filter=bool(cfg.get("vad_filter", True)),
        condition_on_previous_text=bool(cfg.get("context", False)),
        without_timestamps=False,
    )
    if kw["condition_on_previous_text"]:
        kw["no_repeat_ngram_size"] = 8  # bez tego kontekst potrafi zapętlić model na powtarzanym zdaniu
    # Wzorzec startowy: krótkie zdanie z przecinkami, kropką i pytajnikiem. Bez niego model potrafi
    # przepisać całą wypowiedź bez interpunkcji i małymi literami (zmierzone: 0 znaków interpunkcji
    # bez wzorca, 11 z wzorcem na tym samym nagraniu). Nie zmienia treści, tylko styl zapisu.
    prompts = cfg.get("prompts") or {}
    t0 = time.perf_counter()
    forced = False
    detected_prob = None
    mismatch = None
    segs = info = None
    if language is not None and cfg.get("mismatch_warning", True) and len(allowed) > 1:
        # Wymuszony język (klawisz albo menu) respektujemy zawsze, ale sprawdzamy, czy nagranie w ogóle
        # tak brzmi. Whisper był trenowany do TŁUMACZENIA na angielski, więc angielski narzucony polskiej
        # mowie daje gładkie tłumaczenie zamiast bełkotu — bez ostrzeżenia można to przeoczyć.
        try:
            lang0, _p0, all_probs = model.detect_language(audio=audio)
            probs = {l: float(dict(all_probs or []).get(l, 0.0)) for l in allowed}
            other = max((l for l in allowed if l != language), key=lambda l: probs[l])
            if probs[language] < MISMATCH_FORCED_MAX and probs[other] > MISMATCH_OTHER_MIN:
                mismatch = other
                log.warning(
                    "NIEZGODNOŚĆ: wymuszono %s, ale nagranie brzmi na %s (p=%.2f wobec %.2f) — wynik może być tłumaczeniem",
                    language, other, probs[other], probs[language],
                )
        except Exception:
            log.exception("sprawdzenie zgodności języka nie powiodło się")
    if language is None:
        try:
            language, avg, forced = _pick_language(model, xaudio, allowed, log)
            detected_prob = avg[language]
            second = max((avg[l] for l in allowed if l != language), default=0.0)
            unsure = detected_prob < LID_SURE_BEST or second > LID_SURE_SECOND
            locked = not unsure
            if unsure and bool(cfg.get("cross_check", True)) and len(allowed) > 1:
                # Detektor niepewny: przepisujemy w każdym dozwolonym języku i wybieramy lepszą wersję.
                # To ratunek przed „tłumaczeniem” krótkich wypowiedzi na drugi język.
                audio_seconds = len(xaudio) / SAMPLE_RATE
                runs = {}
                for l in allowed:
                    s_l, i_l = _run(model, xaudio, l, kw, _model_prompt(cfg, l))
                    # halucynacje nie mogą wygrać pokryciem
                    s_l = _filter_segments(s_l, l, cfg, log, speech_end_s, final=final)
                    filtered = xaudio is audio
                    conf, cov = _quality(s_l, audio_seconds)
                    runs[l] = (s_l, i_l, conf, cov)
                locked = True
                # Najpierw odsiewamy wersje, które pomijają część nagrania, dopiero potem patrzymy na pewność.
                best_cov = max(r[3] for r in runs.values())
                cands = [l for l in allowed if runs[l][3] >= best_cov - COVERAGE_TOLERANCE] or list(allowed)
                best = max(cands, key=lambda l: runs[l][2])
                log.info(
                    "kontrola krzyżowa (detektor niepewny): %s -> %s",
                    "; ".join(f"{l}: p={avg[l]:.2f} pewność={runs[l][2]:+.3f} pokrycie={runs[l][3]:.2f}" for l in allowed),
                    best,
                )
                if language not in cands or runs[language][2] < runs[best][2] - XCHECK_MARGIN:
                    if best != language:
                        language, forced = best, True
                if xaudio is audio:  # wersje z bufora skanu są dłuższe niż kawałek: kawałek przepisujemy osobno
                    segs, info = runs[language][:2]
        except Exception:
            log.exception("detekcja języka nie powiodła się, zostawiam ją Whisperowi")
            language, segs, info, locked = None, None, None, False
    if segs is None:
        segs, info = _run(model, audio, language, kw, _model_prompt(cfg, language))
    if language is None and info.language not in allowed:  # tylko gdy detekcja w oknach zawiodła
        probs = dict(info.all_language_probs or [])
        best = max(allowed, key=lambda l: probs.get(l, 0.0))
        log.info(
            "wykryto %r (p=%.2f) poza dozwolonymi, wymuszam %r (p=%.2f)",
            info.language, info.language_probability or 0.0, best, probs.get(best, 0.0),
        )
        segs, info = _run(model, audio, best, kw, _model_prompt(cfg, best))
        forced = True
    if not filtered:
        segs = _filter_segments(segs, info.language or language, cfg, log, speech_end_s, final=final)
    text = _join_without_echo(segs, prompts.get(info.language) or prompts.get(language or ""), log)
    secs = time.perf_counter() - t0
    prob = detected_prob if detected_prob is not None else float(info.language_probability or 0.0)
    return {
        "text": text,
        "language": info.language,
        "language_probability": prob,
        "seconds": round(secs, 2),
        "audio_seconds": round(len(audio) / SAMPLE_RATE, 2),
        "forced_language": forced,
        "mismatch": mismatch,
        "language_locked": locked,
    }


def _correct(text: str, language, copt: dict, cfg: dict, log: logging.Logger):
    """Warstwa korekty AI (opcjonalna): tylko gdy użytkownik ją włączył w trayu. Surowy tekst zawsze wraca obok."""
    if not (text and copt.get("enabled")):
        return None
    try:
        return _corrector(cfg).correct(text, language, cloud=bool(copt.get("cloud")))
    except Exception as e:
        log.exception("warstwa korekty")
        return {"applied": False, "text": text, "backend": "?", "seconds": 0.0, "reason": f"błąd: {str(e)[:120]}", "change": 0.0,
                "error_kind": "other"}


def _chunk_state(session) -> dict:
    """Stan sesji kawałków (zob. _CHUNK_SESSIONS); nowa sesja wypiera najstarszą ponad CHUNK_SESSIONS_KEPT."""
    st = _CHUNK_SESSIONS.get(session)
    if st is None:
        while len(_CHUNK_SESSIONS) >= CHUNK_SESSIONS_KEPT:
            _CHUNK_SESSIONS.pop(next(iter(_CHUNK_SESSIONS)))
        st = _CHUNK_SESSIONS[session] = {"until": 0, "loudest": 0.0}
    return st


def _chunk_scan(model, msg: dict, cfg: dict, log: logging.Logger) -> dict:
    """Tryb kawałków: sprawdza bufor od ostatniego zamkniętego miejsca (`base`) i jeśli da się zamknąć kawałek,
    przepisuje go na czysto. Bez zamknięcia działa tylko VAD na CPU — model (GPU) nie jest w ogóle wołany.

    Kawałek idzie tym samym torem co całe nagranie (_transcribe_audio), z final=False i bez korekty AI — ta działa
    na końcu na całym sklejonym tekście. W trybie auto język wybieramy na całym buforze skanu (do limitu kawałka),
    nie tylko na zamykanej części; proces główny blokuje go dopiero, gdy wynik ma `language_locked`.
    """
    import numpy as np

    t0 = time.perf_counter()
    audio = np.asarray(msg["audio"], dtype=np.float32)
    base = int(msg.get("base", 0))
    st = _chunk_state(msg.get("session"))
    reply = {"event": "chunk", "session": msg.get("session"), "seq": msg.get("seq"), "base": base, "text": None, "until": None}
    if base < st["until"]:
        skip = st["until"] - base
        log.info("skan zaczyna się %.1f s przed zamkniętym miejscem, docinam", skip / SAMPLE_RATE)
        if skip >= len(audio):
            return reply
        audio, base = audio[skip:], st["until"]
        reply["base"] = base
    _reset_caches()
    ts = _speech_timestamps(audio)
    if ts is None:
        raise RuntimeError("detektor mowy (VAD) nie powiódł się")
    cut = _chunk_cut(ts, len(audio))
    if cut is None or cut <= 0:
        return reply
    chunk = audio[:cut]
    chunk_ts = [s for s in ts if int(s["start"]) < cut]
    st["until"] = reply["until"] = base + cut
    level = _speech_level(chunk, [{"start": s["start"], "end": min(int(s["end"]), cut)} for s in chunk_ts])
    quiet = st["loudest"] > 0 and level < SPLIT["quiet_ratio"] * st["loudest"]
    st["loudest"] = max(st["loudest"], level)
    if not chunk_ts or quiet:
        # Sama cisza (klawisz trzymany bez mówienia) albo tło po tym, jak dyktujący przestał mówić: granica się przesuwa,
        # model nie jest wołany — tekstu i tak by nie było, najwyżej halucynacja albo cudza mowa.
        reply.update(text="", seconds=round(time.perf_counter() - t0, 2), audio_seconds=round(cut / SAMPLE_RATE, 2))
        log.info("kawałek %.1f s pominięty: %s", cut / SAMPLE_RATE, "cichy (tło)" if chunk_ts else "bez mowy")
        return reply
    max_n = int(SPLIT["max_seconds"] * SAMPLE_RATE)
    inner = {"language": msg.get("language"), "allowed": msg.get("allowed")}
    # Bez ostrzeżeń o niezgodności języka: w trybie kawałków są niepożądane, a język po pierwszym kawałku i tak
    # nie jest wymuszony przez niego.
    res = _transcribe_audio(model, chunk, inner, {**cfg, "mismatch_warning": False}, log, final=False, lid_audio=audio[:max_n])
    reply.update(
        text=res["text"], language=res["language"], language_locked=res["language_locked"],
        language_probability=res["language_probability"], forced_language=res["forced_language"],
        seconds=round(time.perf_counter() - t0, 2), audio_seconds=res["audio_seconds"],
    )
    log.info("kawałek zamknięty: bufor %.1f s, cięcie %.1f s, %.2f s", len(audio) / SAMPLE_RATE, cut / SAMPLE_RATE, reply["seconds"])
    return reply


def _transcribe_chunks(model, msg: dict, cfg: dict, log: logging.Logger) -> dict:
    """Koniec nagrania w trybie kawałków: `audio` to tylko ogon od ostatniego zamkniętego kawałka, `chunks_text`
    to gotowe teksty kawałków. Ogon idzie pełnym torem (z ucięciem ciszy i regułą końcówki), całość jest sklejana
    i dopiero sklejony tekst przechodzi przez korektę AI — jak w zwykłej ścieżce.

    Ogon bez mowy wg VAD albo cichy (tło, jak w _run) nie trafia do modelu: po puszczeniu klawisza zwykle zostaje
    sama cisza, a cisza w modelu to okazja do „Dziękuję.”. Awaria VAD (None) to NIE cisza: wtedy ogon idzie do modelu.
    """
    import numpy as np

    t0 = time.perf_counter()
    chunks = [str(t).strip() for t in (msg.get("chunks_text") or []) if t and str(t).strip()]
    audio = np.asarray(msg["audio"], dtype=np.float32)
    # stan sesji zostaje do udanego wyniku: ponowienie na CPU po błędzie CUDA potrzebuje tego samego `loudest`
    st = _CHUNK_SESSIONS.get(msg.get("session")) or {"loudest": 0.0}
    _reset_caches()
    ts = _speech_timestamps(audio) if len(audio) else []
    if ts is None:
        skip = None
        log.warning("ogon %.1f s: VAD niedostępny, przepisuję bez sprawdzania ciszy", len(audio) / SAMPLE_RATE)
    elif not ts:
        skip = "bez mowy"
    else:
        level = _speech_level(audio, ts)
        skip = "cichy (tło)" if st["loudest"] > 0 and level < SPLIT["quiet_ratio"] * st["loudest"] else None
    detected = bool(msg.get("detected"))
    allowed = [str(l) for l in (msg.get("allowed") or ("pl", "en"))]
    if skip:
        log.info("ogon %.1f s pominięty: %s", len(audio) / SAMPLE_RATE, skip)
        # język „auto” bez blokady: wynik dostaje język ostatniego kawałka, nie „auto”
        lang0 = msg.get("language") if msg.get("language") in allowed else msg.get("last_language")
        res = {"text": "", "language": lang0, "language_probability": 0.0, "forced_language": False}
    else:
        res = _transcribe_audio(model, audio, msg, {**cfg, "mismatch_warning": False}, log, final=True)
    if detected or skip:
        # język ustalony na pierwszym kawałku: pewność i „skorygowany” pochodzą z tamtej detekcji, nie z ogona
        res["language_probability"] = float(msg.get("language_probability") or 0.0)
        res["forced_language"] = bool(msg.get("forced_language"))
    text = " ".join(t for t in [*chunks, res["text"].strip()] if t)
    lang = res["language"] or msg.get("language")
    correction = _correct(text, lang, msg.get("correction") or {}, cfg, log)
    secs = time.perf_counter() - t0
    total = float(msg.get("audio_seconds_total") or 0.0) or len(audio) / SAMPLE_RATE
    log.info("transkrypcja ogona: %d kawałków + ogon %.1f s (nagranie %.1f s), czas %.2f s, %d znaków",
             len(chunks), len(audio) / SAMPLE_RATE, total, secs, len(text))
    _CHUNK_SESSIONS.pop(msg.get("session"), None)  # sesja zakończona wynikiem
    return {
        "text": text,
        "language": lang,
        "language_probability": res["language_probability"],
        "seconds": round(secs, 2),
        "audio_seconds": round(total, 2),
        "forced_language": res["forced_language"],
        "mismatch": None,
        "corrected": (correction or {}).get("text") if (correction or {}).get("applied") else None,
        "correction": correction,
        "chunks": len(chunks),
        "tail_skipped": skip,
        "t_release": msg.get("t_release"),  # znacznik procesu głównego, odsyłany bez zmian (pomiar czekania)
    }


def _handle_transcribe(model, msg: dict, cfg: dict, log: logging.Logger, notify=None) -> dict:
    """`transcribe` z listą gotowych kawałków = koniec sesji kawałków; bez niej = dotychczasowa pełna ścieżka.
    `notify` (wysyłka zdarzenia do procesu głównego) jest używane tylko dla pliku."""
    if msg.get("chunks_text") is not None:
        return _transcribe_chunks(model, msg, cfg, log)
    return _transcribe(model, msg, cfg, log, notify=notify)


def _transcribe_error(msg: dict, e: Exception) -> dict:
    """Zdarzenie `error` po nieudanym `transcribe`. Dla pliku z menu dochodzi `source` (proces główny kończy wtedy
    zadanie pliku, a nie nagranie) i `error_kind`, gdy pliku nie dało się odczytać."""
    reply = {"event": "error", "fatal": False, "message": str(e)[:300]}
    if msg.get("file"):
        reply["source"] = "file"
        if isinstance(e, FileDecodeError):
            reply["error_kind"] = "file_decode"
    return reply


_CORRECTOR = None


def _corrector(cfg: dict):
    """Jedna instancja korektora na proces modelu (model GGUF ładowany raz, przy pierwszym użyciu)."""
    global _CORRECTOR
    if _CORRECTOR is None:
        import cts_correct

        _CORRECTOR = cts_correct.Corrector(cfg.get("correction") or {})
    return _CORRECTOR


def _vram_used_mb():
    """Zajęta pamięć karty (MB) wg nvidia-smi albo None (brak sterownika/narzędzia). Tylko do logu: przełącznik
    korekty ma zwalniać 2,4 GB, a bez liczby w logu nie widać, czy zwolnił."""
    try:
        import subprocess

        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=VRAM_QUERY_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # pythonw: bez migającej konsoli
        )
        return int(out.stdout.strip().splitlines()[0]) if out.returncode == 0 else None
    except Exception:
        return None


def _startup_correction(conn, cfg: dict, device: str, log: logging.Logger) -> None:
    """Model korekty ładujemy od razu, gdy przełącznik w trayu jest włączony (correction_on_start = stan przełącznika,
    nie [correction] enabled — ten klucz to tylko wartość startowa przełącznika), żeby pierwsze dyktowanie po
    starcie nie czekało dodatkowych ~2 s. Wynik idzie do procesu głównego jak odpowiedź na komendę `correction`:
    przy złej model_path przełącznik się cofa i jest okienko, zamiast cichego wpisu w logu. Nieudane ładowanie
    zostawia _CORRECTOR (tworzony przed backend()); wyłączenie wysłane po cofnięciu przełącznika zamyka go
    normalną ścieżką, z pomiarem VRAM i wpisem „zwolniona” — to celowe, nie pusta odpowiedź."""
    if not cfg.get("correction_on_start"):
        return
    try:
        conn.send(_set_correction(True, cfg, log, device))
    except Exception as e:
        log.warning("wstępne ładowanie modelu korekty nie powiodło się: %s", str(e)[:200])


def _set_correction(enabled: bool, cfg: dict, log: logging.Logger, device: str = "cuda") -> dict:
    """Komenda `correction` (przełącznik w trayu): włączona = model korekty w pamięci, wyłączona = zwolniony.

    Dotąd wyłączenie w trayu zostawiało model na karcie (zmierzone: 2,4 GB VRAM zajęte na nic, wideo w przeglądarce
    się cięło), a włączenie ładowało go dopiero przy pierwszym użyciu (2–3 s zwłoki na pierwszym wyniku).
    """
    global _CORRECTOR
    if enabled and device != "cuda":
        # Na CPU nie ładujemy z wyprzedzeniem (jak przy starcie): VRAM nie ma czego oszczędzać, transkrypcja na CPU
        # trwa dziesiątki sekund, więc 2–3 s ładowania przy pierwszym użyciu jest niezauważalne, a model korekty
        # zająłby ok. 2 GB RAM także wtedy, gdy przełącznik był włączony tylko na chwilę.
        log.info("korekta AI na CPU: model załaduje się przy pierwszym użyciu")
        return {"event": "correction", "enabled": True, "seconds": 0.0, "error": None, "skipped": True}
    if not enabled and _CORRECTOR is None:
        # nic do zwolnienia: bez zapytań nvidia-smi i bez mylącego wpisu „zwolniona”
        return {"event": "correction", "enabled": False, "seconds": 0.0, "error": None, "skipped": True}
    t0 = time.perf_counter()
    before = _vram_used_mb()
    error = kind = None
    if enabled:
        backend = str((cfg.get("correction") or {}).get("backend", "llama_cpp"))
        if backend not in LOCAL_CORRECTION_BACKENDS:
            error = f'[correction] backend = "{backend}" nie jest lokalny; korekta w chmurze działa tylko przez osobny przełącznik'
            kind = "other"
            log.warning("korekta lokalna nie została włączona: %s", error)
        else:
            try:
                _corrector(cfg).backend(backend)
            except Exception as e:
                error = str(e)[:300]
                kind = _correction_error_kind(e, backend)
                log.warning("ładowanie modelu korekty nie powiodło się (%s): %s", kind, error)
    elif _CORRECTOR is not None:
        try:
            _CORRECTOR.close()
        except Exception:
            log.debug("zamykanie korektora", exc_info=True)
        _CORRECTOR = None
    secs = time.perf_counter() - t0
    after = _vram_used_mb()
    log.info("korekta AI %s w %.1f s, VRAM %s -> %s MB%s", "załadowana" if enabled else "zwolniona", secs,
             before if before is not None else "?", after if after is not None else "?", " (BŁĄD)" if error else "")
    res = {"event": "correction", "enabled": bool(enabled), "seconds": round(secs, 2), "error": error}
    if error:
        res["error_kind"] = kind  # nowe pole: rodzaj błędu do zrozumiałego komunikatu; `error` zostaje dla logu
    return res


def _correction_error_kind(e: Exception, backend: str) -> str:
    """Rodzaj niepowodzenia korekty (cts_correct.error_kind); bez tej funkcji albo przy jej błędzie — ogólny."""
    try:
        from cts_correct import error_kind

        return error_kind(e, backend)
    except Exception:
        return "other"


def _partial(model, msg: dict, cfg: dict, log: logging.Logger) -> dict:
    """Podgląd na żywo: szybka transkrypcja bieżącego, niedokończonego fragmentu nagrania.

    Dostajemy bufor od ostatniego zatwierdzonego miejsca do teraz. Detektor ciszy szuka ostatniej pauzy;
    wszystko przed nią to tekst „zatwierdzony” (nie zmieni się już w podglądzie), reszta to niepewna
    końcówka. Jedno przejście modelu na cały bufor, podział po znacznikach czasu segmentów. Ustawienia
    szybkie (beam 1, bez prób z temperaturą), bo to brudnopis — czystopis robi pełna ścieżka po
    puszczeniu klawisza.
    """
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    t0 = time.perf_counter()
    audio = np.asarray(msg["audio"], dtype=np.float32)
    base = int(msg.get("base", 0))
    n = len(audio)
    allowed = [str(l) for l in (msg.get("allowed") or ("pl", "en"))]
    language = msg.get("language") if msg.get("language") in allowed else None
    if language is None:
        try:
            _l, _p, all_probs = model.detect_language(audio=audio)
            probs = dict(all_probs or [])
            language = max(allowed, key=lambda l: float(probs.get(l, 0.0)))
        except Exception:
            log.exception("detekcja języka w podglądzie")
            language = allowed[0]

    pause_samples = int(SAMPLE_RATE * float(cfg.get("live_pause_seconds", 0.5)))
    split = 0
    speech_seconds = 0.0
    try:
        # speech_pad_ms=0: fragmenty bez marginesów, więc przerwa między nimi to prawdziwa pauza.
        # Punkt zatwierdzenia leży kawałek ZA końcem mowy (w ciszy), żeby następny bufor nie zaczynał się
        # w ogonie ostatniego słowa i nie rozpoznawał go drugi raz.
        opts = VadOptions(min_silence_duration_ms=int(pause_samples * 1000 / SAMPLE_RATE), speech_pad_ms=0)
        chunks = get_speech_timestamps(audio, opts)
        speech_seconds = sum(int(c["end"]) - int(c["start"]) for c in chunks) / SAMPLE_RATE
        margin = int(0.12 * SAMPLE_RATE)
        for i, c in enumerate(chunks):
            nxt = int(chunks[i + 1]["start"]) if i + 1 < len(chunks) else n
            if nxt - int(c["end"]) >= pause_samples:
                split = min(int(c["end"]) + margin, nxt)
    except Exception:
        log.exception("detektor ciszy w podglądzie")

    prompts = cfg.get("prompts") or {}
    prompt = prompts.get(language)
    # word_timestamps: przy płynnej mowie Whisper zwraca JEDEN segment na cały bufor, więc podział po
    # segmentach nigdy by nic nie zatwierdził; dzielimy po końcach słów. Wzorzec stylu tylko przez
    # hotwords (bez initial_prompt): w jednym oknie oba kanały dublowałyby ten sam tekst w podpowiedzi,
    # a każda kopia to dodatkowa okazja do echa.
    kw = dict(
        beam_size=int(cfg.get("live_beam", 1)),
        vad_filter=False,
        condition_on_previous_text=False,
        without_timestamps=False,
        word_timestamps=True,
        hotwords=_model_prompt(cfg, language),
    )
    segs, info = model.transcribe(audio, language=language, **kw)
    segs = list(segs)
    words = [w for s in segs for w in (s.words or [])]
    raw_text = "".join(w.word for w in words).strip()
    # Bufor zaczynający się w ciszy bywa „przepisany” jako jedno słowo-halucynacja („Dziękuję.”) albo kawałek
    # wzorca. Taki wynik oznaczamy jako podejrzany: nic nie zatwierdzamy, a okno zostawia poprzedni tekst.
    # Echo = CAŁE zdanie podpowiedzi (wzorca albo listy słownika), nie podłańcuch: „to” czy pojedyncza nazwa ze
    # słownika to zwykła mowa. Log bez treści (zasada prywatności).
    full_prompt = _model_prompt(cfg, language) or ""
    prompt_sentences = {x.strip().lower().strip(" .,!?") for x in re.split(r"(?<=[.!?])\s+", full_prompt) if x.strip()}
    suspect = (speech_seconds >= 2.5 and len(words) <= 2) or (
        bool(raw_text) and raw_text.lower().strip(" .,!?") in prompt_sentences
    )
    if suspect:
        log.debug("podgląd: wynik podejrzany (%.1f s mowy, %d słów)", speech_seconds, len(words))
        return {
            "event": "partial", "seq": msg.get("seq"), "session": msg.get("session"),
            "committed": "", "committed_until": None, "tail": "", "language": language,
            "suspect": True, "seconds": round(time.perf_counter() - t0, 2),
        }
    max_window = int(SAMPLE_RATE * float(cfg.get("live_max_window_seconds", 15)))
    if split == 0 and n > max_window and words:
        # mowa bez pauz: nie pozwalamy buforowi rosnąć bez końca — zatwierdzamy wszystko starsze niż 3 s
        cutoff = n / SAMPLE_RATE - 3.0
        older = [w for w in words if w.end <= cutoff]
        if older:
            split = int(older[-1].end * SAMPLE_RATE)
    tol = 0.3  # s: słowo kończące się tuż za pauzą nadal liczymy jako zatwierdzone
    split_s = split / SAMPLE_RATE + tol if split else -1.0
    committed_words = [w for w in words if w.end <= split_s]
    tail_words = words[len(committed_words):]
    if not committed_words:
        split = 0  # punkt zatwierdzenia zostaje punktem z detektora ciszy (w pauzie), nie końcem słowa

    def _text(ws):
        txt = "".join(w.word for w in ws).strip()
        return _join_without_echo([SimpleNamespace(text=txt)], prompt, log) if txt else ""

    committed_text = _text(committed_words)
    tail_text = _text(tail_words)
    committed = committed_words
    tail = tail_words
    log.debug("podgląd: bufor %.1f s, podział %.1f s, %d+%d segmentów, %.2f s",
              n / SAMPLE_RATE, split / SAMPLE_RATE, len(committed), len(tail), time.perf_counter() - t0)
    return {
        "event": "partial",
        "seq": msg.get("seq"),
        "session": msg.get("session"),
        "committed": committed_text,
        "committed_until": (base + split) if split else None,
        "tail": tail_text,
        "language": language,
        "seconds": round(time.perf_counter() - t0, 2),
    }


def _hang_limit(msg: dict, cpu: bool = False) -> float:
    """Po ilu sekundach polecenie uznajemy za zawieszone i zrzucamy stos: dla transkrypcji przed restartem przez
    strażnika (ten sam wzór, CPU i zapas na korektę AI), dla podglądu i pliku — stałe limity."""
    import cts_watchdog

    if msg.get("cmd") != "transcribe":
        return HANG["min_seconds"]
    if msg.get("file"):
        return HANG["file_seconds"]
    copt = msg.get("correction") or {}
    extra = cts_watchdog.CORRECTION_EXTRA_SECONDS if copt.get("enabled") or copt.get("cloud") else 0.0
    base = cts_watchdog.effective_base(HANG["watchdog_seconds"]) or HANG["min_seconds"]
    return HANG["dump_fraction"] * cts_watchdog.hang_limit(_audio_seconds(msg), base, cpu, extra)


def _audio_seconds(msg: dict) -> float:
    audio = msg.get("audio")
    return (len(audio) if audio is not None else 0) / SAMPLE_RATE


def _hang_dump_path(cfg: dict) -> Path:
    return Path(cfg.get("log_dir", "logs")) / HANG_LOG_NAME


def _open_hang_dump(cfg: dict, log: logging.Logger):
    """Plik zrzutów otwierany raz na proces (dopisywanie). None = mechanizm wyłączony albo plik niedostępny."""
    if not HANG["enabled"]:
        return None
    path = _hang_dump_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # faulthandler pisze wprost do deskryptora, więc rotacja tylko przy otwarciu (start procesu modelu)
        cts_logs.rotate_if_large(path, log)
        f = open(path, "a", encoding="utf-8")
        f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} start workera pid={os.getpid()}\n")
        f.flush()
        return f
    except OSError as e:
        log.warning("nie mogę otworzyć %s, zrzut stanu przy zawieszeniu wyłączony: %s", path, e)
        return None


def _hang_arm(hang_file, msg: dict, log: logging.Logger, cpu: bool = False) -> None:
    if hang_file is None:
        return
    # Diagnostyka nie może przerwać pętli poleceń: błąd zapisu (pełny dysk) albo zły limit kończy się wpisem w logu,
    # a polecenie idzie dalej bez zrzutu.
    try:
        limit = _hang_limit(msg, cpu)
        if msg.get("cmd") == "transcribe":
            # Nagłówek tylko dla transkrypcji: podgląd idzie co 1,5 s i rozdmuchałby plik; zrzut bez nagłówka to podgląd.
            hang_file.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} polecenie transcribe, limit {limit:.0f} s\n")
            hang_file.flush()
        faulthandler.dump_traceback_later(limit, repeat=False, file=hang_file)
    except Exception as e:
        log.warning("zrzut stanu przy zawieszeniu: nie mogę uzbroić (%s)", str(e)[:200])


def _hang_cancel(hang_file) -> None:
    if hang_file is not None:
        faulthandler.cancel_dump_traceback_later()


def _drain(conn, first: dict) -> list:
    """Zbiera wszystko, co czeka w potoku. Z żądań podglądu zostaje tylko najnowsze, a gdy czeka już
    pełna transkrypcja (klawisz puszczony), podglądy są zbędne i wypadają w całości.

    Skany kawałków (`chunk_scan`) tak samo: zostaje najnowszy, a te sprzed czekającej transkrypcji wypadają.
    Na każdy wyrzucony skan odsyłamy pusty `chunk` (`dropped`), bo proces główny czeka na odpowiedź do
    każdego wysłanego skanu, zanim wyśle koniec nagrania."""
    pending = [first]
    try:
        while conn.poll():
            pending.append(conn.recv())
    except (EOFError, OSError):
        pass
    partials = [m for m in pending if m.get("cmd") == "partial"]
    others = [m for m in pending if m.get("cmd") not in ("partial", "chunk_scan")]
    if partials and not any(m.get("cmd") in ("transcribe", "quit") for m in others):
        others.append(partials[-1])
    last_final = max((i for i, m in enumerate(pending) if m.get("cmd") in ("transcribe", "quit")), default=-1)
    scans = [(i, m) for i, m in enumerate(pending) if m.get("cmd") == "chunk_scan"]
    keep = scans[-1] if scans and scans[-1][0] > last_final else None
    for i, m in scans:
        if keep is not None and i == keep[0]:
            continue
        try:
            conn.send({"event": "chunk", "session": m.get("session"), "seq": m.get("seq"), "base": m.get("base"),
                       "text": None, "until": None, "dropped": True})
        except (EOFError, OSError):
            pass
    if keep is not None:
        others.append(keep[1])
    return others


def main(conn, cfg: dict) -> None:
    for k, v in OFFLINE_ENV.items():
        os.environ.setdefault(k, v)
    log = _setup_logging(cfg)
    log.info("start workera pid=%s model=%s", os.getpid(), cfg.get("model_key"))
    SPLIT.update({
        "enabled": bool(cfg.get("split_on_pauses", True)),
        "max_seconds": float(cfg.get("split_max_seconds", 28.0)),
        "min_pause_ms": int(cfg.get("split_min_pause_ms", 300)),
        "late_window_seconds": float(cfg.get("split_late_window_seconds", 12.0)),
    })
    FILTER.update({
        "enabled": bool(cfg.get("hallucination_filter", True)),
        "trim_tail": bool(cfg.get("trim_tail", True)),
    })
    CHUNKS.update({
        "pause_seconds": float(cfg.get("live_chunk_pause_seconds", 0.7)),
        "min_chunk_seconds": float(cfg.get("live_min_chunk_seconds", 10.0)),
    })
    HANG["enabled"] = bool(cfg.get("hang_dump", True))
    import cts_watchdog

    HANG["watchdog_seconds"] = cts_watchdog.parse_seconds(cfg.get("watchdog_seconds", HANG["watchdog_seconds"]))
    loaded: list[str] = []
    try:
        loaded = _preload_cuda_dlls(log)
    except Exception:
        log.exception("preload CUDA")
    try:
        from faster_whisper import WhisperModel
    except Exception as e:
        log.exception("import faster_whisper")
        conn.send({"event": "error", "fatal": True, "message": f"import faster_whisper: {e}"})
        os._exit(1)

    model, device, ctype, load_s = _load_with_fallback(WhisperModel, cfg, conn, log, loaded)
    if model is None:
        os._exit(1)
    conn.send({
        "event": "ready", "model": cfg.get("model_key"), "device": device, "compute_type": ctype,
        "load_seconds": round(load_s, 1), "pid": os.getpid(),
    })
    _startup_correction(conn, cfg, device, log)

    hang_file = _open_hang_dump(cfg, log)
    queue: list = []
    while True:
        if not queue:
            _hang_cancel(hang_file)  # czekanie na polecenie to nie zawieszenie
            try:
                queue = _drain(conn, conn.recv())
            except (EOFError, OSError):
                log.info("potok zamknięty (proces główny zakończony), kończę")
                break
        msg = queue.pop(0)
        cmd = msg.get("cmd")
        _hang_arm(hang_file, msg, log, cpu=device == "cpu")  # kolejne uzbrojenie zastępuje poprzednie
        if cmd == "quit":
            if _CORRECTOR is not None:
                try:
                    _CORRECTOR.close()
                except Exception:
                    log.debug("zamykanie korektora", exc_info=True)
            break
        if cmd == "partial":
            try:
                reply = _partial(model, msg, cfg, log)
                if reply.get("seconds", 0.0) > PARTIAL_SLOW_SECONDS:
                    log.info("podgląd: %.1f s (bufor %.1f s)", reply["seconds"], _audio_seconds(msg))
                conn.send(reply)
            except Exception as e:
                log.warning("podgląd nie powiódł się: %s", str(e)[:200])
                conn.send({"event": "partial", "seq": msg.get("seq"), "session": msg.get("session"),
                           "error": str(e)[:200]})
            continue
        if cmd == "chunk_scan":
            try:
                conn.send(_chunk_scan(model, msg, cfg, log))
            except Exception as e:
                # Błąd kawałka kończy sesję kawałków w procesie głównym; całe nagranie pójdzie potem pełną
                # ścieżką, która ma własne przejście na CPU przy błędzie CUDA.
                log.warning("skan kawałka nie powiódł się: %s", str(e)[:200])
                conn.send({"event": "chunk", "seq": msg.get("seq"), "session": msg.get("session"),
                           "base": msg.get("base"), "text": None, "until": None, "error": str(e)[:200]})
            continue
        if cmd == "correction":
            try:
                conn.send(_set_correction(bool(msg.get("enabled")), cfg, log, device))
            except Exception as e:
                log.warning("komenda correction nie powiodła się: %s", str(e)[:200])
                conn.send({"event": "correction", "enabled": bool(msg.get("enabled")), "seconds": 0.0, "error": str(e)[:300],
                           "error_kind": "other"})
            continue
        if cmd != "transcribe":
            continue
        try:
            result = _handle_transcribe(model, msg, cfg, log, notify=conn.send)
            result["device"] = device
            conn.send({"event": "result", **result})
        except Exception as e:
            if device == "cuda" and _is_cuda_error(e):
                log.warning("błąd CUDA w trakcie transkrypcji (%s), przechodzę na CPU", str(e)[:200])
                conn.send({"event": "fallback", "message": str(e)[:300]})
                try:
                    # Starego modelu celowo nie usuwamy (destruktor CTranslate2 na GPU bywa niestabilny);
                    # zwolnienie VRAM = "Zwolnij GPU" w tray, czyli koniec tego procesu.
                    model, device, ctype, _ = _load_device(WhisperModel, cfg, "cpu", log)
                    # to samo polecenie jeszcze raz, ale na CPU: limit zrzutu od nowa i dłuższy, inaczej fałszywy zrzut
                    _hang_arm(hang_file, msg, log, cpu=True)
                    result = _handle_transcribe(model, msg, cfg, log, notify=conn.send)
                    result["device"] = device
                    conn.send({"event": "result", **result})
                    continue
                except Exception as e2:
                    e = e2
            log.exception("transkrypcja nie powiodła się")
            conn.send(_transcribe_error(msg, e))

    _hang_cancel(hang_file)
    log.info("koniec workera")
    os._exit(0)  # pomijamy destruktory CTranslate2/CUDA (znane natywne crashe przy zwalnianiu modelu)
