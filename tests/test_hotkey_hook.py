"""Hook klawiatury (cts_hotkey.PushToTalkHook) bez instalacji w systemie: zdarzenia podawane wprost do _callback,
CallNextHookEx podmieniony. Zasada pary: puszczenie jest połykane tylko po połkniętym naciśnięciu, więc system nigdy
nie zostaje z klawiszem „wciśniętym” (błąd po przypisaniu lewego Ctrl, potem lewego Alt w panelu)."""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytestmark = pytest.mark.skipif(sys.platform != "win32",
                                reason="ctypes.WinDLL i hook klawiatury istnieją tylko na Windows")

LEFT_CTRL, LEFT_ALT, RIGHT_CTRL, F13, LETTER_A = 0xA2, 0xA4, 0xA3, 0x7C, 0x41
SWALLOWED, PASSED = 1, 0


class Rig:
    """Hook z zapisem: co dostał program (on_press/on_release) i co przeszło do systemu (CallNextHookEx)."""

    def __init__(self, monkeypatch, vks):
        import cts_hotkey as H

        self.H = H
        self.system: list[tuple[int, str]] = []
        self.program: list[tuple[str, int]] = []
        self._last = None
        monkeypatch.setattr(H.user32, "CallNextHookEx", self._next)
        self.hook = H.PushToTalkHook(vks, lambda vk: self.program.append(("press", vk)),
                                     lambda vk: self.program.append(("release", vk)))

    def _next(self, *_a):
        self.system.append(self._last)
        return PASSED

    def send(self, vk, kind, injected=False, sys_key=False):
        H = self.H
        msg = {("down", False): H.WM_KEYDOWN, ("up", False): H.WM_KEYUP,
               ("down", True): H.WM_SYSKEYDOWN, ("up", True): H.WM_SYSKEYUP}[(kind, sys_key)]
        kb = H.KBDLLHOOKSTRUCT(vkCode=vk, scanCode=0, flags=H.LLKHF_INJECTED if injected else 0, time=0,
                               dwExtraInfo=None)
        self._last = (vk, kind)
        return self.hook._callback(H.HC_ACTION, msg, ctypes.addressof(kb))

    def down(self, vk, **kw):
        return self.send(vk, "down", **kw)

    def up(self, vk, **kw):
        return self.send(vk, "up", **kw)

    def unbalanced(self) -> set[int]:
        """Klawisze, które system widział naciśnięte bez puszczenia (to był objaw błędu)."""
        held: set[int] = set()
        for vk, kind in self.system:
            if kind == "down":
                held.add(vk)
            else:
                held.discard(vk)
        return held


# ----------------------------------------------------------------------------- sekwencja z błędu


def test_key_assigned_while_held_passes_its_release_to_the_system(monkeypatch):
    rig = Rig(monkeypatch, [])  # okno przechwycenia: lista pusta
    assert rig.down(LEFT_ALT, sys_key=True) == PASSED  # naciśnięcie dociera do systemu i do okienka
    rig.hook.set_keys([LEFT_ALT])  # przypisanie, klawisz nadal fizycznie wciśnięty
    assert rig.down(LEFT_ALT, sys_key=True) == PASSED  # autorepeat: przechodzi, nie zaczyna nagrywania
    assert rig.up(LEFT_ALT, sys_key=True) == PASSED  # puszczenie musi dotrzeć do systemu
    assert rig.program == []  # samo przypisanie nie rusza nagrywania
    assert rig.unbalanced() == set()  # nic nie zostało „wciśnięte”
    # uzbrojony po puszczeniu: następne naciśnięcie to już dyktowanie
    assert rig.down(LEFT_ALT, sys_key=True) == SWALLOWED
    assert rig.up(LEFT_ALT, sys_key=True) == SWALLOWED
    assert rig.program == [("press", LEFT_ALT), ("release", LEFT_ALT)]
    assert rig.unbalanced() == set()


def test_two_keys_assigned_one_after_another(monkeypatch):
    # przebieg z próby właściciela: najpierw lewy Ctrl, potem lewy Alt
    rig = Rig(monkeypatch, [RIGHT_CTRL])
    for key in (LEFT_CTRL, LEFT_ALT):
        rig.hook.set_keys([])  # „Zmień…”: hook zawieszony
        assert rig.down(key) == PASSED
        rig.hook.set_keys([key])  # przypisanie od razu po naciśnięciu
        assert rig.down(key) == PASSED
        assert rig.up(key) == PASSED
    assert rig.program == []
    assert rig.unbalanced() == set()
    assert rig.down(LEFT_ALT) == SWALLOWED and rig.up(LEFT_ALT) == SWALLOWED
    assert rig.down(LEFT_CTRL) == PASSED and rig.up(LEFT_CTRL) == PASSED  # zdjęty z listy: zwykły klawisz
    assert rig.unbalanced() == set()


def test_capture_released_before_rebind_works_at_once(monkeypatch):
    rig = Rig(monkeypatch, [])
    assert rig.down(F13) == PASSED and rig.up(F13) == PASSED
    rig.hook.set_keys([F13])
    assert rig.down(F13) == SWALLOWED and rig.program == [("press", F13)]


# ----------------------------------------------------------------------------- odpięcie w trakcie trzymania


def test_unbinding_a_held_key_resets_state_and_ends_the_press(monkeypatch):
    rig = Rig(monkeypatch, [RIGHT_CTRL])
    assert rig.down(RIGHT_CTRL) == SWALLOWED  # system nie widział naciśnięcia
    rig.hook.set_keys([F13])
    assert rig.hook._down == set()
    assert rig.program == [("press", RIGHT_CTRL), ("release", RIGHT_CTRL)]  # program kończy jak przy puszczeniu
    assert rig.down(RIGHT_CTRL) == PASSED  # autorepeat po odpięciu: już nie połykany, bez nowego nagrania
    assert rig.up(RIGHT_CTRL) == PASSED  # puszczenie bez naciśnięcia w systemie jest nieszkodliwe
    assert rig.program == [("press", RIGHT_CTRL), ("release", RIGHT_CTRL)]  # drugiego puszczenia nie ma


def test_clearing_all_keys_while_held(monkeypatch):
    rig = Rig(monkeypatch, [RIGHT_CTRL, F13])
    rig.down(F13)
    rig.hook.set_keys([])
    assert rig.program == [("press", F13), ("release", F13)] and rig.hook._down == set()
    assert rig.up(F13) == PASSED


def test_keeping_a_held_key_on_the_list_keeps_its_press(monkeypatch):
    rig = Rig(monkeypatch, [RIGHT_CTRL])
    rig.down(RIGHT_CTRL)
    rig.hook.set_keys([RIGHT_CTRL, F13])  # klawisz zostaje: nic nie jest kończone na siłę
    assert rig.program == [("press", RIGHT_CTRL)]
    assert rig.up(RIGHT_CTRL) == SWALLOWED and rig.program[-1] == ("release", RIGHT_CTRL)


def test_stop_forgets_pressed_keys(monkeypatch):
    rig = Rig(monkeypatch, [RIGHT_CTRL])
    rig.down(RIGHT_CTRL)
    rig.down(LETTER_A)
    rig.hook.stop()  # hook nie był uruchomiony: stop tylko zeruje stan
    assert rig.hook._down == set() and rig.hook._passed == set()


# ----------------------------------------------------------------------------- dotychczasowe zachowanie


def test_plain_dictation_swallows_press_repeat_and_release(monkeypatch):
    rig = Rig(monkeypatch, [RIGHT_CTRL])
    assert rig.down(RIGHT_CTRL) == SWALLOWED
    assert rig.down(RIGHT_CTRL) == SWALLOWED  # autorepeat połknięty, bez drugiego „press”
    assert rig.up(RIGHT_CTRL) == SWALLOWED
    assert rig.program == [("press", RIGHT_CTRL), ("release", RIGHT_CTRL)]
    assert rig.system == []  # system nie widział nic


def test_tap_lock_sequence_is_unchanged(monkeypatch):
    rig = Rig(monkeypatch, [RIGHT_CTRL])
    for _ in range(2):  # stuknięcie blokuje, drugie stuknięcie kończy (logika w App._on_key)
        assert rig.down(RIGHT_CTRL) == SWALLOWED
        assert rig.up(RIGHT_CTRL) == SWALLOWED
    assert rig.program == [("press", RIGHT_CTRL), ("release", RIGHT_CTRL)] * 2
    assert rig.system == []


def test_other_keys_and_injected_events_pass(monkeypatch):
    rig = Rig(monkeypatch, [RIGHT_CTRL])
    assert rig.down(LETTER_A) == PASSED and rig.up(LETTER_A) == PASSED
    assert rig.down(RIGHT_CTRL, injected=True) == PASSED and rig.up(RIGHT_CTRL, injected=True) == PASSED
    assert rig.program == [] and rig.unbalanced() == set()


def test_letter_key_can_be_a_dictation_key(monkeypatch):
    rig = Rig(monkeypatch, [LETTER_A])  # swobodny wybór: litera połykana jak każdy klawisz z listy
    assert rig.down(LETTER_A) == SWALLOWED and rig.up(LETTER_A) == SWALLOWED
    assert rig.program == [("press", LETTER_A), ("release", LETTER_A)]


def test_app_ignores_release_without_recording():
    # puszczenie z odpięcia klawisza, gdy nic nie nagrywa: App go ignoruje (nie zaczyna ani nie kończy nagrania)
    import clicktospeak as A

    app = A.App.__new__(A.App)
    app.recording, app.ignore_release, app.recording_vk = False, False, 0
    app._on_key("release", 1.0, RIGHT_CTRL)
    assert app.recording is False
