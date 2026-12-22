"""Sprzęt bez ręcznego strojenia: device = "auto" (CUDA albo od razu CPU), kolejne typy obliczeń, auto wątki CPU,
lżejszy model w trybie awaryjnym na CPU. Wszystko na atrapach (WhisperModel, biblioteki CUDA, liczba kart i rdzeni),
bez GPU i bez modelu. Osobno: jawne ustawienia z dotychczasowego config.toml działają tak jak przed zmianą."""
from __future__ import annotations

import importlib.util
import logging
import sys
import types

import pytest

import cts_config as C
import cts_correct
import cts_worker as W

log = logging.getLogger("test")

LEGACY = {"device": "cuda", "compute_type_cuda": "int8_float16", "compute_type_cpu": "int8", "cpu_threads": 6}


@pytest.fixture(autouse=True)
def _numpy_stub(monkeypatch):
    """_load_model rozgrzewa model tablicą numpy; bez numpy w środowisku wystarczy atrapa."""
    if importlib.util.find_spec("numpy") is None:
        monkeypatch.setitem(sys.modules, "numpy", types.SimpleNamespace(zeros=lambda n, dtype=None: [0.0] * n,
                                                                         float32="float32"))


class Conn:
    def __init__(self):
        self.sent: list[dict] = []

    def send(self, msg):
        self.sent.append(msg)


class FakeWhisper:
    """Atrapa WhisperModel: `fail` = {(urządzenie, typ obliczeń): komunikat wyjątku}; zapisuje każdą próbę."""

    def __init__(self, fail=None):
        self.fail = fail or {}
        self.tries: list[tuple] = []

    def __call__(self, model_dir, device, compute_type, **kw):
        self.tries.append((model_dir, device, compute_type, kw))
        msg = self.fail.get((device, compute_type))
        if msg:
            raise ValueError(msg)
        return self

    def transcribe(self, audio, **kw):
        return iter(()), None


UNSUPPORTED = "Requested {} compute type, but the target device or backend do not support efficient {} computation."


def unsupported(ctype):
    return UNSUPPORTED.format(ctype, ctype)


def wcfg(**over):
    base = {"model_key": "large-v3", "model_dir": "dir/large-v3", "device": "auto",
            "compute_type_cuda": "auto", "compute_type_cpu": "auto", "cpu_threads": 0}
    return {**base, **over}


def count(n):
    calls = []

    def f():
        calls.append(1)
        if isinstance(n, BaseException):
            raise n
        return n
    f.calls = calls
    return f


def load(cfg, whisper, loaded=("cublas64_12.dll",), cards=1, dll=False):
    conn = Conn()
    model, device, ctype, _ = W._load_with_fallback(whisper, cfg, conn, log, list(loaded), count_devices=count(cards),
                                                    dll_loadable=lambda name: dll)
    return model, device, ctype, conn


# ----------------------------------------------------------------------------- device = "auto"


def test_auto_picks_cuda_when_libraries_and_card_present():
    assert W._devices(wcfg(), ["cudart64_12.dll", "cublas64_12.dll"], log, count(1), lambda n: False) == ["cuda", "cpu"]


def test_auto_without_cuda_libraries_goes_straight_to_cpu_without_asking_for_cards():
    c = count(1)
    assert W._devices(wcfg(), [], log, c, lambda n: False) == ["cpu"]
    assert c.calls == []  # bez cuBLAS nie pytamy CTranslate2 o karty


def test_auto_uses_system_cublas_when_pip_packages_missing():
    assert W._devices(wcfg(), [], log, count(1), lambda name: name == "cublas64_12.dll") == ["cuda", "cpu"]


@pytest.mark.parametrize("cards", [0, RuntimeError("CUDA driver version is insufficient")])
def test_auto_without_card_or_driver_goes_to_cpu(cards):
    assert W._devices(wcfg(), ["cublas64_12.dll"], log, count(cards), lambda n: False) == ["cpu"]


def test_explicit_devices_skip_detection():
    c = count(0)
    assert W._devices(wcfg(device="cuda"), [], log, c, lambda n: False) == ["cuda", "cpu"]
    assert W._devices(wcfg(device="cpu"), ["cublas64_12.dll"], log, c, lambda n: True) == ["cpu"]
    assert c.calls == []


def test_auto_without_cuda_loads_on_cpu_without_failed_cuda_attempt_or_fallback_event():
    fw = FakeWhisper()
    model, device, ctype, conn = load(wcfg(), fw, loaded=(), cards=0)
    assert (device, ctype) == ("cpu", "int8") and model is fw
    assert [t[1] for t in fw.tries] == ["cpu"] and conn.sent == []


# ----------------------------------------------------------------------------- compute_type: próby po kolei


def test_compute_types_auto_explicit_and_list():
    assert W._compute_types(wcfg(), "cuda") == ["int8_float16", "float16", "int8", "float32"]
    assert W._compute_types(wcfg(), "cpu") == ["int8", "float32"]
    assert W._compute_types({}, "cuda") == list(W.AUTO_COMPUTE_TYPES["cuda"])  # brak klucza = auto
    assert W._compute_types(wcfg(compute_type_cuda="int8_float16"), "cuda") == ["int8_float16"]
    assert W._compute_types(wcfg(compute_type_cuda=["float16", "int8"]), "cuda") == ["float16", "int8"]
    assert W._compute_types(wcfg(compute_type_cpu="  "), "cpu") == ["int8", "float32"]


def test_auto_compute_type_steps_down_on_gpu_before_cpu():
    fw = FakeWhisper({("cuda", "int8_float16"): unsupported("int8_float16"), ("cuda", "float16"): unsupported("float16")})
    _, device, ctype, conn = load(wcfg(), fw)
    assert (device, ctype) == ("cuda", "int8")
    assert [(t[1], t[2]) for t in fw.tries] == [("cuda", "int8_float16"), ("cuda", "float16"), ("cuda", "int8")]
    assert conn.sent == []  # zmiana typu obliczeń to nie przejście na CPU


def test_all_gpu_types_failing_falls_back_to_cpu_with_event():
    fw = FakeWhisper({("cuda", t): unsupported(t) for t in W.AUTO_COMPUTE_TYPES["cuda"]})
    _, device, ctype, conn = load(wcfg(), fw)
    assert (device, ctype) == ("cpu", "int8") and len(fw.tries) == 5
    assert [m["event"] for m in conn.sent] == ["fallback"]


def test_library_error_skips_remaining_types_on_that_device():
    fw = FakeWhisper({("cuda", "int8_float16"): "Library cublas64_12.dll is not found or cannot be loaded"})
    _, device, ctype, conn = load(wcfg(), fw)
    assert (device, ctype) == ("cpu", "int8")
    assert [(t[1], t[2]) for t in fw.tries] == [("cuda", "int8_float16"), ("cpu", "int8")]


def test_cpu_int8_failure_tries_float32():
    fw = FakeWhisper({("cpu", "int8"): unsupported("int8")})
    _, device, ctype, _ = load(wcfg(device="cpu"), fw)
    assert (device, ctype) == ("cpu", "float32")


def test_everything_failing_sends_fatal_error():
    fw = FakeWhisper({("cuda", "int8_float16"): "boom", ("cpu", "int8"): "boom2"})
    model, _, _, conn = load(wcfg(compute_type_cuda="int8_float16", compute_type_cpu="int8"), fw)
    assert model is None and conn.sent[-1]["event"] == "error" and conn.sent[-1]["fatal"] is True


def test_fatal_load_error_window_text_in_interface_language():
    # proces modelu nie zna języka interfejsu: wysyła rodzaj błędu i szczegół, okno składa tekst w procesie głównym
    import clicktospeak as A
    import cts_i18n as I18N

    fw = FakeWhisper({("cuda", "int8_float16"): "boom", ("cpu", "int8"): "boom2"})
    _, _, _, conn = load(wcfg(compute_type_cuda="int8_float16", compute_type_cpu="int8"), fw)
    msg = conn.sent[-1]
    assert msg["error_kind"] == "load_failed" and "boom2" in msg["detail"] and "boom2" in msg["message"]
    I18N.set_language("en")
    text = A.worker_error_text(msg)
    assert text.startswith("Cannot load the model:") and "boom2" in text and "nie udało" not in text
    I18N.set_language("pl")
    assert A.worker_error_text(msg).startswith("Nie mogę załadować modelu:")
    # inne błędy procesu modelu (transkrypcja) jak dotąd
    assert A.worker_error_text({"event": "error", "message": "x"}) == I18N.t("error.transcription", error="x")


def test_load_success_is_logged_with_device_and_type(caplog):
    with caplog.at_level(logging.INFO, logger="test"):
        load(wcfg(), FakeWhisper({("cuda", "int8_float16"): unsupported("int8_float16")}))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "typ obliczeń int8_float16 na cuda nie działa" in text and "cuda/float16" in text


# ----------------------------------------------------------------------------- wątki CPU


def test_cpu_threads_auto_from_core_count(monkeypatch):
    monkeypatch.setattr(W.os, "cpu_count", lambda: 12)
    assert W.cpu_threads(0) == 6 and W.cpu_threads(None) == 6 and W.cpu_threads("x") == 6 and W.cpu_threads(3) == 3
    monkeypatch.setattr(W.os, "cpu_count", lambda: 1)
    assert W.cpu_threads(0) == 1
    monkeypatch.setattr(W.os, "cpu_count", lambda: None)
    assert W.cpu_threads(0) == 1


def test_whisper_on_cpu_gets_auto_threads(monkeypatch):
    monkeypatch.setattr(W.os, "cpu_count", lambda: 8)
    fw = FakeWhisper()
    load(wcfg(device="cpu"), fw)
    assert fw.tries[0][3] == {"cpu_threads": 4}


def test_correction_threads_auto(monkeypatch):
    monkeypatch.setattr(cts_correct.os, "cpu_count", lambda: 16)
    assert cts_correct.cpu_threads(0) == 8 and cts_correct.cpu_threads(6) == 6


# ----------------------------------------------------------------------------- lżejszy model na CPU


CPU_MODEL = {"key": "large-v3-turbo", "dir": "dir/turbo"}


def test_auto_on_cpu_uses_lighter_model_and_reports_it():
    fw = FakeWhisper()
    cfg = wcfg(cpu_model=CPU_MODEL)
    load(cfg, fw, loaded=(), cards=0)
    assert fw.tries[0][0] == "dir/turbo" and cfg["model_key"] == "large-v3-turbo"  # „ready” wysyła cfg["model_key"]


def test_auto_gpu_failure_then_cpu_uses_lighter_model():
    fw = FakeWhisper({("cuda", "int8_float16"): "CUDA failed with error no CUDA-capable device is detected"})
    load(wcfg(cpu_model=CPU_MODEL), fw)
    assert [t[0] for t in fw.tries] == ["dir/large-v3", "dir/turbo"]


def test_auto_on_gpu_keeps_default_model():
    fw = FakeWhisper()
    cfg = wcfg(cpu_model=CPU_MODEL)
    load(cfg, fw)
    assert fw.tries[0][0] == "dir/large-v3" and cfg["model_key"] == "large-v3"


def test_explicit_cpu_keeps_chosen_model():
    fw = FakeWhisper()
    load(wcfg(device="cpu", cpu_model=CPU_MODEL), fw)
    assert fw.tries[0][0] == "dir/large-v3"


def _model_dir(root, name):
    d = root / name
    d.mkdir()
    (d / "model.bin").write_bytes(b"")
    return d


def test_config_cpu_model_only_for_auto_and_default_model(tmp_path):
    turbo = _model_dir(tmp_path, "turbo")
    cfg = C._merge(C.DEFAULTS, {"model": {"paths": {"large-v3-turbo": str(turbo)}}})
    assert C.cpu_model(cfg, "large-v3") == {"key": "large-v3-turbo", "dir": str(turbo)}
    assert C.cpu_model(cfg, "large-v3-turbo") is None  # już lżejszy
    assert C.cpu_model(C._merge(cfg, {"model": {"default": "large-v3-turbo"}}), "large-v3") is None  # model z trayu
    assert C.cpu_model(C._merge(cfg, {"model": {"device": "cuda"}}), "large-v3") is None
    assert C.cpu_model(C._merge(cfg, {"model": {"device": "cpu"}}), "large-v3") is None
    assert C.cpu_model(C._merge(cfg, {"model": {"default_cpu": ""}}), "large-v3") is None


def test_config_cpu_model_missing_from_cache_keeps_default(tmp_path):
    cfg = C._merge(C.DEFAULTS, {"model": {"hf_hub_dir": str(tmp_path)}})
    assert C.cpu_model(cfg, "large-v3") is None


# ----------------------------------------------------------------------------- zgodność wstecz


def test_legacy_explicit_settings_load_exactly_as_before():
    """Dotychczasowy config.toml: cuda + int8_float16 + 6 wątków. Jedna próba GPU z tym typem, bez detekcji kart;
    przy błędzie od razu CPU z jawnym int8 i 6 wątkami (jak przed zmianą); bez podmiany modelu."""
    fw = FakeWhisper()
    _, device, ctype, conn = load(wcfg(**LEGACY, cpu_model=CPU_MODEL), fw, loaded=(), cards=0)
    assert (device, ctype) == ("cuda", "int8_float16") and fw.tries == [("dir/large-v3", "cuda", "int8_float16", {})]
    fw = FakeWhisper({("cuda", "int8_float16"): unsupported("int8_float16")})
    _, device, ctype, conn = load(wcfg(**LEGACY, cpu_model=CPU_MODEL), fw)
    assert fw.tries == [("dir/large-v3", "cuda", "int8_float16", {}), ("dir/large-v3", "cpu", "int8", {"cpu_threads": 6})]
    assert [m["event"] for m in conn.sent] == ["fallback"]


def test_legacy_config_file_passes_explicit_values(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.toml")
    (tmp_path / "config.toml").write_text(
        '[model]\ndevice = "cuda"\ncompute_type_cuda = "int8_float16"\ncompute_type_cpu = "int8"\ncpu_threads = 6\n',
        encoding="utf-8")
    m = C.load_config()["model"]
    assert (m["device"], m["compute_type_cuda"], m["compute_type_cpu"], m["cpu_threads"]) == ("cuda", "int8_float16", "int8", 6)
    assert C.cpu_model(C.load_config(), "large-v3") is None
