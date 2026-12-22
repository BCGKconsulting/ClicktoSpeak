"""Plik CI czytany jako tekst (bez PyYAML): uruchamia te same sprawdzenia, które CONTRIBUTING.md każe uruchomić
przed pull requestem, i nie potrzebuje sekretów ani GPU. CONTRIBUTING.md (a nie instrukcja repo roboczego) jest
w kopii publicznej, więc test przechodzi w obu."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
CONTRIBUTING = ROOT / "CONTRIBUTING.md"


def _run_lines() -> list[str]:
    # „run:” jako klucz kroku albo pierwsza pozycja listy („- run: …”)
    lines = [line.strip().removeprefix("- ") for line in CI.read_text(encoding="utf-8").splitlines()]
    return [line[len("run:"):].strip() for line in lines if line.startswith("run:")]


def _contributing_checks() -> list[str]:
    # pierwszy blok ```bash po nagłówku „## Checks”
    text = CONTRIBUTING.read_text(encoding="utf-8")
    section = text.split("## Checks", 1)[1]
    block = section.split("```bash", 1)[1].split("```", 1)[0]
    return [line.strip() for line in block.splitlines() if line.strip()]


def test_ci_runs_the_same_checks_as_contributing_md():
    assert _run_lines() == _contributing_checks() == [
        "python -m pip install -r requirements-dev.txt",
        "python -m pytest -q",
        "python -m py_compile *.py",
        "python tools/hygiene/scan.py",
    ]


def test_ci_triggers_python_and_no_secrets():
    text = CI.read_text(encoding="utf-8")
    assert "pull_request:" in text and "branches: [main]" in text
    assert 'python-version: "3.11"' in text and "runs-on: ubuntu-latest" in text
    assert "secrets." not in text and "contents: read" in text
    assert "cancel-in-progress: true" in text
