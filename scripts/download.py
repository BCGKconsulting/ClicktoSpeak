"""Pobiera jeden plik z podanego URL z paskiem postepu i weryfikuje rozmiar oraz SHA-256.

Uruchamiany BAZOWYM Pythonem (nie z .venv), bo Python z .venv jest odciety od sieci regulami zapory.
Uzycie: python download.py <url> <plik_docelowy> <sha256> <rozmiar_bajtow> [--language en|pl]

Tu jest tez wspolne ladowanie tekstow EN/PL dla skryptow w Pythonie (download-model.py importuje je stad): teksty
w scripts.strings.json (ten sam plik co dla skryptow PowerShell), jezyk z --language, potem [ui] language
z istniejacego config.toml (tylko odczyt), potem en.
"""
import hashlib
import json
import os
import sys
import time
import tomllib
import urllib.request
from pathlib import Path

STRINGS = Path(__file__).resolve().with_name("scripts.strings.json")
CONFIG = Path(__file__).resolve().parents[1] / "config.toml"
LANGUAGES = ("en", "pl")
_texts: dict = {}


def script_language(wanted: str | None, config_path: Path) -> str:
    """Jezyk komunikatow: podany wprost, potem [ui] language z config.toml (gdy plik istnieje), potem en."""
    if wanted:
        return wanted
    try:
        with open(config_path, "rb") as f:
            lang = str((tomllib.load(f).get("ui") or {}).get("language", "")).strip().lower()
    except (OSError, ValueError):  # brak pliku albo bledny TOML (TOMLDecodeError dziedziczy po ValueError)
        return "en"
    return lang if lang in LANGUAGES else "en"


def pop_language(argv: list[str]) -> tuple[str | None, list[str]]:
    """Wyjmuje z argumentow --language en|pl (albo --language=en); reszta zostaje bez zmian. Zly jezyk = ValueError."""
    rest, lang, i = [], None, 0
    while i < len(argv):
        a = argv[i]
        if a == "--language" or a.startswith("--language="):
            if "=" in a:
                value = a.split("=", 1)[1]
            else:
                value = argv[i + 1] if i + 1 < len(argv) else ""
                i += 1
            lang = value.strip().lower()
            if lang not in LANGUAGES:
                raise ValueError(value)
        else:
            rest.append(a)
        i += 1
    return lang, rest


def load_texts(lang: str) -> dict:
    """Teksty w danym jezyku; brakujace w nim = angielskie; plik niedostepny = pusty slownik (wtedy nazwy tekstow)."""
    try:
        data = json.loads(STRINGS.read_text(encoding="utf-8"))
        texts = dict(data["en"])
        texts.update(data.get(lang) or {})
        return texts
    except (OSError, ValueError, KeyError):
        return {}


def use_language(lang: str) -> None:
    """Ustawia jezyk komunikatow. Wyjscie bez UTF-8 (przekierowane do pliku w konsoli z inna strona kodowa) zamienia
    znaki, ktorych nie umie zapisac, zamiast przerywac skrypt na polskiej literze."""
    _texts.clear()
    _texts.update(load_texts(lang))
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass


def t(name: str, *args) -> str:
    s = _texts.get(name) or name
    return s.format(*args) if args else s


def language_error() -> str:
    """Komunikat o zlym --language w obu jezykach (jezyk komunikatow nie jest wtedy jeszcze znany)."""
    key, fallback = "dl_err_language", "--language: en | pl"
    return load_texts("en").get(key, fallback) + " / " + load_texts("pl").get(key, fallback)


def main(argv: list[str] | None = None) -> int:
    try:
        lang, args = pop_language(sys.argv[1:] if argv is None else argv)
    except ValueError:
        print(language_error())
        return 1
    use_language(script_language(lang, CONFIG))
    url, dest, sha_expected, size_expected = args[0], args[1], args[2].lower(), int(args[3])
    tmp = dest + ".part"
    if os.path.exists(dest):
        if os.path.getsize(dest) == size_expected and _sha256(dest) == sha_expected:
            print(t("dl_cached", dest))
            return 0
        print(t("dl_redownload", dest))
        os.remove(dest)
    req = urllib.request.Request(url, headers={"User-Agent": "ClicktoSpeak-installer/1.0"})
    h = hashlib.sha256()
    done, t0, last = 0, time.time(), -1
    with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as out:
        total = int(resp.headers.get("Content-Length") or size_expected)
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            h.update(chunk)
            done += len(chunk)
            pct = int(done * 100 / max(total, 1))
            if pct // 5 != last // 5:
                last = pct
                speed = done / max(time.time() - t0, 1e-6) / (1 << 20)
                print(f"  {pct:3d}%  {done/(1<<20):7.0f} MB  {speed:5.1f} MB/s", flush=True)
    if done != size_expected:
        os.remove(tmp)
        print(t("dl_err_size", done, size_expected))
        return 2
    if h.hexdigest() != sha_expected:
        os.remove(tmp)
        print(t("dl_err_sha", h.hexdigest(), sha_expected))
        return 3
    os.replace(tmp, dest)
    print(t("dl_ok", dest, done / (1 << 20)))
    return 0


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


if __name__ == "__main__":
    sys.exit(main())
