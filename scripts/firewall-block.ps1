<#
 ClicktoSpeak - firewall-block.ps1  (WYMAGA uruchomienia jako administrator)

 Dodaje reguly Zapory Windows blokujace CALY ruch sieciowy (wychodzacy i przychodzacy)
 dla ClicktoSpeak.exe, clicktospeak-worker.exe, python.exe i pythonw.exe z .venv tego programu.
 Dodatkowa ochrona: te cztery pliki nie wysla niczego do sieci niezaleznie od kodu i bibliotek.
 Reguly dzialaja po sciezce pliku: nie obejmuja innych programow ani zapytan DNS wykonywanych przez Windows.

 Uwaga: po dodaniu regul "pip install" z tego venv tez nie bedzie mial sieci.
 Aktualizacja zaleznosci: uruchom najpierw firewall-block.ps1 -Remove, potem install.ps1, potem znow firewall-block.ps1.

 Uzycie (PowerShell jako administrator):
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\firewall-block.ps1          # dodaj
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\firewall-block.ps1 -Remove  # usun
 -Language en|pl: jezyk komunikatow; bez niego [ui] language z config.toml, a bez pliku albo klucza: en
 (install.ps1 przekazuje tu jezyk instalatora). Nazwy i opisy regul zapory sa zawsze po angielsku:
 install.ps1 i uninstall.ps1 szukaja ich po prefiksie "ClicktoSpeak".
#>
#Requires -RunAsAdministrator
param(
    [switch]$Remove,
    [ValidateSet('en', 'pl')]
    [string]$Language = ''
)
$ErrorActionPreference = 'Stop'
$Base = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Venv = Join-Path $Base '.venv'
$Prefix = 'ClicktoSpeak'
# Wszystkie obrazy wykonywalne z .venv\Scripts: proces glowny (ClicktoSpeak.exe), proces modelu
# (clicktospeak-worker.exe) oraz python.exe/pythonw.exe uzywane do diagnostyki i pip. To PRAWDZIWE kopie
# interpretera (install.ps1), a nie launchery, wiec regula "po programie" trafia we wlasciwy proces.
$Exes = @('ClicktoSpeak.exe', 'clicktospeak-worker.exe', 'python.exe', 'pythonw.exe') | ForEach-Object { Join-Path $Venv "Scripts\$_" }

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

# Wczytanie kropka (testy) daje same funkcje i teksty, bez zmian w zaporze
if ($MyInvocation.InvocationName -eq '.') { return }

$existing = Get-NetFirewallRule -DisplayName "$Prefix*" -ErrorAction SilentlyContinue
if ($existing) {
    $existing | Remove-NetFirewallRule
    Write-Host (Msg 'fw_removed_old' $Prefix)
}
if ($Remove) {
    Write-Host (Msg 'fw_done_removed')
    exit 0
}

foreach ($exe in $Exes) {
    if (-not (Test-Path $exe)) { Write-Warning (Msg 'fw_missing' $exe); continue }
    $name = Split-Path -Leaf $exe
    New-NetFirewallRule -DisplayName "$Prefix - block outbound ($name)" -Direction Outbound -Program $exe `
        -Action Block -Profile Any -Enabled True -Description "ClicktoSpeak: no network for $exe" | Out-Null
    New-NetFirewallRule -DisplayName "$Prefix - block inbound ($name)" -Direction Inbound -Program $exe `
        -Action Block -Profile Any -Enabled True -Description "ClicktoSpeak: no network for $exe" | Out-Null
}
Write-Host (Msg 'fw_added')
Get-NetFirewallRule -DisplayName "$Prefix*" | Format-Table DisplayName, Direction, Action, Enabled -AutoSize
