"""Zwalnianie karty po bezczynności (proces główny), bez Tk — czysta logika, testowalna w pytest.

Model Whisper trzyma ok. 1,6 GB VRAM przez cały dzień, także gdy nikt nie dyktuje godzinami; przy innych
obciążeniach (wideo, gry, inne narzędzia na GPU) na karcie z małą pamięcią tego miejsca brakuje. Po N minutach
bez dyktowania App woła tę samą ścieżkę co „Zwolnij GPU”; następne dyktowanie ładuje model ponownie (ok. 10 s, leniwy start procesu modelu).
Domyślnie wyłączone (0): włączenie i wartość to decyzja użytkownika.
"""
from __future__ import annotations

from cts_i18n import t

MENU_MINUTES = (0, 10, 20, 60)  # podmenu w trayu; 0 = nigdy
CHECK_SECONDS = 30  # co tyle App sprawdza licznik (dokładność do pół minuty wystarcza)


def normalize_minutes(value, default: int = 0, warn=None, truncated=None) -> int:
    """Wartość z konfiguracji albo state.json: liczba całkowita >= 0; śmieci -> wartość domyślna.

    `true` w TOML to dla Pythona 1, czyli zwalnianie po minucie — dlatego bool odrzucamy, a nie zamieniamy na liczbę.
    warn(wartość): wołane przy odrzuceniu (wynik = default), żeby literówka w config.toml była widoczna w logu;
    truncated(wartość, minuty): przy obciętym ułamku — osobno, bo wartość działa, tylko inna niż wpisana.
    `inf` to poprawny TOML, a int(inf) rzuca OverflowError — też jest odrzucany."""
    minutes = None
    if not isinstance(value, bool):
        try:
            minutes = int(value)
        except (TypeError, ValueError, OverflowError):
            minutes = None
    if minutes is None or minutes < 0:
        if warn is not None:
            warn(value)
        return default
    if isinstance(value, float) and not value.is_integer() and truncated is not None:
        truncated(value, minutes)  # 12.5 -> 12: działa, ale użytkownik powinien wiedzieć, że ułamek przepadł
    return minutes


def menu_minutes(current: int) -> list[int]:
    """Pozycje podmenu: stała lista plus bieżąca wartość spoza niej (np. 5 z config.toml), żeby była widoczna i
    zaznaczona, a nie zgubiona przy pierwszym otwarciu menu."""
    values = set(MENU_MINUTES)
    values.add(normalize_minutes(current))
    return sorted(values)


def item_label(minutes: int) -> str:
    return t("idle.never") if minutes == 0 else t("idle.after", minutes=minutes)


def menu_label(minutes: int) -> str:
    """Podpis podmenu z wybraną wartością: bez otwierania podmenu widać, czy automat jest włączony."""
    return t("idle.menu", value=t("idle.menu_never") if minutes == 0 else t("idle.menu_after", minutes=minutes))


class IdleUnloader:
    def __init__(self, minutes: int, now: float):
        self.minutes = normalize_minutes(minutes)
        self.last = now

    def touch(self, now: float) -> None:
        """Aktywność: nagranie, wynik, podgląd, załadowanie modelu (ręczne albo przy dyktowaniu)."""
        self.last = now

    def set_minutes(self, minutes: int, now: float) -> None:
        # zmiana w menu liczy się od teraz, a nie od ostatniego dyktowania sprzed godziny
        self.minutes = normalize_minutes(minutes)
        self.last = now

    def due(self, now: float, busy: bool = False) -> bool:
        """Czy zwolnić model. Nigdy przy 0 ani gdy coś trwa (nagrywanie, przetwarzanie, kolejka, podgląd) —
        wtedy licznik startuje od nowa, żeby nie zwolnić modelu sekundę po końcu długiej pracy."""
        if self.minutes <= 0:
            return False
        if busy:
            self.last = now
            return False
        return now - self.last >= self.minutes * 60
