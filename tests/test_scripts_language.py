"""Komunikaty pozostałych skryptów po angielsku i po polsku: install-correction.ps1, uninstall.ps1, firewall-block.ps1,
download-model.py i download.py. Teksty w scripts/scripts.strings.json (UTF-8), język: -Language / --language, potem
[ui] language z istniejącego config.toml (tylko odczyt), potem en.

Część tekstowa działa wszędzie (komplet tekstów EN i PL, każdy klucz użyty, wspólny blok ładowania taki sam we
wszystkich skryptach PowerShell, instalator przekazuje język dalej). Skrypty w Pythonie są uruchamiane funkcją main
bez sieci. Skrypty PowerShell wczytuje się kropką w Windows PowerShell 5.1 (same funkcje i teksty, bez zmian
w systemie); bez powershell.exe ta część jest pomijana. config.toml powstaje tylko w katalogu tymczasowym testu."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import cts_config as C

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
STRINGS = SCRIPTS / "scripts.strings.json"
POWERSHELL = shutil.which("powershell") if sys.platform == "win32" else None
needs_ps = pytest.mark.skipif(POWERSHELL is None, reason="brak Windows PowerShell (sprawdzane lokalnie na Windowsie)")
PLACEHOLDER = re.compile(r"\{\d+(?::[^}]*)?\}")
# prefiks klucza tekstu -> skrypt, który go używa
OWNERS = {"ic": "install-correction.ps1", "un": "uninstall.ps1", "fw": "firewall-block.ps1",
          "dm": "download-model.py", "dl": "download.py"}
PS_SCRIPTS = ["install-correction.ps1", "uninstall.ps1", "firewall-block.ps1"]
PL_CONFIG = '[hotkey]\nkey = "right_ctrl"\n\n[ui]\nlanguage = "pl"  # interfejs\nquick_add = false\n'


def strings() -> dict:
    return json.loads(STRINGS.read_text(encoding="utf-8"))


# --- teksty -----------------------------------------------------------------------------------------------------

def test_strings_complete_in_en_and_pl_and_utf8():
    assert not STRINGS.read_bytes().startswith(b"\xef\xbb\xbf")
    data = strings()
    en, pl = data["en"], data["pl"]
    assert set(data) == {"en", "pl"} and set(en) == set(pl) and len(en) > 40
    for lang, table in (("en", en), ("pl", pl)):
        empty = [k for k, v in table.items() if not str(v).strip()]
        assert not empty, f"{lang}: puste teksty {empty}"
    for k in en:
        assert sorted(PLACEHOLDER.findall(en[k])) == sorted(PLACEHOLDER.findall(pl[k])), k
    assert "Reguły zapory" in pl["un_step3"] and "BŁĄD" in pl["dm_error"]  # polskie litery w pliku tekstów


def test_every_key_used_by_its_script_and_every_used_key_exists():
    keys = set(strings()["en"])
    for key in keys:
        assert key.split("_")[0] in OWNERS, key
    for prefix, name in OWNERS.items():
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        mine = {k for k in keys if k.startswith(prefix + "_")}
        quote = "'" if name.endswith(".ps1") else '"'
        unused = {k for k in mine if f"{quote}{k}{quote}" not in text}
        assert not unused, f"{name}: nieużywane teksty {unused}"
        if name.endswith(".ps1"):
            used = set(re.findall(r"\bMsg\s+'(\w+)'", text))
        else:
            used = set(re.findall(r"\bt\(\"(\w+)\"", text))
        assert used and used <= keys, f"{name}: brak tekstów {used - keys}"


def test_powershell_scripts_ascii_with_language_parameter():
    for name in PS_SCRIPTS:
        text = (SCRIPTS / name).read_bytes().decode("ascii")  # PowerShell 5.1: plik bez BOM czytany jako ANSI
        assert re.search(r"\[ValidateSet\('en', 'pl'\)\]\s*\[string\]\$Language = ''", text), name
        assert "if ($MyInvocation.InvocationName -eq '.') { return }" in text, name  # wczytanie kropką: bez działań


def shared_block(name: str) -> str:
    text = (SCRIPTS / name).read_text(encoding="ascii")
    start = text.index("# --- teksty EN/PL (wspolny blok")
    end = text.index("# --- koniec wspolnego bloku", start)
    return text[start:end]


def test_one_shared_loader_in_all_powershell_scripts():
    blocks = {name: shared_block(name) for name in PS_SCRIPTS}
    first = blocks[PS_SCRIPTS[0]]
    assert all(b == first for b in blocks.values())
    # ten sam sposób co instalator: plik czytany jawnie jako UTF-8, config.toml tylko czytany
    assert "[IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json" in first
    assert "scripts\\scripts.strings.json" in first and "config.toml" in first
    assert not re.search(r"Set-Content|Out-File|WriteAll|New-Item", first)


def test_no_untranslated_messages_left_in_powershell_scripts():
    allowed = {'"[ClicktoSpeak] llama-cpp-python $LlamaVer ($VariantName)"'}  # same nazwy i wersje, bez słów
    for name in PS_SCRIPTS:
        text = (SCRIPTS / name).read_text(encoding="ascii")
        code = re.sub(r"<#.*?#>", "", text, flags=re.DOTALL)
        for m in re.finditer(r"(?:Write-Host|Write-Warning|throw)\s+(\"[^\"]*\"|'[^']*')", code):
            literal = m.group(1)
            if literal in allowed or not re.search(r"[A-Za-z]{3,}", literal):
                continue
            pytest.fail(f"{name}: komunikat bez tekstów EN/PL: {literal}")


def test_firewall_rules_and_admin_requirement_unchanged():
    text = (SCRIPTS / "firewall-block.ps1").read_text(encoding="ascii")
    assert "#Requires -RunAsAdministrator" in text
    assert '-DisplayName "$Prefix - block outbound ($name)"' in text
    assert '-DisplayName "$Prefix - block inbound ($name)"' in text


def test_installer_passes_its_language_to_called_scripts():
    code = (SCRIPTS / "install.ps1").read_text(encoding="ascii")
    assert re.search(r"\$dlArgs = @\(\(Join-Path \$Base 'scripts\\download-model\.py'\), \$Choice\.Model, "
                     r"'--language', \$Choice\.Language\)", code)
    assert "& $ps -NoProfile -ExecutionPolicy Bypass -File $fw -Language $Choice.Language" in code
    assert re.search(r"\$fwArgs = @\(.*'-File', \('\"' \+ \$fw \+ '\"'\), '-Language', \$Choice\.Language\)", code)
    assert "-ArgumentList $fwArgs -Verb RunAs -Wait -PassThru" in code
    correction = (SCRIPTS / "install-correction.ps1").read_text(encoding="ascii")
    assert "--language $script:TextLang" in correction  # download.py w języku install-correction.ps1


# --- skrypty w Pythonie (bez sieci) --------------------------------------------------------------------------------

def load(name: str, module: str):
    spec = importlib.util.spec_from_file_location(module, SCRIPTS / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pop_language_and_config_language(tmp_path):
    dl = load("download.py", "download_texts")
    assert dl.pop_language(["a", "--language", "pl", "b"]) == ("pl", ["a", "b"])
    assert dl.pop_language(["--language=EN", "x"]) == ("en", ["x"])
    assert dl.pop_language(["x"]) == (None, ["x"])
    with pytest.raises(ValueError):
        dl.pop_language(["--language", "de"])
    cfg = tmp_path / "config.toml"
    assert dl.script_language(None, cfg) == "en"  # brak pliku
    assert not cfg.exists()  # tylko odczyt: plik nie powstaje
    cfg.write_text(PL_CONFIG, encoding="utf-8")
    assert dl.script_language(None, cfg) == "pl" and dl.script_language("en", cfg) == "en"
    cfg.write_text('[ui]\nquick_add = true\n', encoding="utf-8")
    assert dl.script_language(None, cfg) == "en"  # brak klucza
    cfg.write_text('[ui]\nlanguage = "de"\n', encoding="utf-8")
    assert dl.script_language(None, cfg) == "en"
    cfg.write_text('to nie jest [toml', encoding="utf-8")
    assert dl.script_language(None, cfg) == "en"


def cfg_with_hub(hub: Path) -> dict:
    return C._merge(C.DEFAULTS, {"model": {"hf_hub_dir": str(hub)}})


@pytest.mark.parametrize("args, config, expected", [
    ([], None, "en"),
    (["--language", "pl"], None, "pl"),
    ([], PL_CONFIG, "pl"),
    (["--language", "en"], PL_CONFIG, "en"),
])
def test_download_model_messages(tmp_path, monkeypatch, capsys, args, config, expected):
    dm = load("download-model.py", "download_model_texts")
    cfg_path = tmp_path / "config.toml"
    if config:
        cfg_path.write_text(config, encoding="utf-8")
    monkeypatch.setattr(dm, "CONFIG", cfg_path)
    monkeypatch.setattr(dm.C, "load_config", lambda: cfg_with_hub(tmp_path / "hub"))
    assert dm.main(["nie-ma", *args]) == 1  # nieznany klucz: błąd przed jakimkolwiek pobieraniem
    out = capsys.readouterr().out
    if expected == "en":
        assert "ERROR: could not download the model 'nie-ma'" in out and "unknown model 'nie-ma'" in out
        assert "Check the network connection." in out
    else:
        assert "BŁĄD: nie udało się pobrać modelu 'nie-ma'" in out and "nieznany model 'nie-ma'" in out
        assert "Sprawdź połączenie z siecią." in out
    assert (cfg_path.exists()) == bool(config)  # config.toml nie powstaje


def test_download_model_ok_message_and_bad_language(tmp_path, monkeypatch, capsys):
    dm = load("download-model.py", "download_model_texts")
    hub = tmp_path / "hub"
    snap = hub / "models--Systran--faster-whisper-large-v3" / "snapshots" / "rev1"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"x")
    (snap / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(dm, "CONFIG", tmp_path / "config.toml")
    monkeypatch.setattr(dm.C, "load_config", lambda: cfg_with_hub(hub))
    assert dm.main(["--language", "pl"]) == 0
    assert capsys.readouterr().out.startswith("OK: model 'large-v3' jest w ")
    assert dm.main([]) == 0
    assert capsys.readouterr().out.startswith("OK: model 'large-v3' is in ")
    assert dm.main(["--language", "de"]) == 1
    assert capsys.readouterr().out.strip() == "--language must be en or pl. / --language przyjmuje en albo pl."


@pytest.mark.parametrize("args, config, expected", [
    ([], None, "OK (already downloaded, checksum matches): "),
    (["--language", "pl"], None, "OK (już pobrany, suma zgodna): "),
    ([], PL_CONFIG, "OK (już pobrany, suma zgodna): "),
])
def test_download_messages_without_network(tmp_path, monkeypatch, capsys, args, config, expected):
    dl = load("download.py", "download_texts")
    cfg_path = tmp_path / "config.toml"
    if config:
        cfg_path.write_text(config, encoding="utf-8")
    monkeypatch.setattr(dl, "CONFIG", cfg_path)
    dest = tmp_path / "model.gguf"
    dest.write_bytes(b"model")
    sha = hashlib.sha256(b"model").hexdigest()
    assert dl.main(["https://example.invalid/model.gguf", str(dest), sha, "5", *args]) == 0  # plik już jest: bez sieci
    assert capsys.readouterr().out.strip() == expected + str(dest)


# --- skrypty PowerShell wczytane kropką (same funkcje i teksty, bez działań) ------------------------------------------

HARNESS = r"""
param([string]$Script, [string]$Out, [string]$Lang)
$ErrorActionPreference = 'Stop'
if ($Lang) { . $Script -Language $Lang } else { . $Script }
$all = @{}
foreach ($k in $script:Texts.Keys) { $all[$k] = $script:Texts[$k] }
$res = @{ lang = $script:TextLang; texts = $all; one = (Msg 'un_stop_pid' 12 'x.exe') }
[IO.File]::WriteAllText($Out, ($res | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding $false))
"""
SAMPLE = {"uninstall.ps1": "un_step3", "firewall-block.ps1": "fw_added", "install-correction.ps1": "ic_selftest_todo"}


def copy_script(tmp_path: Path, name: str, config: str | None) -> Path:
    (tmp_path / "scripts").mkdir()
    text = (SCRIPTS / name).read_text(encoding="ascii")
    if name == "firewall-block.ps1":
        # wczytanie kropką też wymaga administratora: test bez uprawnień usuwa tylko tę linię w kopii
        text = text.replace("#Requires -RunAsAdministrator\n", "")
    (tmp_path / "scripts" / name).write_text(text, encoding="ascii", newline="\n")
    shutil.copy(STRINGS, tmp_path / "scripts" / STRINGS.name)
    if config is not None:
        (tmp_path / "config.toml").write_text(config, encoding="utf-8")
    return tmp_path / "scripts" / name


def dot_source(tmp_path: Path, name: str, lang: str = "", config: str | None = None) -> dict:
    script = copy_script(tmp_path, name, config)
    harness = tmp_path / "harness.ps1"
    harness.write_text(HARNESS, encoding="utf-8-sig")
    out = tmp_path / "out.json"
    args = [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(harness),
            "-Script", str(script), "-Out", str(out)]
    if lang:
        args += ["-Lang", lang]
    r = subprocess.run(args, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
    assert (tmp_path / "config.toml").exists() == (config is not None)  # tylko odczyt config.toml
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["scripts", "harness.ps1", "out.json"] + (["config.toml"] if config is not None else []))  # nic nie zrobiono
    return json.loads(out.read_text(encoding="utf-8"))


@needs_ps
@pytest.mark.parametrize("name", PS_SCRIPTS)
@pytest.mark.parametrize("lang, config, expected", [
    ("", None, "en"),
    ("pl", None, "pl"),
    ("", PL_CONFIG, "pl"),
    ("en", PL_CONFIG, "en"),
])
def test_powershell_script_language(tmp_path, name, lang, config, expected):
    r = dot_source(tmp_path, name, lang, config)
    data = strings()
    assert r["lang"] == expected
    assert r["texts"] == data[expected]  # cały plik tekstów wczytany, polskie litery bez zniekształceń
    key = SAMPLE[name]
    assert r["texts"][key] == data[expected][key]
    assert r["one"] == {"en": "  stopping PID 12 (x.exe)", "pl": "  kończę PID 12 (x.exe)"}[expected]


@needs_ps
def test_missing_strings_file_falls_back_to_text_names(tmp_path):
    script = copy_script(tmp_path, "uninstall.ps1", None)
    (tmp_path / "scripts" / STRINGS.name).unlink()
    harness = tmp_path / "harness.ps1"
    harness.write_text(HARNESS, encoding="utf-8-sig")
    out = tmp_path / "out.json"
    r = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(harness), "-Script", str(script), "-Out", str(out)],
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert json.loads(out.read_text(encoding="utf-8"))["one"] == "un_stop_pid"  # skrypt działa dalej


@needs_ps
@pytest.mark.parametrize("args, config, expected", [
    ([], None, "Base Python not found: "),
    (["-Language", "pl"], None, "Nie znaleziono bazowego Pythona: "),
    ([], PL_CONFIG, "Nie znaleziono bazowego Pythona: "),
])
def test_install_correction_refusal_message(tmp_path, args, config, expected):
    # prawdziwe uruchomienie bez działającego bazowego Pythona: komunikat odmowy, kod 1, nic nie powstaje
    script = copy_script(tmp_path, "install-correction.ps1", config)
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "pyvenv.cfg").write_text(f"home = {tmp_path / 'brak-pythona'}\n", encoding="utf-8")
    r = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(script), *args], capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    out = r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
    assert r.returncode == 1, out
    assert expected in out, out
    assert not (tmp_path / "wheelhouse").exists() and not (tmp_path / "models").exists()
