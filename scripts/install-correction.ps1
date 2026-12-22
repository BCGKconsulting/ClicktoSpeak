<#
 ClicktoSpeak - install-correction.ps1  (Windows PowerShell 5.1, bez uprawnien administratora)

 Korekta AI jest OPCJONALNA, eksperymentalna i domyslnie wylaczona. Ten skrypt instaluje warstwe korekty
 (lokalny model jezykowy) do .venv programu, NIE ruszajac regul zapory:
   - pliki pobiera BAZOWY Python 3.11 (ten z pyvenv.cfg), bo Python z .venv moze byc odciety od sieci,
   - do .venv instaluje je OFFLINE z lokalnego katalogu wheelhouse\,
   - model GGUF laduje do models\ i weryfikuje rozmiar oraz SHA-256.

 Co pobiera (domyslnie):
   1. llama-cpp-python 0.3.36, kolo CUDA 12.4 dla Windows x64 (ok. 0,4-0,5 GB); inna wersja: -LlamaVersion
      (0.3.36 to ostatnia wersja z pomiarami; kolo 0.3.37 na procesorze bez AVX-512 konczy sie przy ladowaniu
      kodem nieobslugiwanej instrukcji procesora, WinError -1073741795 / 0xc000001d)
      zrodlo kola: https://abetlen.github.io/llama-cpp-python/whl/cu124 ; jego zaleznosci (numpy, diskcache,
      jinja2, ...) tylko z PyPI, w wersjach z requirements.lock.txt tam, gdzie lock je wymienia
   2. przykladowy model Qwen2.5-3B-Instruct, kwantyzacja Q4_K_M, 2 104 932 768 B (2,10 GB)
      LICENCJA: Qwen RESEARCH LICENSE AGREEMENT - tylko uzytek niekomercyjny;
      uzycie komercyjne wymaga osobnej licencji od Alibaba Cloud. Szczegoly: THIRD_PARTY_NOTICES.md
      zrodlo: https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF
   Zamiast przykladowego modelu mozesz wskazac dowolny wlasny model GGUF: -SkipModel, a potem w config.toml
   [correction] model_path = "models/twoj-model.gguf". Za zgodnosc z licencja wybranego modelu odpowiadasz sam.
 Opcje:
   -Cpu        kolo llama-cpp-python bez CUDA (komputer bez karty NVIDIA albo instalacja z install.ps1 -CpuOnly)
               zrodlo: https://abetlen.github.io/llama-cpp-python/whl/cpu
   -Gemma      zamiast Qwen pobiera Gemma 3 4B it Q4_K_M, 2 489 758 112 B (2,49 GB), bartowski/google_gemma-3-4b-it-GGUF
               (licencja tego modelu nie byla sprawdzana: sprawdz licencje modelu przed uzyciem)
               (po instalacji ustaw w config.toml: [correction] model_path = "models/google_gemma-3-4b-it-Q4_K_M.gguf")
   -Cloud      dodatkowo instaluje pakiet `anthropic` (PyPI) do opcji chmurowej; klucz API wpisz do secrets\anthropic.key
   -LlamaVersion X.Y.Z   inna wersja llama-cpp-python niz domyslna (np. -LlamaVersion 0.3.37), bez edycji skryptu
   -SkipWheels / -SkipModel   pomija dany krok (np. przy ponownym uruchomieniu albo przy wlasnym modelu)
   -Language en|pl   jezyk komunikatow; bez niego [ui] language z config.toml, a bez pliku albo klucza: en

 Samokontrola: po instalacji skrypt uruchamia Pythonem z .venv krotki test (import biblioteki z katalogami DLL
 ustawionymi tak jak w programie i jej inicjalizacja, potem ladowanie modelu na CPU, jesli model nie byl pominiety).
 Gdy test nie przejdzie, skrypt wypisuje, co zrobic (-Cpu albo inna wersja przez -LlamaVersion), i konczy sie kodem 2.

 Po instalacji: zrestartuj program i wlacz w menu tray "Korekta AI". Pierwsze uzycie laduje model (kilka sekund).

 Antywirus: biblioteka wnosi nowe pliki DLL (llama.dll, ggml*.dll) do .venv\Lib\site-packages\llama_cpp\lib.
 Jesli antywirus zareaguje, dodaj wyjatek dla katalogu .venv programu.
#>
param(
    [switch]$Cloud,
    [switch]$Gemma,
    [switch]$Cpu,
    [switch]$SkipWheels,
    [switch]$SkipModel,
    [ValidatePattern('^[0-9]+([.][0-9]+)+$')]
    [string]$LlamaVersion = '',
    [ValidateSet('en', 'pl')]
    [string]$Language = ''
)
$ErrorActionPreference = 'Stop'
$Base = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)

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

# Wczytanie kropka (testy) daje same funkcje i teksty, bez instalacji
if ($MyInvocation.InvocationName -eq '.') { return }

$Venv = Join-Path $Base '.venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$cfgLine = Get-Content -Encoding UTF8 (Join-Path $Venv 'pyvenv.cfg') | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
$BaseHome = ($cfgLine -replace '^\s*home\s*=\s*', '').Trim()
$BasePy = Join-Path $BaseHome 'python.exe'
if (-not (Test-Path $BasePy)) { throw (Msg 'ic_err_base_python' $BasePy) }
$Lock = Join-Path $Base 'requirements.lock.txt'
$Models = Join-Path $Base 'models'

# Domyslna wersja llama-cpp-python: 0.3.36, ostatnia z pomiarami. Kolo 0.3.37 (CUDA) na procesorze bez AVX-512
# konczy sie przy ladowaniu kodem nieobslugiwanej instrukcji (0xc000001d). Inna wersja: -LlamaVersion.
$DefaultLlamaVersion = '0.3.36'
if ($LlamaVersion) { $LlamaVer = $LlamaVersion } else { $LlamaVer = $DefaultLlamaVersion }
if ($Cpu) {
    $Variant = 'cpu'
    $VariantName = Msg 'ic_variant_cpu'
} else {
    $Variant = 'cu124'
    $VariantName = 'CUDA 12.4'
}
$Index = 'https://abetlen.github.io/llama-cpp-python/whl/' + $Variant
# Osobny katalog na wariant: kola CPU i CUDA maja te sama nazwe pliku, wiec w jednym katalogu pip wzialby stare kolo.
$Wheelhouse = Join-Path (Join-Path $Base 'wheelhouse') $Variant
New-Item -ItemType Directory -Force -Path $Wheelhouse, $Models | Out-Null

$Model = @{
    Name    = 'qwen2.5-3b-instruct-q4_k_m.gguf'
    Url     = 'https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf'
    Sha     = '626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d'
    Size    = 2104932768
    License = Msg 'ic_license_qwen'
}
if ($Gemma) {
    $Model = @{
        Name    = 'google_gemma-3-4b-it-Q4_K_M.gguf'
        Url     = 'https://huggingface.co/bartowski/google_gemma-3-4b-it-GGUF/resolve/main/google_gemma-3-4b-it-Q4_K_M.gguf'
        Sha     = '4996030242583a40aa151ff93f49ed787ac8c25e4120c3ae4588b2e2a7d1ae94'
        Size    = 2489758112
        License = Msg 'ic_license_gemma'
    }
}

Write-Host (Msg 'ic_folder' $Base)
Write-Host (Msg 'ic_base_python' $BasePy)
Write-Host "[ClicktoSpeak] llama-cpp-python $LlamaVer ($VariantName)"

# Samokontrola nie przeszla: zrozumialy komunikat z rada zamiast samego sladu bledu i kod wyjscia rozny od zera.
function Stop-SelfTest([string]$Step) {
    Write-Host ''
    Write-Host (Msg 'ic_selftest_failed' $Step) -ForegroundColor Red
    Write-Host (Msg 'ic_selftest_broken' $LlamaVer $VariantName)
    Write-Host (Msg 'ic_selftest_details')
    Write-Host (Msg 'ic_selftest_todo')
    if (-not $Cpu) { Write-Host (Msg 'ic_selftest_cpu') }
    if ($LlamaVer -ne $DefaultLlamaVersion) {
        Write-Host (Msg 'ic_selftest_default' $DefaultLlamaVersion)
    } else {
        Write-Host (Msg 'ic_selftest_other')
    }
    Write-Host (Msg 'ic_selftest_readme')
    exit 2
}
if (-not $Cpu -and -not (Test-Path (Join-Path $Venv 'Lib\site-packages\nvidia\cublas'))) {
    Write-Warning (Msg 'ic_warn_no_cuda')
}

if (-not $SkipWheels) {
    Write-Host (Msg 'ic_step1' $Wheelhouse $LlamaVer $VariantName)
    # Samo kolo llama-cpp-python z indeksu wariantu (--index-url, bez --no-deps nic wiecej stamtad nie bierzemy),
    # a jego zaleznosci osobno, wylacznie z PyPI: bez --extra-index-url pip nie miesza dwoch indeksow
    # (ryzyko podstawienia pakietu o tej samej nazwie z innego zrodla).
    & $BasePy -m pip download "llama-cpp-python==$LlamaVer" --only-binary=:all: --no-deps --index-url $Index -d $Wheelhouse --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw (Msg 'ic_err_dl_llama') }
    $wheel = Get-ChildItem -Path $Wheelhouse -Filter "llama_cpp_python-$LlamaVer-*.whl" | Select-Object -First 1
    if (-not $wheel) { throw (Msg 'ic_err_no_wheel' $LlamaVer $Wheelhouse) }
    & $BasePy -m pip download $wheel.FullName --only-binary=:all: -c $Lock -d $Wheelhouse --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw (Msg 'ic_err_dl_deps') }
    if ($Cloud) {
        Write-Host (Msg 'ic_cloud_package')
        & $BasePy -m pip download anthropic --only-binary=:all: -d $Wheelhouse --disable-pip-version-check
        if ($LASTEXITCODE -ne 0) { throw (Msg 'ic_err_dl_anthropic') }
    }
} else { Write-Host (Msg 'ic_step1_skip') }

Write-Host (Msg 'ic_step2')
$wheel = Get-ChildItem -Path $Wheelhouse -Filter "llama_cpp_python-$LlamaVer-*.whl" | Select-Object -First 1
if (-not $wheel) { throw (Msg 'ic_err_no_wheel_skip' $LlamaVer $Wheelhouse) }
& $Py -m pip install --no-index --find-links $Wheelhouse -c $Lock $wheel.FullName --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { throw (Msg 'ic_err_install_llama') }
# Przy zmianie wariantu (CPU <-> CUDA) wersja jest ta sama, wiec pip uznalby pakiet za zainstalowany:
# samo kolo wybranego wariantu instalujemy ponownie, bez ruszania zaleznosci.
& $Py -m pip install --no-index --no-deps --force-reinstall $wheel.FullName --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { throw (Msg 'ic_err_install_wheel') }
if ($Cloud) {
    & $Py -m pip install --no-index --find-links $Wheelhouse anthropic --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw (Msg 'ic_err_install_anthropic') }
    $Secrets = Join-Path $Base 'secrets'
    New-Item -ItemType Directory -Force -Path $Secrets | Out-Null
    Write-Host (Msg 'ic_api_key' $Secrets)
}
# Samokontrola, czesc 1 (przed pobraniem modelu, zeby nie sciagac 2 GB na prozno): import i inicjalizacja tak, jak
# robi to proces modelu: najpierw katalogi CUDA (cudart/cuBLAS z pakietow pip) na PATH, bo kolo CUDA nie wozi ich
# ze soba; bez tego llama.dll zglasza "Could not find module". Bez CUDA (-Cpu) ten krok niczego nie wczytuje.
# llama_backend_init uruchamia kod biblioteki, wiec tu wychodzi nieobslugiwana instrukcja procesora (0xc000001d).
# Katalog programu idzie do Pythona jako argument (sys.argv[1]), nie jest wklejany w kod.
$probe = 'import sys, logging; sys.path.insert(0, sys.argv[1]); import cts_worker as W; W._preload_cuda_dlls(logging.getLogger(''x'')); import llama_cpp; from llama_cpp import llama_cpp as lc; lc.llama_backend_init(); print(''llama-cpp-python'', llama_cpp.__version__, ''OK, GPU offload:'', bool(lc.llama_supports_gpu_offload()))'
& $Py -c $probe $Base
if ($LASTEXITCODE -ne 0) { Stop-SelfTest (Msg 'ic_check_import') }

if (-not $SkipModel) {
    Write-Host (Msg 'ic_step3' $Model.Name $Model.License)
    Write-Host (Msg 'ic_step3_get' $Model.Size $Models)
    & $BasePy (Join-Path $Base 'scripts\download.py') $Model.Url (Join-Path $Models $Model.Name) $Model.Sha $Model.Size `
        --language $script:TextLang
    if ($LASTEXITCODE -ne 0) { throw (Msg 'ic_err_model') }
} else { Write-Host (Msg 'ic_step3_skip') }

# Samokontrola, czesc 2: ladowanie pobranego modelu na CPU (n_gpu_layers=0, maly kontekst), z katalogami DLL jak
# w programie. Bez modelu (-SkipModel) ten krok jest pomijany. Sciezki ida jako argumenty (sys.argv), nie w kodzie.
if (-not $SkipModel) {
    Write-Host (Msg 'ic_step4')
    $modelProbe = 'import sys, logging; sys.path.insert(0, sys.argv[1]); import cts_worker as W; W._preload_cuda_dlls(logging.getLogger(''x'')); import llama_cpp; llama_cpp.Llama(model_path=sys.argv[2], n_gpu_layers=0, n_ctx=256, verbose=False); print(sys.argv[3])'
    & $Py -c $modelProbe $Base (Join-Path $Models $Model.Name) (Msg 'ic_model_ok')
    if ($LASTEXITCODE -ne 0) { Stop-SelfTest (Msg 'ic_check_model') }
} else { Write-Host (Msg 'ic_step4_skip') }

Write-Host ''
Write-Host (Msg 'ic_done')
Write-Host (Msg 'ic_done_restart')
Write-Host (Msg 'ic_done_restart_manual')
Write-Host (Msg 'ic_done_tray')
if ($Gemma) { Write-Host (Msg 'ic_done_gemma') }
Write-Host (Msg 'ic_done_uninstall')
