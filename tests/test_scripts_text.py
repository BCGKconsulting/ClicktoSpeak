"""Skrypty instalacyjne czytane jako tekst (w chmurze nie ma Windowsa ani PowerShella): zadanie Harmonogramu
uruchamia ClicktoSpeak.exe wprost, bez VBScript, z dotychczasowymi ustawieniami, a składnia pasuje do Windows
PowerShell 5.1. Pełne sprawdzenie (PSParser, rejestracja zadania) robi właściciel lokalnie."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
# Operatory z PowerShell 7, których Windows PowerShell 5.1 nie zna (łańcuchy potoków, operatory null).
PS7_ONLY = [r"&&", r"\|\|", r"\?\?", r"\?\.", r"\?\["]


def ps_code(path: Path, encoding: str = "ascii") -> str:
    """Kod PowerShell bez komentarzy (<# … #> i od # do końca linii) i bez treści napisów w pojedynczych i podwójnych
    cudzysłowach (żeby `#` albo `&&` w napisie nie udawały kodu)."""
    text = path.read_text(encoding=encoding)
    text = re.sub(r"<#.*?#>", "", text, flags=re.DOTALL)
    lines = []
    for line in text.splitlines():
        out, quote = [], None
        for ch in line:
            if quote:
                out.append(ch if ch == quote else " ")
                if ch == quote:
                    quote = None
            elif ch in "'\"":
                quote = ch
                out.append(ch)
            elif ch == "#":
                break
            else:
                out.append(ch)
        lines.append("".join(out))
    return "\n".join(lines)


def ps_code_keep_strings(path: Path) -> str:
    text = re.sub(r"<#.*?#>", "", path.read_text(encoding="ascii"), flags=re.DOTALL)
    return "\n".join(re.sub(r"(^|\s)#.*$", "", line) for line in text.splitlines())


@pytest.mark.parametrize("name", ["install.ps1", "uninstall.ps1", "install-correction.ps1", "firewall-block.ps1"])
def test_scripts_are_ascii_for_powershell_51(name):
    # Windows PowerShell 5.1 czyta plik bez BOM jako ANSI: polskie litery w kodzie lub komunikatach by się rozsypały
    (SCRIPTS / name).read_bytes().decode("ascii")


def ps_statement(code: str, command: str) -> str:
    """Całe polecenie od `command` do końca instrukcji, także rozbite na linie znakiem kontynuacji (`)."""
    start = code.index(command)
    end = start
    while True:
        nl = code.find("\n", end)
        if nl < 0:
            return code[start:]
        if not code[start:nl].rstrip().endswith("`"):
            return code[start:nl]
        end = nl + 1


def test_install_task_runs_exe_directly_without_vbscript():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    assert "wscript" not in code.lower() and "start.vbs" not in code.lower()
    action = ps_statement(code, "New-ScheduledTaskAction")
    assert re.search(r"-Execute\s+\$exe\b", action)
    assert re.search(r"-WorkingDirectory\s+\$Base\b", action)
    # ścieżki ze spacjami: skrypt główny w cudzysłowie w argumencie akcji
    assert re.search(r"""-Argument\s+\(\s*'"'\s*\+\s*\$main\s*\+\s*'"'\s*\)""", action)
    assert re.search(r"\$exe\s*=\s*Join-Path\s+\$Scripts\s+'ClicktoSpeak\.exe'", code)
    assert re.search(r"\$main\s*=\s*Join-Path\s+\$Base\s+'clicktospeak\.py'", code)


def test_ps_statement_follows_line_continuation():
    code = "$a = New-ScheduledTaskAction -Execute $exe `\n    -WorkingDirectory $Base\n$b = 1"
    assert ps_statement(code, "New-ScheduledTaskAction").endswith("-WorkingDirectory $Base")


def test_install_task_runs_at_normal_priority():
    # domyslny priorytet zadan Harmonogramu (7) = ponizej zwyklego: model wczytuje sie wtedy bardzo wolno
    settings = ps_statement(ps_code_keep_strings(SCRIPTS / "install.ps1"), "New-ScheduledTaskSettingsSet")
    assert re.search(r"-Priority 4(?!\d)", settings), settings


def test_install_keeps_task_settings():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    for needle in ("New-ScheduledTaskTrigger -AtLogOn -User $User", "$trigger.Delay = 'PT15S'",
                   "-LogonType Interactive", "-RunLevel Limited", "-ExecutionTimeLimit (New-TimeSpan -Seconds 0)",
                   "-AllowStartIfOnBatteries", "-DontStopIfGoingOnBatteries", "-RestartCount 3",
                   "-RestartInterval (New-TimeSpan -Minutes 1)", "-MultipleInstances IgnoreNew",
                   "Register-ScheduledTask -TaskName $TaskName"):
        assert needle in code, needle
    # kroki instalacji bez zmian: kopiowanie interpretera przed rejestracją zadania
    copy = re.search(r"Copy-Item\s+-Force\s+\(Join-Path\s+\$BaseHome\s+'pythonw\.exe'\)\s+"
                     r"\(Join-Path\s+\$Scripts\s+'ClicktoSpeak\.exe'\)", code)
    assert copy and copy.start() < code.index("New-ScheduledTaskAction")


@pytest.mark.parametrize("name, required", [("install.ps1", True), ("uninstall.ps1", True),
                                            ("firewall-block.ps1", False), ("install-correction.ps1", False)])
def test_no_powershell7_only_operators(name, required):
    path = SCRIPTS / name
    if required:
        assert path.exists(), f"brak {name}"  # instalator i deinstalator muszą być: test nie może ich cicho pominąć
    elif not path.exists():
        pytest.skip(f"brak {name}")
    try:
        code = ps_code(path)
    except UnicodeDecodeError:  # skrypty spoza instalatora mogą mieć BOM i polskie litery — te same reguły czyszczenia
        code = ps_code(path, encoding="utf-8-sig")
    for op in PS7_ONLY:
        assert not re.search(op, code), f"{name}: operator {op} nie działa w PowerShell 5.1"


def test_uninstall_does_not_reference_vbscript():
    assert "vbs" not in ps_code_keep_strings(SCRIPTS / "uninstall.ps1").lower()


def test_start_vbs_removed_and_not_referenced():
    assert not (SCRIPTS / "start.vbs").exists()
    for path in SCRIPTS.iterdir():
        if path.suffix in (".ps1", ".py"):
            assert "start.vbs" not in path.read_text(encoding="utf-8").lower(), path.name


ROOT = SCRIPTS.parent


def ps_params(code: str) -> set[str]:
    block = re.search(r"^param\((.*?)^\)", code, flags=re.DOTALL | re.MULTILINE)
    assert block, "brak bloku param(...)"
    return set(re.findall(r"\$(\w+)", block.group(1)))


def ps_if_block(code: str, condition: str) -> str:
    """Treść bloku `if (<condition>) { … }` (do pasującego nawiasu klamrowego)."""
    start = code.index("if (" + condition + ")")
    open_ = code.index("{", start)
    depth = 0
    for i in range(open_, len(code)):
        depth += {"{": 1, "}": -1}.get(code[i], 0)
        if depth == 0:
            return code[open_ + 1:i]
    raise AssertionError(f"niedomknięty blok if ({condition})")


def test_ps_if_block_handles_nesting():
    code = "if ($a) {\n  if ($b) { x }\n  y\n} else { z }"
    assert ps_if_block(code, "$a").strip().endswith("y") and "z" not in ps_if_block(code, "$a")


# --- korekta AI: licencja modelu, argumenty zamiast wklejania, wariant CPU ------------------------------------

def test_correction_model_license_is_not_apache_and_printed_before_download():
    text = (SCRIPTS / "install-correction.ps1").read_text(encoding="ascii")
    assert "apache" not in text.lower()  # Qwen2.5-3B-Instruct ma Qwen Research License, nie Apache 2.0
    code = ps_code_keep_strings(SCRIPTS / "install-correction.ps1")
    qwen = code[code.index("$Model = @{"):code.index("if ($Gemma)")]
    gemma = ps_if_block(code, "$Gemma")
    # teksty licencji w obu językach w scripts.strings.json (komunikaty skryptu są EN/PL)
    assert re.search(r"License\s*=\s*Msg 'ic_license_qwen'", qwen)
    assert re.search(r"License\s*=\s*Msg 'ic_license_gemma'", gemma)
    texts = json.loads((SCRIPTS / "scripts.strings.json").read_text(encoding="utf-8"))
    assert texts["en"]["ic_license_qwen"].startswith("Qwen RESEARCH LICENSE AGREEMENT")
    assert "non-commercial" in texts["en"]["ic_license_qwen"] and "niekomercyjny" in texts["pl"]["ic_license_qwen"]
    assert texts["en"]["ic_license_gemma"].startswith("check the model license before use")
    assert texts["pl"]["ic_license_gemma"].startswith("sprawdź licencję modelu przed użyciem")
    for lang in ("en", "pl"):
        for key in ("ic_license_qwen", "ic_license_gemma"):
            assert "apache" not in texts[lang][key].lower() and "mit" not in texts[lang][key].lower().split()
    model_step = ps_if_block(code, "-not $SkipModel")
    assert model_step.index("$Model.License") < model_step.index("download.py")


def test_correction_passes_base_path_as_argument():
    code = ps_code_keep_strings(SCRIPTS / "install-correction.ps1")
    probe = re.search(r"^\$probe\s*=\s*'(.*)'\s*$", code, flags=re.MULTILINE)
    assert probe, "kod testu importu ma być w napisie w pojedynczych cudzysłowach (bez rozwijania zmiennych)"
    assert "$" not in probe.group(1) and "sys.path.insert(0, sys.argv[1])" in probe.group(1)
    assert re.search(r"&\s*\$Py\s+-c\s+\$probe\s+\$Base\s*$", code, flags=re.MULTILINE)


def test_correction_does_not_mix_package_indexes_and_has_cpu_variant():
    code = ps_code_keep_strings(SCRIPTS / "install-correction.ps1")
    assert "--extra-index-url" not in code
    llama = ps_statement(code, '& $BasePy -m pip download "llama-cpp-python')
    assert "--index-url $Index" in llama and "--no-deps" in llama
    assert "[switch]$Cpu" in code
    assert "$Index = 'https://abetlen.github.io/llama-cpp-python/whl/' + $Variant" in code
    assert re.search(r"\$Variant\s*=\s*'cpu'", ps_if_block(code, "$Cpu"))


# --- korekta AI: wersja biblioteki z parametru, domyślnie 0.3.36, samokontrola po instalacji --------------------

def test_correction_llama_version_parameter_and_default():
    code = ps_code_keep_strings(SCRIPTS / "install-correction.ps1")
    assert "LlamaVersion" in ps_params(code)
    assert re.search(r"\[ValidatePattern\('[^']+'\)\]\s*\[string\]\$LlamaVersion\s*=\s*''", code)
    # domyślnie stała ze skryptu: 0.3.36 (0.3.37 kończy się kodem nieobsługiwanej instrukcji bez AVX-512)
    assert "$DefaultLlamaVersion = '0.3.36'" in code
    assert re.search(r"if \(\$LlamaVersion\) \{ \$LlamaVer = \$LlamaVersion \} else \{ \$LlamaVer = \$DefaultLlamaVersion \}",
                     code)
    assert "'0.3.37'" not in code
    header = re.search(r"<#.*?#>", (SCRIPTS / "install-correction.ps1").read_text(encoding="ascii"), re.DOTALL).group(0)
    assert "llama-cpp-python 0.3.36" in header and "-LlamaVersion" in header and "Samokontrola" in header


def test_correction_self_test_after_install():
    code = ps_code_keep_strings(SCRIPTS / "install-correction.ps1")
    # import i inicjalizacja biblioteki z katalogami DLL jak w programie, przed pobieraniem modelu
    probe = re.search(r"^\$probe\s*=\s*'(.*)'\s*$", code, flags=re.MULTILINE).group(1)
    assert "W._preload_cuda_dlls(" in probe and "lc.llama_backend_init()" in probe
    assert code.index("& $Py -c $probe $Base") < code.index("download.py")
    assert re.search(r"& \$Py -c \$probe \$Base\s*\n\s*if \(\$LASTEXITCODE -ne 0\) \{ Stop-SelfTest ", code)
    # ładowanie modelu tylko, gdy modelu nie pominięto; ścieżki jako argumenty, bez wklejania w kod
    model = re.search(r"^\s*\$modelProbe\s*=\s*'(.*)'\s*$", code, flags=re.MULTILINE)
    assert model and "$" not in model.group(1) and "model_path=sys.argv[2]" in model.group(1)
    assert "n_gpu_layers=0" in model.group(1) and "W._preload_cuda_dlls(" in model.group(1)
    tail = code[code.index("download.py"):]
    block = ps_if_block(tail, "-not $SkipModel")
    assert "& $Py -c $modelProbe $Base (Join-Path $Models $Model.Name)" in block and "Stop-SelfTest" in block
    # przy niepowodzeniu: rada (-Cpu, inna wersja przez -LlamaVersion) i kod wyjścia różny od zera
    fn = code[code.index("function Stop-SelfTest"):]
    fn = fn[:fn.index("\n}\n")]
    assert "Msg 'ic_selftest_cpu'" in fn and "Msg 'ic_selftest_other'" in fn and re.search(r"\bexit 2\b", fn)
    texts = json.loads((SCRIPTS / "scripts.strings.json").read_text(encoding="utf-8"))
    for lang in ("en", "pl"):
        assert "-Cpu" in texts[lang]["ic_selftest_cpu"] and "-LlamaVersion" in texts[lang]["ic_selftest_other"]


@pytest.mark.parametrize("name, heading", [("README.md", "AI correction is unavailable"),
                                           ("README.pl.md", "Korekta AI jest niedostępna")])
def test_readme_describes_llama_version_and_correction_messages(name, heading):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert "`-LlamaVersion X.Y.Z`" in text and "0.3.36" in text and heading in text


# --- instalator: lock, Python 3.11, model Whisper, flagi, pliki użytkownika ----------------------------------

def test_install_flags():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    assert {"SkipVenv", "NoTask", "NoStart", "CpuOnly", "Python", "DownloadModel", "NoModel", "Model", "Firewall",
            "Autostart", "LineInput"} <= ps_params(code)


def test_install_uses_lock_and_gpu_requirements_only_without_cpuonly():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    pip = ps_statement(code, "& $Py -m pip install --disable-pip-version-check @Req")
    assert "-c (Join-Path $Base 'requirements.lock.txt')" in pip
    assert "requirements-gpu.txt" not in ps_if_block(code, "$CpuOnly")
    gpu = code[code.index("if ($CpuOnly)"):code.index("& $Py -m pip install --disable-pip-version-check @Req")]
    assert "$Req += @('-r', (Join-Path $Base 'requirements-gpu.txt'))" in gpu.split("} else {", 1)[1]


def test_install_checks_python_311_with_hint():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    assert "$Check311 = 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 11) else 1)'" in code
    assert "$PyArgs = @('-3.11')" in code and "winget install -e --id Python.Python.3.11" in code
    venv = ps_if_block(code, "-not $SkipVenv")
    assert venv.index("-c $Check311") < venv.index("-m venv $Venv")


def test_install_autostart_and_firewall_only_behind_flags():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    task = ps_if_block(code, "$Autostart -and -not $NoTask")
    assert "Register-ScheduledTask" in task and code.count("Register-ScheduledTask") == 1
    fw = ps_if_block(code, "$Firewall")
    # ścieżka skryptu zapory ($fw) jest ustalana tuż przed blokiem, bo używają jej też podpowiedzi „dodaj później”
    assert "$fw" in fw and "-Verb RunAs" in fw and code.count("-Verb RunAs") == 1
    assert code.index("$fw = Join-Path $Base 'scripts\\firewall-block.ps1'") < code.index("if ($Firewall)")
    # zapora odcina Python z .venv od sieci: model Whisper pobieramy wcześniej
    assert code.index("download-model.py") < code.index("if ($Firewall)")


def test_install_firewall_refusal_does_not_stop_installation():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    fw = ps_if_block(code, "$Firewall")
    # bez administratora: jedno okno zgody (Start-Process -Verb RunAs) w try; odmowa = ostrzeżenie, bez przerwania
    body, catch = fw.split("} catch {", 1)
    assert "-Verb RunAs" in body and "try {" in body and "if ($IsAdmin)" in body
    assert "Write-Warning (T 'warn_fw'" in catch
    assert not re.search(r"\b(throw|exit)\b", fw)
    warn = re.search(r"^\s*warn_fw\s*=\s*'([^']*)'", code, flags=re.MULTILINE).group(1)
    # pełna ścieżka skryptu ({1}), bo nowe okno administratora startuje w innym katalogu i ścieżka względna by nie zadziałała
    assert 'powershell -NoProfile -ExecutionPolicy Bypass -File "{1}"' in warn and "scripts\\firewall-block.ps1" not in warn
    assert "$fw = Join-Path $Base 'scripts\\firewall-block.ps1'" in code
    assert "(T 'warn_fw' $_.Exception.Message $fw)" in catch and "(T 'step6_skip' $fw)" in code


def test_pyvenv_cfg_is_read_as_utf8():
    # Python zapisuje pyvenv.cfg w UTF-8; Windows PowerShell 5.1 bez -Encoding czyta go w stronie kodowej systemu,
    # więc ścieżka bazowego Pythona z polskimi znakami (profil użytkownika) wychodziła zniekształcona
    for name in ("install.ps1", "install-correction.ps1"):
        text = (SCRIPTS / name).read_text(encoding="ascii")
        reads = [line for line in text.splitlines() if "pyvenv.cfg" in line and "Get-Content" in line]
        assert reads and all("Get-Content -Encoding UTF8" in line for line in reads), name


def test_install_downloads_whisper_model_always_unless_nomodel():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    assert "$getModel = [bool]$DownloadModel" in code
    # bez pytania o model: pobierany zawsze, chyba że -NoModel
    dialog = code[code.index("function Get-InstallChoices"):code.index("function Get-ConfigSummary")]
    assert "$c.DownloadModel = -not $P.ContainsKey('NoModel')" in dialog
    assert "q_model" not in code and "opt_model_later" not in code
    assert "Read-Host" in code[code.index("function Read-InstallerLine"):code.index("function Read-Select")]
    assert "$DownloadModel = [switch]$Choice.DownloadModel" in code
    # model już w pamięci podręcznej: komunikat i bez pobierania; inaczej download-model.py
    cached = ps_if_block(code, "$getModel -and (Test-ModelCached -PyExe $Py -ModelKey $Choice.Model)")
    assert "T 'step5_cached'" in cached and "download-model.py" not in cached
    step = ps_if_block(code, "$getModel")  # gałąź "} elseif ($getModel) {"
    # model wybrany przed podsumowaniem (na CPU lżejszy) i język instalatora dla komunikatów download-model.py
    assert ("$dlArgs = @((Join-Path $Base 'scripts\\download-model.py'), $Choice.Model, '--language', $Choice.Language)"
            in step and "& $Py @dlArgs" in step)
    assert (SCRIPTS / "download-model.py").exists()


def test_model_probe_passes_paths_as_arguments_without_double_quotes():
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    probe = re.search(r"^\$ModelProbe\s*=\s*'(.*)'\s*$", code, flags=re.MULTILINE)
    assert probe, "kod sprawdzenia modelu ma być w napisie w pojedynczych cudzysłowach (bez rozwijania zmiennych)"
    text = probe.group(1)
    assert '"' not in text and "$" not in text  # PowerShell 5.1 gubi cudzysłowy podwójne w argumentach
    assert "sys.path.insert(0, sys.argv[1])" in text and "C.resolve_model_dir(C.load_config(), sys.argv[2])" in text
    fn = code[code.index("function Test-ModelCached"):]
    assert "& $PyExe -c $ModelProbe $Base $ModelKey" in fn[:fn.index("\n}\n")]


@pytest.mark.parametrize("var, example", [("$Cfg", "config.example.toml"), ("$Vocab", "vocabulary.example.txt")])
def test_install_never_overwrites_user_files(var, example):
    code = ps_code_keep_strings(SCRIPTS / "install.ps1")
    block = ps_if_block(code, f"-not (Test-Path {var})")
    assert re.search(r"Copy-Item\s+\(Join-Path\s+\$Base\s+'" + re.escape(example) + r"'\)\s+" + re.escape(var), block)
    for line in code.splitlines():
        if var in line and re.search(r"Copy-Item|Set-Content|Out-File|Add-Content|>", line):
            assert "-Force" not in line and line.count("Copy-Item") <= 1, line
    assert code.count(f"'{example}'") == 1  # jedyne kopiowanie wzorca to to pod warunkiem


def test_scripts_never_request_elevated_task():
    for name in ("install.ps1", "install-correction.ps1", "uninstall.ps1"):
        assert "highest" not in ps_code_keep_strings(SCRIPTS / name).lower(), name


def test_uninstall_matches_venv_with_path_separator():
    code = ps_code_keep_strings(SCRIPTS / "uninstall.ps1")
    assert "$VenvPrefix = $Venv.TrimEnd('\\') + '\\'" in code
    assert ".StartsWith($VenvPrefix," in code and ".StartsWith($Venv," not in code


# --- zależności: biblioteki CUDA osobno, wersje z locka -------------------------------------------------------

def requirement_names(path: Path) -> list[str]:
    names = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.append(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0].lower().replace("_", "-"))
    return names


def test_gpu_packages_split_from_base_requirements_and_pinned_in_lock():
    base = requirement_names(ROOT / "requirements.txt")
    gpu = requirement_names(ROOT / "requirements-gpu.txt")
    assert not [n for n in base if n.startswith("nvidia-")]
    assert {"nvidia-cublas-cu12", "nvidia-cuda-runtime-cu12"} <= set(gpu)
    assert all(n.startswith("nvidia-") for n in gpu)
    lock = set(requirement_names(ROOT / "requirements.lock.txt"))
    assert set(base + gpu) <= lock  # install.ps1 przypina wersje lockiem (pip -c)


def test_license_files_present():
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "Qwen RESEARCH LICENSE AGREEMENT" in notices and "non-commercial" in notices
