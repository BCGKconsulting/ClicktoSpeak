<#
 ClicktoSpeak - uninstall.ps1  (Windows PowerShell 5.1)

 Co robi:
   1. zatrzymuje dzialajacy program (pythonw/python z .venv tego katalogu)
   2. usuwa zadanie Harmonogramu "ClicktoSpeak"
   3. probuje usunac reguly zapory "ClicktoSpeak*" (jesli byly dodane; wymaga administratora)
   4. opcjonalnie usuwa .venv (-RemoveVenv) oraz logs\ i state.json (-RemoveLogs)

 Uzycie:
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\uninstall.ps1 [-RemoveVenv] [-RemoveLogs] [-Language en|pl]

 -Language en|pl: jezyk komunikatow; bez niego [ui] language z config.toml, a bez pliku albo klucza: en.

 Nie usuwa: modeli Whisper w %USERPROFILE%\.cache\huggingface\hub (wspoldzielone z innymi narzedziami)
 ani samego katalogu programu (skasuj go recznie, jesli chcesz).
#>
param(
    [switch]$RemoveVenv,
    [switch]$RemoveLogs,
    [ValidateSet('en', 'pl')]
    [string]$Language = ''
)
$ErrorActionPreference = 'Continue'
$Base = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Venv = Join-Path $Base '.venv'
$TaskName = 'ClicktoSpeak'

# --- teksty EN/PL (wspolny blok: ten sam w uninstall.ps1, firewall-block.ps1 i install-correction.ps1; pilnuje test) ---
# Teksty z polskimi literami sa w scripts\scripts.strings.json (UTF-8, czytany jawnie jako UTF-8, bo PowerShell 5.1
# czyta plik bez BOM jako ANSI; ten sam sposob co install.ps1). Jezyk: -Language, potem [ui] language z istniejacego
# config.toml (tylko odczyt), potem en. Brak tekstu w wybranym jezyku = tekst angielski, brak pliku = nazwa tekstu.
function Get-ScriptLanguage {
    param([string]$Wanted, [string]$CfgPath)
    if ($Wanted) { return $Wanted.Trim().ToLowerInvariant() }
    try {
        if (-not (Test-Path -LiteralPath $CfgPath)) { return 'en' }
        $section = ''
        foreach ($line in [IO.File]::ReadAllLines($CfgPath, [Text.Encoding]::UTF8)) {
            if ($line -match '^\s*\[([^\]]+)\]') { $section = $Matches[1].Trim(); continue }
            if ($section -eq 'ui' -and $line -match '^\s*language\s*=\s*["'']([^"'']*)["'']') {
                $v = $Matches[1].Trim().ToLowerInvariant()
                if (@('en', 'pl') -contains $v) { return $v }
                return 'en'
            }
        }
    } catch {
        return 'en'
    }
    return 'en'
}

function Import-ScriptTexts {
    param([string]$Path, [string]$Lang)
    $t = @{}
    try {
        $json = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json
        foreach ($p in $json.en.PSObject.Properties) { $t[$p.Name] = [string]$p.Value }
        if ($Lang -ne 'en') { foreach ($p in $json.$Lang.PSObject.Properties) { $t[$p.Name] = [string]$p.Value } }
    } catch {
        $t = @{}
    }
    return $t
}

function Msg {
    # Tekst w jezyku skryptu; dalsze argumenty wypelniaja {0}, {1}...
    param([string]$Name)
    $s = $script:Texts[$Name]
    if (-not $s) { $s = $Name }
    if ($args.Count -gt 0) { return [string]::Format($s, [object[]]$args) }
    return $s
}

$script:TextLang = Get-ScriptLanguage $Language (Join-Path $Base 'config.toml')
$script:Texts = Import-ScriptTexts (Join-Path $Base 'scripts\scripts.strings.json') $script:TextLang
# --- koniec wspolnego bloku ---------------------------------------------------------------------------------------

# Wczytanie kropka (testy) daje same funkcje i teksty, bez odinstalowania
if ($MyInvocation.InvocationName -eq '.') { return }

Write-Host (Msg 'un_folder' $Base)

Write-Host (Msg 'un_step1')
# Prefiks z separatorem na koncu: inaczej pasowalby tez sasiedni katalog o dluzszej nazwie (np. .venv2).
$VenvPrefix = $Venv.TrimEnd('\') + '\'
Get-CimInstance Win32_Process |
    Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($VenvPrefix, [System.StringComparison]::OrdinalIgnoreCase) } |
    ForEach-Object {
        Write-Host (Msg 'un_stop_pid' $_.ProcessId $_.Name)
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

Write-Host (Msg 'un_step2' $TaskName)
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host (Msg 'un_removed')
} else {
    Write-Host (Msg 'un_no_task')
}

Write-Host (Msg 'un_step3')
$rules = Get-NetFirewallRule -DisplayName 'ClicktoSpeak*' -ErrorAction SilentlyContinue
if ($rules) {
    try {
        $rules | Remove-NetFirewallRule -ErrorAction Stop
        Write-Host (Msg 'un_removed')
    } catch {
        Write-Warning (Msg 'un_fw_admin' (Join-Path $Base 'scripts\firewall-block.ps1'))
    }
} else {
    Write-Host (Msg 'un_no_rules')
}

Write-Host (Msg 'un_step4')
if ($RemoveVenv -and (Test-Path $Venv)) {
    Remove-Item -Recurse -Force $Venv
    Write-Host (Msg 'un_venv_removed')
}
if ($RemoveLogs) {
    Remove-Item -Recurse -Force (Join-Path $Base 'logs') -ErrorAction SilentlyContinue
    Remove-Item -Force (Join-Path $Base 'state.json') -ErrorAction SilentlyContinue
    Write-Host (Msg 'un_logs_removed')
}
Write-Host (Msg 'un_done')
