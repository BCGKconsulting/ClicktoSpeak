"""ClicktoSpeak — lokalne dyktowanie push-to-talk na Whisper (faster-whisper / CTranslate2), 100% offline.

Proces główny (ten plik): ikona w trayu, globalny klawisz push-to-talk, nagrywanie do RAM,
okienko z wynikiem, schowek. Transkrypcja odbywa się w osobnym procesie (cts_worker.py,
obraz clicktospeak-worker.exe), który trzyma model na GPU; "Zwolnij GPU" w menu tray kończy ten proces.

Uruchomienie (bez konsoli):  .venv\\Scripts\\ClicktoSpeak.exe clicktospeak.py
Autostart:                    scripts\\install.ps1 rejestruje zadanie Harmonogramu "ClicktoSpeak", które uruchamia
                              wprost .venv\\Scripts\\ClicktoSpeak.exe clicktospeak.py (bez VBScript)
Diagnostyka (z konsolą):      .venv\\Scripts\\python.exe clicktospeak.py --selftest
                              .venv\\Scripts\\python.exe clicktospeak.py --transcribe-file plik.wav [--model large-v3-turbo] [--language pl]
                              .venv\\Scripts\\python.exe clicktospeak.py --record 5
"""
from __future__ import annotations

import argparse
import ctypes
import faulthandler
import logging
import logging.handlers
import math
import multiprocessing as mp
import os
import queue
import sys
import threading
import time
from collections import deque
from pathlib import Path

import cts_config as C
import cts_help
import cts_i18n as I18N
import cts_idle
import cts_live
import cts_logs
import cts_mediapause
import cts_micguard
import cts_settings
import cts_watchdog
from cts_i18n import t

# Twarde offline: żadna biblioteka Hugging Face nie ma prawa niczego sprawdzać w sieci.
for _k, _v in (
    ("HF_HUB_OFFLINE", "1"),
    ("HF_HUB_DISABLE_TELEMETRY", "1"),
    ("TRANSFORMERS_OFFLINE", "1"),
    ("DO_NOT_TRACK", "1"),
):
    os.environ.setdefault(_k, _v)

log = logging.getLogger("cts")
lang_name = I18N.lang_name  # nazwa języka dyktowania w języku interfejsu (pl, en, auto; inne kody bez zmian)
# Nazwy klawiszy do wyświetlenia: wspólne z panelem ustawień, więc w cts_i18n ("key.<nazwa>", F13–F24, kod 0xNN).
KEY_LABELS = I18N.KEY_LABELS


def key_label(name: str) -> str:
    return I18N.key_label(name, C.VK_CODES)


# Polecenie instalacji korekty AI w komunikatach dla użytkownika (to samo co w README, sekcja korekty).
INSTALL_CORRECTION_COMMAND = "powershell -NoProfile -ExecutionPolicy Bypass -File scripts\\install-correction.ps1"
# Rodzaje niepowodzenia korekty z procesu modelu (cts_correct.KINDS), dla których są teksty w cts_i18n.
CORRECTION_ERROR_KINDS = ("not_installed", "no_model", "cant_run", "vram", "cloud_not_installed", "no_key",
                          "refused", "network", "other")


def correction_kind(kind) -> str:
    """Rodzaj z procesu modelu albo „other”, gdy go nie ma (starszy proces modelu) lub jest nieznany."""
    return kind if kind in CORRECTION_ERROR_KINDS else "other"


def correction_error_text(kind) -> tuple[str, str]:
    """(tytuł okna, treść) dla niepowodzenia ładowania korekty: zrozumiałe zdanie z radą, potem informacja, że
    dyktowanie działa, a przełącznik jest wyłączony, i gdzie są szczegóły. Bez kodów systemowych i nazw wyjątków."""
    body = t(f"correction_err.{correction_kind(kind)}", command=INSTALL_CORRECTION_COMMAND)
    return t("correction_err.title"), body + "\n\n" + t("correction_err.tail")


def correction_error_short(kind) -> str:
    """Jedno zdanie do wiersza opisu w okienku wyniku (korekta zawiodła przy dyktowaniu: chmura albo model ładowany
    przy pierwszym użyciu)."""
    return t("correction_err.short", reason=t(f"correction_err.short_{correction_kind(kind)}"))


def worker_error_text(msg: dict) -> str:
    """Treść okna błędu dla zdarzenia `error` z procesu modelu: nieudane ładowanie modelu w języku interfejsu
    (`error_kind` = "load_failed"), inne błędy jak dotąd jako błąd transkrypcji z surowym komunikatem."""
    if msg.get("error_kind") == "load_failed":
        return t("error.load_model", error=msg.get("detail", ""))
    if msg.get("source") == "file":
        if msg.get("error_kind") == "file_decode":
            return t("file.error_decode")
        return t("file.error", error=msg.get("message"))
    return t("error.transcription", error=msg.get("message"))


def file_percent(done: float, total: float) -> int:
    """Postęp pliku w procentach. Najwyżej 99: po ostatnim kawałku zostają jeszcze filtry i zapis, a ciche kawałki
    na końcu nagrania nie zgłaszają postępu, więc „100%” przed wynikiem byłoby nieprawdą."""
    return max(0, min(99, int(100 * done / total))) if total > 0 else 0


def duration_text(seconds: float) -> str:
    """Długość dla człowieka: poniżej półtorej minuty w sekundach (do 10 s), dalej w minutach."""
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return t("file.seconds", n=max(10, int(round(seconds / 10.0)) * 10))
    return t("file.minutes", n=int(round(seconds / 60.0)))


def file_output_path(src: Path) -> Path:
    """Gdzie zapisać tekst przepisanego pliku: obok nagrania, ta sama nazwa z rozszerzeniem .txt. Istniejącego pliku
    nie nadpisujemy (ktoś mógł już poprawić poprzedni tekst), tylko dopisujemy numer."""
    out = src.with_suffix(".txt")
    n = 2
    while out.exists():
        out = src.with_name(f"{src.stem} ({n}).txt")
        n += 1
    return out


COLORS = {
    "off": "#7a7a7a",
    "loading": "#3a7bd5",
    "ready": "#2e9e4f",
    "recording": "#d62828",
    "processing": "#e8a400",
    "error": "#8e2de2",
}
MAX_START_FAILURES = 2  # tyle nieudanych startów procesu modelu z rzędu i przestajemy próbować sami
# Rozszerzenia podpowiadane w oknie wyboru pliku. Plik odczytuje FFmpeg (PyAV), więc to podpowiedź, nie ograniczenie:
# filtr „Wszystkie pliki” pozwala wskazać inny format, a nieczytelny plik kończy się zrozumiałym komunikatem.
FILE_EXTENSIONS = (".mp3", ".wav", ".m4a", ".ogg", ".opus", ".flac", ".aac", ".wma", ".mp4", ".mkv", ".webm", ".mov")
FILE_TAG = "file"  # znacznik okienka wyniku na czas przepisywania pliku: tylko wtedy postęp wolno w nim odświeżać
# Wpis historii o nieprzepisanym nagraniu zaczyna się od przedrostka "history.error_prefix": widoczny w „Ostatnie”,
# ale nie do skopiowania. Rozpoznajemy przedrostek w każdym języku interfejsu (is_history_error).
HISTORY_ERROR_PREFIXES = I18N.variants("history.error_prefix")
PULSE_FRAMES = 10  # klatki pulsowania ikony podczas przetwarzania
PULSE_MS = 110  # co tyle ms następna klatka (PULSE_FRAMES * PULSE_MS ≈ jeden „oddech” na sekundę)
PULSE_MIN = 0.45  # najciemniejsza klatka jako ułamek jasności koloru
WM_QUERYENDSESSION = 0x0011  # Windows pyta, czy może się zamknąć
WM_ENDSESSION = 0x0016  # ...i informuje, że faktycznie kończy sesję
_MUTEX_HANDLE = None  # uchwyt mutexu pojedynczej instancji; musi żyć do końca procesu


# ----------------------------------------------------------------------------- narzędzia


def is_history_error(text: str) -> bool:
    return text.startswith(HISTORY_ERROR_PREFIXES)


def setup_logging(level_name: str = "INFO") -> None:
    """Log do logs\\clicktospeak.log (i na stderr, gdy jest konsola). Wywoływane PRZED czytaniem konfiguracji,
    żeby błąd w config.toml też trafił do pliku; poziom jest potem korygowany z konfiguracji."""
    root = logging.getLogger()
    level = getattr(logging, str(level_name).upper(), logging.INFO)
    root.setLevel(level)
    if root.handlers:
        return
    C.LOG_DIR.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(
        C.LOG_DIR / "clicktospeak.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr is not None:  # pythonw nie ma konsoli
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        root.addHandler(sh)


def message_box(text: str, title: str = "ClicktoSpeak", icon: int = 0x10) -> None:
    """Okno komunikatu Win32, działa także bez konsoli i bez Tk (ostatnia deska ratunku przy starcie)."""
    try:
        ctypes.windll.user32.MessageBoxW(0, text, title, icon | 0x1000)  # MB_SYSTEMMODAL, żeby było widać
    except Exception:
        pass


def acquire_single_instance() -> bool:
    """Nazwany mutex: druga instancja kończy się od razu (Harmonogram może próbować uruchomić ponownie)."""
    global _MUTEX_HANDLE
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    k32.CreateMutexW.restype = ctypes.c_void_p
    h = k32.CreateMutexW(None, False, "Local\\ClicktoSpeak.SingleInstance")
    if not h:
        return True  # nie da się sprawdzić; nie blokujemy startu
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    _MUTEX_HANDLE = h
    return True


def dim_color(hex_color: str, factor: float) -> str:
    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(c * factor))) for c in (r, g, b))


def make_pulse_frames(color: str) -> list:
    """Klatki „oddechu”: pełna jasność -> przygaszona -> pełna, po cosinusie, więc bez skoków."""
    frames = []
    for k in range(PULSE_FRAMES):
        factor = PULSE_MIN + (1.0 - PULSE_MIN) * (0.5 + 0.5 * math.cos(2 * math.pi * k / PULSE_FRAMES))
        frames.append(make_icon_image(dim_color(color, factor)))
    return frames


def make_icon_image(color: str, size: int = 64):
    """Ikona tray: kolorowe kółko z białym mikrofonem. Kolor = stan programu."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size
    d.ellipse((2, 2, s - 2, s - 2), fill=color)
    w = max(3, int(s * 0.07))
    d.rounded_rectangle((s * 0.39, s * 0.18, s * 0.61, s * 0.55), radius=int(s * 0.11), fill="white")
    d.arc((s * 0.30, s * 0.30, s * 0.70, s * 0.70), 0, 180, fill="white", width=w)
    d.line((s * 0.5, s * 0.70, s * 0.5, s * 0.82), fill="white", width=w)
    d.line((s * 0.38, s * 0.82, s * 0.62, s * 0.82), fill="white", width=w)
    return img


# ----------------------------------------------------------------------------- proces modelu


# Pola komendy `transcribe`, które niesie koniec sesji kawałków (patrz cts_worker._transcribe_chunks).
CHUNK_FIELDS = ("chunks_text", "audio_seconds_total", "detected", "language_probability", "forced_language", "session",
                "last_language", "t_release")


class WorkerManager:
    """Zarządza procesem cts_worker: start/stop, wysyłanie audio (w osobnym wątku), odbiór zdarzeń do kolejki.

    Wysyłka idzie przez wątek, bo potok Windows blokuje nadawcę, dopóki odbiorca nie odczyta wiadomości.
    Gdyby wysyłać z wątku Tk, drugie dyktowanie w trakcie transkrypcji pierwszego zamroziłoby interfejs.
    """

    def __init__(self, cfg: dict, events: queue.Queue):
        self.cfg = cfg
        self.events = events
        self.ctx = mp.get_context("spawn")
        # Proces modelu ma własny obraz wykonywalny (kopia pythonw.exe w .venv\Scripts, tworzona przez
        # install.ps1). Dzięki temu: (1) widać go po nazwie w Menedżerze zadań, (2) reguła zapory po ścieżce
        # programu obejmuje właśnie ten proces, (3) multiprocessing nie ucieka do bazowego python.exe
        # (na Windows w venv robi to domyślnie, bo venv\Scripts\python.exe bywa tylko launcherem).
        worker_exe = Path(sys.executable).with_name("clicktospeak-worker.exe")
        if worker_exe.exists():
            mp.set_executable(str(worker_exe))
            log.info("proces modelu: %s", worker_exe)
        else:
            log.warning("brak %s, proces modelu użyje %s (uruchom scripts\\install.ps1)", worker_exe.name, sys.executable)
        self.proc = None
        self.conn = None
        self._send_q: queue.Queue | None = None
        self._threads: dict = {}  # reader/sender bieżącego procesu (diagnostyka zawieszenia)
        self.state = "off"  # off | loading | ready | error
        self.info: dict = {}
        self.model_key: str | None = None
        # Stan lokalnego modelu korekty ZAŻĄDANY od bieżącego procesu modelu (przy starcie albo ostatnią komendą
        # `correction`), niekoniecznie potwierdzony: po błędzie ładowania albo na CPU model może nie być w pamięci.
        # Porównujemy z nim przełącznik, żeby wysyłać komendę tylko przy rozjeździe; nadmiarowe `False` jest ciche.
        self.correction_loaded = False

    @property
    def pid(self):
        return self.proc.pid if self.proc is not None else None

    def start(self, model_key: str, correction_on_start: bool = False) -> None:
        """correction_on_start: czy proces modelu ma od razu załadować lokalny model korekty — przełącznik „Korekta AI”
        włączony i bez chmury (nie [correction] enabled, które jest jedynie wartością startową przełącznika)."""
        if self.proc is not None and self.proc.is_alive():
            return
        model_dir = C.resolve_model_dir(self.cfg, model_key)
        m = self.cfg["model"]
        wcfg = {
            "model_key": model_key,
            "model_dir": str(model_dir),
            "device": m["device"],
            "compute_type_cuda": m["compute_type_cuda"],
            "compute_type_cpu": m["compute_type_cpu"],
            "cpu_threads": m["cpu_threads"],
            "cpu_model": C.cpu_model(self.cfg, model_key),
            "beam_size": m["beam_size"],
            "vad_filter": m["vad_filter"],
            "context": m["context"],
            "split_on_pauses": m.get("split_on_pauses", True),
            "split_max_seconds": m.get("split_max_seconds", 28.0),
            "split_min_pause_ms": m.get("split_min_pause_ms", 300),
            "split_late_window_seconds": m.get("split_late_window_seconds", 12.0),
            "hallucination_filter": m.get("hallucination_filter", True),
            "trim_tail": m.get("trim_tail", True),
            "hang_dump": m.get("hang_dump", True),
            "watchdog_seconds": cts_watchdog.parse_seconds(m.get("watchdog_seconds", 45)),
            "cross_check": self.cfg["language"]["cross_check"],
            "prompts": self.cfg["language"]["prompt"],
            "vocabulary": C.load_vocabulary(self.cfg),
            "mismatch_warning": self.cfg["language"]["mismatch_warning"],
            "live_pause_seconds": self.cfg["live"]["pause_seconds"],
            "live_beam": self.cfg["live"]["beam_size"],
            "live_max_window_seconds": self.cfg["live"]["max_window_seconds"],
            "live_min_chunk_seconds": self.cfg["live"].get("min_chunk_seconds", 10.0),
            "live_chunk_pause_seconds": self.cfg["live"].get("chunk_pause_seconds", 0.7),
            "correction": dict(self.cfg["correction"]),
            "correction_on_start": bool(correction_on_start),
            "log_dir": str(C.LOG_DIR),
            "log_level": self.cfg["logging"]["level"],
        }
        import cts_worker

        parent, child = self.ctx.Pipe()
        proc = self.ctx.Process(target=cts_worker.main, args=(child, wcfg), name="cts-worker", daemon=True)
        proc.start()
        child.close()
        self.proc, self.conn, self.model_key = proc, parent, model_key
        self.correction_loaded = bool(correction_on_start)
        self.state, self.info = "loading", {"model": model_key}
        self._send_q = queue.Queue()
        self._threads = {
            "reader": threading.Thread(target=self._reader, args=(parent, proc), name="cts-worker-reader", daemon=True),
            "sender": threading.Thread(target=self._sender, args=(parent, proc, self._send_q), name="cts-worker-sender", daemon=True),
        }
        for th in self._threads.values():
            th.start()
        log.info("proces modelu uruchomiony pid=%s (%s: %s)", proc.pid, model_key, model_dir)

    def _reader(self, conn, proc) -> None:
        while True:
            try:
                msg = conn.recv()
            except (EOFError, OSError):
                break
            msg["_pid"] = proc.pid
            self.events.put(("worker", msg))
        proc.join(5)
        self.events.put(("worker", {"event": "exited", "exitcode": proc.exitcode, "_pid": proc.pid}))

    def _sender(self, conn, proc, q: queue.Queue) -> None:
        while True:
            item = q.get()
            if item is None:
                return
            try:
                conn.send(item)
            except Exception as e:
                log.warning("wysyłka do procesu modelu (pid %s) nie powiodła się: %s", proc.pid, e)
                self.events.put(("worker", {"event": "send_failed", "msg": item, "_pid": proc.pid}))

    def diagnostics(self) -> dict:
        """Stan strony głównej przy zawieszeniu: czy proces żyje, ile czeka do wysłania, czy wątki potoku żyją."""
        proc, q = self.proc, self._send_q
        return {
            "pid": proc.pid if proc is not None else None,
            "alive": bool(proc is not None and proc.is_alive()),
            "send_queue": q.qsize() if q is not None else None,
            **{f"{name}_alive": t.is_alive() for name, t in self._threads.items()},
        }

    def stop(self, graceful: bool = True) -> None:
        """graceful=False (strażnik): zawieszony proces i tak nie odczyta `quit`, a join(2) mroziłby wątek Tk
        i klawisz push-to-talk — od razu terminate()."""
        proc, conn, q = self.proc, self.conn, self._send_q
        self.proc = self.conn = self._send_q = None
        self.state = "off"
        if q is not None:
            if graceful:
                q.put({"cmd": "quit"})
            q.put(None)
        if proc is not None and proc.is_alive():
            if graceful:
                proc.join(2.0)
            if proc.is_alive():
                proc.terminate()
                proc.join(3.0)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if proc is not None:
            log.info("proces modelu zakończony pid=%s", proc.pid)

    def transcribe(self, audio=None, language: str = "auto", allowed=("pl", "en"), file: str | None = None,
                   correction: dict | None = None, chunks: dict | None = None) -> None:
        """`chunks` (tryb kawałków): `audio` to wtedy tylko ogon nagrania, a słownik niesie gotowe teksty
        kawałków (`chunks_text`) i resztę pól z CHUNK_FIELDS."""
        if self._send_q is None:
            raise RuntimeError("proces modelu nie działa")
        msg: dict = {"cmd": "transcribe", "language": language, "allowed": list(allowed),
                     "correction": correction or {"enabled": False}}
        if file:
            msg["file"] = str(file)
        else:
            msg["audio"] = audio
        if chunks:
            msg.update({k: chunks[k] for k in CHUNK_FIELDS if k in chunks})
        self._send_q.put(msg)

    def chunk_scan(self, audio, req: dict) -> None:
        """Tryb kawałków: bufor od ostatniego zamkniętego miejsca (req["base"]) do teraz; req z ChunkSession.on_tick."""
        if self._send_q is None:
            raise RuntimeError("proces modelu nie działa")
        self._send_q.put({**{k: v for k, v in req.items() if k != "end"}, "audio": audio})

    def correction(self, enabled: bool) -> None:
        """Przełącznik korekty: proces modelu ładuje (True) albo zwalnia (False) model korekty; odpowiedź `correction`."""
        if self._send_q is None:
            raise RuntimeError("proces modelu nie działa")
        self._send_q.put({"cmd": "correction", "enabled": bool(enabled)})

    def partial(self, audio, seq: int, session: int, base: int, language, allowed=("pl", "en")) -> None:
        """Podgląd na żywo: bufor od ostatniego zatwierdzonego miejsca (base, w próbkach) do teraz."""
        if self._send_q is None:
            raise RuntimeError("proces modelu nie działa")
        self._send_q.put({
            "cmd": "partial", "seq": seq, "session": session, "base": base,
            "audio": audio, "language": language, "allowed": list(allowed),
        })


# ----------------------------------------------------------------------------- aplikacja (tray + klawisz + okienko)


class App:
    # Plik przepisywany z menu: {"path", "language", "sent", "seconds", "done", "t0"} albo None (jeden plik naraz;
    # "seconds" = długość nagrania, "done" = ile już przepisano, "t0" = start przepisywania). Pole na poziomie
    # klasy, żeby miał je także obiekt złożony bez __init__ (testy logiki bez Tk).
    _file_job: dict | None = None

    def __init__(self, cfg: dict, state: dict, persist_state: bool = True):
        import tkinter as tk

        import cts_audio
        import cts_hotkey
        import cts_window

        self.cfg, self.state = cfg, state
        self.persist_state = persist_state
        cts_live.normalize_mode(cfg)
        self.events: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = cts_window.ResultWindow(self.root, cfg, self.copy_to_clipboard)
        self.live = cts_window.LiveWindow(self.root, cfg)
        self._settings_window = None  # okno „Ustawienia…”, budowane przy pierwszym otwarciu
        self._about_window = None  # okno „O programie…”, budowane przy pierwszym otwarciu
        self._help_window = None  # okno „Jak używać…”, budowane przy pierwszym otwarciu
        # device = "auto" bez GPU: informacja o pracy na CPU raz na uruchomienie, nie przy każdym przeładowaniu modelu
        self._cpu_notice_shown = False
        self._live: dict | None = None  # stan bieżącej sesji podglądu (None = podgląd nieaktywny)
        self._chunks: cts_live.ChunkSession | None = None  # sesja kawałków bieżącego nagrania (tryb "chunks")
        self._chunk_stop: dict | None = None  # nagranie po puszczeniu klawisza, czekające na ostatni skan
        self._live_sessions = 0
        keep_last = C.APP_DIR / "debug" / "last.wav" if cfg["privacy"]["keep_last_recording"] else None
        if keep_last is not None:
            log.warning("opcja keep_last_recording jest włączona: kopia ostatniego nagrania trafia do %s", keep_last)
        self.recorder = cts_audio.Recorder(
            int(cfg["audio"]["sample_rate"]), str(cfg["audio"]["device"]), keep_last=keep_last
        )
        self.worker = WorkerManager(cfg, self.events)
        self.history: deque[str] = deque(maxlen=int(cfg["ui"]["history_size"]))
        # nagrania czekające na gotowy model: (audio, język, pola kawałków | None, liczba restartów strażnika)
        self.pending: deque = deque()
        # wysłane, bez odpowiedzi — z audio, żeby po zawieszeniu procesu modelu wysłać je jeszcze raz
        self.watch = cts_watchdog.Watchdog(cfg["model"].get("watchdog_seconds", 45), int(cfg["audio"]["sample_rate"]))
        self.idle = cts_idle.IdleUnloader(state.get("unload_after_minutes", 0), time.monotonic())
        # Strażnik głośności mikrofonu: własny wątek w procesie głównym, niezależny od procesu modelu (działa także
        # przy zwolnionym GPU); wyłączony śpi i nie dotyka urządzenia.
        self.micguard = cts_micguard.MicGuardThread(cts_micguard.MicGuard(
            state.get("mic_guard", False), state.get("mic_guard_level", cts_micguard.DEFAULT_LEVEL),
            cts_micguard.acquire_default))
        # Pauza muzyki i wideo przy zajętym mikrofonie: własny wątek w procesie głównym; wyłączona albo bez pakietów
        # PyWinRT śpi i nie dotyka systemu. Listy aplikacji i źródeł tylko z config.toml (bez panelu).
        self.mediapause = cts_mediapause.MediaPause(
            enabled=state.get("media_pause_mic", False), during_dictation=state.get("media_pause_dictation", True),
            ignored_apps=cfg["audio"].get("media_pause_ignored_apps", cts_mediapause.DEFAULT_IGNORED_APPS),
            allowlist=cfg["audio"].get("media_pause_sources", cts_mediapause.SOURCE_ALLOWLIST),
            other=state.get("media_pause_other", False),
            other_delay=C.normalize_other_delay(
                cfg["audio"].get("media_pause_other_delay", cts_mediapause.OTHER_START_S),
                warn=lambda v: log.warning("[audio] media_pause_other_delay ma złą wartość (%r), przyjmuję %.1f s",
                                           v, cts_mediapause.OTHER_START_S)),
            fade=state.get("media_pause_fade", True), saved_volumes=state.get("media_pause_fade_saved"),
            persist=self._save_fade_volumes)
        self._mediapause_pids()
        self.inflight = 0  # wysłane do procesu modelu, bez wyniku
        self.recording = False
        self.locked = False
        self.press_t = 0.0
        self.recording_vk = 0
        self.recording_language = "auto"
        self.ignore_release = False
        self._start_failures = 0
        self._ready_pids: set = set()
        self._fatal_pids: set = set()
        # Klawisze push-to-talk: kod -> (wymuszony język albo None = język z menu tray, nazwa z konfiguracji);
        # wybór z panelu ustawień (state["hotkeys"]) wygrywa z [hotkey] z config.toml
        self.hotkeys = C.hotkey_map(cfg, C.hotkey_names(cfg, state))
        # Czas zdarzenia bierzemy z wątku hooka, nie z chwili obsługi w Tk: otwarcie mikrofonu trwa 0,1-0,2 s
        # i inaczej zjadałoby okno na "stuknięcie".
        self.hook = cts_hotkey.PushToTalkHook(
            list(self.hotkeys),
            lambda vk: self.events.put(("key", ("press", time.monotonic(), vk))),
            lambda vk: self.events.put(("key", ("release", time.monotonic(), vk))),
        )
        self.icon = None
        self._icons = {k: make_icon_image(v) for k, v in COLORS.items()}
        self._pulse_on = bool(cfg["ui"]["pulse_processing"])
        self._pulse_frames = make_pulse_frames(COLORS["processing"]) if self._pulse_on else []
        self._pulse_i = 0
        self._pulse_job = None
        self._last_icon_state = None
        self._menu_sig = None
        self._quitting = False
        self._shut = False

    # --- cykl życia ---
    def run(self) -> None:
        import pystray

        self.icon = pystray.Icon("ClicktoSpeak", self._icons["loading"], f"ClicktoSpeak · {t('app.starting')}",
                                 menu=self._build_menu())
        self._allow_windows_shutdown()
        self.icon.run_detached()
        self.micguard.start()
        self.mediapause.available()  # sprawdzenie pakietów raz, na wątku głównym, zanim menu zapyta z wątku traya
        self.mediapause.start()
        try:
            self.hook.start()
        except OSError as e:
            log.error("hook klawiatury: %s", e)
            self.window.show(t("error.hook", error=e), t("error.hook_title"))
        if self.state.get("gpu_loaded", True):
            self._start_worker(manual=True)
        self._refresh_icon()
        self.root.after(50, self._pump)
        self.root.after(1000, self._tick)
        self.root.after(cts_idle.CHECK_SECONDS * 1000, self._idle_tick)
        log.info(
            "ClicktoSpeak gotowy: %s, język=%s, model=%s",
            self._keys_line(), self.state["language_mode"], self.state["model"],
        )
        self.root.mainloop()

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        log.info("zamykanie")
        self._stop_pulse()
        self.shutdown()
        self.root.after(0, self.root.destroy)

    def shutdown(self) -> None:
        """Zwalnia zasoby; bezpieczne do wielokrotnego wywołania (także z finally w main)."""
        if self._shut:
            return
        self._shut = True
        self._live = None
        self._chunks = None
        self._chunk_stop = None
        try:
            self.live.hide()
        except Exception:
            log.debug("live.hide", exc_info=True)
        try:
            self.hook.stop()
        except Exception:
            log.exception("hook.stop")
        if self.recording:
            try:
                self.recorder.stop()
            except Exception:
                log.exception("recorder.stop")
        self.worker.stop()
        try:
            self.micguard.stop()
        except Exception:
            log.exception("micguard.stop")
        try:
            self.mediapause.stop()  # wznawia to, co sama zapauzowała
        except Exception:
            log.exception("mediapause.stop")
        self._save_state()
        try:
            if self.icon is not None:
                self.icon.stop()
        except Exception:
            log.exception("icon.stop")

    def _save_state(self) -> None:
        if self.persist_state:
            C.save_state(self.state)

    # --- pętla zdarzeń (wątek Tk) ---
    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                try:
                    self._dispatch(kind, payload)
                except Exception:
                    log.exception("błąd obsługi zdarzenia %s", kind)
                    self._refresh_icon()
        except queue.Empty:
            pass
        if not self._quitting:
            self.root.after(50, self._pump)

    def _dispatch(self, kind: str, payload) -> None:
        if kind == "key":
            self._on_key(*payload)
        elif kind == "worker":
            self._on_worker(payload)
        elif kind == "ui":
            payload()

    def _tick(self) -> None:
        if self.recording and self.recorder.elapsed() >= float(self.cfg["hotkey"]["max_recording_seconds"]):
            log.info("osiągnięto limit długości nagrania, kończę")
            self._stop_and_transcribe()
        try:
            self._check_watchdog()
        except Exception:
            log.exception("strażnik procesu modelu")
        if not self._quitting:
            self.root.after(1000, self._tick)

    def _idle_tick(self) -> None:
        try:
            self._check_idle()
        except Exception:
            log.exception("zwalnianie karty po bezczynności")
        if not self._quitting:
            self.root.after(cts_idle.CHECK_SECONDS * 1000, self._idle_tick)

    def _check_idle(self) -> None:
        """Model zwalniany po N min bez dyktowania, tą samą ścieżką co „Zwolnij GPU”. Nigdy w trakcie nagrywania,
        przetwarzania, sesji podglądu ani gdy coś czeka w kolejce."""
        if self.worker.state != "ready":
            return
        now = time.monotonic()
        # nagranie czekające na ostatni skan kawałka (_chunk_stop) to też praca w toku: zwolnienie by je odrzuciło
        busy = (self.recording or self.inflight > 0 or bool(self.pending) or self._live is not None
                or self._chunk_stop is not None or self._file_job is not None)
        if not self.idle.due(now, busy=busy):
            return
        # Na CPU (fallback) zwolnienie oddaje RAM, nie VRAM — wpis nie może twierdzić, że karta jest wolna.
        # Urządzenie czytamy przed zatrzymaniem: dziś stop() zostawia info, ale log nie może od tego zależeć.
        on_gpu = (self.worker.info or {}).get("device") == "cuda"
        self._unload_model()
        log.info("model zwolniony po %d min bezczynności%s", self.idle.minutes, " (GPU wolne)" if on_gpu else "")
        self.idle.touch(now)
        self._refresh_icon()

    # --- klawisz ---
    def _on_key(self, action: str, t: float, vk: int) -> None:
        if action == "press":
            if self.recording:
                if self.locked:  # stuknięcie (dowolnym klawiszem PTT) kończy zablokowane nagranie
                    self.ignore_release = True
                    self._stop_and_transcribe()
                return
            self._start_recording(t, vk)
        elif action == "release":
            if self.ignore_release:
                self.ignore_release = False
                return
            if not self.recording or vk != self.recording_vk:
                return
            if t - self.press_t < float(self.cfg["hotkey"]["tap_lock_seconds"]):
                self.locked = True
                log.info("nagrywanie zablokowane (stuknięcie); kolejne stuknięcie kończy")
                self._refresh_icon()
            else:
                self._stop_and_transcribe()

    def _start_recording(self, t_press: float, vk: int) -> None:
        forced, _name = self.hotkeys.get(vk, (None, ""))
        try:
            self.recorder.start()
        except Exception as e:
            log.exception("nie mogę uruchomić nagrywania")
            self.window.show(t("error.mic", error=e), t("error.audio_title"))
            return
        self.recording, self.locked, self.press_t = True, False, t_press
        self.idle.touch(time.monotonic())
        self.mediapause.dictation_started()  # liczy się tylko przy włączonym „także podczas dyktowania”
        self.recording_vk = vk
        self.recording_language = forced or self.state["language_mode"]
        if forced:
            log.info("nagrywanie z wymuszonym językiem: %s", forced)
        self._live_start()
        self._refresh_icon()

    # --- podgląd na żywo ---
    def _live_start(self) -> None:
        """Startuje sesję podglądu, jeśli jest włączony i model siedzi na GPU (na CPU byłby za wolny)."""
        mode = cts_live.live_mode(self.cfg, self.state)
        if mode == "off" or self.worker.state != "ready":
            return
        if (self.worker.info or {}).get("device") != "cuda":
            return
        self._live_sessions += 1
        lang = self.recording_language
        if mode == "chunks":
            if self.recorder.sr != cts_live.SAMPLE_RATE:
                # granice kawałków liczy proces modelu w próbkach 16 kHz; inna częstotliwość przesunęłaby cięcia
                log.warning("kawałki: rekorder %s Hz, model %s Hz — tryb kawałków wyłączony", self.recorder.sr, cts_live.SAMPLE_RATE)
                return
            live = self.cfg["live"]
            sess = self._chunks = cts_live.ChunkSession(
                self._live_sessions, lang, self.cfg["language"]["allowed"], self.recorder.sr,
                float(live["min_audio_seconds"]), float(live["min_chunk_seconds"]), float(live["chunk_pause_seconds"]),
            )
            try:
                self.live.show(t("live.chunks_ready", n=0))
            except Exception:
                log.exception("okno podglądu")
                self._chunks = None
                return
            self.root.after(int(live["tick_seconds"] * 1000), lambda: self._chunks_tick(sess))
            return
        self._live = {
            "id": self._live_sessions, "seq": 0, "inflight": None,
            "committed": [], "until": 0, "tail": "",
            "language": lang if lang in self.cfg["language"]["allowed"] else None,
        }
        try:
            self.live.show(t("live.preview"))
        except Exception:
            log.exception("okno podglądu")
            self._live = None
            return
        self.root.after(int(self.cfg["live"]["tick_seconds"] * 1000), self._live_tick)

    def _live_tick(self) -> None:
        live = self._live
        if live is None or not self.recording or self._quitting:
            return
        try:
            if live["inflight"] is None and self.worker.state == "ready":
                audio = self.recorder.snapshot()
                buf = audio[live["until"]:]
                if len(buf) >= int(self.cfg["live"]["min_audio_seconds"] * self.recorder.sr):
                    live["seq"] += 1
                    live["inflight"] = live["seq"]
                    self.worker.partial(buf, live["seq"], live["id"], live["until"], live["language"],
                                        list(self.cfg["language"]["allowed"]))
                    self.idle.touch(time.monotonic())
                    self.watch.live_sent(time.monotonic())
        except Exception:
            log.exception("podgląd: wysyłka fragmentu")
            live["inflight"] = None
        self.root.after(int(self.cfg["live"]["tick_seconds"] * 1000), self._live_tick)

    def _chunks_tick(self, sess) -> None:
        # Pętla ticków należy do jednej sesji: szybkie puść-naciśnij nie może zostawić dwóch pętli na nowej sesji.
        if sess is not self._chunks or not self.recording or self._quitting:
            return
        try:
            if self.worker.state == "ready":
                req = sess.on_tick(self.recorder.samples())
                if req is not None:  # kopia nagrania tylko wtedy, gdy skan naprawdę idzie
                    self.worker.chunk_scan(self.recorder.snapshot()[req["base"]:req["end"]], req)
        except Exception:
            log.exception("kawałki: wysyłka skanu")
            sess.abort("wysyłka skanu nie powiodła się")
        self.root.after(int(self.cfg["live"]["tick_seconds"] * 1000), lambda: self._chunks_tick(sess))

    def _on_chunk(self, msg: dict) -> None:
        stop = self._chunk_stop
        if stop is not None and msg.get("session") == stop["session"].id:
            self._chunks_finish(stop["session"].on_chunk(msg))
            return
        sess = self._chunks
        if sess is None:
            return  # ze starej sesji
        closed, failed = sess.closed, sess.failed
        sess.on_chunk(msg)
        if sess.failed and not failed:
            self.live.set_meta(t("live.preview_aborted"))
        elif sess.closed != closed:
            self.live.set_text(sess.text, "")
            self.live.set_meta(t("live.chunks_ready", n=len(sess.chunks)))

    def _stop_worker(self, reason: str) -> None:
        """Każde zatrzymanie procesu modelu na żądanie (Zwolnij GPU, zmiana modelu) idzie tędy: sesja kawałków jest
        przerywana, a nagranie czekające na ostatni skan trafia do kolejki jako całe nagranie (pełna ścieżka)."""
        self.worker.stop()
        self._chunks_abort(reason, flush=False)

    def _chunks_abort(self, reason: str, flush: bool = True) -> None:
        """Przejście na CPU, błąd lub koniec procesu modelu: sesja kawałków kończy się, całe nagranie pełną ścieżką."""
        if self._chunks is not None:
            self._chunks.abort(reason)
        if self._chunk_stop is not None:
            self._chunks_finish(self._chunk_stop["session"].abort(reason), flush=flush)

    def _chunks_stop(self, audio, language: str) -> None:
        """Puszczony klawisz w trybie kawałków: jeśli skan jest w locie, czekamy na niego (mógł zamknąć kawałek)."""
        sess, self._chunks = self._chunks, None
        if self._chunk_stop is not None:
            # poprzednie nagranie wciąż czeka na swój ostatni skan: rozstrzygamy je teraz, żeby kolejność wyników
            # zgadzała się z kolejnością nagrań
            self._chunks_finish(self._chunk_stop["session"].on_timeout())
        self._chunk_stop = {"session": sess, "audio": audio, "language": language, "t_release": time.monotonic()}
        self.live.set_meta(t("live.finishing_chunk") if sess.chunks else t("live.processing_full"))
        plan = sess.on_stop()
        if plan is None:
            self.root.after(int(sess.wait_seconds * 1000), lambda: self._chunks_timeout(sess))
        else:
            self._chunks_finish(plan)

    def _chunks_timeout(self, sess) -> None:
        stop = self._chunk_stop
        if stop is not None and stop["session"] is sess:
            self._chunks_finish(sess.on_timeout())

    def _chunks_finish(self, plan: dict | None, flush: bool = True) -> None:
        stop = self._chunk_stop
        if plan is None or stop is None:
            return
        self._chunk_stop = None
        audio = stop["audio"]
        sr = float(stop["session"].sr)  # ta sama częstotliwość, w której liczone są granice kawałków
        if plan["mode"] == "chunks":
            base = int(plan["base"])
            extra = {
                "chunks_text": plan["chunks_text"], "audio_seconds_total": round(len(audio) / sr, 2),
                "detected": plan["detected"], "language_probability": plan["language_probability"],
                "forced_language": plan["forced_language"], "session": stop["session"].id,
                "last_language": plan["last_language"], "t_release": stop["t_release"],
            }
            log.info("koniec nagrania: %d kawałków gotowych, do przepisania ogon %.1f s z %.1f s",
                     len(plan["chunks_text"]), (len(audio) - base) / sr, len(audio) / sr)
            self.pending.append((audio[base:], plan["language"] or stop["language"], extra, 0))
        else:
            log.info("koniec nagrania: pełna ścieżka (%s)", plan["reason"])
            self.live.set_meta(t("live.processing_full"))
            self.pending.append((audio, stop["language"], None, 0))
        if flush:
            self._flush_pending()
        self._refresh_icon()

    def _on_partial(self, msg: dict) -> None:
        live = self._live
        if live is None or msg.get("session") != live["id"]:
            return  # wynik ze starej sesji (klawisz już puszczony)
        if msg.get("seq") == live["inflight"]:
            live["inflight"] = None
            self.watch.live_answered()
        if msg.get("error") or msg.get("suspect"):
            return  # zostawiamy poprzedni tekst; następny tick spróbuje ponownie
        if msg.get("language") and live["language"] is None:
            live["language"] = msg["language"]  # wykryty raz, trzymany do końca nagrania
        until = msg.get("committed_until")
        if until and msg.get("committed"):
            live["committed"].append(msg["committed"])
            live["until"] = int(until)
        live["tail"] = msg.get("tail") or ""
        self.live.set_text(" ".join(live["committed"]), live["tail"])

    def _live_end(self, processing: bool) -> None:
        """Koniec nagrania: zamykamy sesję podglądu; okno zostaje do chwili wyniku końcowego."""
        self._chunks = None
        self.watch.live_answered()  # na podgląd z zamkniętej sesji już nie czekamy (bez fałszywego ostrzeżenia)
        if self._live is None:
            if not processing:
                self.live.hide()
            return
        self._live = None
        if processing:
            self.live.set_meta(t("live.processing_full"))
        else:
            self.live.hide()

    def toggle_live(self) -> None:
        self.state["live_preview"] = not self.state.get("live_preview", False)
        self._save_state()
        log.info("podgląd na żywo: %s", "włączony" if self.state["live_preview"] else "wyłączony")
        self._refresh_icon()

    def _stop_and_transcribe(self) -> None:
        try:
            audio = self.recorder.stop()
            self.mediapause.dictation_stopped()
            self.recording = self.locked = False
            secs = len(audio) / float(self.cfg["audio"]["sample_rate"])
            if secs < float(self.cfg["hotkey"]["min_recording_seconds"]):
                log.info("nagranie za krótkie (%.2f s), pomijam", secs)
                self._live_end(processing=False)
                return
            if self._chunks is not None:
                self._chunks_stop(audio, self.recording_language)
                return
            if self._chunk_stop is not None:
                # poprzednie nagranie wciąż czeka na ostatni skan, a to idzie bez kawałków (np. podgląd wyłączony):
                # najpierw rozstrzygamy tamto, żeby wyniki przyszły w kolejności nagrań
                self._chunks_finish(self._chunk_stop["session"].on_timeout())
            self._live_end(processing=True)
            self.pending.append((audio, self.recording_language, None, 0))
            self._flush_pending()
        finally:
            self._refresh_icon()

    def _flush_pending(self) -> None:
        if self.worker.state == "ready":
            while self.pending:
                audio, lang, chunks, restarts = self.pending.popleft()
                corr = self._correction_opts()  # raz: ta sama decyzja dla workera i dla limitu strażnika
                extra = cts_watchdog.CORRECTION_EXTRA_SECONDS if corr["enabled"] or corr["cloud"] else 0.0
                # z kawałkami audio to sam ogon: kawałki są już przepisane, więc limit strażnika liczy się od ogona
                self.worker.transcribe(audio, lang, list(self.cfg["language"]["allowed"]), correction=corr, chunks=chunks)
                self.watch.sent(audio, lang, time.monotonic(), restarts, extra=extra, chunks=chunks)
                self.inflight += 1
        elif self.worker.state in ("off", "error"):
            self._start_worker()  # użytkownik dyktuje, więc ładujemy model (nagranie czeka w kolejce)

    # --- proces modelu ---
    def _start_worker(self, manual: bool = False) -> None:
        if manual:
            self._start_failures = 0
        elif self._start_failures >= MAX_START_FAILURES:
            dropped = len(self.pending)
            self.pending.clear()
            self._file_job = None
            self.inflight = 0
            self.worker.state = "error"
            log.error("proces modelu padł %d razy z rzędu, nie próbuję dalej (odrzucono %d nagrań)", self._start_failures, dropped)
            self.window.show(t("error.worker_restarts"), t("error.model_title"))
            self._refresh_icon()
            return
        try:
            self.worker.start(self.state["model"], correction_on_start=self._local_correction())
            self._mediapause_pids()
        except Exception as e:
            log.exception("nie mogę uruchomić procesu modelu")
            self.worker.state = "error"
            self.pending.clear()
            self._file_job = None
            self.inflight = 0
            self.window.show(t("error.load_model", error=e), t("error.title"))
        self._refresh_icon()

    def _on_worker(self, msg: dict) -> None:
        pid = msg.get("_pid")
        ev = msg.get("event")
        if pid != self.worker.pid:  # zdarzenie ze starego (zatrzymanego) procesu: tylko notujemy
            log.debug("zdarzenie ze starego procesu modelu (pid %s): %s", pid, ev)
            return
        if ev == "ready":
            self.worker.state = "ready"
            self.worker.info = {k: msg.get(k) for k in ("model", "device", "compute_type", "load_seconds")}
            self._ready_pids.add(pid)
            self._start_failures = 0
            log.info(
                "model gotowy: %s @ %s/%s w %s s",
                msg.get("model"), msg.get("device"), msg.get("compute_type"), msg.get("load_seconds"),
            )
            self.state["gpu_loaded"] = True
            self._save_state()
            self.idle.touch(time.monotonic())  # świeżo załadowany model nie jest zwalniany od razu
            self._notify_cpu(msg)
            self._first_run_tip()
            self._sync_correction()  # przełącznik zmieniony w trakcie ładowania: proces wystartował ze starym stanem
            self._flush_pending()
            self._flush_file()
        elif ev == "fallback":
            log.warning("fallback: %s", msg.get("message"))
            self.worker.info["device"] = "cpu"
            self._chunks_abort("model przeszedł na CPU")
            self.watch.answered("fallback", time.monotonic())
            self._cpu_notice_shown = True  # ten dymek już mówi o CPU: bez drugiego zaraz po „ready”
            self._notify(t("notify.fallback"))
        elif ev == "correction":
            self._on_correction(msg)
        elif ev == "partial":
            # każda odpowiedź na podgląd bieżącego procesu to znak życia, także spóźniona po końcu sesji
            self.watch.live_answered()
            self._on_partial(msg)
            return  # bez odświeżania ikony: podgląd nie zmienia stanu programu
        elif ev == "chunk":
            self._on_chunk(msg)
        elif ev == "file_info":
            seconds = float(msg.get("audio_seconds") or 0.0)
            self.watch.file_info(seconds, time.monotonic())
            if self._file_job is not None:
                self._file_job.update(seconds=seconds, done=0.0, t0=time.monotonic())
                self.window.update(FILE_TAG, meta=self._file_meta())
        elif ev == "file_progress":
            if self._file_job is not None:
                self._file_job["done"] = float(msg.get("done_seconds") or 0.0)
                self.window.update(FILE_TAG, text=msg.get("text") or "", meta=self._file_meta())
            return  # jak podgląd: postęp nie zmienia stanu programu, więc bez odświeżania ikony
        elif ev == "result":
            self.inflight = max(0, self.inflight - 1)
            self.idle.touch(time.monotonic())
            self.watch.answered("result", time.monotonic())
            if msg.get("device"):
                self.worker.info["device"] = msg["device"]
            if msg.get("source") == "file":
                self._show_file_result(msg)
            else:
                self._show_result(msg)
        elif ev == "send_failed":
            # nagranie wraca na początek kolejki; proces zaraz zgłosi 'exited' i zdecydujemy o restarcie
            failed = msg.get("msg") or {}
            self.worker.state = "error"
            if failed.get("cmd") == "chunk_scan":
                self._chunks_abort("wysyłka skanu nie powiodła się", flush=False)
            elif failed.get("cmd") == "transcribe":
                self.inflight = max(0, self.inflight - 1)
                if failed.get("file"):
                    self._file_requeue()  # plik pójdzie jeszcze raz, gdy nowy proces modelu będzie gotowy
                # podgląd (partial) też niesie audio, ale to nie nagranie do przepisania — do kolejki tylko transcribe
                if failed.get("audio") is not None:
                    # Ponowienie ogona zachowuje przepisane kawałki (pola CHUNK_FIELDS jadą z nim), ale poziom „tło”
                    # sesji żyje w procesie modelu i ginie z restartem: nowy proces oceni ogon bez odniesienia.
                    chunks = {k: failed[k] for k in CHUNK_FIELDS if k in failed} or None
                    restarts = next((it["restarts"] for it in self.watch.items if it["audio"] is failed["audio"]), 0)
                    self.watch.discard(failed["audio"])
                    self.pending.appendleft((failed["audio"], failed.get("language", "auto"), chunks, restarts))
        elif ev == "error":
            if msg.get("fatal"):
                self._fatal_pids.add(pid)
                self.worker.state = "error"
                self._chunks_abort("błąd procesu modelu", flush=False)
                # błąd fatalny = model się nie załaduje: nagrania z kolejki (także po przerwanej sesji kawałków)
                # przepadają jak dotąd, użytkownik dostaje okno z błędem
                self.pending.clear()
                self._file_job = None
                self.inflight = 0
                self.watch.clear()
            else:
                self.inflight = max(0, self.inflight - 1)
                self.watch.answered("error", time.monotonic())
                if msg.get("source") == "file":
                    self._file_job = None
            log.error("proces modelu: %s", msg.get("message"))
            self.window.show(worker_error_text(msg), t("error.title"))
        elif ev == "exited":
            code = msg.get("exitcode")
            expected = pid in self._fatal_pids
            if pid not in self._ready_pids:
                self._start_failures += 1
            self.inflight = 0
            self._chunks_abort("proces modelu zakończył się", flush=False)
            self.watch.clear()  # jak dotąd: nagrania w trakcie przepisywania giną razem z procesem
            # Plik w trakcie przepisywania też ginie, bez ponawiania: długi plik mógł sam wyczerpać pamięć procesu.
            file_lost = self._file_job is not None and self._file_job["sent"]
            if file_lost:
                self._file_job = None
            if not expected:
                log.error("proces modelu zakończył się nieoczekiwanie (kod %s)", code)
                self.worker.state = "error"
                if file_lost:
                    self.window.show(t("file.error_stopped"), t("error.title"))
                if self.pending or self._file_job is not None:
                    self._start_worker()  # ktoś czeka na wynik: próbujemy ponownie (z limitem prób)
                elif not file_lost:
                    self._notify(t("notify.exited", code=code))
        self._refresh_icon()

    def _check_watchdog(self) -> None:
        """Co sekundę (z _tick): czy proces modelu odpowiada. Zawieszony = restart i ponowna wysyłka nagrań."""
        now = time.monotonic()
        silent = self.watch.live_overdue(now)
        if silent is not None:
            log.warning("podgląd: proces modelu nie odpowiada od %.0f s (bez restartu)", silent)
        cpu = (self.worker.info or {}).get("device") == "cpu"
        stuck = self.watch.overdue(now, cpu=cpu)
        if stuck is None:
            return
        log.warning("proces modelu nie odpowiada od %.0f s (audio %.1f s), restartuję", now - stuck["t"], stuck["seconds"])
        self._dump_hang_state()
        items = self.watch.take_all()
        self.worker.stop(graceful=False)
        # Sesja kawałków żyje w zatrzymanym procesie (stan „until”, poziom tła): przerywamy ją, a nagranie czekające
        # na ostatni skan idzie do kolejki całe, pełną ścieżką — tak jak przy „Zwolnij GPU”.
        self._chunks_abort("proces modelu zawiesił się — restart", flush=False)
        self.inflight = 0
        if self._live is not None:
            self._live["inflight"] = None
        self.watch.live_answered()
        requeue = []
        for it in items:
            if it.get("file"):
                # Pliku nie mamy w pamięci jak nagrania i nie wysyłamy go drugi raz po zawieszeniu na nim samym;
                # gdy tylko czekał w kolejce za zawieszonym nagraniem, pójdzie jeszcze raz po starcie procesu.
                if it is stuck:
                    log.error("plik (audio %.1f s): proces modelu nie odpowiedział w limicie, rezygnuję", it["seconds"])
                    self._file_job = None
                    self.window.show(t("file.error_hang"), t("error.model_title"))
                elif self._file_job is not None:
                    self._file_job["sent"] = False
                continue
            restarts = it["restarts"] + (1 if it is stuck else 0)
            if restarts > cts_watchdog.MAX_RESTARTS_PER_RECORDING:
                log.error("nagranie %.1f s: proces modelu zawiesił się na nim %d razy, rezygnuję", it["seconds"], restarts)
                self.history.appendleft(t("history.not_transcribed", prefix=t("history.error_prefix"),
                                          seconds=it["seconds"]))
                self.window.show(t("error.hang_twice"), t("error.model_title"))
                continue
            requeue.append((it["audio"], it["language"], it.get("chunks"), restarts))
        if stuck["restarts"] == 0 and not stuck.get("file"):
            self._notify(t("notify.hang"))
        self.pending.extendleft(reversed(requeue))
        self._start_worker()  # z limitem MAX_START_FAILURES; nagrania z kolejki pójdą po gotowości modelu
        self._refresh_icon()

    def _dump_hang_state(self) -> None:
        """Stan strony głównej i stos jej wątków do logs\\worker-hang.log: przy zawieszeniu trzeba wiedzieć, czy stoi
        proces modelu, czy np. wątek wysyłki w procesie głównym. Tylko stan i stos, bez treści dyktowania."""
        diag = self.worker.diagnostics()
        log.warning("strażnik: stan procesu głównego %s", diag)
        if not self.cfg["model"].get("hang_dump", True):
            return
        try:
            C.LOG_DIR.mkdir(exist_ok=True)
            # ten sam plik i schemat rotacji co zrzuty procesu modelu; zawieszony proces modelu może go jeszcze
            # trzymać otwartym (Windows) — wtedy rotacja się nie uda i dopisujemy dalej, zrzut ważniejszy
            cts_logs.rotate_if_large(C.LOG_DIR / "worker-hang.log", log)
            with open(C.LOG_DIR / "worker-hang.log", "a", encoding="utf-8") as f:
                f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} strażnik w procesie głównym: {diag}\n")
                f.flush()
                faulthandler.dump_traceback(file=f, all_threads=True)
        except Exception:
            log.exception("zrzut stosu procesu głównego")

    def _show_result(self, msg: dict) -> None:
        self.live.hide()  # czystopis zastępuje brudnopis
        text = (msg.get("text") or "").strip()
        lang = msg.get("language") or "?"
        info = self.worker.info or {}
        meta = t("result.meta", lang=lang_name(lang), prob=msg.get("language_probability", 0),
                 audio=msg.get("audio_seconds", 0), secs=msg.get("seconds", 0), model=info.get("model"),
                 device=msg.get("device") or info.get("device"))
        if msg.get("chunks"):
            meta += t("result.meta_chunks", n=msg["chunks"])
        if msg.get("t_release") is not None:
            # kryterium trybu kawałków mierzone tam, gdzie czeka użytkownik: od puszczenia klawisza do wyniku
            log.info("puszczenie klawisza → wynik %.2f s (kawałki: %d)", time.monotonic() - float(msg["t_release"]),
                     int(msg.get("chunks") or 0))
        if not text:
            self.window.show(t("result.no_speech"), meta)
            return
        raw_text, alt_text = text, None
        corr = msg.get("correction") or {}
        if corr:
            label = t("result.backend_cloud") if corr.get("backend") == "anthropic" else t("result.backend_local")
            if corr.get("applied") and msg.get("corrected"):
                text = msg["corrected"]
                alt_text = raw_text
                meta += t("result.meta_corrected", backend=label, secs=corr.get("seconds", 0),
                          change=corr.get("change", 0))
            else:
                # powód pochodzi z procesu modelu (cts_correct, cts_worker) i jest poza warstwą tłumaczeń;
                # niepowodzenie (error_kind) zamiast surowego wyjątku dostaje zrozumiałe zdanie, szczegół jest w logu
                reason = corr.get("reason") or t("result.reason_none")
                if corr.get("error_kind"):
                    log.warning("korekta przy dyktowaniu niedostępna (%s, %s)", corr.get("backend"), corr["error_kind"])
                    reason = correction_error_short(corr["error_kind"])
                meta += t("result.meta_not_corrected", reason=reason)
        copied = self.copy_to_clipboard(text)
        self.history.appendleft(text)
        log.info("wynik: %d znaków, język %s, %.2f s%s", len(text), lang, msg.get("seconds", 0),
                 " (po korekcie)" if alt_text else "")
        mismatch = msg.get("mismatch")
        if mismatch:
            # Wymuszony język nie pasuje do nagrania: pokazujemy okienko (nawet w quick add), żeby nie
            # wkleić po cichu tłumaczenia zamiast transkrypcji.
            self.window.show(text, t("result.mismatch", heard=lang_name(mismatch), forced=lang_name(lang)) + meta)
            self._notify(t("notify.mismatch", heard=lang_name(mismatch)))
            return
        if copied and self.state.get("quick_add"):
            try:
                import cts_paste

                if cts_paste.paste_to_foreground():
                    log.info("quick add: wklejono do aktywnego okna")
                    return
                log.info("quick add: brak obcego aktywnego okna, pokazuję okienko")
            except Exception:
                log.exception("quick add: wklejanie nie powiodło się, pokazuję okienko")
        self.window.show(text, meta + (t("result.in_clipboard") if copied else t("result.clipboard_unavailable")),
                         alt_text=alt_text)

    # --- plik audio z menu ---
    def transcribe_file(self, language: str = "auto") -> None:
        """Pozycja menu: systemowe okno wyboru pliku, potem transkrypcja w procesie modelu (lokalnie, jak dyktowanie)."""
        if self._file_job is not None:
            return
        import cts_window

        patterns = " ".join(f"*{ext}" for ext in FILE_EXTENSIONS)
        path = cts_window.ask_audio_file(self.root, t("file.dialog_title"),
                                         [(t("file.types_audio"), patterns), (t("file.types_all"), "*.*")])
        if path:
            self.start_file_job(path, language)

    def start_file_job(self, path: str, language: str = "auto") -> bool:
        if self._file_job is not None:
            return False
        self._file_job = {"path": str(path), "language": language, "sent": False, "seconds": 0.0, "done": 0.0,
                          "t0": time.monotonic()}
        # bez nazwy pliku: nazwy plików użytkownika nie trafiają do logu, tak jak treść dyktowania
        log.info("plik: przyjęty do transkrypcji (%s, język %s)", Path(path).suffix.lower() or "bez rozszerzenia", language)
        self.idle.touch(time.monotonic())
        self._flush_file(manual=True)
        # Okienko od razu: plik liczy się minutami, a bez niego nie widać, czy cokolwiek się dzieje. Potem jest tylko
        # odświeżane (bez zabierania fokusu), a tekst roboczy dopisuje się w nim w miarę postępu.
        self.window.show("", self._file_meta(), tag=FILE_TAG)
        self._refresh_icon()
        return True

    def _flush_file(self, manual: bool = False) -> None:
        job = self._file_job
        if job is None or job["sent"]:
            return
        if self.worker.state == "ready":
            # Bez korekty AI: jest strojona pod krótkie dyktowanie, a długi tekst szedłby przez nią minutami.
            self.worker.transcribe(None, job["language"], list(self.cfg["language"]["allowed"]), file=job["path"])
            self.watch.sent_file(job["path"], job["language"], time.monotonic())
            self.inflight += 1
            job["sent"] = True
            self.window.update(FILE_TAG, meta=self._file_meta())
        elif self.worker.state in ("off", "error"):
            self._start_worker(manual=manual)  # użytkownik wskazał plik, więc ładujemy model (plik czeka)

    def _file_requeue(self) -> None:
        """Proces modelu jest zatrzymywany, a plik był już wysłany: pójdzie jeszcze raz, gdy nowy proces będzie gotowy."""
        if self._file_job is not None and self._file_job["sent"]:
            self._file_job.update(sent=False, seconds=0.0, done=0.0)
            self.watch.discard_file()
            self.window.update(FILE_TAG, text="", meta=self._file_meta())

    def cancel_file(self) -> None:
        job = self._file_job
        if job is None:
            return
        self._file_job = None
        log.info("plik: transkrypcja przerwana na żądanie")
        self.window.update(FILE_TAG, meta=t("file.cancelled"))
        if job["sent"]:
            # Proces modelu nie umie przerwać pracy w połowie pliku: zatrzymujemy go i startujemy od nowa, a nagrania
            # czekające za plikiem wracają do kolejki (ta sama droga co po zawieszeniu).
            items = [it for it in self.watch.take_all() if not it.get("file")]
            self.worker.stop(graceful=False)
            self._chunks_abort("przerwano transkrypcję pliku", flush=False)
            self.inflight = 0
            if self._live is not None:
                self._live["inflight"] = None
            self.watch.live_answered()
            self.pending.extendleft(reversed([(it["audio"], it["language"], it.get("chunks"), it["restarts"])
                                              for it in items]))
            self._start_worker(manual=True)
        self._refresh_icon()

    def _file_status(self) -> str:
        job = self._file_job or {}
        seconds = float(job.get("seconds") or 0.0)
        if not job.get("sent") or seconds <= 0:
            return t("status.file")
        done = float(job.get("done") or 0.0)
        if done > 0:
            return t("status.file_progress", percent=file_percent(done, seconds))
        return t("status.file_len", minutes=int(seconds // 60), seconds=int(seconds % 60))

    def _file_meta(self) -> str:
        """Wiersz opisu w okienku na czas pracy nad plikiem: etap, procent i szacowany czas do końca."""
        job = self._file_job or {}
        if not job.get("sent"):
            return t("file.progress_loading")
        total = float(job.get("seconds") or 0.0)
        if total <= 0:
            return t("file.progress_reading")
        done = float(job.get("done") or 0.0)
        if done <= 0:
            return t("file.progress_start", length=duration_text(total))
        # czas do końca z dotychczasowego tempa: pierwszy kawałek bywa wolniejszy (rozgrzewka), potem się wyrównuje
        remaining = (time.monotonic() - float(job.get("t0") or 0.0)) * (total - done) / done
        return t("file.progress", percent=file_percent(done, total), remaining=duration_text(remaining))

    def _show_file_result(self, msg: dict) -> None:
        """Wynik pliku: okienko z tekstem i plik .txt obok nagrania. Bez schowka i bez szybkiego wklejania: plik
        przepisuje się minutami, a użytkownik w tym czasie pracuje w innym oknie i ma w schowku coś swojego."""
        job, self._file_job = self._file_job, None
        if job is None:
            return
        text = (msg.get("text") or "").strip()
        lang = msg.get("language") or "?"
        info = self.worker.info or {}
        meta = t("result.meta", lang=lang_name(lang), prob=msg.get("language_probability", 0),
                 audio=msg.get("audio_seconds", 0), secs=msg.get("seconds", 0), model=info.get("model"),
                 device=msg.get("device") or info.get("device"))
        log.info("plik: wynik %d znaków, audio %.1f s, język %s, %.2f s", len(text), float(msg.get("audio_seconds") or 0),
                 lang, float(msg.get("seconds") or 0))
        if not text:
            self.window.show(t("result.no_speech"), meta)
            return
        try:
            out = file_output_path(Path(job["path"]))
            out.write_text(text + "\n", encoding="utf-8")
            meta += t("file.saved", path=out)
        except OSError as e:
            log.warning("plik: nie mogę zapisać tekstu obok nagrania (%s)", type(e).__name__)
            meta += t("file.not_saved")
        if msg.get("mismatch"):
            meta = t("result.mismatch", heard=lang_name(msg["mismatch"]), forced=lang_name(lang)) + meta
        self.history.appendleft(text)
        self.window.show(text, meta)

    def _correction_opts(self) -> dict:
        return {"enabled": bool(self.state.get("correction")), "cloud": bool(self.state.get("correction_cloud"))}

    # --- akcje z menu ---
    def toggle_correction(self) -> None:
        self.state["correction"] = not self.state.get("correction", False)
        if not self.state["correction"]:
            self.state["correction_cloud"] = False
        self._save_state()
        log.info("korekta AI: %s", "włączona" if self.state["correction"] else "wyłączona")
        self._sync_correction()
        self._refresh_icon()

    def _local_correction(self) -> bool:
        # Korekta w chmurze nie używa lokalnego modelu, więc trzymanie go wtedy w VRAM (2,4 GB) nic nie daje.
        return bool(self.state.get("correction")) and not self.state.get("correction_cloud")

    def _sync_correction(self) -> None:
        """Przełącznik rządzi modelem: lokalna korekta włączona = model w pamięci, inaczej zwolniony (2,4 GB VRAM).

        Gdy proces modelu nie jest gotowy, nic nie wysyłamy: przy starcie dostaje stan w correction_on_start,
        a zmianę w trakcie ładowania nadrabia obsługa `ready`."""
        enabled = self._local_correction()
        if self.worker.state != "ready" or enabled == self.worker.correction_loaded:
            return
        try:
            self.worker.correction(enabled)
            self.worker.correction_loaded = enabled  # bieżący proces ma już ten stan (albo zgłosi błąd)
        except Exception:
            log.exception("wysyłka komendy correction")

    def _on_correction(self, msg: dict) -> None:
        if not msg.get("error"):
            if msg.get("skipped"):  # nic nie zrobiono (wyłączenie bez modelu, włączenie na CPU): bez mylącego wpisu
                log.debug("model korekty: bez zmian (%s)", "włączenie" if msg.get("enabled") else "wyłączenie")
            else:
                log.info("model korekty %s (%.1f s)", "załadowany" if msg.get("enabled") else "zwolniony",
                         msg.get("seconds", 0))
            return
        log.error("model korekty (%s): %s", correction_kind(msg.get("error_kind")), msg.get("error"))
        if msg.get("enabled") and self._local_correction():
            # ładowanie nie wyszło: cofamy przełącznik, żeby tray nie udawał, że korekta działa. Gdy w międzyczasie
            # użytkownik wyłączył korektę albo przeszedł na chmurę, błąd lokalnego modelu go już nie dotyczy.
            self.state["correction"] = False
            self._save_state()
            # Po cofnięciu proces mógł już dostać późniejsze włączenie (wł. z błędem / wył. / wł. z sukcesem) —
            # synchronizacja wysyła wtedy wyłączenie, żeby model nie został w pamięci przy wyłączonym przełączniku.
            self._sync_correction()
            self._refresh_icon()
            title, text = correction_error_text(msg.get("error_kind"))
            self.window.show(text, title)

    def toggle_cloud(self) -> None:
        new = not self.state.get("correction_cloud", False)
        self.state["correction_cloud"] = new
        if new:
            self.state["correction"] = True
            log.warning("korekta w CHMURZE włączona: tekst dyktowania będzie wysyłany do Anthropic")
            self._notify(t("notify.cloud_on"))
        else:
            log.info("korekta w chmurze wyłączona")
        self._save_state()
        self._sync_correction()
        self._refresh_icon()
    def toggle_gpu(self) -> None:
        if self.worker.state in ("off", "error"):
            self.state["gpu_loaded"] = True
            self.idle.touch(time.monotonic())
            self._start_worker(manual=True)
        else:
            dropped = self._unload_model()
            log.info("model wyładowany na żądanie (GPU wolne)%s", f", odrzucono {dropped} nagrań w kolejce" if dropped else "")
        self._refresh_icon()

    def _unload_model(self) -> int:
        """Wspólna ścieżka „Zwolnij GPU” (ręcznie i po bezczynności). Zwraca liczbę odrzuconych nagrań z kolejki.
        Zdarzenie 'exited' zatrzymanego procesu przychodzi już ze „starego” pid i jest pomijane, więc sesję kawałków
        kończymy tutaj (_stop_worker); kolejka jest odrzucana jak dotąd, a z nią nagranie czekające na skan."""
        self._stop_worker("model wyładowany")
        dropped = len(self.pending)
        self.pending.clear()
        self._file_job = None  # plik w kolejce albo w trakcie przepada razem z nagraniami
        self.inflight = 0
        self.watch.clear()  # model wyładowany na żądanie: brak odpowiedzi to nie zawieszenie
        self.state["gpu_loaded"] = False
        self._save_state()
        return dropped

    def set_unload_minutes(self, minutes: int) -> None:
        self.state["unload_after_minutes"] = cts_idle.normalize_minutes(minutes)
        self.idle.set_minutes(self.state["unload_after_minutes"], time.monotonic())
        self._save_state()
        log.info("zwalnianie karty po bezczynności: %s",
                 f"po {self.idle.minutes} min" if self.idle.minutes else "wyłączone")
        self._refresh_icon()

    def set_language(self, mode: str) -> None:
        self.state["language_mode"] = mode
        self._save_state()
        log.info("język: %s", mode)
        self._refresh_icon()

    def set_ui_language(self, lang: str) -> None:
        """Język interfejsu z panelu: zapis do state.json, działa po ponownym uruchomieniu (okna i menu są budowane
        raz, a przełączenie w locie zostawiłoby interfejs w połowie w starym języku)."""
        self.state["ui_language"] = I18N.normalize(lang)
        self._save_state()
        log.info("język interfejsu: %s (po ponownym uruchomieniu)", self.state["ui_language"])

    def _mediapause_pids(self) -> None:
        """Własne PID (proces główny i bieżący proces modelu): ich nagrywanie to nie „inna aplikacja”. Po każdym starcie
        procesu modelu od nowa, bo restart zmienia jego PID."""
        self.mediapause.set_own_pids([os.getpid(), self.worker.pid])

    def _configure_mediapause(self) -> None:
        self.mediapause.configure(enabled=bool(self.state.get("media_pause_mic")),
                                  during_dictation=bool(self.state.get("media_pause_dictation", True)))

    def toggle_media_pause_mic(self) -> None:
        self.state["media_pause_mic"] = not self.state.get("media_pause_mic", False)
        self._configure_mediapause()  # działa bez restartu; wyłączenie wznawia to, co zapauzowano
        self._save_state()
        log.info("pauza multimediów przy zajętym mikrofonie: %s",
                 "włączona" if self.state["media_pause_mic"] else "wyłączona")
        self._refresh_icon()

    def toggle_media_pause_dictation(self) -> None:
        self.state["media_pause_dictation"] = not self.state.get("media_pause_dictation", True)
        self._configure_mediapause()
        self._save_state()
        log.info("pauza multimediów także podczas dyktowania: %s",
                 "włączona" if self.state["media_pause_dictation"] else "wyłączona")
        self._refresh_icon()

    def toggle_media_pause_other(self) -> None:
        """Drugi wyzwalacz pauzy: inna aplikacja zaczyna grać. Niezależny od pauzy przy mikrofonie."""
        self.state["media_pause_other"] = not self.state.get("media_pause_other", False)
        self.mediapause.configure(other=self.state["media_pause_other"])  # wyłączenie wznawia to, co zapauzowano
        self._save_state()
        log.info("pauza multimediów, gdy inna aplikacja zaczyna grać: %s",
                 "włączona" if self.state["media_pause_other"] else "wyłączona")
        self._refresh_icon()

    def toggle_media_pause_fade(self) -> None:
        """Płynne wyciszanie zamiast nagłego cięcia (tylko w panelu ustawień). Wyłączenie przywraca głośność od razu."""
        self.state["media_pause_fade"] = not self.state.get("media_pause_fade", True)
        self.mediapause.configure(fade=self.state["media_pause_fade"])
        self._save_state()
        log.info("pauza multimediów z płynnym wyciszaniem: %s",
                 "włączona" if self.state["media_pause_fade"] else "wyłączona")

    def _save_fade_volumes(self, saved: dict) -> None:
        """Głośność aplikacji sprzed ściszenia (z wątku pauzy multimediów), zapisana od razu: po awarii programu
        następny start ją przywróci. Nowy słownik zamiast zmiany w miejscu: zapis z wątku głównego go nie rozjedzie."""
        self.state["media_pause_fade_saved"] = dict(saved)
        self._save_state()

    def toggle_mic_guard(self) -> None:
        self.state["mic_guard"] = not self.state.get("mic_guard", False)
        self.micguard.configure(enabled=self.state["mic_guard"])
        self._save_state()
        log.info("pilnowanie głośności mikrofonu: %s", "włączone" if self.state["mic_guard"] else "wyłączone")
        self._refresh_icon()  # znacznik w trayu: przełączenie z menu albo z panelu widać od razu

    def set_mic_guard_level(self, level: int) -> None:
        self.state["mic_guard_level"] = cts_micguard.normalize_level(level)
        self.micguard.configure(level=self.state["mic_guard_level"])
        self._save_state()
        log.info("pilnowanie głośności mikrofonu: cel %d%%", self.state["mic_guard_level"])
        self._refresh_icon()  # podpis przełącznika w trayu pokazuje wartość

    def toggle_quick_add(self) -> None:
        self.state["quick_add"] = not self.state.get("quick_add", False)
        self._save_state()
        log.info("quick add: %s", "włączony" if self.state["quick_add"] else "wyłączony")
        self._refresh_icon()

    def set_model(self, key: str) -> None:
        if key == self.state["model"]:
            return
        self.state["model"] = key
        self._save_state()
        log.info("model: %s", key)
        if self.worker.state != "off":
            self._stop_worker("zmiana modelu")  # nagranie idzie pełną ścieżką po załadowaniu nowego modelu
            self.inflight = 0
            self._file_requeue()
            self.watch.clear()
            self._start_worker(manual=True)  # nagrania z kolejki pójdą po załadowaniu
        self._refresh_icon()

    def show_settings(self) -> None:
        """Okno „Ustawienia…” z traya. Widok budowany leniwie (Tk), logika w cts_settings.SettingsModel."""
        if self._settings_window is None:
            import cts_settings_window

            model = cts_settings.SettingsModel(self.cfg, self.state)
            self._settings_window = cts_settings_window.SettingsWindow(
                self.root, model, self.apply_settings, self.save_vocabulary_text, self.settings_lock,
                keys=cts_settings.KeysModel(self.cfg, self.state), set_keys_fn=self.set_hotkeys,
                suspend_keys_fn=self.suspend_hotkeys, key_lock_fn=self.hotkey_lock)
        self._settings_window.show()

    def show_about(self) -> None:
        """Okno „O programie…” z traya: jedno naraz, ponowny klik podnosi istniejące. Dane okna w cts_about."""
        if self._about_window is None:
            import cts_about

            self._about_window = cts_about.AboutWindow(self.root, on_help=self.show_help)
        self._about_window.show()

    def help_info(self) -> dict:
        """Dane okna „Jak używać…” z bieżących klawiszy i progu stuknięcia (cts_help)."""
        return cts_help.help_info(self.hotkeys, self.cfg["hotkey"]["tap_lock_seconds"], key_label)

    def show_help(self) -> None:
        """Okno „Jak używać…” (z Narzędzi i z okna About): jedno naraz, ponowny klik podnosi istniejące."""
        if self._help_window is None:
            self._help_window = cts_help.HelpWindow(self.root, self.help_info)
        self._help_window.show()

    def _first_run_tip(self) -> None:
        """Jednorazowa podpowiedź po pierwszym uruchomieniu, gdy model jest gotowy; znacznik w state.json."""
        if not cts_help.should_show_first_run_tip(self.state):
            return
        self._notify(cts_help.first_run_tip(self.hotkeys, self.cfg["hotkey"]["tap_lock_seconds"], key_label))
        self.state[cts_help.TIP_FLAG] = True
        self._save_state()

    def hotkey_lock(self) -> tuple[bool, str]:
        """(można zmienić klawisz, powód) — w trakcie nagrywania nie (cts_settings.KeysModel.can_change)."""
        return cts_settings.KeysModel.can_change(self.recording)

    def suspend_hotkeys(self, suspended: bool) -> None:
        """Okno przechwycenia klawisza: na ten czas hook niczego nie połyka (bieżący klawisz dyktowania też trafia do
        okna, zamiast zaczynać nagranie); po zamknięciu okna wracają bieżące klawisze."""
        self.hook.set_keys([] if suspended else list(self.hotkeys))

    def set_hotkeys(self, names: dict) -> tuple[bool, str]:
        """Nowe klawisze z panelu: od razu w hooku (bez restartu), w state.json („hotkeys”), w wierszu traya, w oknie
        „Jak używać” i w podpowiedzi powitalnej. (zmieniono, komunikat błędu). Walidacja z komunikatem: KeysModel."""
        ok, why = self.hotkey_lock()
        if not ok:
            log.info("klawisze: zmiana odrzucona (nagrywanie w toku)")
            return False, why
        clean = {f: str(names.get(f) or "").strip() for f in C.HOTKEY_FIELDS}
        try:
            new_map = C.hotkey_map(self.cfg, clean)
        except ValueError as e:
            return False, t("settings.key_failed", error=e)
        self.hotkeys = new_map
        self.state["hotkeys"] = clean
        self.hook.set_keys(list(new_map))
        self._save_state()
        if self._help_window is not None:
            self._help_window.refresh()
        log.info("klawisze z panelu: %s", self._keys_line())
        self._refresh_icon()
        return True, ""

    def settings_lock(self) -> tuple[bool, str]:
        """(można zapisać, powód blokady) — okno odpytuje to przez cały czas, gdy jest widoczne."""
        # nagranie czekające na ostatni skan kawałka (_chunk_stop) też jest przepisywaniem w toku
        busy = bool(self.inflight or self.pending or self._chunk_stop is not None)
        return cts_settings.SettingsModel.can_save(self.recording, busy)

    def apply_settings(self, changes: list) -> bool:
        """Zmiany z panelu przez te same metody co tray (jedno źródło stanu: self.state, zapis do state.json).
        False = odrzucone (nagrywanie albo przepisywanie w toku), nic nie zmieniono."""
        ok, why = self.settings_lock()
        if not ok:
            log.info("ustawienia: zapis odrzucony (%s)", why)
            return False
        for name, args in cts_settings.SettingsModel(self.cfg, self.state).actions(changes):
            getattr(self, name)(*args)
        if changes:
            log.info("ustawienia z panelu: %s", ", ".join(c.key for c in changes))  # nazwy ustawień, bez treści
        self._refresh_icon()
        return True

    def save_vocabulary_text(self, text: str) -> tuple[bool, str]:
        """Zapis słownika z panelu: (zapisano, komunikat do okna). Blokada sprawdzana PRZED zapisem pliku — plik
        zapisany w trakcie nagrania bez przeładowania modelu rozjechałby się z tym, co model faktycznie zna."""
        ok, why = self.settings_lock()
        if not ok:
            return False, t("settings.not_saved", reason=why)
        model = cts_settings.SettingsModel(self.cfg, self.state)
        try:
            change = model.save_vocabulary(text)
        except (OSError, ValueError) as e:
            return False, t("settings.not_saved", reason=e)
        if change is None:
            return True, t("vocab.unchanged")
        if not change.reload:
            return True, t("vocab.comments_only")
        unloaded = self.worker.state == "off"
        self.apply_settings([change])
        if unloaded:
            return True, t("vocab.saved_next_start", n=change.new)
        return True, t("vocab.saved_reload", n=change.new)

    def reload_model(self) -> None:
        """Nowy słownik nazw: proces modelu czyta go przy starcie, więc ta sama ścieżka co zmiana modelu
        (stop + start, kolejka nagrań czeka). Gdy model jest wyładowany, wczyta nowy słownik przy następnym starcie.
        W stanie „error” też startujemy od nowa (z wyzerowanym licznikiem nieudanych startów, jak „Załaduj model”):
        zapis słownika to świadoma akcja użytkownika, a nowy proces i tak jest jedyną drogą do nowego słownika."""
        if self.worker.state == "off":
            log.info("słownik zapisany; model wyładowany, wczyta go przy następnym starcie")
            return
        self._stop_worker("przeładowanie po zmianie słownika")  # przerywa też sesję kawałków
        self.inflight = 0
        self._file_requeue()
        self._start_worker(manual=True)
        log.info("przeładowanie modelu po zmianie słownika")
        self._refresh_icon()

    def show_last(self) -> None:
        # wpis [błąd] to informacja, nie tekst do skopiowania: „ostatni tekst” to ostatnia prawdziwa transkrypcja
        last = next((h for h in self.history if not is_history_error(h)), None)
        if last is not None:
            self.window.show(last, t("result.last"))
        else:
            self.window.show(t("result.none_yet"), "")

    def recall(self, text: str) -> None:
        if is_history_error(text):
            return
        copied = self.copy_to_clipboard(text)
        self.window.show(text, t("result.from_history") + (t("result.in_clipboard") if copied else ""))

    def copy_to_clipboard(self, text: str) -> bool:
        allow_history = bool(self.cfg["privacy"]["clipboard_history"])
        try:
            import cts_clipboard

            cts_clipboard.set_text(text, allow_history=allow_history)
            return True
        except Exception as e:
            log.warning("schowek Win32: %s, próbuję przez Tk", e)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
            return True
        except Exception:
            log.exception("schowek niedostępny")
            return False

    # --- tray ---
    def _ui(self, fn, *args):
        """Akcje menu pystray działają w jego wątku; przerzucamy je do wątku Tk."""

        def action(*_):
            self.events.put(("ui", lambda: fn(*args)))

        return action

    def _build_menu(self):
        from pystray import Menu
        from pystray import MenuItem as Item

        lang_items = [
            Item(
                t("tray.lang_auto"),
                self._ui(self.set_language, "auto"),
                checked=lambda i: self.state["language_mode"] == "auto",
                radio=True,
            )
        ]
        for l in self.cfg["language"]["allowed"]:
            lang_items.append(
                Item(
                    lang_name(l).capitalize(),
                    self._ui(self.set_language, l),
                    checked=lambda i, l=l: self.state["language_mode"] == l,
                    radio=True,
                )
            )
        idle_items = [
            Item(cts_idle.item_label(m), self._ui(self.set_unload_minutes, m),
                 checked=lambda i, m=m: int(self.state.get("unload_after_minutes", 0)) == m, radio=True)
            for m in cts_idle.menu_minutes(self.state.get("unload_after_minutes", 0))
        ]
        model_items = [
            Item(k, self._ui(self.set_model, k), checked=lambda i, k=k: self.state["model"] == k, radio=True)
            for k in self.cfg["model"]["repos"]
        ]

        # Gdy proces modelu podmienił model na lżejszy (CPU), zaznaczony zostaje wybór użytkownika, a nad listą
        # widać, co faktycznie pracuje — inaczej menu twierdziłoby, że działa model, którego nie ma w pamięci.
        model_items.insert(0, Item(lambda i: t("tray.model_loaded", model=self._loaded_model()), None,
                                   enabled=False, visible=lambda i: self._loaded_model() != self.state["model"]))

        def history_items():
            if not self.history:
                return [Item(t("tray.empty"), None, enabled=False)]
            return [Item(self._shorten(h), None, enabled=False) if is_history_error(h)
                    else Item(self._shorten(h), self._ui(self.recall, h)) for h in list(self.history)]

        def switch(key: str, label, action):
            return Item(label, self._ui(action), checked=lambda i: bool(self.state.get(key)))

        # Przełączniki funkcji: znacznik, bez wielokropka; wartość progu pilnowania mikrofonu zmienia się w panelu.
        features = Menu(
            switch("quick_add", t("tray.quick_add"), self.toggle_quick_add),
            switch("live_preview", t("tray.live_preview"), self.toggle_live),
            switch("correction", t("tray.correction"), self.toggle_correction),
            switch("correction_cloud", t("tray.correction_cloud"), self.toggle_cloud),
            switch("mic_guard", lambda i: self._mic_guard_label(), self.toggle_mic_guard),
            # Pauza multimediów: bez pakietów PyWinRT obie pozycje nieaktywne (powód w podpisie), a doprecyzowanie
            # „także podczas dyktowania” działa tylko przy włączonej głównej, więc wtedy też jest nieaktywne.
            Item(lambda i: self._media_pause_label(), self._ui(self.toggle_media_pause_mic),
                 checked=lambda i: bool(self.state.get("media_pause_mic")),
                 enabled=lambda i: self.mediapause.available()),
            Item(t("tray.media_pause_dictation"), self._ui(self.toggle_media_pause_dictation),
                 checked=lambda i: bool(self.state.get("media_pause_dictation")),
                 enabled=lambda i: self.mediapause.available() and bool(self.state.get("media_pause_mic"))),
            Item(t("tray.media_pause_other"), self._ui(self.toggle_media_pause_other),
                 checked=lambda i: bool(self.state.get("media_pause_other")),
                 enabled=lambda i: self.mediapause.available()),
            Menu.SEPARATOR,
            Item(lambda i: cts_idle.menu_label(int(self.state.get("unload_after_minutes", 0))), Menu(*idle_items)),
        )
        tools = Menu(
            Item(lambda i: self._gpu_label(), self._ui(self.toggle_gpu)),
            Menu.SEPARATOR,
            Item(t("tray.open_folder"), self._ui(os.startfile, str(C.APP_DIR))),
            Item(t("tray.open_log"), self._ui(os.startfile, str(C.LOG_DIR / "clicktospeak.log"))),
            Menu.SEPARATOR,
            Item(t("tray.how_to_use"), self._ui(self.show_help)),
        )
        # Plik audio z dysku: język wybiera się od razu w podmenu (bez osobnego okna), potem systemowe okno wyboru
        # pliku. Jeden plik naraz: w trakcie pracy czynna jest tylko pozycja „Przerwij”.
        file_items = [Item(t("tray.lang_auto") + "…", self._ui(self.transcribe_file, "auto"),
                           enabled=lambda i: self._file_job is None)]
        file_items += [Item(lang_name(l).capitalize() + "…", self._ui(self.transcribe_file, l),
                            enabled=lambda i: self._file_job is None)
                       for l in self.cfg["language"]["allowed"]]
        file_menu = Menu(*file_items, Menu.SEPARATOR,
                         Item(t("tray.file_cancel"), self._ui(self.cancel_file),
                              enabled=lambda i: self._file_job is not None))
        return Menu(
            Item(lambda i: f"ClicktoSpeak · {self._status()}", None, enabled=False),
            Item(lambda i: self._keys_line(), None, enabled=False),
            Menu.SEPARATOR,
            Item(t("tray.show_last"), self._ui(self.show_last), default=True),
            Item(t("tray.recent"), Menu(history_items)),
            Item(t("tray.file"), file_menu),
            Menu.SEPARATOR,
            Item(t("tray.language"), Menu(*lang_items)),
            Item(lambda i: t("tray.model_menu", model=self._loaded_model()), Menu(*model_items)),
            Item(t("tray.features"), features),
            Item(t("tray.tools"), tools),
            Menu.SEPARATOR,
            Item(t("tray.settings"), self._ui(self.show_settings)),
            Item(t("tray.about"), self._ui(self.show_about)),
            Menu.SEPARATOR,
            Item(t("tray.quit"), self._ui(self.quit)),
        )

    def _loaded_model(self) -> str:
        """Model, który faktycznie pracuje (z „ready” procesu modelu), a bez gotowego modelu — wybrany w menu."""
        if self.worker.state == "ready":
            return (self.worker.info or {}).get("model") or self.state["model"]
        return self.state["model"]

    def _mic_guard_label(self) -> str:
        return t("tray.mic_guard", level=int(self.state.get("mic_guard_level", cts_micguard.DEFAULT_LEVEL)))

    def _media_pause_label(self) -> str:
        """Podpis przełącznika pauzy multimediów; bez pakietów PyWinRT albo poza Windows z krótkim powodem (szczegóły
        w logu, jedna linia z cts_mediapause)."""
        label = t("tray.media_pause_mic")
        st = self.mediapause.status()
        if st.state != "unavailable":
            return label
        missing = any(p in (st.reason or "") for p in cts_mediapause.WINRT_PACKAGES)
        return label + t("tray.media_pause_no_packages" if missing else "tray.media_pause_no_system")

    def _gpu_label(self) -> str:
        return t("tray.load_model") if self.worker.state in ("off", "error") else t("tray.unload_model")

    def _keys_line(self) -> str:
        parts = []
        for lang, name in self.hotkeys.values():
            target = lang_name(lang) if lang else t("tray.key_menu_language", lang=lang_name(self.state["language_mode"]))
            parts.append(f"{key_label(name)} → {target}")
        return t("tray.keys", keys=" · ".join(parts))

    @staticmethod
    def _shorten(text: str, n: int = 48) -> str:
        t = " ".join(text.split())
        return t if len(t) <= n else t[: n - 1] + "…"

    def _waiting_for_model(self) -> bool:
        # Nagranie czeka, a proces modelu dopiero wczytuje model (po wyładowaniu trwa to od kilkunastu sekund do
        # paru minut na obciążonym komputerze). „Przetwarzanie” wyglądało wtedy jak zawieszenie: nic się nie liczy.
        return (bool(self.inflight or self.pending or self._chunk_stop or self._file_job)
                and self.worker.state == "loading")

    def _status(self) -> str:
        if self.recording:
            lang = f" [{lang_name(self.recording_language)}]"
            return (t("status.recording_locked") if self.locked else t("status.recording")) + lang
        if self._waiting_for_model():
            return t("status.loading_pending")
        if self._file_job is not None:
            return self._file_status()
        if self.inflight or self.pending or self._chunk_stop:
            return t("status.processing")
        st = self.worker.state
        if st == "ready":
            info = self.worker.info
            qa = t("status.quick_add") if self.state.get("quick_add") else ""
            if self.state.get("correction_cloud"):
                qa += t("status.correction_cloud")
            elif self.state.get("correction"):
                qa += t("status.correction")
            return t("status.ready", model=info.get("model"), device=info.get("device"),
                     lang=lang_name(self.state["language_mode"]), extra=qa)
        if st in ("loading", "off", "error"):
            return t(f"status.{st}")
        return st

    def _icon_state(self) -> str:
        if self.recording:
            return "recording"
        if self._waiting_for_model():
            return "loading"
        if self.inflight or self.pending or self._chunk_stop or self._file_job:
            return "processing"
        return self.worker.state if self.worker.state in COLORS else "error"

    def _refresh_icon(self) -> None:
        if self.icon is None:
            return
        st = self._icon_state()
        if st != self._last_icon_state:
            self._last_icon_state = st
            if st == "processing" and self._pulse_on:
                self._start_pulse()  # migotanie: „w toku, czekaj”
            else:
                self._stop_pulse()
                self.icon.icon = self._icons[st]
        status = self._status()
        self.icon.title = f"ClicktoSpeak · {status}"
        # Menu przebudowujemy tylko, gdy zmieniła się jego treść (pystray niszczy i tworzy HMENU od nowa).
        sig = (status, self._gpu_label(), len(self.history), self.state["language_mode"],
               self.state["model"], bool(self.state.get("quick_add")), bool(self.state.get("live_preview")),
               bool(self.state.get("correction")), bool(self.state.get("correction_cloud")),
               bool(self.state.get("media_pause_mic")), bool(self.state.get("media_pause_dictation")),
               bool(self.state.get("media_pause_other")),
               self.mediapause.available(), self.state.get("unload_after_minutes", 0),
               bool(self.state.get("mic_guard")), self.state.get("mic_guard_level"), self._loaded_model(),
               repr(self.state.get("hotkeys")))  # klawisze zmienione w panelu: nowy wiersz „Klawisze” w menu
        if sig != self._menu_sig:
            self._menu_sig = sig
            try:
                self.icon.update_menu()
            except Exception:
                log.debug("update_menu", exc_info=True)

    # --- zamykanie Windows ---
    def _allow_windows_shutdown(self) -> None:
        """Nie blokuj wyłączania i restartu Windows.

        Okno ikony w trayu (pystray) odpowiada zerem na każdy nieznany komunikat, a zero na
        WM_QUERYENDSESSION znaczy „nie zgadzam się na zamknięcie systemu”. Windows pokazuje wtedy
        ekran „ta aplikacja uniemożliwia zamknięcie” i zapisuje zdarzenie 10001. Dopisujemy własne
        obsługi: na pytanie odpowiadamy zgodą, a przy faktycznym końcu sesji porządnie się zamykamy.
        """
        try:
            self.icon._message_handlers[WM_QUERYENDSESSION] = lambda w, l: 1
            self.icon._message_handlers[WM_ENDSESSION] = self._on_end_session
        except Exception:
            log.warning("nie mogę dopisać obsługi zamykania Windows", exc_info=True)

    def _on_end_session(self, wparam, lparam):
        if wparam:
            log.info("Windows kończy sesję, zamykam program")
            self.events.put(("ui", self.quit))
        return 0

    # --- pulsowanie ikony podczas przetwarzania ---
    def _start_pulse(self) -> None:
        self._stop_pulse()
        self._pulse_i = 0
        self._pulse()

    def _stop_pulse(self) -> None:
        if self._pulse_job is not None:
            try:
                self.root.after_cancel(self._pulse_job)
            except Exception:
                log.debug("after_cancel", exc_info=True)
            self._pulse_job = None

    def _pulse(self) -> None:
        self._pulse_job = None
        if self._quitting or self.icon is None or self._icon_state() != "processing":
            return
        try:
            self.icon.icon = self._pulse_frames[self._pulse_i]
        except Exception:
            log.debug("pulsowanie ikony", exc_info=True)
        self._pulse_i = (self._pulse_i + 1) % len(self._pulse_frames)
        self._pulse_job = self.root.after(PULSE_MS, self._pulse)

    def _notify_cpu(self, ready: dict) -> None:
        """Model gotowy na CPU. Jawne `cuda`: dymek przy każdym takim starcie (jak dotąd). `auto`: raz na uruchomienie
        programu — na komputerze bez karty to stan normalny, a dyktowanie trwa wtedy wyraźnie dłużej."""
        if ready.get("device") == "cuda":
            return
        device = str(self.cfg["model"]["device"]).strip().lower()
        if device == "cuda":
            self._notify(t("notify.cpu"))
        elif device == "auto" and not getattr(self, "_cpu_notice_shown", False):
            self._cpu_notice_shown = True
            self._notify(t("notify.cpu_auto", model=ready.get("model") or self.state.get("model")))

    def _notify(self, message: str) -> None:
        log.info("powiadomienie: %s", message)
        try:
            if self.icon is not None:
                self.icon.notify(message, "ClicktoSpeak")
        except Exception:
            log.debug("notify", exc_info=True)


# ----------------------------------------------------------------------------- tryby diagnostyczne (konsola)


def _wait_event(q: queue.Queue, wanted: str, timeout: float):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(t("cli.timeout", timeout=timeout, wanted=wanted))
            return None
        try:
            kind, msg = q.get(timeout=min(remaining, 1.0))
        except queue.Empty:
            continue
        if kind != "worker":
            continue
        ev = msg.get("event")
        if ev == wanted:
            return msg
        if ev == "fallback":
            print(t("cli.fallback", message=msg.get("message")))
        elif ev == "error":
            detail = msg.get("detail") if msg.get("error_kind") == "load_failed" else None
            print(t("cli.error", message=t("error.load_model", error=detail) if detail else msg.get("message")))
            if msg.get("fatal"):
                return None
        elif ev == "send_failed":
            print(t("cli.send_failed"))
        elif ev == "exited":
            print(t("cli.exited", code=msg.get("exitcode")))
            return None


def _start_worker_cli(cfg: dict, state: dict):
    # Brak modelu to zwykła sytuacja po instalacji (pobierany jest jeden z dwóch): komunikat w konsoli z nazwą
    # skryptu pobierania i kod 1, bez okna błędu krytycznego i bez startu procesu modelu.
    try:
        model_dir = C.resolve_model_dir(cfg, state["model"])
    except FileNotFoundError as e:
        print(e)
        return None, None
    q: queue.Queue = queue.Queue()
    mgr = WorkerManager(cfg, q)
    t0 = time.perf_counter()
    mgr.start(state["model"])
    print(f"model: {state['model']} -> {model_dir}")
    print(t("status.loading"))
    ready = _wait_event(q, "ready", 300)
    if not ready:
        mgr.stop()
        return None, None
    print(t("cli.ready", device=ready["device"], compute=ready["compute_type"], load=ready["load_seconds"],
            total=time.perf_counter() - t0))
    return mgr, q


def _print_result(res: dict | None) -> None:
    if not res:
        print(t("cli.no_result"))
        return
    print(t("cli.result", lang=res.get("language"), prob=res.get("language_probability", 0),
            forced=t("cli.forced") if res.get("forced_language") else "", audio=res.get("audio_seconds"),
            secs=res.get("seconds"), device=res.get("device")))
    print(t("cli.text"), res.get("text") or t("tray.empty"))


def cli_selftest(cfg: dict, state: dict) -> int:
    ok = True
    print(t("cli.config", source=cfg["_source"]))
    keys = C.hotkey_map(cfg, C.hotkey_names(cfg, state))
    for vk, (lang, name) in keys.items():
        print(t("cli.key", name=name, vk=vk, target=lang_name(lang) if lang else t("cli.key_menu_language")))
    print(t("cli.menu", lang=state["language_mode"], model=state["model"]))
    print(f"interpreter: {sys.executable}")
    for key in cfg["model"]["repos"]:
        try:
            print(f"model {key}: {C.resolve_model_dir(cfg, key)}")
        except Exception as e:
            print(t("cli.model_missing", key=key, error=e))
            ok = ok and key != state["model"]
    try:
        import cts_audio

        print(t("cli.mics"), *cts_audio.Recorder.list_inputs(), sep="\n  ")
    except Exception as e:
        print(t("cli.audio_error", error=e))
        ok = False
    try:
        import cts_hotkey

        h = cts_hotkey.PushToTalkHook(list(keys), lambda vk: None, lambda vk: None)
        h.start()
        h.stop()
        print(t("cli.hook_ok"))
    except Exception as e:
        print(t("cli.hook_error", error=e))
        ok = False
    try:
        import cts_clipboard

        cts_clipboard.set_text("ClicktoSpeak selftest", allow_history=bool(cfg["privacy"]["clipboard_history"]))
        print(t("cli.clipboard_ok"))
    except Exception as e:
        print(t("cli.clipboard_error", error=e))
        ok = False
    mgr, q = _start_worker_cli(cfg, state)
    if mgr is None:
        print(t("cli.model_error"))
        return 1
    import numpy as np

    mgr.transcribe(np.zeros(16000, dtype=np.float32), "auto", cfg["language"]["allowed"])
    res = _wait_event(q, "result", 120)
    print(t("cli.silence"), "OK" if res is not None else t("cli.error_word"),
          t("cli.silence_detail", secs=res.get("seconds"), text=repr(res.get("text"))) if res else "")
    ok = ok and res is not None
    mgr.stop()
    print(t("cli.summary"), "OK" if ok else t("cli.has_errors"))
    return 0 if ok else 1


def cli_transcribe_file(cfg: dict, state: dict, path: str) -> int:
    mgr, q = _start_worker_cli(cfg, state)
    if mgr is None:
        return 1
    mgr.transcribe(None, state["language_mode"], cfg["language"]["allowed"], file=path)
    res = _wait_event(q, "result", 600)
    _print_result(res)
    mgr.stop()
    return 0 if res else 1


def cli_record(cfg: dict, state: dict, seconds: float) -> int:
    import cts_audio

    mgr, q = _start_worker_cli(cfg, state)
    if mgr is None:
        return 1
    rec = cts_audio.Recorder(int(cfg["audio"]["sample_rate"]), str(cfg["audio"]["device"]))
    rec.start()
    print(t("cli.recording", seconds=seconds, device=rec.device_name))
    time.sleep(seconds)
    audio = rec.stop()
    print(t("cli.recorded", seconds=len(audio) / rec.sr))
    mgr.transcribe(audio, state["language_mode"], cfg["language"]["allowed"])
    res = _wait_event(q, "result", 600)
    _print_result(res)
    mgr.stop()
    return 0 if res else 1


# ----------------------------------------------------------------------------- start


def main(argv=None) -> int:
    # Pomoc --help powstaje przed wczytaniem konfiguracji (błąd w config.toml nie może zablokować --help),
    # więc jest w języku domyślnym (angielskim); komunikaty po wczytaniu konfiguracji są już w języku interfejsu.
    ap = argparse.ArgumentParser(description=t("cli.description"))
    ap.add_argument("--selftest", action="store_true", help=t("cli.help_selftest"))
    ap.add_argument("--transcribe-file", metavar=t("cli.metavar_file"), help=t("cli.help_transcribe"))
    ap.add_argument("--record", type=float, metavar=t("cli.metavar_seconds"), help=t("cli.help_record"))
    ap.add_argument("--model", help=t("cli.help_model"))
    ap.add_argument("--language", help=t("cli.help_language"))
    args = ap.parse_args(argv)

    setup_logging()
    app = None
    try:
        cfg = C.load_config()
        setup_logging(cfg["logging"]["level"])
        state = C.load_state(cfg)
        # Język interfejsu na cały czas działania: wybór z panelu (state.json), potem [ui] language, potem "en".
        state["ui_language"] = I18N.setup(cfg, I18N.saved_language(C.STATE_PATH))
        # Podpowiedź po pierwszym uruchomieniu: czytana osobno jak ui_language (load_state bierze tylko swoje klucze).
        state[cts_help.TIP_FLAG] = cts_help.tip_already_shown(cts_help.read_saved_state(C.STATE_PATH))
        overridden = False
        if args.model:
            if args.model not in cfg["model"]["repos"]:
                ap.error(t("cli.err_model", model=args.model, available=", ".join(cfg["model"]["repos"])))
            state["model"] = args.model
            overridden = True
        if args.language:
            if args.language not in ("auto", *cfg["language"]["allowed"]):
                ap.error(t("cli.err_language", language=args.language, available=", ".join(cfg["language"]["allowed"])))
            state["language_mode"] = args.language
            overridden = True

        if args.selftest:
            return cli_selftest(cfg, state)
        if args.transcribe_file:
            return cli_transcribe_file(cfg, state, args.transcribe_file)
        if args.record:
            return cli_record(cfg, state, args.record)

        if not acquire_single_instance():
            log.warning("ClicktoSpeak już działa, kończę tę instancję")
            return 0
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # ostre okienko na ekranach HiDPI
        except Exception:
            pass
        app = App(cfg, state, persist_state=not overridden)
        app.run()
        return 0
    except SystemExit:
        raise
    except Exception as e:
        log.exception("błąd krytyczny")
        message_box(t("error.fatal", error=f"{type(e).__name__}: {e}", log=C.LOG_DIR / "clicktospeak.log"))
        return 1
    finally:
        if app is not None:
            app.shutdown()


if __name__ == "__main__":
    mp.freeze_support()
    sys.exit(main())
