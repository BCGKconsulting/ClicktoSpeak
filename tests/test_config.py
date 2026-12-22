"""cts_config: scalanie z domyślnymi, wczytanie konfiguracji, stan z trayu, słownik nazw, klawisze, lokalizacja modelu.
Wszystkie pliki w katalogu tymczasowym (tmp_path), ścieżki modułu podmienione; nic nie trafia do repo."""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

import cts_config as C


@pytest.fixture
def paths(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "APP_DIR", tmp_path)
    monkeypatch.setattr(C, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(C, "EXAMPLE_PATH", tmp_path / "config.example.toml")
    monkeypatch.setattr(C, "STATE_PATH", tmp_path / "state.json")
    return tmp_path


def cfg(**over):
    return C._merge(C.DEFAULTS, over)


# ----------------------------------------------------------------------------- scalanie i wczytanie


def test_merge_nested_overrides_and_keeps_missing_keys():
    base = {"a": {"x": 1, "y": {"z": 2, "w": 3}}, "b": 5}
    out = C._merge(base, {"a": {"y": {"z": 20}}, "c": 7})
    assert out == {"a": {"x": 1, "y": {"z": 20, "w": 3}}, "b": 5, "c": 7}
    assert base["a"]["y"]["z"] == 2  # oryginał nietknięty


def test_merge_non_dict_replaces_dict():
    assert C._merge({"a": {"x": 1}}, {"a": 3}) == {"a": 3}


def test_load_config_prefers_config_then_example_then_defaults(paths, caplog):
    (paths / "config.example.toml").write_text('[model]\nbeam_size = 3\n', encoding="utf-8")
    c = C.load_config()
    assert c["model"]["beam_size"] == 3 and c["_source"].endswith("config.example.toml")
    assert c["live"]["tick_seconds"] == C.DEFAULTS["live"]["tick_seconds"]
    (paths / "config.toml").write_text('[model]\nbeam_size = 2\n', encoding="utf-8")
    assert C.load_config()["model"]["beam_size"] == 2
    (paths / "config.toml").unlink()
    (paths / "config.example.toml").unlink()
    with caplog.at_level(logging.WARNING, logger="cts.config"):
        assert C.load_config()["model"]["beam_size"] == C.DEFAULTS["model"]["beam_size"]
    assert any("wartości domyślnych" in r.getMessage() for r in caplog.records)


def test_repo_example_config_parses_and_has_only_known_keys():
    import tomllib

    example = tomllib.loads((Path(C.__file__).parent / "config.example.toml").read_text(encoding="utf-8"))

    def unknown(ex, base, prefix=""):
        out = []
        for k, v in ex.items():
            if k not in base:
                out.append(prefix + k)
            elif isinstance(v, dict) and isinstance(base[k], dict) and base[k]:
                out += unknown(v, base[k], prefix + k + ".")
        return out

    # mapy bez stałych kluczy można rozszerzać: nowe modele w [model.repos]/[model.paths], języki w [language.prompt]
    maps = ("model.repos.", "model.paths.", "language.prompt.")
    assert [u for u in unknown(example, C.DEFAULTS) if not u.startswith(maps)] == []


# ----------------------------------------------------------------------------- stan z trayu (state.json)


def test_load_state_defaults_without_file(paths):
    st = C.load_state(cfg())
    assert st["language_mode"] == "auto" and st["model"] == "large-v3" and st["live_preview"] is True
    assert st["correction_cloud"] is False


def test_defaults_are_hardware_neutral():
    m, ui = C.DEFAULTS["model"], C.DEFAULTS["ui"]
    assert (m["device"], m["compute_type_cuda"], m["compute_type_cpu"], m["cpu_threads"]) == ("auto", "auto", "auto", 0)
    assert m["default"] == "large-v3" and m["default_cpu"] in m["repos"]
    assert C.DEFAULTS["correction"]["cpu_threads"] == 0
    assert ui["language"] == "en" and "media_pause" not in ui  # dawny sygnał: klucz usunięty
    au = C.DEFAULTS["audio"]
    assert au["media_pause_mic"] is False and au["media_pause_dictation"] is True


def test_repo_example_config_matches_hardware_defaults():
    import tomllib

    ex = tomllib.loads((Path(C.__file__).parent / "config.example.toml").read_text(encoding="utf-8"))
    for key in ("device", "compute_type_cuda", "compute_type_cpu", "cpu_threads", "default", "default_cpu"):
        assert ex["model"][key] == C.DEFAULTS["model"][key], key
    assert ex["ui"]["language"] == "en" and "media_pause" not in ex["ui"]
    for key in ("media_pause_mic", "media_pause_dictation", "media_pause_ignored_apps", "media_pause_sources"):
        assert ex["audio"][key] == C.DEFAULTS["audio"][key], key  # wzorzec = wartości domyślne z modułu
    assert ex["correction"]["cpu_threads"] == 0


def toml_comments(text: str) -> list[tuple[int, str]]:
    """(numer wiersza, komentarz) z tekstu TOML: `#` poza cudzysłowem do końca wiersza; `#` w wartości się nie liczy."""
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        quote = None
        for i, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "#":
                out.append((no, line[i:]))
                break
    return out


def test_repo_example_config_comments_are_english():
    # wzorzec konfiguracji otwiera użytkownik spoza Polski: komentarze bez polskich liter; wartości (np. polski
    # wzorzec stylu w [language.prompt]) nie są komentarzem i mogą je mieć
    text = (Path(C.__file__).parent / "config.example.toml").read_text(encoding="utf-8")
    comments = toml_comments(text)
    assert len(comments) > 100  # wyszukiwanie naprawdę coś znajduje
    assert [(no, c) for no, c in comments if POLISH_LETTERS & set(c)] == []
    assert POLISH_LETTERS & set(text)  # polski wzorzec stylu zostaje jako wartość
    assert toml_comments('pl = "Dobrze # ąę"  # Język\n') == [(1, "# Język")]


def test_load_state_media_pause_off_by_default(paths):
    st = C.load_state(cfg())
    assert st["media_pause_mic"] is False and st["media_pause_dictation"] is True
    st = C.load_state(cfg(audio={"media_pause_mic": True, "media_pause_dictation": False}))
    assert st["media_pause_mic"] is True and st["media_pause_dictation"] is False


def test_legacy_media_pause_key_is_ignored_with_one_log_line(paths, caplog):
    # dawny sygnał włączony w config.toml i w state.json: bez błędu, nowa funkcja startuje wyłączona
    (paths / "state.json").write_text(json.dumps({"media_pause": True, "quick_add": True}), encoding="utf-8")
    with caplog.at_level(logging.INFO, logger="cts.config"):
        st = C.load_state(cfg(ui={"media_pause": True}))
    assert st["media_pause_mic"] is False and "media_pause" not in st and st["quick_add"] is True
    lines = [r.getMessage() for r in caplog.records if "media_pause" in r.getMessage()]
    assert len(lines) == 1 and "config.toml" in lines[0] and "state.json" in lines[0]
    C.save_state(st)
    assert "media_pause" not in json.loads((paths / "state.json").read_text(encoding="utf-8"))  # znika po zapisie
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="cts.config"):
        C.load_state(cfg())
    assert not [r for r in caplog.records if "media_pause" in r.getMessage()]  # bez dawnego klucza: cisza


def test_load_state_with_corrupt_file_falls_back_to_defaults(paths, caplog):
    (paths / "state.json").write_text("{to nie jest json", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="cts.config"):
        st = C.load_state(cfg())
    assert st["language_mode"] == "auto" and any("state.json" in r.getMessage() for r in caplog.records)


def test_load_state_validates_values_and_never_remembers_cloud(paths):
    (paths / "state.json").write_text(json.dumps({
        "language_mode": "de", "model": "nieznany", "quick_add": 1, "correction_cloud": True, "extra": "x",
    }), encoding="utf-8")
    st = C.load_state(cfg())
    assert st["language_mode"] == "auto" and st["model"] == "large-v3" and st["quick_add"] is True
    assert st["correction_cloud"] is False and "extra" not in st


def test_load_state_keeps_valid_choices(paths):
    (paths / "state.json").write_text(json.dumps({"language_mode": "en", "model": "large-v3-turbo", "live_preview": False}),
                                      encoding="utf-8")
    st = C.load_state(cfg())
    assert (st["language_mode"], st["model"], st["live_preview"]) == ("en", "large-v3-turbo", False)


def test_save_state_roundtrip(paths):
    C.save_state({"language_mode": "pl", "model": "large-v3"})
    assert json.loads((paths / "state.json").read_text(encoding="utf-8"))["language_mode"] == "pl"


# ----------------------------------------------------------------------------- słownik nazw


def test_vocabulary_comments_duplicates_and_bom(paths):
    (paths / "vocabulary.txt").write_text("\ufeff# nazwy fikcyjne\nAnna Testowa\n\nJira  # narzędzie\nAnna Testowa\n  \n",
                                          encoding="utf-8")
    assert C.load_vocabulary(cfg()) == ["Anna Testowa", "Jira"]


def test_vocabulary_empty_missing_and_disabled(paths):
    assert C.load_vocabulary(cfg()) == []  # brak pliku
    (paths / "vocabulary.txt").write_text("", encoding="utf-8")
    assert C.load_vocabulary(cfg()) == []
    assert C.load_vocabulary(cfg(language={"vocabulary_file": ""})) == []


def test_vocabulary_absolute_path(paths, tmp_path_factory):
    other = tmp_path_factory.mktemp("inne") / "nazwy.txt"
    other.write_text("Confluence\n", encoding="utf-8")
    assert C.load_vocabulary(cfg(language={"vocabulary_file": str(other)})) == ["Confluence"]


# ----------------------------------------------------------------------------- klawisze


def test_hotkey_map_and_errors():
    m = C.hotkey_map(cfg(hotkey={"key": "right_ctrl", "key_pl": "f13", "key_en": "0x91"}))
    assert m == {0xA3: (None, "right_ctrl"), 0x7C: ("pl", "f13"), 0x91: ("en", "0x91")}
    with pytest.raises(ValueError, match="ten sam klawisz"):
        C.hotkey_map(cfg(hotkey={"key": "right_ctrl", "key_pl": "right_ctrl"}))
    with pytest.raises(ValueError, match="nie jest w"):
        C.hotkey_map(cfg(hotkey={"key_en": "f14"}, language={"allowed": ["pl"]}))
    with pytest.raises(ValueError, match="nieznany klawisz"):
        C.hotkey_map(cfg(hotkey={"key": "spacja"}))
    with pytest.raises(ValueError, match="nie ustawiono"):
        C.hotkey_map(cfg(hotkey={"key": "", "key_pl": "", "key_en": ""}))


# ----------------------------------------------------------------------------- lokalizacja modelu (bez sieci)


def test_resolve_model_dir_explicit_and_hub_cache(tmp_path):
    explicit = tmp_path / "model"
    explicit.mkdir()
    (explicit / "model.bin").write_bytes(b"")
    assert C.resolve_model_dir(cfg(model={"paths": {"large-v3": str(explicit)}}), "large-v3") == explicit
    with pytest.raises(FileNotFoundError):
        C.resolve_model_dir(cfg(model={"paths": {"large-v3": str(tmp_path / "brak")}}), "large-v3")
    hub = tmp_path / "hub"
    snap = hub / "models--Systran--faster-whisper-large-v3" / "snapshots" / "abc123"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"")
    (snap / "config.json").write_text("{}", encoding="utf-8")
    refs = hub / "models--Systran--faster-whisper-large-v3" / "refs"
    refs.mkdir()
    (refs / "main").write_text("abc123\n", encoding="utf-8")
    assert C.resolve_model_dir(cfg(model={"hf_hub_dir": str(hub)}), "large-v3") == snap
    with pytest.raises(FileNotFoundError, match="download-model.py"):
        C.resolve_model_dir(cfg(model={"hf_hub_dir": str(tmp_path / "pusty")}), "large-v3")
    with pytest.raises(KeyError):
        C.resolve_model_dir(cfg(), "nieznany")


POLISH_LETTERS = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")


def test_missing_model_message_in_interface_language(tmp_path):
    # komunikat trafia do okna błędu: w języku interfejsu, z radą o skrypcie pobierania i instalatorze
    import cts_i18n as I18N

    missing = cfg(model={"hf_hub_dir": str(tmp_path / "pusty")})
    no_bin = cfg(model={"paths": {"large-v3": str(tmp_path / "brak")}})
    I18N.set_language("en")
    with pytest.raises(FileNotFoundError) as e:
        C.resolve_model_dir(missing, "large-v3")
    text = str(e.value)
    assert "Systran/faster-whisper-large-v3" in text and "scripts\\download-model.py" in text
    assert "installer" in text and "never downloads" in text
    assert not POLISH_LETTERS & set(text) and "Pobierz" not in text
    with pytest.raises(FileNotFoundError) as e:
        C.resolve_model_dir(no_bin, "large-v3")
    assert "model.bin not found" in str(e.value) and not POLISH_LETTERS & set(str(e.value))
    I18N.set_language("pl")
    with pytest.raises(FileNotFoundError) as e:
        C.resolve_model_dir(missing, "large-v3")
    text = str(e.value)
    assert "scripts\\download-model.py" in text and "instalator" in text and "niczego nie pobiera" in text
    with pytest.raises(FileNotFoundError, match="nie ma model.bin"):
        C.resolve_model_dir(no_bin, "large-v3")


# ----------------------------------------------------------------------------- moduły tylko dla Windows


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes.WinDLL, schowek i hook klawiatury istnieją tylko na Windows")
def test_windows_modules_import():
    import cts_clipboard  # noqa: F401
    import cts_hotkey  # noqa: F401
