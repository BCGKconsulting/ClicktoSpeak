"""Strażnik głośności mikrofonu (proces główny): każde obniżenie poziomu domyślnego mikrofonu Windows poniżej celu
jest przywracane do celu.

Aplikacje z automatyczną regulacją wzmocnienia (komunikatory, tryby głosowe w przeglądarce) ściszają systemowy
mikrofon skokami po ok. 6 pkt (95 -> 89 -> 83), a Windows nie ma blokady takiej zmiany. Dyktowanie na coraz
cichszym mikrofonie gubi słowa, więc użytkownik może włączyć pilnowanie poziomu w panelu ustawień.

Dwie warstwy:
- czysta logika (`MicGuard`, `MicGuardThread`) bez Windowsa, testowana atrapami „końca” (get_level/set_level)
  i zegara;
- warstwa Windows (`acquire_default`, `com_mta`) w czystym ctypes, importowana leniwie wewnątrz funkcji.

Mechanizm to odpytywanie, nie wywołania zwrotne COM: rejestrator z wywołaniami zwrotnymi (próba w PowerShell)
zawieszał się po kilku minutach, a odczyt co 0,3 s jest prosty, tani i sam łapie zmianę domyślnego mikrofonu
przy ponownym pozyskaniu urządzenia. W logu tylko poziomy i czasy (bez treści dyktowania).
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager

log = logging.getLogger("cts.micguard")

POLL_S = 0.3  # co tyle sekund odczyt poziomu: obniżenie wraca, zanim zdąży się nagrać zdanie na cichym mikrofonie
REACQUIRE_S = 10.0  # co tyle sekund domyślny mikrofon pozyskiwany od nowa (zmiana urządzenia w Windows)
TOLERANCE_PTS = 1.0  # odczyt 94,6 przy celu 95 to zaokrąglenie skali, nie ściszenie — nie walczymy o ułamki
LOG_MIN_INTERVAL_S = 1.0  # najwyżej jeden wpis o przywróceniu na sekundę, gdy inna aplikacja ścisza w pętli
DEFAULT_LEVEL = 95
STOP_JOIN_S = 2.0  # zamykanie programu nie czeka dłużej na wątek strażnika


def normalize_level(value, default: int = DEFAULT_LEVEL, warn=None, clamped=None) -> int:
    """Cel w procentach: liczba całkowita 0–100; wartości spoza zakresu przycinane, śmieci -> wartość domyślna.

    `true` w TOML to dla Pythona 1 (czyli 1% głośności) — bool odrzucamy, a nie zamieniamy na liczbę.
    warn(wartość): przy odrzuceniu; clamped(wartość, wynik): przy przycięciu do 0–100 (działa, ale inaczej niż wpisano).
    """
    level = None
    if not isinstance(value, bool):
        try:
            level = int(value)
        except (TypeError, ValueError, OverflowError):
            level = None
    if level is None:
        if warn is not None:
            warn(value)
        return default
    out = min(100, max(0, level))
    if out != level and clamped is not None:
        clamped(value, out)
    return out


class MicGuard:
    """Jeden obieg strażnika na wywołanie `step()`. `acquire()` zwraca „koniec” z metodami get_level() -> 0..1,
    set_level(x) i opcjonalnie close() oraz atrybutem device_id; `clock()` to zegar monotoniczny w sekundach."""

    def __init__(self, enabled: bool, level, acquire, clock=time.monotonic):
        self.enabled = bool(enabled)
        self.level = normalize_level(level)
        self._acquire = acquire
        self._clock = clock
        self._endpoint = None
        self._acquired_at = 0.0
        self._device_id = None
        self._last_log = None  # czas ostatniego wpisu o przywróceniu
        self._failing = False  # błąd już zalogowany: brak mikrofonu nie zalewa logu co 0,3 s
        self.restores = 0

    def configure(self, enabled=None, level=None) -> None:
        """Zmiana z panelu: działa od następnego obiegu, bez restartu programu."""
        if enabled is not None:
            self.enabled = bool(enabled)
        if level is not None:
            self.level = normalize_level(level)

    def release(self) -> None:
        ep, self._endpoint = self._endpoint, None
        if ep is not None and hasattr(ep, "close"):
            try:
                ep.close()
            except Exception:
                log.debug("mic-guard: zwolnienie urządzenia", exc_info=True)

    def _fail(self, what: str, e: Exception) -> None:
        # Brak mikrofonu albo zmiana urządzenia w trakcie odczytu: wątek żyje dalej, urządzenie od nowa w następnym obiegu.
        self.release()
        if not self._failing:
            log.warning("mic-guard: błąd %s (%s), ponawiam przy następnym odczycie", what, e)
        self._failing = True

    def step(self) -> bool:
        """Jeden odczyt; True = poziom przywrócony. Wyłączony strażnik nie dotyka urządzenia."""
        if not self.enabled:
            return False
        now = self._clock()
        if self._endpoint is not None and now - self._acquired_at >= REACQUIRE_S:
            self.release()
        if self._endpoint is None:
            try:
                self._endpoint = self._acquire()
            except Exception as e:
                self._fail("pozyskania mikrofonu", e)
                return False
            self._acquired_at = now
            device = getattr(self._endpoint, "device_id", None)
            if self._device_id is not None and device != self._device_id:
                log.info("mic-guard: zmiana domyślnego mikrofonu")  # bez nazwy urządzenia
            self._device_id = device
        try:
            current = float(self._endpoint.get_level()) * 100.0
            restored = current < self.level - TOLERANCE_PTS
            if restored:
                self._endpoint.set_level(self.level / 100.0)
        except Exception as e:
            self._fail("odczytu/zapisu poziomu", e)
            return False
        if self._failing:
            log.info("mic-guard: mikrofon znowu dostępny")
            self._failing = False
        if restored:
            self.restores += 1
            if self._last_log is None or now - self._last_log >= LOG_MIN_INTERVAL_S:
                log.info("mic-guard: %d -> %d", round(current), self.level)
                self._last_log = now
        return restored


class MicGuardThread:
    """Wątek-demon z pętlą odpytywania. Wyłączony strażnik śpi na zdarzeniu (zero wywołań COM), `configure()` go budzi.
    `com_scope` to kontekst inicjalizacji COM na wątku (domyślnie MTA z warstwy Windows; w testach atrapa)."""

    def __init__(self, guard: MicGuard, com_scope=None, poll_s: float = POLL_S):
        self.guard = guard
        self._com_scope = com_scope if com_scope is not None else com_mta
        self.poll_s = poll_s
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="mic-guard", daemon=True)
        self._thread.start()

    def configure(self, enabled=None, level=None) -> None:
        self.guard.configure(enabled=enabled, level=level)
        self._wake.set()

    def stop(self, timeout: float = STOP_JOIN_S) -> None:
        self._stop.set()
        self._wake.set()
        t, self._thread = self._thread, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout)

    def _run(self) -> None:
        try:
            with self._com_scope():
                log.info("mic-guard: start (%s, cel %d%%)", "włączony" if self.guard.enabled else "wyłączony",
                         self.guard.level)
                try:
                    self._loop()
                finally:
                    self.guard.release()  # jawne Release na tym samym wątku, który pozyskał urządzenie
        except Exception:
            log.exception("mic-guard: wątek zakończony błędem")
        log.info("mic-guard: stop")

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.guard.enabled:
                try:
                    self.guard.step()
                except Exception:  # step łapie błędy urządzenia; to ostatnia siatka, żeby wątek nie zginął po cichu
                    log.exception("mic-guard: nieoczekiwany błąd obiegu")
                self._wake.wait(self.poll_s)
            else:
                self.guard.release()
                self._wake.wait()
            self._wake.clear()


# ----------------------------------------------------------------------------- warstwa Windows (ctypes, Core Audio)

_E_CAPTURE = 1  # EDataFlow.eCapture
_E_CONSOLE = 0  # ERole.eConsole
_CLSCTX_INPROC_SERVER = 0x1
_COINIT_MULTITHREADED = 0x0
_CLSID_MMDEVICE_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_IMMDEVICE_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IID_IAUDIO_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
# Indeksy w tablicy metod (vtable) interfejsów COM, wg kolejności deklaracji w mmdeviceapi.h i endpointvolume.h.
_RELEASE = 2
_ENUM_GET_DEFAULT_AUDIO_ENDPOINT = 4
_DEVICE_ACTIVATE = 3
_DEVICE_GET_ID = 5
_VOLUME_SET_MASTER_SCALAR = 7
_VOLUME_GET_MASTER_SCALAR = 9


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


class WinEndpoint:
    """IAudioEndpointVolume domyślnego mikrofonu. Wskaźnik należy do tego obiektu; close() woła Release."""

    def __init__(self, volume_ptr, device_id: str | None = None):
        self._vol = volume_ptr
        self.device_id = device_id

    def get_level(self) -> float:
        import ctypes

        out = ctypes.c_float()
        _method(self._vol, _VOLUME_GET_MASTER_SCALAR, ctypes.HRESULT, ctypes.POINTER(ctypes.c_float))(
            self._vol, ctypes.byref(out))
        return float(out.value)

    def set_level(self, value: float) -> None:
        import ctypes

        value = min(1.0, max(0.0, float(value)))
        # kontekst zdarzenia NULL: nikt w programie nie nasłuchuje powiadomień, więc nie trzeba odróżniać własnych zmian
        _method(self._vol, _VOLUME_SET_MASTER_SCALAR, ctypes.HRESULT, ctypes.c_float, ctypes.c_void_p)(
            self._vol, value, None)

    def close(self) -> None:
        vol, self._vol = self._vol, None
        _release(vol)


def acquire_default() -> WinEndpoint:
    """Domyślne urządzenie nagrywania (eCapture, eConsole) -> IAudioEndpointVolume. Wymaga COM na bieżącym wątku.
    Brak mikrofonu = OSError (E_NOTFOUND z GetDefaultAudioEndpoint), który MicGuard łapie i ponawia."""
    import ctypes

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoTaskMemFree.restype = None
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    clsid, iid_enum, iid_vol = (_guid(_CLSID_MMDEVICE_ENUMERATOR), _guid(_IID_IMMDEVICE_ENUMERATOR),
                                _guid(_IID_IAUDIO_ENDPOINT_VOLUME))
    enum, dev, vol = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(clsid), None, _CLSCTX_INPROC_SERVER, ctypes.byref(iid_enum), ctypes.byref(enum))
    try:
        _method(enum, _ENUM_GET_DEFAULT_AUDIO_ENDPOINT, ctypes.HRESULT, ctypes.c_int, ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p))(enum, _E_CAPTURE, _E_CONSOLE, ctypes.byref(dev))
        try:
            raw_id = ctypes.c_void_p()
            device_id = None
            try:
                _method(dev, _DEVICE_GET_ID, ctypes.HRESULT, ctypes.POINTER(ctypes.c_void_p))(dev, ctypes.byref(raw_id))
                device_id = ctypes.wstring_at(raw_id.value) if raw_id.value else None
            except OSError:
                device_id = None  # identyfikator służy tylko do wpisu o zmianie urządzenia; bez niego strażnik działa
            finally:
                if raw_id.value:
                    ole32.CoTaskMemFree(raw_id)
            _method(dev, _DEVICE_ACTIVATE, ctypes.HRESULT, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p))(dev, ctypes.byref(iid_vol), _CLSCTX_INPROC_SERVER, None,
                                                     ctypes.byref(vol))
        finally:
            _release(dev)
    finally:
        _release(enum)
    return WinEndpoint(vol, device_id)


@contextmanager
def com_mta():
    """COM w trybie MTA na bieżącym wątku (wątek strażnika nie ma pętli komunikatów, więc STA nie wchodzi w grę)."""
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
