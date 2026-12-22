"""Warstwa korekty AI dla ClicktoSpeak: interpunkcja, wielkie litery, oczywiste przesłyszenia.

Zasady:
- domyślnie WYŁĄCZNIE lokalnie: model GGUF ładowany w tym procesie przez llama.cpp (bez serwera,
  bez sieci) albo lokalna Ollama na 127.0.0.1; chmura (Anthropic) tylko po jawnym włączeniu w trayu;
- model dostaje twardy zakaz zmieniania treści i stylu, a wynik przechodzi przez bezpiecznik: jeśli
  różni się od oryginału bardziej niż o ustalony próg słów, korekta jest ODRZUCANA i wraca surowy
  tekst Whispera (zdarzenie trafia do logu); dzięki temu mały model nie „przeredaguje” wypowiedzi;
- oryginał zawsze wraca razem z poprawką, więc użytkownik może go podejrzeć w okienku.
"""
from __future__ import annotations

import difflib
import logging
import os
import re
import time
import unicodedata
from pathlib import Path

log = logging.getLogger("cts.correct")

LANG_NAMES = {"pl": "polskim", "en": "angielskim"}

SYSTEM_PROMPT = """Jesteś korektorem transkrypcji dyktowania. Dostajesz surowy tekst rozpoznany z mowy.
Popraw WYŁĄCZNIE:
1. interpunkcję (kropki, przecinki, pytajniki) i wielkie litery na początku zdań oraz w nazwach własnych,
2. oczywiste przesłyszenia: słowo, które w tym miejscu nie ma sensu, a brzmi podobnie do słowa, które ma sens,
3. ewidentne zacięcia typu „to to”, „the the”.
NIE WOLNO: zmieniać treści, stylu, kolejności ani doboru słów; usuwać wtrąceń („no wiesz”, „you know”) ani
powtórzeń stylistycznych; skracać, streszczać, dopowiadać, tłumaczyć na inny język ani odpowiadać na treść.
Tekst mieszany polsko-angielski zostaje mieszany. Zwróć TYLKO poprawiony tekst, bez komentarzy, cudzysłowów
i oznaczeń. Jeśli nie ma czego poprawiać, zwróć tekst bez zmian."""

_WORD = re.compile(r"\w+", re.UNICODE)
_APOSTROPHES = re.compile(r"[’'`´]")


def _norm_words(text: str) -> list[str]:
    """Słowa bez interpunkcji i wielkości liter; apostrofy sklejamy (its == it's), żeby poprawka
    kontrakcji nie liczyła się jako zmiana treści."""
    text = unicodedata.normalize("NFC", text).lower()
    text = _APOSTROPHES.sub("", text)
    return _WORD.findall(text)


def change_ratio(original: str, corrected: str) -> float:
    """Udział słów zmienionych (0 = identyczne po zdjęciu interpunkcji i wielkości liter)."""
    a, b = _norm_words(original), _norm_words(corrected)
    if not a:
        return 0.0 if not b else 1.0
    return 1.0 - difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _clean_output(text: str) -> str:
    t = text.strip()
    # modele lubią opakować odpowiedź w cudzysłów albo poprzedzić etykietą
    t = re.sub(r"^(poprawiony tekst|corrected text|tekst)\s*:\s*", "", t, flags=re.IGNORECASE)
    if len(t) >= 2 and t[0] in "\"„«'" and t[-1] in "\"”»'":
        t = t[1:-1].strip()
    return t


def cpu_threads(value) -> int:
    """Wątki CPU dla llama.cpp: wartość > 0 = dokładnie ona; 0 = auto (połowa wątków logicznych, co najmniej 1).
    Ta sama reguła co cts_worker.cpu_threads (Whisper); osobna kopia, żeby moduł korekty nie zależał od procesu modelu."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else max(1, (os.cpu_count() or 2) // 2)


class CorrectionError(RuntimeError):
    """Niepowodzenie korekty z rodzajem (`kind`, jeden z KINDS), po którym proces główny dobiera zrozumiały komunikat."""

    def __init__(self, message: str, kind: str | None = None):
        super().__init__(message)
        self.kind = kind


# ----------------------------------------------------------------------------- rodzaj niepowodzenia
#
# Użytkownik dostaje jedno zrozumiałe zdanie (cts_i18n: correction_err.<rodzaj>), a szczegół techniczny (typ wyjątku,
# kod, próby n_gpu_layers) zostaje w logu. Przypadek, od którego to się zaczęło: kolo llama-cpp-python zbudowane
# z AVX-512 na procesorze bez AVX-512 kończy ładowanie kodem STATUS_ILLEGAL_INSTRUCTION, a Python zgłasza to jako
# OSError „[WinError -1073741795] Windows Error 0xc000001d”.

KIND_NOT_INSTALLED = "not_installed"  # biblioteki korekty nie ma w .venv
KIND_NO_MODEL = "no_model"  # brak pliku modelu GGUF
KIND_CANT_RUN = "cant_run"  # biblioteka jest, ale nie daje się załadować albo uruchomić na tym komputerze
KIND_VRAM = "vram"  # za mało pamięci karty
KIND_CLOUD_NOT_INSTALLED = "cloud_not_installed"  # brak pakietu anthropic
KIND_NO_KEY = "no_key"  # brak pliku z kluczem API
KIND_REFUSED = "refused"  # usługa odmówiła (klucz, uprawnienia, limit, odmowa modelu)
KIND_NETWORK = "network"  # brak połączenia z usługą
KIND_OTHER = "other"
KINDS = (KIND_NOT_INSTALLED, KIND_NO_MODEL, KIND_CANT_RUN, KIND_VRAM, KIND_CLOUD_NOT_INSTALLED, KIND_NO_KEY,
         KIND_REFUSED, KIND_NETWORK, KIND_OTHER)

WINERROR_ILLEGAL_INSTRUCTION = -1073741795  # 0xC000001D: instrukcja procesora, której ten procesor nie ma
# Fragmenty komunikatów llama.cpp/CUDA przy braku pamięci karty (porównanie bez wielkości liter).
_VRAM_HINTS = ("out of memory", "cudamalloc", "failed to allocate", "outofdevicememory", "insufficient memory")
# Fragmenty komunikatów przy nieudanym ładowaniu bibliotek DLL (llama_cpp opakowuje je w RuntimeError).
_LOAD_HINTS = ("winerror", "failed to load shared library", "could not find module", ".dll", "0xc000")
# Nazwy klas wyjątków pakietu anthropic (bez importu pakietu: może go nie być).
_NETWORK_NAMES = ("APIConnectionError", "APITimeoutError", "ConnectionError", "TimeoutError", "URLError")
_REFUSED_NAMES = ("APIStatusError", "AuthenticationError", "PermissionDeniedError", "RateLimitError",
                  "BadRequestError", "NotFoundError", "InternalServerError", "OverloadedError")


def _class_names(exc: BaseException) -> set[str]:
    return {c.__name__ for c in type(exc).__mro__}


def _local_kind(exc: BaseException) -> str:
    text = str(exc).lower()
    if isinstance(exc, ImportError):
        return KIND_NOT_INSTALLED
    if isinstance(exc, FileNotFoundError):
        return KIND_NO_MODEL
    if isinstance(exc, MemoryError) or any(h in text for h in _VRAM_HINTS):
        return KIND_VRAM
    if isinstance(exc, OSError) or any(h in text for h in _LOAD_HINTS):
        return KIND_CANT_RUN
    return KIND_OTHER


def _cloud_kind(exc: BaseException) -> str:
    names = _class_names(exc)
    if isinstance(exc, ImportError):
        return KIND_CLOUD_NOT_INSTALLED
    if isinstance(exc, FileNotFoundError):
        return KIND_NO_KEY
    if names & set(_NETWORK_NAMES) or isinstance(exc, (ConnectionError, TimeoutError)):
        return KIND_NETWORK
    if names & set(_REFUSED_NAMES):
        return KIND_REFUSED
    return KIND_OTHER


def error_kind(exc: BaseException, backend: str = "llama_cpp") -> str:
    """Rodzaj niepowodzenia korekty (jeden z KINDS) dla danego backendu.

    CorrectionError z rodzajem ustawionym w miejscu zgłoszenia wygrywa; bez rodzaju liczy się przyczyna (__cause__).
    Ollama (osobny serwer użytkownika) ma zawsze rodzaj ogólny."""
    kind = getattr(exc, "kind", None)
    if kind in KINDS:
        return kind
    if isinstance(exc, CorrectionError) and exc.__cause__ is not None:
        exc = exc.__cause__
    if backend == "anthropic":
        return _cloud_kind(exc)
    if backend == "llama_cpp":
        return _local_kind(exc)
    return KIND_OTHER


def describe(exc: BaseException) -> str:
    """Szczegół do logu: typ wyjątku, kod Windows (jeśli jest) i treść; bez tekstu dyktowania."""
    code = getattr(exc, "winerror", None)
    return f"{type(exc).__name__}{f' winerror={code}' if code is not None else ''}: {str(exc)[:200]}"


# ----------------------------------------------------------------------------- przeszczep korekty
#
# Model TYLKO proponuje. Z jego odpowiedzi przejmujemy wyłącznie: interpunkcję, wielkość liter,
# zamianę pojedynczego słowa na podobnie brzmiące (przesłyszenie, literówka, znak diakrytyczny)
# i usunięcie zacięcia (to samo słowo dwa razy pod rząd). Wszystko inne — przeredagowania, usunięte
# lub dodane słowa — cofamy do oryginału. Dzięki temu treść i styl są chronione algorytmicznie,
# a nie obietnicą w prompcie.

_TOKEN = re.compile(r"^(\W*)(.*?)(\W*)$", re.UNICODE | re.DOTALL)
WORD_SIMILARITY = 0.75  # próg podobieństwa, od którego zamianę słowa uznajemy za poprawkę przesłyszenia


def _tokens(text: str) -> list[tuple[str, str, str, str]]:
    """[(interpunkcja_przed, słowo, interpunkcja_po, klucz_porównania)] dla każdego tokenu po spacjach."""
    out = []
    for raw in text.split():
        m = _TOKEN.match(raw)
        lead, core, trail = (m.group(1), m.group(2), m.group(3)) if m else ("", raw, "")
        key = _APOSTROPHES.sub("", unicodedata.normalize("NFC", core).lower())
        out.append((lead, core, trail, key))
    return out


def _similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if len(a) <= 3 and len(b) <= 3:
        return a[0] == b[0] and difflib.SequenceMatcher(None, a, b).ratio() >= 0.5
    return difflib.SequenceMatcher(None, a, b).ratio() >= WORD_SIMILARITY


def merge_correction(original: str, proposed: str) -> tuple[str, dict]:
    """Składa tekst z oryginalnych słów i interpunkcji/wielkości liter z propozycji modelu.

    Zwraca (tekst, statystyki): accepted_subs (przyjęte zamiany słów), reverted (cofnięte zmiany słów),
    stutters (usunięte zacięcia), dropped_inserts (odrzucone dopisane słowa).
    """
    o, p = _tokens(original), _tokens(proposed)
    if not o:
        return original, {}
    if not p:
        return original, {"reverted": len(o)}
    sm = difflib.SequenceMatcher(None, [t[3] for t in o], [t[3] for t in p], autojunk=False)
    out: list[str] = []
    out_orig_trail: list[str] = []  # interpunkcja, jaką dany token miał w ORYGINALE (do cofania sztucznych kropek)
    st = {"accepted_subs": 0, "reverted": 0, "stutters": 0, "dropped_inserts": 0}

    restored_last = [False]  # czy ostatni wyemitowany token to przywrócone słowo oryginału

    def emit(lead, core, trail, orig_trail="", restored=False):
        out.append(f"{lead}{core}{trail}")
        out_orig_trail.append(orig_trail)
        restored_last[0] = restored

    def case_after_restore(core, orig_core):
        """Model zaczął tu nowe zdanie wielką literą, ale przed chwilą przywróciliśmy słowo, które w oryginale
        zdanie kontynuuje („but Also,”) — wracamy do małej litery z oryginału."""
        if restored_last[0] and core[:1].isupper() and orig_core[:1].islower() and out and out[-1][-1] not in ".!?":
            return core[:1].lower() + core[1:]
        return core

    def unsplit():
        """Model zakończył zdanie tam, gdzie oryginał biegnie dalej (bo wyciął/przerobił następne słowa).
        Skoro przywracamy te słowa, zdejmujemy z poprzedniego tokenu kropkę, której w oryginale nie było."""
        if out and out[-1] and out[-1][-1] in ".!?" and out[-1][-1] not in out_orig_trail[-1]:
            out[-1] = out[-1].rstrip(".!?")

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                lead, core, trail, _ = p[j1 + k]
                core = case_after_restore(core, o[i1 + k][1])
                emit(lead, core, trail, o[i1 + k][2])  # to samo słowo (poza wielkością liter/apostrofem): wersja modelu
        elif tag == "replace":
            if (i2 - i1) == (j2 - j1) and all(_similar(o[i1 + k][3], p[j1 + k][3]) for k in range(i2 - i1)):
                for k in range(i2 - i1):
                    lead, core, trail, _ = p[j1 + k]
                    core = case_after_restore(core, o[i1 + k][1])
                    emit(lead, core, trail, o[i1 + k][2])
                    st["accepted_subs"] += 1
            else:
                # przeredagowanie: wracają oryginalne słowa; z modelu zostaje tylko interpunkcja na brzegach bloku
                unsplit()
                for k in range(i1, i2):
                    lead, core, trail, _ = o[k]
                    if k == i1:
                        lead = p[j1][0] or lead
                    if k == i2 - 1:
                        trail = p[j2 - 1][2] or trail
                    emit(lead, core, trail, o[k][2], restored=True)
                st["reverted"] += i2 - i1
        elif tag == "delete":
            prev_key = o[i1 - 1][3] if i1 > 0 else None
            restored = False
            for k in range(i1, i2):
                if o[k][3] and o[k][3] == prev_key:
                    st["stutters"] += 1  # zacięcie: to samo słowo jeszcze raz
                    continue
                if not restored:
                    unsplit()
                    restored = True
                lead, core, trail, key = o[k]
                emit(lead, core, trail, trail, restored=True)
                st["reverted"] += 1
                prev_key = key
        elif tag == "insert":
            for k in range(j1, j2):
                lead, core, trail, key = p[k]
                if not key and (lead or trail):
                    emit(lead, core, trail, "")  # samodzielna interpunkcja (np. myślnik) jest w porządku
                else:
                    st["dropped_inserts"] += 1
    text = " ".join(out)
    text = re.sub(r"\s+([,.;:!?…])", r"\1", text)
    return text.strip(), st


# ----------------------------------------------------------------------------- backendy


class LlamaCppBackend:
    """Model GGUF w tym procesie (llama-cpp-python). Zero sieci, zero serwera."""

    name = "llama_cpp"

    def __init__(self, cfg: dict):
        try:
            from llama_cpp import Llama
        except ImportError as e:
            raise CorrectionError(
                "pakiet llama-cpp-python nie jest zainstalowany w .venv (uruchom scripts\\install-correction.ps1)",
                KIND_NOT_INSTALLED,
            ) from e
        except Exception as e:  # pakiet jest, ale jego biblioteki DLL nie dają się załadować (OSError, RuntimeError)
            log.warning("import llama_cpp nie powiódł się: %s", describe(e))
            raise CorrectionError(f"import llama_cpp nie powiódł się: {describe(e)}", KIND_CANT_RUN) from e
        path = Path(os.path.expandvars(str(cfg.get("model_path", "")))).expanduser()
        if not path.is_absolute():
            path = Path(__file__).resolve().parent / path
        if not path.exists():
            raise CorrectionError(f"brak pliku modelu korekty: {path} (uruchom scripts\\install-correction.ps1)",
                                  KIND_NO_MODEL)
        self.path = path
        n_ctx = int(cfg.get("n_ctx", 4096))
        attempts = [int(cfg.get("n_gpu_layers", -1)), 20, 0]  # pełne GPU -> część warstw -> CPU
        last: Exception | None = None
        for n_gpu in attempts:
            try:
                t0 = time.perf_counter()
                self.llm = Llama(model_path=str(path), n_gpu_layers=n_gpu, n_ctx=n_ctx, verbose=False,
                                 n_threads=cpu_threads(cfg.get("cpu_threads", 0)))
                self.n_gpu_layers = n_gpu
                log.info("model korekty załadowany: %s, n_gpu_layers=%s, %.1f s", path.name, n_gpu, time.perf_counter() - t0)
                return
            except Exception as e:  # np. brak VRAM
                last = e
                log.warning("ładowanie modelu korekty (n_gpu_layers=%s) nie powiodło się: %s", n_gpu, describe(e))
        assert last is not None
        raise CorrectionError(f"nie udało się załadować modelu korekty: {describe(last)}", _local_kind(last)) from last

    def complete(self, system: str, user: str, max_tokens: int, timeout: float) -> str:
        out = self.llm.create_chat_completion(
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.0, top_p=1.0, max_tokens=max_tokens, repeat_penalty=1.0,
        )
        return out["choices"][0]["message"]["content"] or ""

    def close(self) -> None:
        try:
            close = getattr(self.llm, "close", None)
            if close:
                close()
        except Exception:
            log.debug("llama close", exc_info=True)
        self.llm = None


class OllamaBackend:
    """Lokalny serwer Ollama (127.0.0.1). Wymaga osobnej instalacji Ollamy przez użytkownika."""

    name = "ollama"

    def __init__(self, cfg: dict):
        self.url = str(cfg.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
        self.model = str(cfg.get("ollama_model", "qwen2.5:3b"))
        host = re.sub(r"^https?://", "", self.url).split("/")[0].split(":")[0]
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise CorrectionError(f"adres Ollamy musi być lokalny (127.0.0.1), a jest: {self.url}")

    def complete(self, system: str, user: str, max_tokens: int, timeout: float) -> str:
        import json
        import urllib.request

        body = json.dumps({
            "model": self.model, "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0.0, "num_predict": max_tokens},
        }).encode("utf-8")
        req = urllib.request.Request(self.url + "/api/chat", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return (data.get("message") or {}).get("content") or ""

    def close(self) -> None:
        pass


class AnthropicBackend:
    """CHMURA — tekst transkrypcji opuszcza komputer. Tylko po jawnym włączeniu w trayu."""

    name = "anthropic"

    def __init__(self, cfg: dict):
        try:
            import anthropic
        except ImportError as e:
            raise CorrectionError(
                "pakiet anthropic nie jest zainstalowany w .venv (scripts\\install-correction.ps1 -Cloud)",
                KIND_CLOUD_NOT_INSTALLED,
            ) from e
        key_file = Path(os.path.expandvars(str(cfg.get("anthropic_api_key_file", "secrets\\anthropic.key")))).expanduser()
        if not key_file.is_absolute():
            key_file = Path(__file__).resolve().parent / key_file
        if not key_file.exists():
            raise CorrectionError(f"brak pliku z kluczem API: {key_file}", KIND_NO_KEY)
        api_key = key_file.read_text(encoding="utf-8").strip()
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=1)
        self.model = str(cfg.get("cloud_model", "claude-opus-5-5"))

    def complete(self, system: str, user: str, max_tokens: int, timeout: float) -> str:
        # Opus 5.5: myślenie zawsze włączone, głębokość przez effort; zadanie jest proste -> low.
        # fallbacks="default": przy odmowie klasyfikatora serwer ponawia na modelu zapasowym.
        resp = self.client.beta.messages.with_options(timeout=timeout).create(
            model=self.model,
            max_tokens=max(256, max_tokens),
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low"},
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        if resp.stop_reason == "refusal":
            raise CorrectionError("model w chmurze odmówił (stop_reason=refusal)", KIND_REFUSED)
        return "".join(block.text for block in resp.content if block.type == "text")

    def close(self) -> None:
        pass


BACKENDS = {"llama_cpp": LlamaCppBackend, "ollama": OllamaBackend, "anthropic": AnthropicBackend}
# Zwykły przełącznik korekty („model lokalny”) może wybrać tylko te backendy. Wpis `[correction] backend = "anthropic"`
# w config.toml wysyłałby tekst do chmury bez ostrzeżenia i bez statusu CLOUD, i przetrwałby restart; chmura ma
# działać wyłącznie przez swój osobny przełącznik, który nie jest zapamiętywany.
LOCAL_BACKENDS = ("llama_cpp", "ollama")
CLOUD_BACKEND = "anthropic"


def local_backend_name(cfg: dict) -> str:
    """Backend dla przełącznika korekty lokalnej z `[correction] backend`; inny niż lokalny -> CorrectionError."""
    name = str(cfg.get("backend", "llama_cpp"))
    if name not in LOCAL_BACKENDS:
        raise CorrectionError(f'[correction] backend = "{name}" nie jest lokalny (dozwolone: {", ".join(LOCAL_BACKENDS)}); '
                              "korekta w chmurze działa tylko przez osobny przełącznik", KIND_OTHER)
    return name


# ----------------------------------------------------------------------------- korektor


class Corrector:
    """Trzyma załadowany backend i stosuje bezpiecznik. Jedna instancja na proces modelu."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._backends: dict[str, object] = {}

    def backend(self, name: str):
        if name not in BACKENDS:
            raise CorrectionError(f"nieznany backend korekty: {name}")
        if name not in self._backends:
            self._backends[name] = BACKENDS[name](self.cfg)
        return self._backends[name]

    def close(self) -> None:
        for b in self._backends.values():
            try:
                b.close()
            except Exception:
                log.debug("close backend", exc_info=True)
        self._backends.clear()

    def correct(self, text: str, language: str | None, cloud: bool = False) -> dict:
        """Zwraca {applied, text, backend, seconds, reason, change}. Przy błędzie applied=False i surowy tekst.

        Długie wypowiedzi dzielimy na porcje po ok. chunk_words słów (model ma 4096 tokenów kontekstu,
        a bardzo długie dyktowanie by go przepełniło); każda porcja jest poprawiana i przeszczepiana osobno.
        """
        t0 = time.perf_counter()
        if cloud:
            name = CLOUD_BACKEND
        else:
            try:
                name = local_backend_name(self.cfg)
            except CorrectionError as e:
                log.warning("korekta lokalna pominięta: %s", e)
                return {"applied": False, "text": text, "backend": "", "seconds": 0.0, "reason": f"błąd: {str(e)[:120]}",
                        "change": 0.0, "error_kind": KIND_OTHER}
        chunk_words = int(self.cfg.get("chunk_words", 160))
        tokens = text.split()
        if len(tokens) > chunk_words * 1.3:
            n = -(-len(tokens) // chunk_words)  # liczba porcji (sufit)
            size = -(-len(tokens) // n)
            parts, applied_any, stats = [], False, []
            for i in range(0, len(tokens), size):
                r = self._correct_one(" ".join(tokens[i:i + size]), language, name)
                parts.append(r["text"])
                applied_any |= bool(r["applied"])
                stats.append(r.get("reason", ""))
            out = " ".join(parts)
            return {"applied": applied_any, "text": out if applied_any else text, "backend": name,
                    "seconds": round(time.perf_counter() - t0, 2), "reason": f"{n} porcji: " + ", ".join(stats),
                    "change": round(change_ratio(text, out), 3)}
        return self._correct_one(text, language, name)

    def _correct_one(self, text: str, language: str | None, name: str) -> dict:
        t0 = time.perf_counter()
        words = len(_norm_words(text))
        if words < int(self.cfg.get("min_words", 3)):
            return {"applied": False, "text": text, "backend": name, "seconds": 0.0, "reason": "za krótkie", "change": 0.0}
        lang_hint = LANG_NAMES.get(language or "", "polskim lub angielskim")
        user = f"Tekst jest w języku {lang_hint}. Popraw go zgodnie z zasadami i zwróć tylko tekst:\n\n{text}"
        max_tokens = int(words * 2.5) + 64
        try:
            be = self.backend(name)
            raw = be.complete(SYSTEM_PROMPT, user, max_tokens, float(self.cfg.get("timeout_seconds", 8)))
        except Exception as e:
            kind = error_kind(e, name)
            log.warning("korekta (%s) nie powiodła się (%s): %s", name, kind, describe(e))
            # error_kind: proces główny pokazuje zamiast `reason` zrozumiałe zdanie (cts_i18n), reason zostaje dla logu
            return {"applied": False, "text": text, "backend": name, "seconds": round(time.perf_counter() - t0, 2),
                    "reason": f"błąd: {str(e)[:120]}", "change": 0.0, "error_kind": kind}
        out = _clean_output(raw)
        secs = time.perf_counter() - t0
        if not out:
            return {"applied": False, "text": text, "backend": name, "seconds": round(secs, 2), "reason": "pusta odpowiedź", "change": 0.0}
        # Krok 1: propozycja, która przepisuje tekst od nowa, jest odrzucana w całości — nie ufamy wtedy nawet
        # jej interpunkcji. Krok 2: w zasadzie wierna propozycja przechodzi przez przeszczep, który z niej zostawia
        # tylko interpunkcję, wielkie litery, podobne słowa i usunięte zacięcia.
        max_change = float(self.cfg.get("max_change", 0.15))
        proposed_change = change_ratio(text, out)
        len_ratio = len(out) / max(1, len(text))
        if proposed_change > max_change or not (0.5 <= len_ratio <= 2.0):
            log.warning("korekta ODRZUCONA (%s): propozycja zmieniała %.0f%% słów (próg %.0f%%), długość x%.2f",
                        name, proposed_change * 100, max_change * 100, len_ratio)
            return {"applied": False, "text": text, "backend": name, "seconds": round(secs, 2),
                    "reason": f"odrzucona: zmiana {proposed_change:.0%}", "change": round(proposed_change, 3)}
        out, st = merge_correction(text, out)
        if st.get("reverted") or st.get("dropped_inserts"):
            log.info("korekta: cofnięto %d zmian słów i %d dopisków modelu (propozycja zmieniała %.0f%% słów)",
                     st.get("reverted", 0), st.get("dropped_inserts", 0), proposed_change * 100)
        change = change_ratio(text, out)
        if out == text:
            return {"applied": False, "text": text, "backend": name, "seconds": round(secs, 2), "reason": "bez zmian", "change": 0.0}
        log.info("korekta (%s): %.2f s, zmiana słów %.0f%% (zamiany %d, zacięcia %d), %d -> %d znaków",
                 name, secs, change * 100, st.get("accepted_subs", 0), st.get("stutters", 0), len(text), len(out))
        return {"applied": True, "text": out, "backend": name, "seconds": round(secs, 2), "reason": "ok", "change": round(change, 3),
                "stats": st}
