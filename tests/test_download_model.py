"""scripts/download-model.py bez sieci: atrapa snapshot_download zamiast huggingface_hub."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import cts_config as C

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "download-model.py"


def load_script():
    spec = importlib.util.spec_from_file_location("download_model", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cfg_with_hub(hub: Path, **model) -> dict:
    cfg = C._merge(C.DEFAULTS, {"model": {"hf_hub_dir": str(hub), **model}})
    return cfg


def fake_snapshot(calls: list):
    def snapshot_download(repo_id: str, cache_dir: str):
        calls.append((repo_id, cache_dir))
        snap = Path(cache_dir) / ("models--" + repo_id.replace("/", "--")) / "snapshots" / "rev1"
        snap.mkdir(parents=True)
        (snap / "model.bin").write_bytes(b"x")
        (snap / "config.json").write_text("{}", encoding="utf-8")
        return str(snap)
    return snapshot_download


def test_downloads_missing_model_into_configured_hub(tmp_path):
    dm, calls = load_script(), []
    hub = tmp_path / "hub"
    path = dm.ensure_model(cfg_with_hub(hub), "large-v3", snapshot_download=fake_snapshot(calls))
    assert calls == [("Systran/faster-whisper-large-v3", str(hub))]
    assert path == C.resolve_model_dir(cfg_with_hub(hub), "large-v3")  # program znajdzie model tam, gdzie go pobrano


def test_does_not_download_when_model_already_cached(tmp_path):
    dm, calls = load_script(), []
    hub = tmp_path / "hub"
    fake_snapshot([])("Systran/faster-whisper-large-v3", str(hub))
    dm.ensure_model(cfg_with_hub(hub), "large-v3", snapshot_download=fake_snapshot(calls))
    assert calls == []


def test_explicit_path_is_never_replaced_by_download(tmp_path):
    dm, calls = load_script(), []
    cfg = cfg_with_hub(tmp_path / "hub", paths={"large-v3": str(tmp_path / "brak")})
    with pytest.raises(FileNotFoundError):
        dm.ensure_model(cfg, "large-v3", snapshot_download=fake_snapshot(calls))
    assert calls == []


def test_unknown_model_key(tmp_path):
    dm = load_script()
    with pytest.raises(KeyError):
        dm.ensure_model(cfg_with_hub(tmp_path / "hub"), "nie-ma", snapshot_download=fake_snapshot([]))
