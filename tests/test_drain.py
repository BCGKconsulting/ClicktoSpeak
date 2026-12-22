"""Kolejka poleceń procesu modelu (cts_worker._drain) z atrapą połączenia: co zostaje, co wypada, w jakiej kolejności."""
from __future__ import annotations

import cts_worker as W


class Conn:
    def __init__(self, items, broken=False):
        self.items, self.broken = list(items), broken

    def poll(self):
        if self.broken and not self.items:
            raise OSError("potok zamknięty")
        return bool(self.items)

    def recv(self):
        return self.items.pop(0)


def cmds(out):
    return [(m["cmd"], m.get("seq")) for m in out]


def test_only_latest_partial_is_kept():
    out = W._drain(Conn([{"cmd": "partial", "seq": 2}, {"cmd": "partial", "seq": 3}]), {"cmd": "partial", "seq": 1})
    assert cmds(out) == [("partial", 3)]


def test_waiting_transcribe_drops_all_partials():
    items = [{"cmd": "transcribe", "seq": None}, {"cmd": "partial", "seq": 2}]
    assert cmds(W._drain(Conn(items), {"cmd": "partial", "seq": 1})) == [("transcribe", None)]


def test_quit_keeps_order_behind_waiting_transcribes():
    # Stan obecny: quit nie wyprzedza czekających transkrypcji (pętla obsługuje po kolei). Podglądy wypadają tu przez
    # czekającą transkrypcję; to, że sam quit też je wyrzuca, sprawdza test_quit_alone_drops_partials.
    items = [{"cmd": "partial", "seq": 2}, {"cmd": "transcribe", "seq": 7}, {"cmd": "quit"}]
    assert cmds(W._drain(Conn(items), {"cmd": "transcribe", "seq": 6})) == [("transcribe", 6), ("transcribe", 7), ("quit", None)]


def test_quit_alone_drops_partials():
    # bez czekającej transkrypcji: sam `quit` też wyrzuca podglądy (koniec procesu, nie ma po co ich liczyć)
    assert cmds(W._drain(Conn([{"cmd": "quit"}]), {"cmd": "partial", "seq": 1})) == [("quit", None)]


def test_other_commands_keep_order_and_partial_goes_last():
    items = [{"cmd": "partial", "seq": 1}, {"cmd": "unknown"}]
    assert cmds(W._drain(Conn(items), {"cmd": "load", "seq": None})) == [("load", None), ("unknown", None), ("partial", 1)]


def test_broken_pipe_while_draining_returns_what_was_read():
    conn = Conn([{"cmd": "partial", "seq": 2}], broken=True)  # jedno polecenie odczytane, potem potok zerwany
    assert cmds(W._drain(conn, {"cmd": "transcribe", "seq": 1})) == [("transcribe", 1)]
    conn = Conn([{"cmd": "partial", "seq": 2}], broken=True)
    assert cmds(W._drain(conn, {"cmd": "partial", "seq": 1})) == [("partial", 2)]
