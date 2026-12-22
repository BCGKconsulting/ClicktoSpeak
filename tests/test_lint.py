"""`ruff check` na całym repo (konfiguracja w pyproject.toml) — żeby nieużywany import albo zła kolejność importów
nie wróciły po cichu. Pomijany, gdy ruff nie jest zainstalowany (np. sam venv aplikacji na Windowsie)."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(importlib.util.find_spec("ruff") is None, reason="ruff nie jest zainstalowany")
def test_ruff_check_is_clean():
    r = subprocess.run([sys.executable, "-m", "ruff", "check", "--no-cache", "--output-format", "concise", "."],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
