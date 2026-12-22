"""Konfiguracja ClicktoSpeak: config.toml, stan runtime (state.json), lokalizacja modeli.

Nic tutaj nie łączy się z siecią. Modele są szukane wyłącznie w lokalnym cache Hugging Face
albo pod ścieżką podaną wprost w [model.paths].
"""
from __future__ import annotations

import json
import logging
import os
import threading
import tomllib
from pathlib import Path

import cts_i18n as I18N
import cts_idle
import cts_mediapause
import cts_micguard

log = logging.getLogger("cts.config")

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.toml"
EXAMPLE_PATH = APP_DIR / "config.example.toml"
STATE_PATH = APP_DIR / "state.json"
LOG_DIR = APP_DIR / "logs"
LEGACY_MEDIA_PAUSE = "media_pause"  # dawny klucz sygnału dla zewnętrznego narzędzia: pomijany przy odczycie
# state.json zapisują dwa wątki: główny (ustawienia) i wątek pauzy multimediów (głośność sprzed ściszenia).
_STATE_LOCK = threading.Lock()

# Kody klawiszy (Virtual-Key) dopuszczone jako klawisz push-to-talk.
VK_CODES = {
    "right_ctrl": 0xA3,
    "left_ctrl": 0xA2,
    "right_shift": 0xA1,
    "left_shift": 0xA0,
    "right_alt": 0xA5,
    "left_alt": 0xA4,
    "caps_lock": 0x14,
    "menu": 0x5D,  # klawisz menu kontekstowego (obok prawego Alt)
    "scroll_lock": 0x91,
    "pause": 0x13,
    "print_screen": 0x2C,
    "insert": 0x2D,
    **{f"f{n}": 0x70 + n - 1 for n in range(13, 25)},  # F13..F24 = 0x7C..0x87
}
# Pola [hotkey] z klawiszami: główny (język z menu tray), wymuszony polski, wymuszony angielski.
HOTKEY_FIELDS = ("key", "key_pl", "key_en")
HOTKEY_LANGS = {"key": None, "key_pl": "pl", "key_en": "en"}
# Klawisze potrzebne do pisania: dozwolone (celowo: użytkownik wybiera swobodnie), ale z ostrzeżeniem w panelu, bo
# program połyka swój klawisz i ten przestaje działać w innych programach, dopóki przypisanie nie zostanie zmienione.
# Litery A–Z, cyfry (górny rząd i blok numeryczny), spacja, Enter, Backspace, Tab, strzałki.
TYPING_VKS = frozenset([*range(0x41, 0x5B), *range(0x30, 0x3A), *range(0x60, 0x6A),
                        0x20, 0x0D, 0x08, 0x09, 0x25, 0x26, 0x27, 0x28])
# Niedostępne: Esc zamyka okno przechwycenia i okna programu; połknięty odciąłby użytkownika od naprawy.
BLOCKED_VKS = frozenset([0x1B])
# Prawy Alt = AltGr na układach takich jak polski: połknięty wyłącza wpisywanie znaków z ogonkami (osobne ostrzeżenie).
ALTGR_VK = 0xA5
# Klawisze modyfikujące (Shift, Ctrl, Alt, Windows; ogólne i lewy/prawy): dozwolone, z ostrzeżeniem w panelu.
MODIFIER_VKS = frozenset([0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C])

DEFAULTS: dict = {
    "hotkey": {
        "key": "right_ctrl",
        "key_pl": "",
        "key_en": "menu",
        "tap_lock_seconds": 0.4,
        "max_recording_seconds": 600,
        "min_recording_seconds": 0.3,
    },
    "audio": {
        "device": "default",
        "sample_rate": 16000,
        "mic_guard": False,
        "mic_guard_level": 95,
        "media_pause_mic": False,
        "media_pause_dictation": True,
        "media_pause_other": False,
        "media_pause_fade": True,
        "media_pause_other_delay": cts_mediapause.OTHER_START_S,
        "media_pause_ignored_apps": list(cts_mediapause.DEFAULT_IGNORED_APPS),
        "media_pause_sources": list(cts_mediapause.SOURCE_ALLOWLIST),
    },
    "model": {
        "default": "large-v3",
        "default_cpu": "large-v3-turbo",
        "device": "auto",
        "compute_type_cuda": "auto",
        "compute_type_cpu": "auto",
        "cpu_threads": 0,
        "beam_size": 5,
        "vad_filter": True,
        "context": False,
        "split_on_pauses": True,
        "split_max_seconds": 28.0,
        "split_min_pause_ms": 300,
        "split_late_window_seconds": 12.0,
        "hallucination_filter": True,
        "trim_tail": True,
        "unload_after_minutes": 0,
        "watchdog_seconds": 45,
        "hang_dump": True,
        "hf_hub_dir": "~/.cache/huggingface/hub",
        "repos": {
            "large-v3": "Systran/faster-whisper-large-v3",
            "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        },
        "paths": {},
    },
    "language": {
        "mode": "auto",
        "allowed": ["pl", "en"],
        "cross_check": True,
        "mismatch_warning": False,
        "vocabulary_file": "vocabulary.txt",
        "prompt": {
            "pl": "Dobrze. Wyjaśnię to teraz krótko. To jest proste, naprawdę. Masz teraz chwilę? Tak, oczywiście. Nie ma problemu.",
            "en": "Okay. Let me explain this briefly. It is simple, really. Do you have a moment? Yes, of course. No problem.",
        },
    },
    "ui": {
        "history_size": 5,
        "window_width": 640,
        "window_height": 280,
        "quick_add": False,
        "pulse_processing": True,
        "language": "en",
    },
    "privacy": {"clipboard_history": False, "keep_last_recording": False},
    "live": {
        "enabled": True,
        "mode": "chunks",
        "tick_seconds": 1.5,
        "min_audio_seconds": 1.0,
        "pause_seconds": 0.5,
        "min_chunk_seconds": 10.0,
        "chunk_pause_seconds": 0.7,
        "max_window_seconds": 15,
        "beam_size": 1,
        "anchor": "bottom_right",
        "window_width": 520,
        "window_height": 170,
    },
    "correction": {
        "enabled": False,
        "backend": "llama_cpp",
        "model_path": "models/qwen2.5-3b-instruct-q4_k_m.gguf",
        "n_gpu_layers": -1,
        "n_ctx": 4096,
        "cpu_threads": 0,
        "ollama_url": "http://127.0.0.1:11434",
        "ollama_model": "qwen2.5:3b",
        "cloud_model": "claude-opus-5-5",
        "anthropic_api_key_file": "secrets/anthropic.key",
        "max_change": 0.15,
        "timeout_seconds": 8,
        "min_words": 3,
    },
    "logging": {"level": "INFO"},
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    path = CONFIG_PATH if CONFIG_PATH.exists() else EXAMPLE_PATH
    data: dict = {}
    if path.exists():
        with open(path, "rb") as f:
            data = tomllib.load(f)
    else:
        log.warning("brak config.toml i config.example.toml, używam wartości domyślnych")
    cfg = _merge(DEFAULTS, data)
    cfg["_source"] = str(path)
    return cfg


def load_vocabulary(cfg: dict) -> list[str]:
    """Słownik nazw własnych podpowiadanych modelowi: plik tekstowy, jedna nazwa w linii, # = komentarz.

    Czytany przy każdym uruchomieniu procesu modelu (start programu albo „Załaduj model” w trayu),
    więc dopisanie nazwy nie wymaga zmian w konfiguracji.
    """
    path = vocabulary_path(cfg)
    if path is None or not path.exists():
        return []
    return parse_vocabulary(path.read_text(encoding="utf-8-sig"))


def vocabulary_path(cfg: dict) -> Path | None:
    """Ścieżka słownika z [language] vocabulary_file (względna od katalogu programu); None = słownik wyłączony."""
    name = str((cfg.get("language") or {}).get("vocabulary_file") or "").strip()
    if not name:
        return None
    path = Path(name)
    return path if path.is_absolute() else APP_DIR / path


def parse_vocabulary(text: str) -> list[str]:
    """Nazwy z treści słownika: jedna w linii, # zaczyna komentarz, puste linie i duplikaty pomijane.
    Wspólne dla procesu modelu (load_vocabulary) i panelu ustawień (licznik nazw)."""
    out: list[str] = []
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry and entry not in out:
            out.append(entry)
    return out


def hotkey_vk(cfg: dict) -> int:
    return _vk(str(cfg["hotkey"]["key"]))


def _vk(key: str) -> int:
    key = key.lower().strip()
    if key.startswith("0x"):
        vk = int(key, 16)
        if not 0 < vk < 0xFF:
            raise ValueError(f"kod klawisza '{key}' poza zakresem 0x01–0xFE")
        return vk
    if key not in VK_CODES:
        raise ValueError(f"nieznany klawisz '{key}', dozwolone: {', '.join(VK_CODES)} albo kod 0xNN")
    return VK_CODES[key]


def hotkey_names(cfg: dict, state: dict | None = None) -> dict:
    """Bieżące nazwy klawiszy {pole: nazwa}: wybór z panelu ustawień (state["hotkeys"]), a bez niego [hotkey]
    z config.toml. Pusty ciąg = klawisz wyłączony."""
    chosen = (state or {}).get("hotkeys")
    src = chosen if isinstance(chosen, dict) else cfg["hotkey"]
    return {f: str(src.get(f) or "").strip() for f in HOTKEY_FIELDS}


def hotkey_map(cfg: dict, names: dict | None = None) -> dict:
    """Klawisze push-to-talk: kod klawisza -> wymuszony język ('pl'/'en') albo None (język z menu tray).

    Zwraca też etykiety do wyświetlenia: {vk: (język|None, nazwa_z_konfiguracji)}. names: nazwy z panelu
    (hotkey_names); bez nich [hotkey] z konfiguracji.
    """
    hk = cfg["hotkey"] if names is None else names
    allowed = list(cfg["language"]["allowed"])
    out: dict[int, tuple] = {}
    for field in HOTKEY_FIELDS:
        lang = HOTKEY_LANGS[field]
        name = str(hk.get(field) or "").strip()
        if not name:
            continue
        if lang is not None and lang not in allowed:
            raise ValueError(f"[hotkey] {field}: język '{lang}' nie jest w [language] allowed")
        vk = _vk(name)
        if vk in out:
            raise ValueError(f"[hotkey] {field} = '{name}': ten sam klawisz jest już użyty gdzie indziej")
        out[vk] = (lang, name)
    if not out:
        raise ValueError("[hotkey]: nie ustawiono żadnego klawisza (key / key_pl / key_en)")
    return out


def _saved_hotkeys(cfg: dict, value) -> dict | None:
    """Klawisze z panelu zapisane w state.json: poprawny komplet albo None (= klawisze z config.toml)."""
    if value is None:
        return None
    try:
        if not isinstance(value, dict):
            raise ValueError("to nie słownik")
        names = {f: str(value.get(f) or "").strip() for f in HOTKEY_FIELDS}
        if not names["key"]:
            raise ValueError("pusty klawisz główny")
        vks = hotkey_map(cfg, names)
        if any(vk in BLOCKED_VKS for vk in vks):
            raise ValueError("klawisz niedostępny (Esc)")
        return names
    except ValueError as e:
        log.warning("klawisze z panelu w state.json są niepoprawne (%s), używam [hotkey] z config.toml", e)
        return None


def normalize_other_delay(value, warn=None) -> float:
    """[audio] media_pause_other_delay: sekundy w zakresie OTHER_DELAY_MIN_S–OTHER_DELAY_MAX_S (przycinane);
    zła wartość -> domyślna (cts_mediapause.OTHER_START_S)."""
    lo, hi = cts_mediapause.OTHER_DELAY_MIN_S, cts_mediapause.OTHER_DELAY_MAX_S
    try:
        if isinstance(value, bool):
            raise TypeError
        v = float(value)
        if v != v:  # NaN
            raise ValueError
    except (TypeError, ValueError):
        if warn:
            warn(value)
        return cts_mediapause.OTHER_START_S
    return min(max(v, lo), hi)


def resolve_model_dir(cfg: dict, key: str) -> Path:
    """Katalog modelu CTranslate2 (z model.bin) dla klucza z [model.repos]. Szuka tylko na dysku."""
    explicit = (cfg["model"].get("paths") or {}).get(key)
    if explicit:
        p = Path(os.path.expandvars(str(explicit))).expanduser()
        if (p / "model.bin").exists():
            return p
        raise FileNotFoundError(I18N.t("error.model_no_bin", model=key, path=explicit))
    repos = cfg["model"]["repos"]
    if key not in repos:
        raise KeyError(f"nieznany model '{key}', dostępne: {', '.join(repos)}")
    repo = repos[key]
    hub = Path(os.path.expandvars(str(cfg["model"]["hf_hub_dir"]))).expanduser()
    repo_dir = hub / ("models--" + repo.replace("/", "--"))
    snapshots = repo_dir / "snapshots"
    ref = repo_dir / "refs" / "main"
    candidates: list[Path] = []
    if ref.exists():
        candidates.append(snapshots / ref.read_text(encoding="utf-8").strip())
    if snapshots.is_dir():
        candidates.extend(sorted(snapshots.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True))
    for c in candidates:
        if (c / "model.bin").exists() and (c / "config.json").exists():
            return c
    # Tekst trafia do okna błędu (App._start_worker: „Nie mogę załadować modelu”), więc idzie w języku interfejsu.
    raise FileNotFoundError(I18N.t("error.model_missing", repo=repo, path=repo_dir))


def cpu_model(cfg: dict, model_key: str) -> dict | None:
    """Lżejszy model dla trybu awaryjnego na CPU ([model] default_cpu) jako {"key", "dir"} dla procesu modelu albo None.

    Tylko przy [model] device = "auto" i tylko gdy w użyciu jest model domyślny ([model] default): model wybrany
    w trayu i jawne device = "cuda"/"cpu" zostają bez zmian. Czy praca idzie na CPU, rozstrzyga dopiero proces modelu
    (cts_worker); tu tylko szukamy katalogu na dysku. Brak lżejszego modelu w cache = None (zostaje model domyślny).
    """
    m = cfg["model"]
    key = str(m.get("default_cpu") or "").strip()
    if str(m.get("device", "auto")).strip().lower() != "auto" or not key or key == model_key or model_key != m.get("default"):
        return None
    try:
        return {"key": key, "dir": str(resolve_model_dir(cfg, key))}
    except (FileNotFoundError, KeyError) as e:
        log.info("[model] default_cpu = %s niedostępny (%s); na CPU zostaje %s", key, e, model_key)
        return None


def load_state(cfg: dict) -> dict:
    state = {
        "language_mode": cfg["language"]["mode"],
        "model": cfg["model"]["default"],
        "gpu_loaded": True,
        "quick_add": bool(cfg["ui"].get("quick_add", False)),
        "live_preview": bool(cfg["live"].get("enabled", True)),
        "correction": bool(cfg["correction"].get("enabled", False)),
        "correction_cloud": False,
        "media_pause_mic": bool(cfg["audio"].get("media_pause_mic", False)),
        "media_pause_dictation": bool(cfg["audio"].get("media_pause_dictation", True)),
        "media_pause_other": bool(cfg["audio"].get("media_pause_other", False)),
        "media_pause_fade": bool(cfg["audio"].get("media_pause_fade", True)),
        # głośność aplikacji sprzed płynnego wyciszenia (cts_mediapause); niepusty po starcie = przerwane ściszenie
        "media_pause_fade_saved": {},
        # klawisze dyktowania z panelu ustawień; None = [hotkey] z config.toml (wybór z panelu wygrywa, gdy jest)
        "hotkeys": None,
        "unload_after_minutes": cts_idle.normalize_minutes(
            cfg["model"].get("unload_after_minutes", 0), 0,
            warn=lambda v: log.warning("[model] unload_after_minutes w config.toml ma złą wartość (%r), przyjmuję 0", v),
            truncated=lambda v, m: log.warning("[model] unload_after_minutes w config.toml: %r obcięto do %d", v, m)),
        "mic_guard": bool(cfg["audio"].get("mic_guard", False)),
        "mic_guard_level": cts_micguard.normalize_level(
            cfg["audio"].get("mic_guard_level", cts_micguard.DEFAULT_LEVEL), cts_micguard.DEFAULT_LEVEL,
            warn=lambda v: log.warning("[audio] mic_guard_level w config.toml ma złą wartość (%r), przyjmuję %d",
                                       v, cts_micguard.DEFAULT_LEVEL),
            clamped=lambda v, m: log.warning("[audio] mic_guard_level w config.toml: %r przycięto do %d", v, m)),
    }
    # Dawny klucz media_pause (sygnał dla zewnętrznego narzędzia) już nic nie robi: wbudowana pauza ma własne klucze
    # i startuje wyłączona, nawet gdy dawny sygnał był włączony. Jedna linia w logu, bez błędu.
    legacy = ["config.toml [ui]"] if LEGACY_MEDIA_PAUSE in (cfg.get("ui") or {}) else []
    try:
        if STATE_PATH.exists():
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                state.update({k: data[k] for k in state if k in data})
                if LEGACY_MEDIA_PAUSE in data:
                    legacy.append("state.json")
    except Exception as e:  # uszkodzony plik stanu nie może zablokować startu
        log.warning("nie mogę odczytać state.json: %s", e)
    if legacy:
        log.info("%s w %s: dawne ustawienie bez działania, pomijam (pauza multimediów: [audio] media_pause_mic)",
                 LEGACY_MEDIA_PAUSE, " i ".join(legacy))
    if state["language_mode"] not in ("auto", *cfg["language"]["allowed"]):
        state["language_mode"] = "auto"
    if state["model"] not in cfg["model"]["repos"]:
        state["model"] = cfg["model"]["default"]
    state["quick_add"] = bool(state.get("quick_add", False))
    state["gpu_loaded"] = bool(state.get("gpu_loaded", True))
    state["live_preview"] = bool(state.get("live_preview", True))
    state["correction"] = bool(state.get("correction", False))
    state["unload_after_minutes"] = cts_idle.normalize_minutes(
        state.get("unload_after_minutes"), 0,
        warn=lambda v: log.warning("unload_after_minutes w state.json ma złą wartość (%r), przyjmuję 0", v),
        truncated=lambda v, m: log.warning("unload_after_minutes w state.json: %r obcięto do %d", v, m))
    state["media_pause_mic"] = bool(state.get("media_pause_mic", False))
    state["media_pause_dictation"] = bool(state.get("media_pause_dictation", True))
    state["media_pause_other"] = bool(state.get("media_pause_other", False))
    state["media_pause_fade"] = bool(state.get("media_pause_fade", True))
    state["media_pause_fade_saved"] = cts_mediapause.normalize_saved_volumes(state.get("media_pause_fade_saved"))
    state["mic_guard"] = bool(state.get("mic_guard", False))
    state["hotkeys"] = _saved_hotkeys(cfg, state.get("hotkeys"))
    state["mic_guard_level"] = cts_micguard.normalize_level(
        state.get("mic_guard_level"), cts_micguard.DEFAULT_LEVEL,
        warn=lambda v: log.warning("mic_guard_level w state.json ma złą wartość (%r), przyjmuję %d",
                                   v, cts_micguard.DEFAULT_LEVEL),
        clamped=lambda v, m: log.warning("mic_guard_level w state.json: %r przycięto do %d", v, m))
    state["correction_cloud"] = False  # chmura NIGDY nie jest pamiętana między uruchomieniami: zawsze startuje wyłączona
    return state


def save_state(state: dict) -> None:
    try:
        with _STATE_LOCK:  # kopia słownika (jedno wywołanie C) zamiast iteracji po słowniku zmienianym w innym wątku
            STATE_PATH.write_text(json.dumps(dict(state), ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        log.warning("nie mogę zapisać state.json: %s", e)
