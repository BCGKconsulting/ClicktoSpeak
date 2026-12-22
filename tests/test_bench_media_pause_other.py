"""bench/media_pause_other_check.py (podgląd na prawdziwym systemie, uruchamiany lokalnie): próg drogi sesji
multimediów z ustawienia [audio] media_pause_other_delay, nie ze stałej. Bez Windowsa: tylko wybór progu."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import cts_config as C
import cts_mediapause as MP

ROOT = Path(__file__).resolve().parents[1]


def bench():
    spec = importlib.util.spec_from_file_location("media_pause_other_check", ROOT / "bench" / "media_pause_other_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cfg_with(**audio) -> dict:
    return C._merge(C.DEFAULTS, {"audio": audio})


def test_threshold_comes_from_setting():
    b = bench()
    assert b.other_delay(cfg_with(media_pause_other_delay=1.5)) == 1.5
    assert b.other_delay(cfg_with()) == MP.OTHER_START_S  # bez ustawienia: wartość domyślna programu


def test_threshold_is_clamped_and_bad_value_falls_back_like_the_program(capsys):
    b = bench()
    assert b.other_delay(cfg_with(media_pause_other_delay=99)) == MP.OTHER_DELAY_MAX_S
    assert b.other_delay(cfg_with(media_pause_other_delay=0)) == MP.OTHER_DELAY_MIN_S
    assert b.other_delay(cfg_with(media_pause_other_delay="dużo")) == MP.OTHER_START_S
    assert "media_pause_other_delay" in capsys.readouterr().out


def test_run_uses_the_threshold_instead_of_the_constant():
    src = (ROOT / "bench" / "media_pause_other_check.py").read_text(encoding="utf-8")
    assert "PlaybackTracker(delay)" in src and "PlaybackTracker()" not in src
    assert "other_delay(cfg)" in src
