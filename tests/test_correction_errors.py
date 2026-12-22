"""Niepowodzenia korekty AI: rozpoznanie rodzaju (cts_correct.error_kind, atrapy llama_cpp i anthropic) i zrozumiałe
komunikaty dla użytkownika (clicktospeak) bez kodów systemowych, nazw wyjątków i ścieżek; szczegół zostaje w logu.
Bez GPU, bez llama.cpp i bez sieci."""
from __future__ import annotations

import logging
import re
import sys
from collections import deque
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import clicktospeak as A  # noqa: E402
import cts_config as C  # noqa: E402
import cts_correct as K  # noqa: E402
import cts_i18n as I18N  # noqa: E402

ILLEGAL = -1073741795  # 0xC000001D, przypadek zgłoszony przez właściciela


class FakeWinError(OSError):
    """OSError z polem winerror jak na Windows (na Linuksie konstruktor OSError tego pola nie ustawia)."""

    winerror = ILLEGAL

    def __str__(self):
        return "[WinError -1073741795] Windows Error 0xc000001d"


def fake_llama(exc: Exception | None = None) -> ModuleType:
    mod = ModuleType("llama_cpp")

    class Llama:
        def __init__(self, **kw):
            if exc is not None:
                raise exc
            self.kw = kw

    mod.Llama = Llama
    return mod


@pytest.fixture
def model_file(tmp_path):
    p = tmp_path / "model.gguf"
    p.write_bytes(b"GGUF")
    return p


def load_kind(monkeypatch, module, model_path) -> tuple[str, K.CorrectionError]:
    monkeypatch.setitem(sys.modules, "llama_cpp", module)
    with pytest.raises(K.CorrectionError) as e:
        K.LlamaCppBackend({"model_path": str(model_path)})
    return K.error_kind(e.value, "llama_cpp"), e.value


# ----------------------------------------------------------------------------- rozpoznanie rodzaju: lokalny model


def test_library_not_installed(monkeypatch, model_file):
    kind, _ = load_kind(monkeypatch, None, model_file)  # None w sys.modules: import zgłasza ImportError
    assert kind == "not_installed"


def test_model_file_missing(monkeypatch, tmp_path):
    kind, _ = load_kind(monkeypatch, fake_llama(), tmp_path / "brak.gguf")
    assert kind == "no_model"


def test_illegal_instruction_oserror_is_cant_run(monkeypatch, model_file, caplog):
    with caplog.at_level(logging.WARNING, logger="cts.correct"):
        kind, err = load_kind(monkeypatch, fake_llama(FakeWinError()), model_file)
    assert kind == "cant_run"
    # szczegół techniczny (typ, kod, próby n_gpu_layers) zostaje w logu
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "FakeWinError" in logged and f"winerror={ILLEGAL}" in logged and "0xc000001d" in logged
    assert all(f"n_gpu_layers={n}" in logged for n in (-1, 20, 0))


def test_dll_load_failure_at_import_is_cant_run(monkeypatch, model_file):
    # llama_cpp opakowuje nieudane ładowanie llama.dll w RuntimeError już przy imporcie
    mod = ModuleType("llama_cpp")

    def broken(name):
        raise RuntimeError("Failed to load shared library 'llama.dll': [WinError -1073741795] Windows Error 0xc000001d")

    mod.__getattr__ = broken
    kind, _ = load_kind(monkeypatch, mod, model_file)
    assert kind == "cant_run"


def test_out_of_gpu_memory_is_vram(monkeypatch, model_file):
    kind, _ = load_kind(monkeypatch, fake_llama(ValueError("CUDA error: out of memory")), model_file)
    assert kind == "vram"
    assert K.error_kind(MemoryError(), "llama_cpp") == "vram"


def test_any_other_failure_is_general(monkeypatch, model_file):
    kind, _ = load_kind(monkeypatch, fake_llama(ValueError("Failed to load model from file")), model_file)
    assert kind == "other"
    assert K.error_kind(KeyError("x"), "llama_cpp") == "other"
    assert K.error_kind(FakeWinError(), "ollama") == "other"  # osobny serwer użytkownika: zawsze ogólny


def test_kind_from_cause_when_correction_error_has_none():
    try:
        try:
            raise FakeWinError()
        except OSError as e:
            raise K.CorrectionError("opakowanie") from e
    except K.CorrectionError as wrapped:
        assert K.error_kind(wrapped, "llama_cpp") == "cant_run"


# ----------------------------------------------------------------------------- rozpoznanie rodzaju: chmura


def named(name: str, base=Exception):
    return type(name, (base,), {})


@pytest.mark.parametrize("exc, kind", [
    (ImportError("anthropic"), "cloud_not_installed"),
    (FileNotFoundError("secrets/anthropic.key"), "no_key"),
    (named("APIConnectionError")("x"), "network"),
    (named("APITimeoutError")("x"), "network"),
    (ConnectionResetError(), "network"),
    (TimeoutError(), "network"),
    (named("RateLimitError", named("APIStatusError"))("429"), "refused"),
    (named("AuthenticationError")("401"), "refused"),
    (K.CorrectionError("odmowa", K.KIND_REFUSED), "refused"),
    (ValueError("x"), "other"),
])
def test_cloud_kinds(exc, kind):
    assert K.error_kind(exc, "anthropic") == kind


def test_cloud_backend_package_and_key(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    with pytest.raises(K.CorrectionError) as e:
        K.AnthropicBackend({})
    assert K.error_kind(e.value, "anthropic") == "cloud_not_installed"
    monkeypatch.setitem(sys.modules, "anthropic", ModuleType("anthropic"))
    with pytest.raises(K.CorrectionError) as e:
        K.AnthropicBackend({"anthropic_api_key_file": str(tmp_path / "brak.key")})
    assert K.error_kind(e.value, "anthropic") == "no_key"


def test_failed_correction_result_carries_kind(caplog):
    class Broken:
        def complete(self, *a):
            raise named("APIConnectionError")("Connection error.")

    corr = K.Corrector({})
    corr._backends["anthropic"] = Broken()
    with caplog.at_level(logging.WARNING, logger="cts.correct"):
        res = corr.correct("to jest zwykły tekst do poprawy", "pl", cloud=True)
    assert res["applied"] is False and res["error_kind"] == "network" and res["text"] == "to jest zwykły tekst do poprawy"
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "APIConnectionError" in logged and "zwykły tekst" not in logged  # bez treści dyktowanej w logu


# ----------------------------------------------------------------------------- komunikaty dla użytkownika

# Czego nie może być w komunikacie: kody systemowe, nazwy klas wyjątków, ślady stosu, ścieżki z dysku.
FORBIDDEN = re.compile(r"WinError|0x|Traceback|\b[A-Z]\w*(Error|Exception)\b|[A-Za-z]:[\\/]|/home/|/tmp/")


def test_every_kind_has_texts_in_both_languages():
    assert set(A.CORRECTION_ERROR_KINDS) == set(K.KINDS)
    for lang in I18N.SUPPORTED:
        for kind in K.KINDS:
            for key in (f"correction_err.{kind}", f"correction_err.short_{kind}"):
                assert key in I18N.STRINGS[lang], (lang, key)


@pytest.mark.parametrize("kind", K.KINDS)
def test_messages_are_plain_and_end_with_status(kind, ui_lang):
    title, text = A.correction_error_text(kind)
    short = A.correction_error_short(kind)
    for msg in (title, text, short):
        assert not FORBIDDEN.search(msg), msg
        assert "correction_err." not in msg  # brak tekstu = sam klucz
    assert text.endswith(I18N.t("correction_err.tail"))  # dyktowanie działa, przełącznik wyłączony, gdzie szczegóły
    assert I18N.t("tray.open_log") in text and I18N.t("tray.open_log") in short
    assert "error" not in title.lower() and "błąd" not in title.lower()  # łagodny tytuł


def test_install_advice_per_kind(ui_lang):
    cmd = A.INSTALL_CORRECTION_COMMAND
    assert cmd in A.correction_error_text("not_installed")[1]
    assert cmd in A.correction_error_text("no_model")[1]
    cant_run = A.correction_error_text("cant_run")[1]
    assert cant_run.count(cmd) == 2 and f"{cmd} -Cpu" in cant_run  # ponowna instalacja, potem wariant -Cpu
    assert f"{cmd} -Cloud" in A.correction_error_text("cloud_not_installed")[1]
    assert cmd not in A.correction_error_text("vram")[1]


def test_unknown_or_missing_kind_is_general():
    assert A.correction_error_text(None) == A.correction_error_text("other")
    assert A.correction_error_text("cos_nowego") == A.correction_error_text("other")


def test_titles():
    I18N.set_language("en")
    assert A.correction_error_text("cant_run")[0] == "AI correction is unavailable"
    I18N.set_language("pl")
    assert A.correction_error_text("cant_run")[0] == "Korekta AI jest niedostępna"


def test_end_to_end_owner_case_message_has_no_system_code(monkeypatch, model_file, ui_lang):
    # dokładnie zgłoszony przypadek: błąd z kodem 0xc000001d -> okno bez kodu
    kind, err = load_kind(monkeypatch, fake_llama(FakeWinError()), model_file)
    assert "0xc000001d" in str(err)  # w treści wyjątku (log) szczegół jest
    assert not FORBIDDEN.search(A.correction_error_text(kind)[1])


# ----------------------------------------------------------------------------- okienko wyniku


@pytest.fixture
def app():
    a = A.App.__new__(A.App)  # bez Tk, traya i hooka
    a.cfg = C._merge(C.DEFAULTS, {})
    a.state = {"model": "large-v3", "quick_add": False}
    a.worker = SimpleNamespace(info={"model": "large-v3", "device": "cuda"})
    a.live = SimpleNamespace(hide=lambda: None)
    a.history = deque(maxlen=5)
    a.shown = []
    a.window = SimpleNamespace(show=lambda text, meta="", alt_text=None: a.shown.append((text, meta)))
    a.copy_to_clipboard = lambda text: True
    a._notify = lambda message: None
    return a


def test_result_meta_shows_plain_sentence_instead_of_raw_error(app):
    corr = {"applied": False, "backend": "anthropic", "seconds": 0.1, "change": 0.0, "error_kind": "network",
            "reason": "błąd: APIConnectionError: Connection error."}
    app._show_result({"text": "Zwykły tekst.", "language": "pl", "correction": corr})
    text, meta = app.shown[-1]
    assert text == "Zwykły tekst." and A.correction_error_short("network") in meta
    assert "APIConnectionError" not in meta and "błąd:" not in meta


# ----------------------------------------------------------------------------- chmura tylko przez swój przełącznik


class Recorder:
    """Atrapa backendu: zapisuje, że powstała i co dostała, zamiast ładować model albo łączyć się z siecią."""

    made: list = []
    name = "atrapa"

    def __init__(self, cfg):
        Recorder.made.append(type(self).__name__)

    def complete(self, system, user, max_tokens, timeout):
        return "Ala ma kota."

    def close(self):
        pass


@pytest.fixture
def recorded_backends(monkeypatch):
    kinds = {name: type(f"Fake_{name}", (Recorder,), {}) for name in K.BACKENDS}
    monkeypatch.setattr(K, "BACKENDS", kinds)
    Recorder.made = []
    return Recorder.made


@pytest.mark.parametrize("backend", ["anthropic", "cos_innego"])
def test_local_switch_never_uses_cloud_backend_from_config(recorded_backends, backend):
    res = K.Corrector({"backend": backend}).correct("ala ma kota", "pl", cloud=False)
    assert recorded_backends == []
    assert res["applied"] is False and res["text"] == "ala ma kota"
    assert res["error_kind"] == K.KIND_OTHER and res["backend"] != "anthropic"


def test_local_switch_uses_configured_local_backend(recorded_backends):
    res = K.Corrector({"backend": "ollama"}).correct("ala ma kota", "pl", cloud=False)
    assert recorded_backends == ["Fake_ollama"] and res["backend"] == "ollama"


def test_cloud_switch_uses_cloud_backend_whatever_config_says(recorded_backends):
    res = K.Corrector({"backend": "llama_cpp"}).correct("ala ma kota", "pl", cloud=True)
    assert recorded_backends == ["Fake_anthropic"] and res["backend"] == "anthropic"


def test_local_backend_lists_agree_and_exclude_cloud():
    import cts_worker as W

    assert W.LOCAL_CORRECTION_BACKENDS == K.LOCAL_BACKENDS
    assert K.CLOUD_BACKEND not in K.LOCAL_BACKENDS and set(K.LOCAL_BACKENDS) | {K.CLOUD_BACKEND} == set(K.BACKENDS)


def test_result_meta_keeps_normal_reasons(app):
    corr = {"applied": False, "backend": "llama_cpp", "seconds": 0.1, "change": 0.0, "reason": "bez zmian"}
    app._show_result({"text": "Zwykły tekst.", "language": "pl", "correction": corr})
    assert "bez zmian" in app.shown[-1][1]
