"""Wspólne dla testów: katalog aplikacji (moduły cts_*) i katalog testów (atrapy w fakes.py) na sys.path;
język interfejsu (cts_i18n) jawnie ustawiany w testach, które porównują teksty."""
import sys
from pathlib import Path

import pytest

_TESTS = Path(__file__).resolve().parent
for _p in (_TESTS.parent, _TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cts_i18n  # noqa: E402


@pytest.fixture(autouse=True)
def _default_ui_language():
    """Każdy test zaczyna w języku domyślnym (en) i nie zostawia innego języka kolejnym testom."""
    cts_i18n.set_language(cts_i18n.DEFAULT)
    yield
    cts_i18n.set_language(cts_i18n.DEFAULT)


@pytest.fixture(params=cts_i18n.SUPPORTED)
def ui_lang(request):
    """Test porównujący etykiety przechodzi w obu językach interfejsu."""
    return cts_i18n.set_language(request.param)
