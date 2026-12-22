"""Nagrywanie z mikrofonu do pamięci RAM: 16 kHz, mono, float32.

Domyślnie nic nie trafia na dysk. Wyjątkiem jest opcja diagnostyczna keep_last_recording,
która nadpisuje jeden plik debug\\last.wav (do sprawdzenia, czy zgubione słowa zginęły przy
nagrywaniu, czy dopiero w transkrypcji).
"""
from __future__ import annotations

import logging
import threading
import time
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

log = logging.getLogger("cts.audio")


class Recorder:
    def __init__(self, sample_rate: int = 16000, device: str = "default", keep_last: Path | None = None):
        self.sr = int(sample_rate)
        self.device_pref = device or "default"
        self.keep_last = keep_last
        self.overflows = 0
        self._frames: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._stream: sd.InputStream | None = None
        self._t0 = 0.0
        self._last_refresh = 0.0
        self.device_name = "?"

    REFRESH_INTERVAL = 60.0  # s; częściej nie odświeżamy listy urządzeń (kosztuje ~0,1 s przy każdym starcie)

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        if self._stream is not None:
            return
        self._refresh_devices()
        dev = self._resolve_device()
        self._frames = []
        self.overflows = 0
        try:
            stream = self._open(dev)
        except Exception as e:
            # np. odpięty mikrofon: odświeżamy listę urządzeń i próbujemy raz jeszcze
            log.warning("otwarcie mikrofonu nie powiodło się (%s), odświeżam urządzenia i próbuję ponownie", e)
            self._refresh_devices(force=True)
            dev = self._resolve_device()
            stream = self._open(dev)
        self._stream = stream
        self._t0 = time.monotonic()
        self.device_name = self._name_of(dev)
        log.info("nagrywanie start, mikrofon: %s", self.device_name)

    def stop(self) -> np.ndarray:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                log.exception("zamykanie strumienia audio")
        with self._lock:
            frames, self._frames = self._frames, []
        audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)
        if self.overflows:
            # przepełnienie bufora = mikrofon nagrał więcej, niż zdążyliśmy odebrać, czyli urwane słowa
            log.warning("nagrywanie stop, %.1f s, PRZEPEŁNIENIA BUFORA: %d (możliwe zgubione fragmenty)",
                        len(audio) / self.sr, self.overflows)
        else:
            log.info("nagrywanie stop, %.1f s", len(audio) / self.sr)
        if self.keep_last is not None and len(audio):
            self._save(audio)
        return audio

    def _save(self, audio: np.ndarray) -> None:
        try:
            self.keep_last.parent.mkdir(parents=True, exist_ok=True)
            pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
            with wave.open(str(self.keep_last), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(self.sr)
                w.writeframes(pcm)
            log.info("zapisano kopię nagrania: %s (opcja keep_last_recording)", self.keep_last)
        except Exception:
            log.exception("nie mogę zapisać kopii nagrania")

    def elapsed(self) -> float:
        return time.monotonic() - self._t0 if self._stream is not None else 0.0

    def samples(self) -> int:
        """Liczba nagranych dotąd próbek, bez kopiowania: podgląd decyduje o skanie, zanim zrobi kosztowny snapshot()
        (kopia całego nagrania co tick, także gdy skan jest w locie albo nic by nie wysłał)."""
        with self._lock:
            return sum(len(f) for f in self._frames)

    def snapshot(self) -> np.ndarray:
        """Kopia wszystkiego, co nagrano do tej pory, bez przerywania nagrywania (podgląd na żywo)."""
        with self._lock:
            frames = list(self._frames)
        return np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)

    def _cb(self, indata, frames, time_info, status) -> None:
        if status:
            if getattr(status, "input_overflow", False):
                self.overflows += 1
            else:
                log.debug("audio status: %s", status)
        with self._lock:
            self._frames.append(indata[:, 0].copy())

    def _open(self, dev):
        # latency="high": większy bufor sterownika, mniejsze ryzyko przepełnienia (i urwanych słów),
        # gdy proces jest chwilowo zajęty. Dla dyktowania dodatkowe kilkadziesiąt ms nie ma znaczenia.
        stream = sd.InputStream(
            samplerate=self.sr, channels=1, dtype="float32", device=dev,
            blocksize=0, latency="high", callback=self._cb,
        )
        stream.start()
        return stream

    def _refresh_devices(self, force: bool = False) -> None:
        """PortAudio ustala listę urządzeń przy inicjalizacji; odświeżamy ją co jakiś czas (i przy błędzie),
        żeby podpięcie/odpięcie mikrofonu w trakcie działania programu było widoczne."""
        now = time.monotonic()
        if not force and now - self._last_refresh < self.REFRESH_INTERVAL:
            return
        try:
            sd._terminate()
            sd._initialize()
        except Exception as e:
            log.warning("odświeżenie listy urządzeń audio: %s", e)
        self._last_refresh = now

    def _resolve_device(self):
        pref = str(self.device_pref).strip()
        if pref.lower() in ("", "default"):
            return None
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and pref.lower() in str(d["name"]).lower():
                return i
        log.warning("nie znaleziono mikrofonu %r, używam domyślnego", pref)
        return None

    @staticmethod
    def _name_of(dev) -> str:
        try:
            if dev is None:
                dev = sd.default.device[0]
            return str(sd.query_devices(dev, "input")["name"])
        except Exception:
            return "?"

    @staticmethod
    def list_inputs() -> list[str]:
        out = []
        try:
            default_idx = sd.default.device[0]
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] > 0:
                    mark = " (domyślny)" if i == default_idx else ""
                    out.append(f"[{i}] {d['name']}{mark}")
        except Exception as e:
            out.append(f"błąd: {e}")
        return out
