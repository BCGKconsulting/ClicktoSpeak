"""Pobiera model Whisper (CTranslate2) z Hugging Face do lokalnego cache, z ktorego czyta go program.

Uruchamiany Pythonem z .venv (ma huggingface_hub z requirements.lock.txt) PRZED dodaniem regul zapory
(scripts\\firewall-block.ps1 odcina ten interpreter od sieci). Repozytorium modelu i katalog cache bierze z config.toml
(albo config.example.toml): [model] repos i hf_hub_dir, wiec program znajdzie model dokladnie tam, gdzie go szuka.
Pobiera tylko po HTTPS z huggingface.co. Model large-v3 ma ok. 3 GB, large-v3-turbo ok. 1,5 GB.

Uzycie: python scripts\\download-model.py [klucz_modelu] [--language en|pl]   (domyslnie [model] default, np. large-v3)
--language: jezyk komunikatow; bez niego [ui] language z config.toml, a bez pliku albo klucza: en (install.ps1
przekazuje tu jezyk instalatora). Teksty: scripts\\scripts.strings.json, ladowane przez download.py.
Kod wyjscia: 0 = model jest w cache (pobrany albo juz byl), 1 = blad.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # moduly programu (cts_config) z katalogu nadrzednego
sys.path.insert(0, str(Path(__file__).resolve().parent))  # wspolne teksty EN/PL skryptow (download.py)

from download import CONFIG, language_error, pop_language, script_language, t, use_language  # noqa: E402

import cts_config as C  # noqa: E402


def hub_dir(cfg: dict) -> Path:
    return Path(os.path.expandvars(str(cfg["model"]["hf_hub_dir"]))).expanduser()


def ensure_model(cfg: dict, key: str, snapshot_download=None) -> Path:
    """Katalog modelu po pobraniu; nic nie pobiera, gdy model juz jest w cache albo podano go w [model.paths]."""
    repos = cfg["model"]["repos"]
    explicit = (cfg["model"].get("paths") or {}).get(key)
    if key not in repos and not explicit:
        raise KeyError(t("dm_unknown", key, ", ".join(repos)))  # ten sam warunek co w resolve_model_dir, w jezyku skryptu
    try:
        return C.resolve_model_dir(cfg, key)
    except FileNotFoundError:
        if explicit:
            raise  # katalog wskazany wprost w [model.paths]: nie pobieramy w jego miejsce czegos innego
    if snapshot_download is None:
        from huggingface_hub import snapshot_download
    hub = hub_dir(cfg)
    hub.mkdir(parents=True, exist_ok=True)
    print(t("dm_downloading", repos[key], hub), flush=True)
    snapshot_download(repo_id=repos[key], cache_dir=str(hub))
    return C.resolve_model_dir(cfg, key)


def main(argv: list[str]) -> int:
    try:
        lang, argv = pop_language(argv)
    except ValueError:
        print(language_error())
        return 1
    use_language(script_language(lang, CONFIG))
    cfg = C.load_config()
    key = argv[0] if argv else str(cfg["model"]["default"])
    try:
        path = ensure_model(cfg, key)
    except Exception as e:  # komunikat dla czlowieka zamiast zrzutu stosu
        print(t("dm_error", key, e))
        print(t("dm_error_hint", Path(__file__).resolve().with_name("firewall-block.ps1")))
        return 1
    print(t("dm_ok", key, path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
