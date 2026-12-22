"""Dialog instalatora (scripts/install.ps1): język, urządzenie (tylko przy niepewnym wykryciu), autostart, zapora,
podsumowanie i potwierdzenie. O model (pobierany zawsze, chyba że -NoModel) i klawisze (wzorzec albo config.toml,
zmiana w programie) dialog nie pyta.

Każde pytanie to ponumerowana lista z opcją domyślną na górze („(Enter = default)”), poprzedzona jedną pustą linią,
z licznikiem „[n/N]” przy tytule; sam Enter daje zalecaną instalację (model, klawisze domyślne, autostart i zapora:
tak). Wybór jednym klawiszem (cyfra bez Entera) ma czystą
funkcję Resolve-MenuKey i atrapę klawiatury $script:ReadKey; tryb liniowy (-LineInput) podaje odpowiedzi jako linie.

Część tekstowa działa wszędzie (także w chmurze bez Windowsa): komplet tekstów EN i PL, lista klawiszy zgodna
z programem, wartości domyślne zgodne z config.example.toml, flagi z README istnieją w skrypcie.
Część „na żywo” wczytuje skrypt kropką w Windows PowerShell 5.1 (same funkcje, bez instalacji) i podaje
odpowiedzi atrapą wejścia; bez powershell.exe jest pomijana."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import cts_config as C

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
INSTALL = SCRIPTS / "install.ps1"
STRINGS = SCRIPTS / "install.strings.json"
POWERSHELL = shutil.which("powershell") if sys.platform == "win32" else None
needs_ps = pytest.mark.skipif(POWERSHELL is None, reason="brak Windows PowerShell (sprawdzane lokalnie na Windowsie)")
PLACEHOLDER = re.compile(r"\{\d+\}")


def script_text() -> str:
    return INSTALL.read_text(encoding="ascii")


def builtin_en() -> dict[str, str]:
    text = script_text()
    block = text[text.index("$BuiltinEn = @{"):]
    block = block[:block.index("\n}\n")]
    return {m.group(1): m.group(2).replace("''", "'")
            for m in re.finditer(r"^\s*(\w+)\s*=\s*'((?:[^']|'')*)'\s*$", block, flags=re.MULTILINE)}


def strings() -> dict:
    return json.loads(STRINGS.read_text(encoding="utf-8"))


def ps_list(name: str) -> list[str]:
    m = re.search(r"^\$" + name + r"\s*=\s*@\((.*?)\)", script_text(), flags=re.DOTALL | re.MULTILINE)
    assert m, name
    return re.findall(r"'([^']*)'", m.group(1))


def ps_const(name: str) -> str:
    m = re.search(r"^\$" + name + r"\s*=\s*'([^']*)'", script_text(), flags=re.MULTILINE)
    assert m, name
    return m.group(1)


# --- teksty -----------------------------------------------------------------------------------------------------

def test_strings_complete_in_en_and_pl():
    data = strings()
    en, pl = data["en"], data["pl"]
    assert set(en) == set(pl) and len(en) > 50
    for lang, table in (("en", en), ("pl", pl)):
        empty = [k for k, v in table.items() if not str(v).strip()]
        assert not empty, f"{lang}: puste teksty {empty}"
    for k in en:
        assert set(PLACEHOLDER.findall(en[k])) == set(PLACEHOLDER.findall(pl[k])), k


def test_builtin_english_matches_strings_file():
    # bez pliku tekstów instalator mówi po angielsku tekstami ze skryptu: muszą być tymi samymi tekstami
    assert builtin_en() == strings()["en"]


def test_polish_texts_have_polish_letters_and_file_is_utf8():
    raw = STRINGS.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    pl = strings()["pl"]
    assert "Język" in pl["q_language"] and "pytań" in pl["intro"] and "Rozpocząć instalację" in pl["q_proceed"]
    assert pl["enter_default"] == "(Enter = domyślne)" and strings()["en"]["enter_default"] == "(Enter = default)"
    code = script_text()
    assert "[IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)" in code  # jawnie UTF-8, nie ANSI z PS 5.1
    assert "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false" in code


def used_text_keys() -> set[str]:
    code = script_text()
    used = set(re.findall(r"\bT\s+'(\w+)'", code)) | set(re.findall(r"\bTL\s+\S+\s+'(\w+)'", code))
    used |= {"val_lang_en", "val_lang_pl", "val_gpu", "val_cpu"}  # składane: 'val_lang_' + język, 'val_' + urządzenie
    used |= {k for k in builtin_en() if k.startswith("kn_")}  # etykiety klawiszy: ('kn_' + nazwa) w Get-KeyLabel
    return used


def test_every_text_key_used_by_script_exists():
    missing = used_text_keys() - set(builtin_en())
    assert not missing, missing


def test_no_unused_text_keys():
    unused = set(builtin_en()) - used_text_keys()
    assert not unused, unused
    for gone in ("q_model", "opt_model_now", "opt_model_later", "val_model_later", "q_keys", "opt_keys_own", "q_key",
                 "q_key_en", "opt_key_other", "q_key_name", "key_info", "next_settings"):
        assert gone not in strings()["en"] and gone not in strings()["pl"], gone
    code = script_text()
    for word in ("'later'", "'pozniej'", "'download'", "'teraz'", "'own'", "'zostaw'"):
        assert word not in code, word  # skróty słowne usuniętych opcji (model „Later”, klawisze „Choose my own”)


def test_key_labels_are_program_keys():
    labels = {k[3:] for k in builtin_en() if k.startswith("kn_")}
    assert labels <= set(ps_list("KeyNames"))
    assert ps_const("DefaultKey") in labels and ps_const("DefaultKeyEn") in labels  # podsumowanie: etykiety


# --- zgodność z programem i README -------------------------------------------------------------------------------

def test_key_names_match_program():
    assert ps_list("KeyNames") == list(C.VK_CODES)


def test_defaults_match_config_example():
    example = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
    assert ps_const("DefaultKey") == example["hotkey"]["key"] == C.DEFAULTS["hotkey"]["key"]
    assert ps_const("DefaultUiLanguage") == example["ui"]["language"]
    assert ps_const("DefaultModel") == example["model"]["default"]
    assert ps_const("DefaultModelCpu") == example["model"]["default_cpu"] == C.DEFAULTS["model"]["default_cpu"]
    assert ps_const("DefaultKeyEn") in C.VK_CODES


def install_section(name: str, heading: str) -> str:
    text = (ROOT / name).read_text(encoding="utf-8")
    start = text.index(heading)
    return text[start:text.index("\n## ", start + 1)]


@pytest.mark.parametrize("name, heading", [("README.md", "## Installation"), ("README.pl.md", "## Instalacja")])
def test_readme_install_flags_exist_in_script_and_back(name, heading):
    from test_scripts_text import ps_code_keep_strings, ps_params

    params = ps_params(ps_code_keep_strings(INSTALL))
    section = install_section(name, heading)
    powershell_exe = {"NoProfile", "ExecutionPolicy", "File"}
    flags = set(re.findall(r"`-([A-Z][A-Za-z]+)", section)) - powershell_exe
    assert flags and flags <= params, flags - params
    assert params <= flags, f"{name}: brak opisu {params - flags}"


def test_dialog_before_any_change_and_cancel_exits_zero():
    code = script_text()
    main = code[code.index("if ($MyInvocation.InvocationName -eq '.') { return }"):]
    first_change = main.index("if (-not $SkipVenv)")
    assert main.index("Get-InstallChoices -P $P") < main.index("Confirm-Install $interactive") < first_change
    cancel = main[main.index("if (-not (Confirm-Install $interactive))"):first_change]
    assert re.search(r"Write-Host \(T 'cancelled'\)\s*\n\s*exit 0", cancel)
    dry = main[main.index("if ($DryRun)"):main.index("if (-not (Confirm-Install")]
    assert re.search(r"exit 0\s*\}\s*$", dry)
    # bledne parametry: kod 2, zanim padnie pierwsze pytanie
    stop = code[code.index("function Stop-Usage"):]
    assert re.search(r"\bexit 2\b", stop[:stop.index("\n}\n")])
    assert main.index("Stop-Usage") < main.index("Get-InstallChoices -P $P")


# --- na żywo: funkcje dialogu w Windows PowerShell 5.1 ----------------------------------------------------------

# Atrapa wejścia: odpowiedzi z kolejki, a prompt i odpowiedź trafiają na ekran (Write-Host) tak jak w konsoli, więc
# Capture zwraca dokładny zapis sesji (strumień 6 = Write-Host; części z -NoNewline są sklejane w jedną linię).
# Domyślnie tryb liniowy (-LineInput); Press @(...) włącza tryb jednego klawisza z atrapą klawiatury: 'Enter', 'Up',
# 'Down', nazwa ConsoleKey bez znaku (np. 'NumPad2') albo pojedynczy znak; pusta kolejka = odczyt klawisza niemożliwy.
HARNESS = r"""
param([string]$Installer, [string]$Out, [string]$In)
$ErrorActionPreference = 'Stop'
. $Installer
$script:LineInput = $true
$script:Keys = New-Object System.Collections.Queue
function Press {
    param([string[]]$k)
    $script:LineInput = $false
    foreach ($x in $k) { $script:Keys.Enqueue($x) }
    $script:ReadKey = {
        if ($script:Keys.Count -eq 0) { return $null }
        $x = [string]$script:Keys.Dequeue()
        if ($x -eq 'Enter') { return @{ Key = 'Enter'; Char = "`r" } }
        if ($x -eq 'Up') { return @{ Key = 'UpArrow'; Char = '' } }
        if ($x -eq 'Down') { return @{ Key = 'DownArrow'; Char = '' } }
        if ($x.Length -gt 1) { return @{ Key = $x; Char = '' } }
        return @{ Key = 'Other'; Char = $x }
    }
}
$script:Answers = New-Object System.Collections.Queue
$script:Prompts = New-Object System.Collections.ArrayList
$script:ReadLine = {
    param($p)
    [void]$script:Prompts.Add($p)
    if ($script:Answers.Count -eq 0) { Write-Host ($p + ' '); return $null }
    $a = [string]$script:Answers.Dequeue()
    Write-Host ($p + ' ' + $a)
    return $a
}
function Say { param([string[]]$a) foreach ($x in $a) { $script:Answers.Enqueue($x) } }
function Capture {
    param([scriptblock]$Body)
    $out = New-Object System.Collections.ArrayList
    $buf = ''
    foreach ($r in @(& $Body 6>&1)) {
        $m = $r.MessageData
        if ($m -is [System.Management.Automation.HostInformationMessage]) {
            $buf += [string]$m.Message
            if (-not $m.NoNewLine) { [void]$out.Add($buf); $buf = '' }
        } else {
            [void]$out.Add($buf + [string]$r); $buf = ''
        }
    }
    if ($buf) { [void]$out.Add($buf) }
    return @($out)
}
function Save { param($obj) [IO.File]::WriteAllText($Out, ($obj | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding $false)) }
$InText = ''
if ($In) { $InText = [IO.File]::ReadAllText($In, [Text.Encoding]::UTF8) }
"""
NVIDIA = "(Get-DeviceGuess @('Intel UHD', 'NVIDIA GeForce RTX 3060'))"
UNSURE = "(Get-DeviceGuess $null)"
NEW = "(Get-CurrentSettings -Text '')"
USER = "@{ TaskExists = $false; FirewallExists = $false; IsAdmin = $false }"
RECOMMENDED = {"Language": "en", "Device": "gpu", "Model": "large-v3", "CpuModel": False, "DownloadModel": True,
               "Key": "right_ctrl", "KeyEn": "menu", "Autostart": True, "Firewall": True}


def run_ps(tmp_path: Path, body: str, text_in: str | None = None):
    harness = tmp_path / "harness.ps1"
    harness.write_text(HARNESS + body, encoding="utf-8-sig")  # BOM: PS 5.1 czyta polskie litery
    out = tmp_path / "out.json"
    args = [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(harness),
            "-Installer", str(INSTALL), "-Out", str(out)]
    if text_in is not None:
        src = tmp_path / "in.txt"
        src.write_bytes(text_in.encode("utf-8"))
        args += ["-In", str(src)]
    r = subprocess.run(args, capture_output=True, timeout=120)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
    return json.loads(out.read_text(encoding="utf-8"))


def say(answers: list[str]) -> str:
    return "Say @(" + ", ".join("'" + a.replace("'", "''") + "'" for a in answers) + ")\n" if answers else ""


def choices(tmp_path, answers: list[str], p: str = "@{}", current: str = NEW, device: str = NVIDIA,
            interactive: bool = True, text_in: str | None = None, system: str = USER):
    body = say(answers) + (f"$c = Get-InstallChoices -P {p} -Current {current} -Device {device} "
                           f"-Interactive ${str(interactive).lower()} -System {system}\n"
                           "Save @{ c = $c; prompts = @($script:Prompts); left = $script:Answers.Count }\n")
    return run_ps(tmp_path, body, text_in)


def press(keys: list[str]) -> str:
    return "Press @(" + ", ".join("'" + k.replace("'", "''") + "'" for k in keys) + ")\n" if keys else ""


def session(tmp_path, answers: list[str], device: str = NVIDIA, keys: list[str] | None = None,
            p: str = "@{}") -> tuple[str, dict]:
    """Cała rozmowa jak w konsoli: nagłówek, pytania, podsumowanie, potwierdzenie (nowa instalacja, bez admina).
    keys = tryb jednego klawisza (atrapa klawiatury), inaczej tryb liniowy z odpowiedziami answers."""
    body = say(answers) + press(keys or []) + (
        "$lines = Capture {\n"
        "  Write-Host (T 'title'); Write-Host (T 'folder' 'C:\\ClicktoSpeak')\n"
        f"  $script:c = Get-InstallChoices -P {p} -Current {NEW} -Device {device} -Interactive $true -System {USER}\n"
        "  Show-InstallSummary -Choice $script:c -ConfigLine (T 'val_config_new') -Folder 'C:\\ClicktoSpeak'\n"
        "  $script:ok = Confirm-Install $true\n"
        "}\n"
        "Save @{ lines = $lines; c = $script:c; ok = $script:ok; left = $script:Answers.Count }\n")
    r = run_ps(tmp_path, body)
    return "\n".join(line.rstrip() for line in r["lines"]), r


def menu_first_option(prompt: str) -> str:
    return next(line for line in prompt.split("\n") if line.startswith("  > "))


SESSION_ENTER_EN = """\
ClicktoSpeak installer
[ClicktoSpeak] folder: C:\\ClicktoSpeak

[1/3] Language / Język
  > 1) English   (Enter = default / domyślne)
    2) Polski
Choose [1]:
A few questions first. Enter picks the default option (marked with >), or type its number. Then the installation runs without questions.
Graphics card: NVIDIA GeForce RTX 3060. The program will use it (NVIDIA CUDA).

[2/3] Start ClicktoSpeak automatically when you sign in?
  > 1) Yes   (Enter = default)
    2) No
Choose [1]:

[3/3] Add firewall rules that block network access for the program?
This needs administrator rights: Windows will ask once for consent (UAC) during the installation.
  > 1) Yes   (Enter = default)
    2) No
Choose [1]:
Whisper model large-v3 (about 3 GB) will be downloaded during the installation.

Summary:
  Language:              English
  Dictation key:         Right Ctrl (right_ctrl)
  English key:           Menu key (menu)
  Device:                NVIDIA graphics card (CUDA)
  Whisper model:         large-v3, downloaded during the installation (about 3 GB)
  Start at sign-in:      yes
  Firewall rules:        yes (one administrator consent window, UAC)
  Folder:                C:\\ClicktoSpeak
  Settings file:         config.toml will be created from config.example.toml
  Dictate by holding Right Ctrl; to change the key, open Settings... > Keys in the program.

Start installation?
  > 1) Yes   (Enter = default)
    2) No
Choose [1]:"""

SESSION_ENTER_PL = """\
ClicktoSpeak installer
[ClicktoSpeak] folder: C:\\ClicktoSpeak

[1/3] Language / Język
  > 1) English   (Enter = default / domyślne)
    2) Polski
Choose [1]: 2
Najpierw kilka pytań. Enter wybiera opcję domyślną (oznaczoną >), można też wpisać jej numer. Potem instalacja przebiega bez pytań.
Karta graficzna: NVIDIA GeForce RTX 3060. Program będzie jej używał (NVIDIA CUDA).

[2/3] Uruchamiać ClicktoSpeak automatycznie po zalogowaniu?
  > 1) Tak   (Enter = domyślne)
    2) Nie
Wybierz [1]:

[3/3] Dodać reguły zapory blokujące programowi dostęp do sieci?
To wymaga uprawnień administratora: Windows raz poprosi o zgodę (UAC) podczas instalacji.
  > 1) Tak   (Enter = domyślne)
    2) Nie
Wybierz [1]:
Model Whisper large-v3 (ok. 3 GB) zostanie pobrany w trakcie instalacji.

Podsumowanie:
  Język:                 polski
  Klawisz dyktowania:    prawy Ctrl (right_ctrl)
  Klawisz angielski:     klawisz Menu (menu)
  Urządzenie:            karta NVIDIA (CUDA)
  Model Whisper:         large-v3, pobierany w trakcie instalacji (ok. 3 GB)
  Start po zalogowaniu:  tak
  Reguły zapory:         tak (jedno okno zgody administratora, UAC)
  Katalog:               C:\\ClicktoSpeak
  Plik ustawień:         config.toml powstanie z config.example.toml
  Dyktujesz, przytrzymując prawy Ctrl; klawisz zmienisz w programie: Ustawienia… → Klawisze.

Rozpocząć instalację?
  > 1) Tak   (Enter = domyślne)
    2) Nie
Wybierz [1]:"""

SESSION_OWN_PL = """\
ClicktoSpeak installer
[ClicktoSpeak] folder: C:\\ClicktoSpeak

[1/4] Language / Język
  > 1) English   (Enter = default / domyślne)
    2) Polski
Choose [1]: 2
Najpierw kilka pytań. Enter wybiera opcję domyślną (oznaczoną >), można też wpisać jej numer. Potem instalacja przebiega bez pytań.

[2/4] Urządzenie do rozpoznawania mowy
Nie udało się sprawdzić karty graficznej.
  > 1) karta NVIDIA (CUDA)   (Enter = domyślne)
    2) tylko procesor (CPU)
Wybierz [1]: 2

[3/4] Uruchamiać ClicktoSpeak automatycznie po zalogowaniu?
  > 1) Tak   (Enter = domyślne)
    2) Nie
Wybierz [1]: może
  Naciśnij Enter albo wpisz numer od 1 do 2.
Wybierz [1]: nie

[4/4] Dodać reguły zapory blokujące programowi dostęp do sieci?
To wymaga uprawnień administratora: Windows raz poprosi o zgodę (UAC) podczas instalacji.
  > 1) Tak   (Enter = domyślne)
    2) Nie
Wybierz [1]: t
Model Whisper large-v3-turbo (ok. 1,5 GB) zostanie pobrany w trakcie instalacji.

Podsumowanie:
  Język:                 polski
  Klawisz dyktowania:    prawy Ctrl (right_ctrl)
  Klawisz angielski:     klawisz Menu (menu)
  Urządzenie:            tylko procesor (CPU)
  Model Whisper:         large-v3-turbo, pobierany w trakcie instalacji (ok. 1,5 GB)
  Start po zalogowaniu:  nie
  Reguły zapory:         tak (jedno okno zgody administratora, UAC)
  Katalog:               C:\\ClicktoSpeak
  Plik ustawień:         config.toml powstanie z config.example.toml
  Dyktujesz, przytrzymując prawy Ctrl; klawisz zmienisz w programie: Ustawienia… → Klawisze.

Rozpocząć instalację?
  > 1) Tak   (Enter = domyślne)
    2) Nie
Wybierz [1]:"""

COUNTER = re.compile(r"^\[(\d+)/(\d+)\] ")


def check_spacing_and_counter(text: str) -> int:
    """Przed każdym tytułem pytania i przed podsumowaniem dokładnie jedna pusta linia, licznik ciągły 1..N;
    potwierdzenie bez numeru. Wynik: N (liczba pytań z licznikiem)."""
    lines = text.split("\n")
    titles = [i for i, line in enumerate(lines) if COUNTER.match(line)]
    numbers = [COUNTER.match(lines[i]).groups() for i in titles]
    total = len(titles)
    assert numbers == [(str(n), str(total)) for n in range(1, total + 1)], numbers
    summary = [i for i, line in enumerate(lines) if line in ("Summary:", "Podsumowanie:")]
    proceed = [i for i, line in enumerate(lines) if line in ("Start installation?", "Rozpocząć instalację?")]
    assert len(summary) == 1 and len(proceed) == 1  # potwierdzenie bez licznika
    for i in titles + summary + proceed:
        assert i >= 2 and lines[i - 1] == "" and lines[i - 2] != "", (i, lines[max(0, i - 3):i + 1])
    assert lines.count("") == total + 2  # żadnych innych pustych linii (po odpowiedzi nie ma drugiej)
    return total


@needs_ps
def test_enter_everywhere_gives_recommended_install(tmp_path):
    text, r = session(tmp_path, [""] * 4)
    assert r["c"] == RECOMMENDED and r["ok"] is True and r["left"] == 0
    assert text == SESSION_ENTER_EN, text  # dokładny zapis sesji „sam Enter” (raport paczki)
    assert check_spacing_and_counter(text) == 3
    assert "Whisper model" not in text.split("Summary:")[0].replace(
        "Whisper model large-v3 (about 3 GB) will be downloaded during the installation.", "")  # bez pytania o model
    assert "Dictation keys" not in text and "Choose my own" not in text and "config.toml, section" not in text


@needs_ps
def test_enter_everywhere_in_polish(tmp_path):
    text, r = session(tmp_path, ["2", "", "", ""])
    assert text == SESSION_ENTER_PL, text  # zapis sesji „sam Enter” po polsku (raport paczki)
    assert r["c"] == {**RECOMMENDED, "Language": "pl"} and r["ok"] is True and r["left"] == 0
    assert check_spacing_and_counter(text) == 3


@needs_ps
def test_own_choices_session_in_polish(tmp_path):
    answers = ["2", "2", "może", "nie", "t", ""]
    text, r = session(tmp_path, answers, device=UNSURE)
    assert text == SESSION_OWN_PL, text  # dokładny zapis sesji z własnymi wyborami (raport paczki)
    assert r["c"] == {"Language": "pl", "Device": "cpu", "Model": "large-v3-turbo", "CpuModel": True,
                      "DownloadModel": True, "Key": "right_ctrl", "KeyEn": "menu", "Autostart": False,
                      "Firewall": True}  # CPU w nowej instalacji: lżejszy model
    assert r["ok"] is True and r["left"] == 0
    assert check_spacing_and_counter(text) == 4  # niepewne wykrycie karty: pytanie o urządzenie się liczy


@needs_ps
def test_counter_counts_only_questions_asked_in_this_session(tmp_path):
    cases = [  # (parametry, urządzenie, odpowiedzi, oczekiwane N)
        ("@{}", NVIDIA, [""] * 4, 3),
        ("@{}", UNSURE, [""] * 5, 4),
        ("@{ NoAutostart = $true }", NVIDIA, [""] * 3, 2),
        ("@{ Language = 'en'; Firewall = $true }", UNSURE, [""] * 3, 2),
        ("@{ Language = 'en'; Autostart = $true; NoFirewall = $true }", NVIDIA, [""], 0),
    ]
    for p, device, answers, want in cases:
        text, r = session(tmp_path, answers, device=device, p=p)
        assert check_spacing_and_counter(text) == want, (p, text)
        assert r["left"] == 0, p
    one, _ = session(tmp_path, [""] * 2, p="@{ Language = 'pl'; NoAutostart = $true }")
    assert "[1/1] Dodać reguły zapory" in one  # jedyne pytanie: [1/1]


@needs_ps
def test_every_question_says_what_enter_does_in_both_languages(tmp_path):
    # wszystkie pytania naraz: urządzenie niepewne (4 pytania)
    for lang, hint, answers in (("en", "(Enter = default)", ["", "", "", ""]),
                                ("pl", "(Enter = domyślne)", ["2", "", "", ""])):
        r = choices(tmp_path, answers, device=UNSURE)
        prompts = r["prompts"]
        assert len(prompts) == 4 and r["left"] == 0, prompts
        assert all("\n" in q for q in prompts)
        assert menu_first_option(prompts[0]) == "  > 1) English   (Enter = default / domyślne)"  # dwujęzyczny dopisek
        for q in prompts[1:]:
            assert menu_first_option(q).startswith("  > 1) ") and menu_first_option(q).endswith("   " + hint), q
            assert q.endswith("Choose [1]:" if lang == "en" else "Wybierz [1]:"), q
            assert "[Y/n]" not in q and "[T/n]" not in q
        assert [q.split(" ", 1)[0] for q in prompts] == ["[1/4]", "[2/4]", "[3/4]", "[4/4]"]
    existing_pl = choices(tmp_path, [""] * 3, current="(Get-CurrentSettings -Text $InText)",
                          text_in='[ui]\nlanguage = "pl"\n')
    assert menu_first_option(existing_pl["prompts"][0]) == "  > 1) Polski   (Enter = default / domyślne)"
    assert existing_pl["prompts"][0].endswith("Wybierz [1]:") and existing_pl["c"]["Language"] == "pl"


@needs_ps
def test_number_letter_and_word_choose_the_same_option(tmp_path):
    p = "@{ CpuOnly = $true; NoModel = $true; Key = 'f13'; KeyEn = ''; NoAutostart = $true; NoFirewall = $true }"
    for answer in ("2", "p", "pl", "Polski", " PL "):
        r = choices(tmp_path, [answer], p=p)
        assert r["c"]["Language"] == "pl" and len(r["prompts"]) == 1, answer
    body = ""
    for i, answer in enumerate(["2", "n", "no", "NIE", "1", "y", "T", "tak", ""]):
        body += f"Set-InstallerLanguage 'en'\nSay @('{answer}'); $r{i} = Read-YesNo -Title 'Q?'\n"
    body += "Save @{ r = @(" + ", ".join(f"$r{i}" for i in range(9)) + "); left = $script:Answers.Count }\n"
    r = run_ps(tmp_path, body)
    assert r["r"] == [False] * 4 + [True] * 5 and r["left"] == 0


@needs_ps
def test_invalid_answers_repeat_then_default(tmp_path):
    r = choices(tmp_path, ["xx", "yy", "zz", "maybe", "9", "2", ""])
    prompts = r["prompts"]
    assert "\n" in prompts[0] and prompts[1] == prompts[2] == "Choose [1]:"  # tylko wiersz pytania, bez listy
    assert r["c"]["Language"] == "en"  # 3 błędne odpowiedzi: wartość domyślna
    assert prompts[3].startswith("[2/3] Start ClicktoSpeak") and prompts[4] == prompts[5] == "Choose [1]:"
    assert r["c"]["Autostart"] is False and r["c"]["Firewall"] is True and r["left"] == 0  # "maybe", "9" odrzucone
    body = say(["a", "b", "c"]) + ("$lines = Capture { $script:v = Read-YesNo -Title 'Q?' -Default $false }\n"
                                   "Save @{ v = $script:v; lines = $lines }\n")
    out = run_ps(tmp_path, body)
    assert out["v"] is False
    assert out["lines"].count("  Please press Enter or type a number from 1 to 2.") == 3
    assert out["lines"][-1] == "  No valid answer, using the default: No."


@needs_ps
def test_no_model_or_key_questions_keys_from_template_or_config(tmp_path):
    enter = choices(tmp_path, [""] * 3)
    assert len(enter["prompts"]) == 3
    assert not any(w in q for q in enter["prompts"] for w in ("Whisper", "model", "key", "Key"))
    assert enter["c"]["Key"] == "right_ctrl" and enter["c"]["KeyEn"] == "menu" and enter["c"]["DownloadModel"] is True
    # istniejąca konfiguracja: jej klawisze, bez zmian; klawisz polski nie staje się angielskim
    taken = choices(tmp_path, [""] * 3, current="(Get-CurrentSettings -Text $InText)",
                    text_in='[hotkey]\nkey = "right_ctrl"\nkey_pl = "menu"\n')
    assert taken["c"]["Key"] == "right_ctrl" and taken["c"]["KeyEn"] == "" and len(taken["prompts"]) == 3


@needs_ps
def test_parameters_suppress_their_questions(tmp_path):
    p = ("@{ Language = 'pl'; CpuOnly = $true; NoModel = $true; Key = 'f13'; KeyEn = ''; Autostart = $true; "
         "NoFirewall = $true }")
    r = choices(tmp_path, [], p=p)
    assert r["prompts"] == []
    assert r["c"] == {"Language": "pl", "Device": "cpu", "Model": "large-v3-turbo", "CpuModel": True,
                      "DownloadModel": False, "Key": "f13", "KeyEn": "", "Autostart": True, "Firewall": False}
    only_key = choices(tmp_path, ["", "", ""], p="@{ Key = 'f13'; KeyEn = 'f14'; Model = 'large-v3-turbo' }")
    assert len(only_key["prompts"]) == 3 and only_key["left"] == 0
    assert only_key["c"]["Key"] == "f13" and only_key["c"]["KeyEn"] == "f14"
    assert only_key["c"]["Model"] == "large-v3-turbo" and only_key["c"]["DownloadModel"] is True
    key_only = choices(tmp_path, ["", "", ""], p="@{ Key = 'menu' }")
    assert key_only["c"]["Key"] == "menu" and key_only["c"]["KeyEn"] == ""  # domyślny angielski = główny: brak
    no_task = choices(tmp_path, [""] * 2, p="@{ Autostart = $true; NoTask = $true }")
    assert no_task["c"]["Autostart"] is False and len(no_task["prompts"]) == 2  # -NoTask wygrywa jak dotąd
    no_auto = choices(tmp_path, [""], p="@{ NoAutostart = $true; NoFirewall = $true }")
    assert no_auto["c"]["Autostart"] is False and no_auto["c"]["Firewall"] is False and len(no_auto["prompts"]) == 1
    assert no_auto["prompts"][0].startswith("[1/1] Language")


@needs_ps
def test_yes_mode_is_careful_with_system_actions(tmp_path):
    r = choices(tmp_path, ["pl", "n"], interactive=False)
    assert r["prompts"] == [] and r["left"] == 2
    assert r["c"]["Language"] == "en" and r["c"]["Key"] == "right_ctrl" and r["c"]["KeyEn"] == "menu"
    assert r["c"]["DownloadModel"] is True and r["c"]["Autostart"] is False and r["c"]["Firewall"] is False
    explicit = choices(tmp_path, [], p="@{ Autostart = $true; Firewall = $true }", interactive=False)
    assert explicit["c"]["Autostart"] is True and explicit["c"]["Firewall"] is True
    no_model = choices(tmp_path, [], p="@{ NoModel = $true; Key = 'f13'; KeyEn = '' }", interactive=False)
    assert no_model["c"]["DownloadModel"] is False and no_model["c"]["Key"] == "f13" and no_model["c"]["KeyEn"] == ""


@needs_ps
def test_model_line_before_summary_cached_and_no_model(tmp_path):
    body = ("Set-InstallerLanguage 'en'\n"
            "$c = @{ Language = 'en'; Device = 'gpu'; Model = 'large-v3'; DownloadModel = $true; Key = 'right_ctrl'; "
            "KeyEn = 'menu'; Autostart = $false; Firewall = $false }\n"
            "$now = Capture { Show-InstallSummary -Choice $c -ConfigLine 'cfg' -Folder 'C:\\x' }\n"
            "$cached = Capture { Show-InstallSummary -Choice $c -ConfigLine 'cfg' -Folder 'C:\\x' -ModelCached $true }\n"
            "$planCached = Get-InstallPlan -Choice $c -ConfigLine 'cfg' -SkipVenv $true -NoStart $true -IsAdmin $false "
            "-ModelCached $true\n"
            "$c.DownloadModel = $false\n"
            "$skip = Capture { Show-InstallSummary -Choice $c -ConfigLine 'cfg' -Folder 'C:\\x' }\n"
            "$planSkip = Get-InstallPlan -Choice $c -ConfigLine 'cfg' -SkipVenv $true -NoStart $true -IsAdmin $false\n"
            "$noVenv = Test-ModelCached -PyExe 'C:\\no\\such\\python.exe' -ModelKey 'large-v3'\n"
            "Save @{ now = $now; cached = $cached; skip = $skip; planCached = $planCached; planSkip = $planSkip; "
            "noVenv = $noVenv }\n")
    r = run_ps(tmp_path, body)
    assert r["now"][:3] == ["Whisper model large-v3 (about 3 GB) will be downloaded during the installation.", "",
                            "Summary:"]
    assert "  Whisper model:         large-v3, downloaded during the installation (about 3 GB)" in r["now"]
    assert r["now"][-1] == "  Dictate by holding Right Ctrl; to change the key, open Settings... > Keys in the program."
    assert r["cached"][0] == "Whisper model large-v3 is already downloaded; nothing will be downloaded."
    assert "  Whisper model:         large-v3, already downloaded" in r["cached"]
    assert "- Whisper model: large-v3, already downloaded" in r["planCached"]
    assert r["skip"][0].startswith("Whisper model large-v3 will not be downloaded (-NoModel).")
    assert "before the firewall rules are added" in r["skip"][0]
    assert "scripts\\download-model.py large-v3" in r["skip"][0]
    assert "  Whisper model:         large-v3, not downloaded (-NoModel)" in r["skip"]
    assert "- Whisper model: large-v3, not downloaded (-NoModel)" in r["planSkip"]
    assert r["noVenv"] is False  # bez .venv: nie wiadomo, więc pobranie (download-model.py i tak nie powtarza)


@needs_ps
def test_without_admin_rights_plan_has_elevation_step(tmp_path):
    body = ("Set-InstallerLanguage 'en'\n"
            "$c = @{ Language = 'en'; Device = 'gpu'; Model = 'large-v3'; DownloadModel = $true; Key = 'right_ctrl'; "
            "KeyEn = 'menu'; Autostart = $true; Firewall = $true }\n"
            "$user = Get-InstallPlan -Choice $c -ConfigLine 'cfg' -SkipVenv $false -NoStart $false -IsAdmin $false\n"
            "$admin = Get-InstallPlan -Choice $c -ConfigLine 'cfg' -SkipVenv $false -NoStart $false -IsAdmin $true\n"
            "$sum = Capture { Show-InstallSummary -Choice $c -ConfigLine 'cfg' -Folder 'C:\\x' -IsAdmin $false }\n"
            f"$q = Get-InstallChoices -P @{{}} -Current {NEW} -Device {NVIDIA} -Interactive $true "
            "-System @{ IsAdmin = $true; TaskExists = $true; FirewallExists = $true }\n"
            "Save @{ user = $user; admin = $admin; sum = $sum; prompts = @($script:Prompts) }\n")
    r = run_ps(tmp_path, body)
    assert ("- firewall rules: yes, in a separate window after one administrator consent (UAC); a refusal does not "
            "stop the installation") in r["user"]
    assert "- firewall rules: yes (running as administrator)" in r["admin"]
    assert any("Firewall rules:" in s and "one administrator consent window" in s for s in r["sum"])
    autostart, firewall = r["prompts"][1], r["prompts"][2]
    assert "Currently: already set up." in autostart and "Currently: already set up." in firewall
    assert "administrator rights" not in firewall  # jako administrator bez zdania o zgodzie UAC


EXISTING = '[hotkey]\nkey = "f13"\nkey_pl = ""\nkey_en = ""\n\n[model]\ndefault = "large-v3-turbo"\n\n[ui]\nlanguage = "pl"\n'


@needs_ps
def test_existing_config_values_are_defaults_and_nothing_changes(tmp_path):
    body = ("Say @('', '', '')\n"
            "$cur = Get-CurrentSettings -Text $InText\n"
            f"$c = Get-InstallChoices -P @{{}} -Current $cur -Device {NVIDIA} -Interactive $true -System {USER}\n"
            "$same = Get-ConfigChanges -Text $InText -Choice $c -IsNew $false\n"
            "$c2 = $c.Clone(); $c2.Key = 'f14'; $c2.Language = 'en'\n"
            "$one = Get-ConfigChanges -Text $InText -Choice $c2 -IsNew $false\n"
            "Save @{ c = $c; prompts = @($script:Prompts); same = @($same).Count; one = @($one | ForEach-Object { $_ -join '|' }) }\n")
    r = run_ps(tmp_path, body, EXISTING)
    assert r["c"]["Language"] == "pl" and r["c"]["Key"] == "f13" and r["c"]["KeyEn"] == ""
    assert r["c"]["Model"] == "large-v3-turbo"
    assert menu_first_option(r["prompts"][0]) == "  > 1) Polski   (Enter = default / domyślne)"
    assert len(r["prompts"]) == 3 and not any("Klawisz" in q for q in r["prompts"])  # klawisze: bez pytania
    assert r["same"] == 0
    assert r["one"] == ["hotkey|key|f14"]  # tylko zmieniony klucz; [ui] language istniejącej konfiguracji zostaje


@needs_ps
def test_new_config_gets_choices_and_toml_edit_keeps_rest(tmp_path):
    example = (ROOT / "config.example.toml").read_text(encoding="utf-8").replace("\n", "\r\n")
    body = ("$c = @{ Language = 'pl'; Key = 'f13'; KeyEn = 'f14' }\n"
            "$t = $InText\n"
            "foreach ($ch in (Get-ConfigChanges -Text $t -Choice $c -IsNew $true)) {"
            " $t = Set-TomlValue -Text $t -Section $ch[0] -Name $ch[1] -Value $ch[2] }\n"
            "$ins = Set-TomlValue -Text \"[hotkey]`nkey = 'x'`n[ui]`n\" -Section 'ui' -Name 'language' -Value 'pl'\n"
            "$add = Set-TomlValue -Text \"[hotkey]`n\" -Section 'ui' -Name 'language' -Value 'pl'\n"
            "Save @{ t = $t; ins = $ins; add = $add }\n")
    r = run_ps(tmp_path, body, example)
    new = r["t"]
    cfg = tomllib.loads(new)
    assert cfg["hotkey"]["key"] == "f13" and cfg["hotkey"]["key_en"] == "f14" and cfg["ui"]["language"] == "pl"
    assert cfg["hotkey"]["key_pl"] == "" and cfg["model"] == tomllib.loads(example)["model"]
    old_lines, new_lines = example.split("\r\n"), new.split("\r\n")
    assert len(old_lines) == len(new_lines) and new.count("\r\n") == example.count("\r\n")
    changed = [(a, b) for a, b in zip(old_lines, new_lines) if a != b]
    assert len(changed) == 3
    for a, b in changed:  # komentarz w tej samej kolumnie
        assert "#" not in a or a.index("#") == b.index("#"), (a, b)
    assert tomllib.loads(r["ins"])["ui"]["language"] == "pl"
    assert tomllib.loads(r["add"]) == {"hotkey": {}, "ui": {"language": "pl"}}


@needs_ps
def test_confirmation_n_cancels_and_fallback_to_english(tmp_path):
    body = ("Set-InstallerLanguage 'en'\n"
            "Say @('n'); $no = Confirm-Install $true\n"
            "Say @(''); $ok = Confirm-Install $true\n"
            "Say @('2'); $two = Confirm-Install $true\n"
            "Set-InstallerLanguage 'pl'\n"
            "Say @('NIE'); $nie = Confirm-Install $true\n"
            "$auto = Confirm-Install $false\n"
            "$script:Strings = $null\n"
            "$fallback = T 'q_autostart'\n"
            "Save @{ no = $no; yes = $ok; two = $two; nie = $nie; auto = $auto; fallback = $fallback; "
            "prompts = @($script:Prompts) }\n")
    r = run_ps(tmp_path, body)
    assert r["no"] is False and r["yes"] is True and r["two"] is False and r["nie"] is False and r["auto"] is True
    assert r["prompts"][0] == "Start installation?\n  > 1) Yes   (Enter = default)\n    2) No\nChoose [1]:"
    assert r["prompts"][3] == "Rozpocząć instalację?\n  > 1) Tak   (Enter = domyślne)\n    2) Nie\nWybierz [1]:"
    assert r["fallback"] == "Start ClicktoSpeak automatically when you sign in?"


def copy_installer(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    for name in ("install.ps1", "install.strings.json"):
        shutil.copy(SCRIPTS / name, tmp_path / "scripts" / name)
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    return tmp_path / "scripts" / "install.ps1"


def run_installer(script: Path, *args: str):
    r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


@needs_ps
def test_dry_run_changes_nothing_and_bad_parameters_exit_2(tmp_path):
    script = copy_installer(tmp_path)
    code, out = run_installer(script, "-DryRun", "-Language", "pl", "-Key", "f13", "-NoModel")
    assert code == 0, out
    assert "Podsumowanie" in out and "-DryRun" in out and "f13" in out
    assert "Start po zalogowaniu:  nie" in out and "Reguły zapory:         nie" in out  # bez pytań: ostrożnie
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.example.toml", "scripts"]
    (tmp_path / "config.toml").write_text('[hotkey]\nkey = "f13"\nkey_en = ""\n', encoding="utf-8")
    code, out = run_installer(script, "-DryRun", "-Yes", "-Key", "f14", "-NoModel", "-Autostart", "-Firewall")
    assert code == 0, out
    assert "key = f14" in out and (tmp_path / "config.toml").read_text(encoding="utf-8").count("f13") == 1
    assert "- Task Scheduler task at sign-in: yes" in out and "- firewall rules: yes" in out
    assert "will not be downloaded (-NoModel)" in out and "- Whisper model: large-v3, not downloaded" in out
    code, out = run_installer(script, "-DryRun", "-Yes")  # -Yes: model pobierany jak dotąd
    assert code == 0, out
    assert "will be downloaded during the installation" in out
    assert "Dictate by holding F13; to change the key, open Settings... > Keys in the program." in out
    for bad in (["-Key", "nosuchkey"], ["-DownloadModel", "-NoModel"], ["-Language", "de"],
                ["-Key", "menu", "-KeyEn", "menu"], ["-CpuOnly", "-Gpu"], ["-Autostart", "-NoAutostart"]):
        code, out = run_installer(script, "-DryRun", "-Yes", *bad)
        assert code == 2, (bad, out)


# --- lżejszy model na komputerze bez karty NVIDIA ------------------------------------------------------------------

CPU_DETECTED = "(Get-DeviceGuess @('Intel UHD Graphics'))"


@needs_ps
def test_cpu_device_picks_lighter_model_unless_model_given_or_config_exists(tmp_path):
    def pick(p: str, device: str = NVIDIA, current: str = NEW, text_in: str | None = None):
        c = choices(tmp_path, [], p=p, device=device, current=current, interactive=False, text_in=text_in)["c"]
        return c["Model"], c["CpuModel"]

    assert pick("@{ CpuOnly = $true }") == ("large-v3-turbo", True)
    assert pick("@{}", device=CPU_DETECTED) == ("large-v3-turbo", True)  # wykrycie: brak karty NVIDIA
    assert pick("@{ Gpu = $true }") == ("large-v3", False)
    assert pick("@{}") == ("large-v3", False)  # wykryta karta NVIDIA: bez zmian
    assert pick("@{ CpuOnly = $true; Model = 'large-v3' }") == ("large-v3", False)  # -Model wygrywa
    existing = '[model]\ndefault = "large-v3"\n'
    assert pick("@{ CpuOnly = $true }", current="(Get-CurrentSettings -Text $InText)", text_in=existing) == (
        "large-v3", False)  # istniejący config.toml zostaje przy swoim modelu


@needs_ps
def test_dry_run_plan_lighter_model_on_cpu_only(tmp_path):
    script = copy_installer(tmp_path)
    code, out = run_installer(script, "-DryRun", "-Yes", "-CpuOnly")
    assert code == 0, out
    assert "Whisper model large-v3-turbo (about 1.5 GB) will be downloaded during the installation." in out
    assert "  Whisper model:         large-v3-turbo, downloaded during the installation (about 1.5 GB)" in out
    assert "- Whisper model: large-v3-turbo, downloaded during the installation (about 1.5 GB)" in out
    code, out = run_installer(script, "-DryRun", "-Yes", "-CpuOnly", "-Language", "pl")
    assert code == 0, out
    assert "  Model Whisper:         large-v3-turbo, pobierany w trakcie instalacji (ok. 1,5 GB)" in out
    assert "- model Whisper: large-v3-turbo, pobierany w trakcie instalacji (ok. 1,5 GB)" in out
    for args in (["-Gpu"], ["-CpuOnly", "-Model", "large-v3"]):
        code, out = run_installer(script, "-DryRun", "-Yes", *args)
        assert code == 0, out
        assert "- Whisper model: large-v3, downloaded during the installation (about 3 GB)" in out, args
        assert "turbo" not in out, args
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.example.toml", "scripts"]


def fake_cached_model(hub: Path, repo: str) -> None:
    snap = hub / ("models--" + repo.replace("/", "--")) / "snapshots" / "rev1"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"x")
    (snap / "config.json").write_text("{}", encoding="utf-8")


@needs_ps
def test_new_cpu_config_gets_lighter_default_so_program_finds_the_model(tmp_path):
    example = (ROOT / "config.example.toml").read_text(encoding="utf-8")
    # nazwy zmiennych inne niż parametry instalatora wczytanego kropką ($Gpu jest tam przełącznikiem)
    body = (f"$onCpu = Get-InstallChoices -P @{{ CpuOnly = $true }} -Current {NEW} -Device {NVIDIA} -Interactive $false "
            f"-System {USER}\n"
            f"$onGpu = Get-InstallChoices -P @{{ Gpu = $true }} -Current {NEW} -Device {NVIDIA} -Interactive $false "
            f"-System {USER}\n"
            "function Apply($c, [bool]$isNew) {\n"
            "  $t = $InText\n"
            "  foreach ($ch in (Get-ConfigChanges -Text $t -Choice $c -IsNew $isNew)) {"
            " $t = Set-TomlValue -Text $t -Section $ch[0] -Name $ch[1] -Value $ch[2] }\n"
            "  return $t\n"
            "}\n"
            "$ex = Get-ConfigChanges -Text $InText -Choice $onCpu -IsNew $false\n"
            "Save @{ cpu = (Apply $onCpu $true); gpu = (Apply $onGpu $true); existing = @($ex).Count }\n")
    r = run_ps(tmp_path, body, example)
    assert r["gpu"] == example and r["existing"] == 0  # karta NVIDIA i istniejący config.toml: bez zmian
    changed = [(a, b) for a, b in zip(example.split("\n"), r["cpu"].split("\n")) if a != b]
    assert len(changed) == 1 and changed[0][1].startswith('default = "large-v3-turbo"')
    assert changed[0][0].index("#") == changed[0][1].index("#")  # komentarz w tej samej kolumnie
    new_cfg, template = tomllib.loads(r["cpu"]), tomllib.loads(example)
    assert new_cfg["model"]["default"] == template["model"]["default_cpu"]
    # program ładuje [model] default: po instalacji na CPU (pobrany tylko turbo) znajduje model bez ręcznych kroków
    hub = tmp_path / "hub"
    fake_cached_model(hub, template["model"]["repos"]["large-v3-turbo"])

    def program_cfg(data: dict) -> dict:
        return C._merge(C.DEFAULTS, {**data, "model": {**data["model"], "hf_hub_dir": str(hub)}})

    cfg = program_cfg(new_cfg)
    assert C.resolve_model_dir(cfg, cfg["model"]["default"]).name == "rev1"
    old = program_cfg(template)
    with pytest.raises(FileNotFoundError):  # bez zmiany w config.toml program szukałby large-v3
        C.resolve_model_dir(old, old["model"]["default"])


# --- wybór jednym klawiszem ---------------------------------------------------------------------------------------

def test_one_key_texts_in_en_and_pl():
    en, pl = strings()["en"], strings()["pl"]
    assert en["choose_key"] == "Press Enter or a number [{0}]:" and pl["choose_key"] == "Naciśnij Enter albo numer [{0}]:"
    assert en["key_hint"] == "(press 1-{0} or Enter)" and pl["key_hint"] == "(naciśnij 1-{0} albo Enter)"
    assert pl["enter_default_both"] == "(Enter = default / domyślne)" == pl["lang_key_hint"].replace(
        "(press 1-2 or Enter / naciśnij 1-2 albo Enter)", "(Enter = default / domyślne)")
    assert en["enter_default_both"] == "(Enter = default / domyslne)"  # skrypt jest ASCII (PowerShell 5.1)
    assert "Press the number" in en["intro"] and "Naciśnij numer" in pl["intro"]
    assert en["intro_line"].startswith("A few questions first. Enter picks") and "wpisać jej numer" in pl["intro_line"]


def test_key_reader_waits_interruptibly_and_line_input_parameter():
    code = script_text()
    reader = code[code.index("function Read-MenuKey"):code.index("function Get-MenuView")]
    # Ctrl+C: czekanie w petli ze Start-Sleep (PowerShell zatrzymuje skrypt jak przy Read-Host), bez przechwytywania
    assert "while (-not [Console]::KeyAvailable) { Start-Sleep -Milliseconds" in reader
    assert "[Console]::ReadKey($true)" in reader and "TreatControlCAsInput" not in code
    assert "$script:LineInput = [bool]$LineInput" in code
    assert code.index("$script:LineInput = [bool]$LineInput") < code.index("if ($MyInvocation.InvocationName -eq '.')")


RESOLVE = """
$o = @((New-Option 'a' 'A' @('y', 't')), (New-Option 'b' 'B' @('n')), (New-Option 'c' 'C' @('n', 'c')))
function Rk { param($k, $ch, $i = 0) $r = Resolve-MenuKey -Key $k -Char $ch -Options $o -Index $i; return ($r.Action + ':' + $r.Index) }
"""
RESOLVE_CASES = [  # (klawisz, znak, zaznaczona opcja) -> wynik
    ("Enter", "`r", 0, "select:0"), ("Enter", "`r", 2, "select:2"),  # Enter: opcja pod znacznikiem (domyślnie 1.)
    ("D2", "2", 0, "select:1"), ("D3", "3", 0, "select:2"),  # cyfra: od razu, bez Entera
    ("D4", "4", 0, "wait:0"), ("D0", "0", 0, "wait:0"),  # cyfra spoza zakresu: dalsze czekanie
    ("NumPad2", "", 0, "select:1"),  # cyfra z nazwy klawisza (np. układ, w którym cyfra wymaga Shift)
    ("T", "t", 0, "select:0"), ("Y", "Y", 0, "select:0"), ("C", "c", 0, "select:2"),  # skrót literowy
    ("N", "n", 0, "wait:0"),  # litera dwóch opcji: niejednoznaczna, czekanie
    ("X", "x", 0, "wait:0"), ("Spacebar", " ", 0, "wait:0"), ("Escape", "$([char]27)", 0, "wait:0"),
    ("DownArrow", "", 0, "move:1"), ("DownArrow", "", 2, "move:2"), ("UpArrow", "", 0, "move:0"),
    ("UpArrow", "", 2, "move:1"),  # strzałki bez zawijania
]


@needs_ps
def test_resolve_menu_key_pure_logic(tmp_path):
    calls = ", ".join(f'(Rk \'{k}\' "{ch}" {i})' for k, ch, i, _ in RESOLVE_CASES)
    r = run_ps(tmp_path, RESOLVE + f"Save @{{ r = @({calls}) }}\n")
    assert r["r"] == [want for *_, want in RESOLVE_CASES]


SESSION_KEYS_EN = """\
ClicktoSpeak installer
[ClicktoSpeak] folder: C:\\ClicktoSpeak

[1/3] Language / Język
  > 1) English   (Enter = default / domyślne)
    2) Polski
Press Enter or a number [1]: 1  English
A few questions first. Press the number of an option to choose it, or Enter for the default (marked with >). Then the installation runs without questions.
Graphics card: NVIDIA GeForce RTX 3060. The program will use it (NVIDIA CUDA).

[2/3] Start ClicktoSpeak automatically when you sign in?
  > 1) Yes   (Enter = default)
    2) No
Press Enter or a number [1]: (press 1-2 or Enter) 2  No

[3/3] Add firewall rules that block network access for the program?
This needs administrator rights: Windows will ask once for consent (UAC) during the installation.
  > 1) Yes   (Enter = default)
    2) No
Press Enter or a number [1]: 2  No
Whisper model large-v3 (about 3 GB) will be downloaded during the installation.

Summary:
  Language:              English
  Dictation key:         Right Ctrl (right_ctrl)
  English key:           Menu key (menu)
  Device:                NVIDIA graphics card (CUDA)
  Whisper model:         large-v3, downloaded during the installation (about 3 GB)
  Start at sign-in:      no
  Firewall rules:        no
  Folder:                C:\\ClicktoSpeak
  Settings file:         config.toml will be created from config.example.toml
  Dictate by holding Right Ctrl; to change the key, open Settings... > Keys in the program.

Start installation?
  > 1) Yes   (Enter = default)
    2) No
Press Enter or a number [1]: 1  Yes"""


@needs_ps
def test_one_key_session_digit_without_enter(tmp_path):
    # Enter, przypadkowy klawisz (podpowiedź, bez wyboru), cyfra bez Entera, strzałka + Enter, skrót literowy
    keys = ["Enter", "x", "2", "Down", "Enter", "y"]
    text, r = session(tmp_path, [], keys=keys)
    assert text == SESSION_KEYS_EN, text  # dokładny zapis sesji jednym klawiszem (raport paczki)
    assert r["c"] == {**RECOMMENDED, "Autostart": False, "Firewall": False}
    assert r["ok"] is True and r["left"] == 0
    assert check_spacing_and_counter(text) == 3  # odstępy i licznik także w trybie jednego klawisza


@needs_ps
def test_stray_keys_never_pick_the_default(tmp_path):
    body = press(["a", "b", "c", "d", "9", "2"]) + (
        "Set-InstallerLanguage 'en'\n"
        "$lines = Capture { $script:v = Read-YesNo -Title 'Q?' }\n"
        "Save @{ v = $script:v; lines = $lines; left = $script:Keys.Count }\n")
    r = run_ps(tmp_path, body)
    assert r["v"] is False and r["left"] == 0  # 5 złych klawiszy (w trybie liniowym po 3 byłaby domyślna "Yes")
    assert r["lines"][-1] == "Press Enter or a number [1]: (press 1-2 or Enter) 2  No"  # podpowiedź tylko raz
    assert not any("No valid answer" in line for line in r["lines"])


@needs_ps
def test_key_read_failure_falls_back_to_lines_and_line_input_wins(tmp_path):
    body = ("Set-InstallerLanguage 'en'\n"
            "Press @('2'); Say @('n')\n"
            "$lines = Capture { $script:a = Read-YesNo -Title 'A?'; $script:b = Read-YesNo -Title 'B?' }\n"
            "$script:Keys.Clear(); Press @('2'); $script:LineInput = $true; Say @('')\n"
            "$forced = Read-YesNo -Title 'C?'\n"
            "Save @{ a = $script:a; b = $script:b; lines = $lines; forced = $forced; keys = $script:Keys.Count; "
            "prompts = @($script:Prompts) }\n")
    r = run_ps(tmp_path, body)
    assert r["a"] is False and r["b"] is False
    assert r["lines"] == ["A?", "  > 1) Yes   (Enter = default)", "    2) No", "Press Enter or a number [1]: 2  No",
                          "B?", "  > 1) Yes   (Enter = default)", "    2) No", "Press Enter or a number [1]: ",
                          "Choose [1]: n"]  # klawisza nie da się odczytać: to samo pytanie liniowo
    assert r["forced"] is True and r["keys"] == 1  # -LineInput: klawisze nieużyte, odpowiedź z linii (Enter)
    assert r["prompts"][0] == "Choose [1]:" and r["prompts"][1].startswith("C?\n")


@needs_ps
def test_long_lists_use_lines(tmp_path):
    # 10 opcji: cyfra 1-9 nie wystarcza, więc to pytanie jest liniowe (klawisz z atrapy zostaje nieużyty)
    ten = run_ps(tmp_path, press(["1"]) + say(["3"]) + (
        "Set-InstallerLanguage 'en'\n"
        "$o = @(1..10 | ForEach-Object { New-Option ('v' + $_) ('Option ' + $_) })\n"
        "$v = Read-Select -Title 'K' -Options $o\n"
        "Save @{ v = $v; keys = $script:Keys.Count; prompts = @($script:Prompts) }\n"))
    assert ten["v"] == "v3" and ten["keys"] == 1 and ten["prompts"][0].count("\n") == 11


REDIRECTED = r"""
param([string]$Installer, [string]$Out, [switch]$Line)
$ErrorActionPreference = 'Stop'
if ($Line) { . $Installer -LineInput } else { . $Installer }
$keyMode = Test-KeyInput
$v = Read-YesNo -Title 'Q?'
[IO.File]::WriteAllText($Out, (@{ keyMode = $keyMode; v = $v; line = [bool]$script:LineInput } | ConvertTo-Json))
"""


@needs_ps
@pytest.mark.parametrize("line", [False, True])
def test_redirected_input_uses_lines_without_fakes(tmp_path, line):
    # prawdziwe wejście bez atrap: przekierowane (potok) = tryb liniowy, Read-Host czyta linię "2"
    script = tmp_path / "redirected.ps1"
    script.write_text(REDIRECTED, encoding="utf-8-sig")
    out = tmp_path / "out.json"
    args = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Installer", str(INSTALL),
            "-Out", str(out)] + (["-Line"] if line else [])
    r = subprocess.run(args, input=b"2\r\n", capture_output=True, timeout=120)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
    got = json.loads(out.read_text(encoding="utf-8-sig"))
    assert got == {"keyMode": False, "v": False, "line": line}
