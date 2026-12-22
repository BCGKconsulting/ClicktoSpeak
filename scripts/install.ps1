<#
 ClicktoSpeak - install.ps1  (Windows PowerShell 5.1, bez uprawnien administratora)

 Najpierw krotki dialog (wszystkie pytania na poczatku, potem instalacja bez pytan). Kazde pytanie to
 ponumerowana lista; opcja domyslna jest pierwsza, oznaczona znakiem > i dopiskiem "(Enter = default)" /
 "(Enter = domyslne)". Przed kazdym pytaniem i przed podsumowaniem jest jedna pusta linia, a tytul pytania zaczyna
 sie licznikiem, np. "[2/3]" (liczone sa tylko pytania, ktore padna w tej sesji; potwierdzenie nie ma numeru).
 Odpowiedz jednym klawiszem, bez Entera po numerze: Enter = opcja domyslna, cyfra = ta
 opcja od razu, litera-skrot jednoznaczna dla pytania (np. y, n, t, p) = ta opcja; strzalki gora/dol przesuwaja
 znacznik >, a Enter wybiera zaznaczona opcje. Inny klawisz = krotka podpowiedz w tej samej linii, bez wyboru.
 Tryb liniowy (wpisz odpowiedz i Enter, takze slowo, np. pl): z -LineInput (czytniki ekranu, testy) albo sam, gdy
 odczyt pojedynczego klawisza nie jest mozliwy.
 Sam Enter na kazde pytanie daje zalecana instalacje:
   1. jezyk instalatora: English (Enter) / Polski
   2. urzadzenie: karta NVIDIA / tylko procesor (pytanie tylko, gdy wykrycie karty jest niepewne)
   3. start programu po zalogowaniu: tak (Enter) / nie
   4. reguly zapory blokujace programowi siec: tak (Enter) / nie; wymagaja uprawnien administratora: bez nich
      instalator prosi o zgode (jedno okno UAC) tylko dla tego kroku, a odmowa nie przerywa instalacji
   5. podsumowanie i "Start installation?": tak (Enter) / nie
 O model i klawisze instalator nie pyta. Model Whisper jest pobierany zawsze w trakcie instalacji (przed regulami
 zapory; jedna linia informacji przed podsumowaniem), chyba ze -NoModel; model juz obecny w pamieci podrecznej nie
 jest pobierany ponownie. Na komputerze bez karty NVIDIA (urzadzenie CPU) nowa instalacja dostaje lzejszy model
 z [model] default_cpu (large-v3-turbo, ok. 1,5 GB zamiast 3 GB) i ten model jako [model] default w nowym
 config.toml (program laduje model domyslny, wiec bez tego szukalby large-v3); -Model i istniejacy config.toml maja
 pierwszenstwo. Klawisze: nowa instalacja dostaje wartosci domyslne z config.example.toml, istniejacy
 config.toml zostaje bez zmian; zmiana klawiszy w programie: Settings... > Keys (Ustawienia... > Klawisze).
 Kazde pytanie ma odpowiednik w parametrze: podany parametr = pytanie sie nie pojawia. Gdy config.toml juz
 istnieje, jego wartosci sa domyslnymi odpowiedziami, a zmieniane sa tylko klucze, ktorych wartosc wybrano inna
 (lista w podsumowaniu). Istniejace zadanie autostartu i reguly zapory sa pokazane przy pytaniu ("Currently").
 Tryb bez pytan: -Yes albo -NonInteractive, a takze sam, gdy wejscie nie jest interaktywne. W tym trybie
 dzialania systemowe sa ostrozne: autostart tylko z -Autostart, zapora tylko z -Firewall (wtedy prosba o zgode
 administratora, jesli skrypt dziala bez uprawnien); model Whisper jest pobierany, chyba ze -NoModel.
 Teksty EN i PL sa w scripts\install.strings.json (UTF-8); bez tego pliku instalator mowi po angielsku.

 Co robi potem:
   1. sprawdza Pythona 3.11 (launcher py albo -Python) i tworzy .venv
   2. instaluje zaleznosci: requirements.txt (+ requirements-gpu.txt, chyba ze CPU) z wersjami
      przypietymi przez requirements.lock.txt (jako plik ograniczen pip -c), czyli powtarzalnie
   3. kopiuje interpreter do .venv\Scripts (ClicktoSpeak.exe, clicktospeak-worker.exe)
   4. tworzy config.toml z config.example.toml i vocabulary.txt z vocabulary.example.txt, TYLKO gdy ich nie ma
      (istniejacych plikow nigdy nie nadpisuje w calosci), oraz katalog logs\; w config.toml wpisuje wybrane
      klawisze ([hotkey] key, key_en) i, tylko w nowym pliku, jezyk interfejsu ([ui] language) oraz na CPU
      lzejszy model ([model] default)
   5. pobiera model Whisper (scripts\download-model.py, kilka GB), chyba ze -NoModel albo model juz jest pobrany;
      jezyk instalatora idzie dalej do download-model.py (--language) i firewall-block.ps1 (-Language)
   6. reguly zapory blokujace siec programowi (scripts\firewall-block.ps1; bez uprawnien administratora przez
      jedno okno zgody UAC; odmowa = ostrzezenie z poleceniem na pozniej, instalacja idzie dalej)
   7. zadanie Harmonogramu "ClicktoSpeak" (start przy logowaniu, restart po awarii, uprawnienia zwyklego
      uzytkownika); akcja uruchamia .venv\Scripts\ClicktoSpeak.exe clicktospeak.py wprost
   8. uruchamia program (przez zadanie, jesli zarejestrowane), chyba ze -NoStart; na koncu "co dalej"

 Uzycie:
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 [opcje]

 Opcje (pytanie, ktore zastepuja):
   -Language en|pl jezyk instalatora i, w nowym config.toml, [ui] language        (Language / Jezyk)
   -CpuOnly        bez bibliotek CUDA (komputer bez karty NVIDIA); program pracuje na CPU. Nie usuwa pakietow
                   NVIDIA z istniejacego .venv: przy zmianie z GPU na CPU usun .venv i zainstaluj od nowa
   -Gpu            z bibliotekami CUDA dla karty NVIDIA, bez wykrywania                (urzadzenie)
   -DownloadModel  pobierz model Whisper (domyslne)   -NoModel   nie pobieraj modelu
   -Model <klucz>  ktory model pobrac, klucz z [model.repos] w config.toml (domyslnie [model] default; na CPU
                   w nowej instalacji [model] default_cpu)
   -Key <nazwa>    klawisz dyktowania, np. right_ctrl (bez pytania; domyslnie wzorzec albo obecny config.toml)
   -KeyEn <nazwa>  drugi klawisz wymuszajacy angielski, none = brak
   -Autostart      zarejestruj zadanie Harmonogramu (start przy logowaniu)              (autostart)
   -NoAutostart    bez zadania Harmonogramu                                             (autostart)
   -NoTask         bez zadania Harmonogramu, takze z -Autostart (zachowane dla zgodnosci)
   -Firewall       dodaj reguly zapory (po pobraniu modelu, bo zapora odcina Python z .venv od sieci)
   -NoFirewall     bez regul zapory                                                     (zapora)
   -Yes            bez pytan: parametry i wartosci domyslne, autostart i zapora tylko z -Autostart / -Firewall
                   (to samo: -NonInteractive)
   -DryRun         pytania i podsumowanie, potem plan krokow; niczego nie zmienia
   -LineInput      pytania w trybie liniowym (odpowiedz i Enter) zamiast jednego klawisza
   -Python <plik>  interpreter Python 3.11 podany wprost (gdy nie ma launchera py)
   -NoStart        nie uruchamiaj programu na koncu
   -SkipVenv       nie tworz .venv i nie instaluj zaleznosci (.venv musi istniec)

 Kody wyjscia: 0 = gotowe albo anulowane w potwierdzeniu (nic nie zmieniono), 1 = blad instalacji,
 2 = bledne parametry.

 Przerejestrowanie zadania Harmonogramu bez budowy .venv (dawne "install.ps1 -SkipVenv"):
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -SkipVenv -Autostart -NoModel -Yes
#>
param(
    [switch]$SkipVenv,
    [switch]$CpuOnly,
    [switch]$Gpu,
    [string]$Python = '',
    [switch]$DownloadModel,
    [switch]$NoModel,
    [string]$Model = '',
    [switch]$Firewall,
    [switch]$NoFirewall,
    [switch]$Autostart,
    [switch]$NoAutostart,
    [switch]$NoTask,
    [switch]$NoStart,
    [string]$Language = '',
    [string]$Key = '',
    [string]$KeyEn = '',
    [switch]$Yes,
    [switch]$NonInteractive,
    [switch]$DryRun,
    [switch]$LineInput
)
$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Base = Split-Path -Parent $ScriptDir
$Venv = Join-Path $Base '.venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$TaskName = 'ClicktoSpeak'
$User = "$env:USERDOMAIN\$env:USERNAME"
# Kod Pythona bez cudzyslowow podwojnych (PowerShell 5.1 gubi je w argumentach programow zewnetrznych)
$Check311 = 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 11) else 1)'

# --- wartosci domyslne nowej instalacji (te same co w config.example.toml; pilnuje tego test) --------------
$DefaultKey = 'right_ctrl'
$DefaultKeyEn = 'menu'
$DefaultUiLanguage = 'en'
$DefaultModel = 'large-v3'
$DefaultModelCpu = 'large-v3-turbo'  # [model] default_cpu: lzejszy model dla komputera bez karty NVIDIA
# Nazwy klawiszy, ktore rozumie program (cts_config.VK_CODES; zgodnosc pilnuje test), oraz "0xNN"
$KeyNames = @('right_ctrl', 'left_ctrl', 'right_shift', 'left_shift', 'right_alt', 'left_alt', 'caps_lock', 'menu',
    'scroll_lock', 'pause', 'print_screen', 'insert', 'f13', 'f14', 'f15', 'f16', 'f17', 'f18', 'f19', 'f20', 'f21', 'f22',
    'f23', 'f24')
# Model Whisper juz w pamieci podrecznej? Ten sam test co program (cts_config.resolve_model_dir), Pythonem z .venv;
# sciezka katalogu i klucz modelu jako argumenty, bledy na stderr wyciszone (kod 1 = brak modelu albo blad).
$ModelProbe = 'import os, sys; sys.stderr = open(os.devnull, ''w''); sys.path.insert(0, sys.argv[1]); import cts_config as C; C.resolve_model_dir(C.load_config(), sys.argv[2])'

# --- teksty: angielskie wpisane w skrypt (gdy nie da sie wczytac install.strings.json); w pliku sa EN i PL ---
# Ta tabela musi byc taka sama jak "en" w scripts\install.strings.json (pilnuje tego test).
$BuiltinEn = @{
    q_language          = 'Language / Jezyk'
    lang_invalid        = 'Please press Enter or type 1 or 2. / Nacisnij Enter albo wpisz 1 albo 2.'
    pl_missing          = 'Polish texts (scripts\install.strings.json) could not be loaded; the installer continues in English.'
    title               = 'ClicktoSpeak installer'
    intro               = 'A few questions first. Press the number of an option to choose it, or Enter for the default (marked with >). Then the installation runs without questions.'
    intro_line          = 'A few questions first. Enter picks the default option (marked with >), or type its number. Then the installation runs without questions.'
    noninteractive      = 'Running without questions: using the parameters and default values; start at sign-in and firewall rules only with -Autostart / -Firewall.'
    choose              = 'Choose [{0}]:'
    choose_key          = 'Press Enter or a number [{0}]:'
    key_hint            = '(press 1-{0} or Enter)'
    lang_key_hint       = '(press 1-2 or Enter / nacisnij 1-2 albo Enter)'
    enter_default       = '(Enter = default)'
    enter_default_both  = '(Enter = default / domyslne)'
    select_invalid      = 'Please press Enter or type a number from 1 to {0}.'
    opt_yes             = 'Yes'
    opt_no              = 'No'
    state_on            = 'Currently: already set up.'
    device_gpu_found    = 'Graphics card: {0}. The program will use it (NVIDIA CUDA).'
    device_cpu_found    = 'No NVIDIA graphics card found. The program will run on the CPU (slower).'
    device_unsure       = 'Could not check the graphics card.'
    q_device            = 'Device for speech recognition'
    size_gb             = 'about {0} GB'
    size_unknown        = 'a few GB'
    model_info          = 'Whisper model {0} ({1}) will be downloaded during the installation.'
    model_info_cached   = 'Whisper model {0} is already downloaded; nothing will be downloaded.'
    model_info_skip     = 'Whisper model {0} will not be downloaded (-NoModel). To download it yourself, run this before the firewall rules are added: .venv\Scripts\python.exe scripts\download-model.py {0}'
    keys_note           = 'Dictate by holding {0}; to change the key, open Settings... > Keys in the program.'
    kn_right_ctrl       = 'Right Ctrl'
    kn_menu             = 'Menu key'
    kn_right_shift      = 'Right Shift'
    kn_caps_lock        = 'Caps Lock'
    kn_scroll_lock      = 'Scroll Lock'
    kn_pause            = 'Pause'
    kn_f13              = 'F13'
    q_autostart        = 'Start ClicktoSpeak automatically when you sign in?'
    q_firewall          = 'Add firewall rules that block network access for the program?'
    fw_admin_note       = 'This needs administrator rights: Windows will ask once for consent (UAC) during the installation.'
    invalid_default     = 'No valid answer, using the default: {0}.'
    summary_title       = 'Summary:'
    lbl_language        = 'Language'
    lbl_key             = 'Dictation key'
    lbl_key_en          = 'English key'
    lbl_device          = 'Device'
    lbl_model           = 'Whisper model'
    lbl_autostart       = 'Start at sign-in'
    lbl_firewall        = 'Firewall rules'
    lbl_folder          = 'Folder'
    lbl_config          = 'Settings file'
    val_lang_en         = 'English'
    val_lang_pl         = 'Polish'
    val_none            = 'none'
    val_gpu             = 'NVIDIA graphics card (CUDA)'
    val_cpu             = 'CPU only'
    val_model_now       = '{0}, downloaded during the installation ({1})'
    val_model_cached    = '{0}, already downloaded'
    val_model_skip      = '{0}, not downloaded (-NoModel)'
    val_yes             = 'yes'
    val_no              = 'no'
    val_firewall_yes    = 'yes (one administrator consent window, UAC)'
    val_config_new      = 'config.toml will be created from config.example.toml'
    val_config_change   = 'config.toml exists; only these keys change: {0}'
    val_config_same     = 'config.toml exists and stays unchanged'
    q_proceed           = 'Start installation?'
    cancelled           = 'Cancelled. Nothing was changed.'
    dryrun_title        = 'Dry run (-DryRun): the installer would now do the following. Nothing was changed.'
    plan_venv           = '- .venv with Python 3.11 and dependencies {0}'
    plan_venv_skip      = '- .venv: skipped (-SkipVenv), must exist'
    plan_deps_gpu       = 'with NVIDIA CUDA libraries'
    plan_deps_cpu       = 'without CUDA libraries'
    plan_copy           = '- copy the interpreter to .venv\Scripts'
    plan_config         = '- {0}; vocabulary.txt only if missing'
    plan_model          = '- Whisper model: {0}'
    plan_firewall       = '- firewall rules: {0}'
    plan_fw_elevate     = 'yes, in a separate window after one administrator consent (UAC); a refusal does not stop the installation'
    plan_fw_admin       = 'yes (running as administrator)'
    plan_autostart      = '- Task Scheduler task at sign-in: {0}'
    plan_start          = '- start the program: {0}'
    err_both            = 'Use only one of {0} and {1}.'
    err_language        = '-Language must be en or pl.'
    err_key             = '-{0} {1}: unknown key name. Allowed: {2}, or 0xNN.'
    err_key_same        = '-Key and -KeyEn must be different keys ({0}).'
    err_key_pl          = '-{0} {1}: this key is already used as key_pl in config.toml.'
    err_hint            = 'Fix the parameters and run the installer again (the options are listed at the top of scripts\install.ps1 and in README).'
    folder              = '[ClicktoSpeak] folder: {0}'
    py_hint             = 'Python 3.11 (64-bit) is required. Install it from python.org (with the "py launcher" option) or with: winget install -e --id Python.Python.3.11 . You can also pass the interpreter: -Python <folder>\python.exe'
    err_no_file         = 'The file {0} does not exist. {1}'
    err_no_py_launcher  = 'The py launcher was not found. {0}'
    err_no_py311        = 'Python 3.11 was not found ({0}). {1}'
    step1_create        = '[1/8] Creating .venv ({0})'
    err_venv            = 'Could not create the venv. {0}'
    err_venv_not311     = '.venv does not use Python 3.11. Delete the folder {0} and run the installer again. {1}'
    step1_exists        = '[1/8] .venv exists (Python 3.11)'
    step2_cpu           = '[2/8] Installing dependencies without CUDA libraries (CPU only); network: PyPI'
    step2_gpu           = '[2/8] Installing dependencies with CUDA libraries for an NVIDIA card; network: PyPI'
    err_pip             = 'pip install failed (details above). Check the network connection and run the installer again.'
    err_skipvenv        = 'SkipVenv: {0} is missing. Run the installer without -SkipVenv.'
    step12_skip         = '[1/8][2/8] skipped (SkipVenv)'
    err_base_python     = 'Base Python not found: {0} (pyvenv.cfg). Delete .venv and run the installer again.'
    warn_missing        = '{0} is missing (skipping)'
    step3               = '[3/8] Copied the interpreter to .venv\Scripts (ClicktoSpeak.exe, clicktospeak-worker.exe, python.exe, pythonw.exe + DLL)'
    err_no_exe          = '{0} is missing (step 3 did not copy the interpreter). Run the installer again.'
    step4_created       = '[4/8] Created config.toml from config.example.toml'
    step4_exists        = '[4/8] config.toml exists, keeping it'
    step4_set           = '      config.toml: {0} = "{1}"'
    vocab_created       = '      Created vocabulary.txt from vocabulary.example.txt (names vocabulary, edit as needed)'
    vocab_exists        = '      vocabulary.txt exists, keeping it'
    step5_get           = '[5/8] Downloading the Whisper model (huggingface.co)'
    step5_cached        = '[5/8] The Whisper model {0} is already downloaded; nothing to download'
    warn_model          = 'The model was not downloaded (details above). Later: .venv\Scripts\python.exe scripts\download-model.py'
    step5_skip          = '[5/8] Skipped the model download (-NoModel). To download it, before the firewall rules are added: .venv\Scripts\python.exe scripts\download-model.py [model_key]'
    step6               = '[6/8] Firewall rules: Windows asks once for administrator consent (UAC)'
    step6_admin         = '[6/8] Firewall rules (the installer runs as administrator)'
    warn_fw_code        = 'firewall-block.ps1 exited with code {0}'
    warn_fw             = 'Firewall rules were not added ({0}). The installation continues. To add them later, run in PowerShell as administrator: powershell -NoProfile -ExecutionPolicy Bypass -File "{1}"'
    step6_skip          = '[6/8] Skipped the firewall (later, as administrator: powershell -NoProfile -ExecutionPolicy Bypass -File "{0}")'
    step7               = '[7/8] Registering the Task Scheduler task "{0}" (at sign-in of {1}, without administrator rights)'
    step7_skip          = '[7/8] Skipped autostart (later: run the installer again with -Autostart)'
    step8               = '[8/8] Started. A microphone icon appears in the tray (blue = loading the model, green = ready).'
    step8_skip          = '[8/8] Skipped starting the program (NoStart)'
    done                = 'Done.'
    next_title          = 'What next:'
    next_start_task     = '- Start the program later: sign in again, or Start-ScheduledTask -TaskName {0}'
    next_start_exe      = '- Start the program later, in the folder {0}: .venv\Scripts\ClicktoSpeak.exe clicktospeak.py'
    next_dictate        = '- Dictate: hold {0}, speak, release (a short tap locks recording until the next tap); to change the key, open Settings... > Keys in the program.'
    next_dictate_en     = '- {0} does the same but forces English.'
    next_uninstall      = '- Uninstall: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\uninstall.ps1'
}

# --- teksty i odpowiedzi ------------------------------------------------------------------------------------

function Import-InstallerStrings {
    # Tabele {en, pl} z pliku JSON czytanego jawnie jako UTF-8 (PowerShell 5.1 czyta plik bez BOM jako ANSI);
    # $null, gdy pliku nie ma albo jest uszkodzony.
    param([string]$Path)
    try {
        $json = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json
        $result = @{}
        foreach ($lang in @('en', 'pl')) {
            $table = @{}
            foreach ($p in $json.$lang.PSObject.Properties) { $table[$p.Name] = [string]$p.Value }
            $result[$lang] = $table
        }
        return $result
    } catch {
        return $null
    }
}

function TL {
    # Tekst w podanym jezyku: plik tekstow, potem angielski z tego skryptu; dalsze argumenty wypelniaja {0}, {1}...
    param([string]$Lang, [string]$Name)
    $s = $null
    if ($script:Strings -and $script:Strings.ContainsKey($Lang) -and $script:Strings[$Lang].ContainsKey($Name)) {
        $s = $script:Strings[$Lang][$Name]
    }
    if (-not $s) { $s = $BuiltinEn[$Name] }
    if (-not $s) { $s = $Name }
    if ($args.Count -gt 0) { return [string]::Format($s, [object[]]$args) }
    return $s
}

function T {
    # Tekst w jezyku instalatora
    param([string]$Name)
    if ($args.Count -gt 0) { return (TL $script:Lang $Name @args) }
    return (TL $script:Lang $Name)
}

function Set-InstallerLanguage {
    param([string]$Lang)
    $script:Lang = $Lang
    if ($Lang -eq 'pl' -and -not ($script:Strings -and $script:Strings.ContainsKey('pl'))) {
        Write-Host (TL 'en' 'pl_missing')
    }
}

function Test-KeyName {
    param([string]$Name)
    return (($KeyNames -contains $Name) -or ($Name -match '^0x[0-9a-f]{2}$'))
}

function Format-Answer {
    param([string]$Kind, [string]$Value)
    if ($Kind -eq 'yesno') { if ($Value -eq 'y') { return (T 'val_yes') } else { return (T 'val_no') } }
    if ($Kind -eq 'key' -and $Value -eq '') { return 'none' }
    return $Value
}

function Get-KeyLabel {
    # Nazwa klawisza dla czlowieka (np. "Right Ctrl"); klawisze spoza listy tekstow: nazwa z config.toml
    param([string]$Name)
    if ($Name -eq '') { return (T 'val_none') }
    $label = T ('kn_' + $Name)
    if ($label -eq ('kn_' + $Name)) { return $Name }
    return $label
}

function Format-KeySummary {
    # Klawisz w podsumowaniu: etykieta dla czlowieka z nazwa z config.toml w nawiasie, np. "Right Ctrl (right_ctrl)";
    # gdy etykieta to ta sama nazwa (bez rozrozniania wielkosci liter, np. F13) albo jej nie ma: sama nazwa
    param([string]$Name)
    if ($Name -eq '') { return (T 'val_none') }
    $label = Get-KeyLabel $Name
    if ($label -eq $Name) { return $Name }
    return ($label + ' (' + $Name + ')')
}

function Read-InstallerLine {
    # Jedna linia od uzytkownika (tryb liniowy); $null = brak wejscia (wtedy obowiazuje
    # wartosc domyslna). Prompt moze miec kilka linii (lista opcji), ostatnia to wlasciwe pytanie. Testy podmieniaja
    # $script:ReadLine na atrape z odpowiedziami.
    param([string]$Prompt)
    if ($script:ReadLine) { return (& $script:ReadLine $Prompt) }
    Write-Host -NoNewline ($Prompt + ' ')
    try {
        return (Read-Host)
    } catch [System.Management.Automation.PSInvalidOperationException] {
        return $null  # sesja -NonInteractive: Read-Host jest niedostepny
    } catch [System.IO.IOException] {
        return $null
    }
}

function New-Option {
    # Opcja listy: wartosc, napis i slowa, ktore ja wybieraja (male litery; numer dziala zawsze)
    param([string]$Value, [string]$Label, [string[]]$Words = @())
    return @{ Value = $Value; Label = $Label; Words = @($Words) }
}

function Get-MenuLines {
    # Tytul pytania i ponumerowane opcje: pierwsza opcja jest domyslna, ze znacznikiem > i dopiskiem o Enterze ($Hint)
    param([string]$Title, [object[]]$Options, [string]$Hint)
    $lines = @($Title)
    for ($i = 0; $i -lt $Options.Count; $i++) {
        $line = [string]($i + 1) + ') ' + $Options[$i].Label
        if ($i -eq 0) { $lines += ('  > ' + $line + '   ' + $Hint) } else { $lines += ('    ' + $line) }
    }
    return $lines
}

function Format-Menu {
    # Pytanie trybu liniowego jako jeden prompt: lista opcji i wiersz "Choose [1]:"
    param([string]$Title, [object[]]$Options, [string]$Lang, [string]$Hint = '')
    if (-not $Hint) { $Hint = TL $Lang 'enter_default' }
    $lines = @(Get-MenuLines -Title $Title -Options $Options -Hint $Hint) + @(TL $Lang 'choose' 1)
    return ($lines -join "`n")
}

function Resolve-MenuKey {
    # Czysta logika wyboru jednym klawiszem. $Key = nazwa klawisza (System.ConsoleKey: Enter, UpArrow, DownArrow,
    # D2, NumPad2...), $Char = znak klawisza, $Index = opcja pod znacznikiem > (0 = pierwsza, domyslna).
    # Wynik @{Action = 'select' | 'move' | 'wait'; Index = n}: Enter wybiera opcje pod znacznikiem; cyfra 1-9 z zakresu
    # wybiera od razu; litera wybiera, gdy jest jednoliterowym slowem dokladnie jednej opcji; strzalki przesuwaja
    # znacznik (bez zawijania); wszystko inne (cyfra spoza zakresu, inny klawisz) = dalsze czekanie.
    param([string]$Key, [string]$Char, [object[]]$Options, [int]$Index = 0)
    if ($Key -eq 'Enter') { return @{ Action = 'select'; Index = $Index } }
    if ($Key -eq 'UpArrow') { return @{ Action = 'move'; Index = [Math]::Max(0, $Index - 1) } }
    if ($Key -eq 'DownArrow') { return @{ Action = 'move'; Index = [Math]::Min($Options.Count - 1, $Index + 1) } }
    $digit = ''
    if ($Char -match '^[1-9]$') { $digit = $Char } elseif ($Key -match '^(?:D|NumPad)([1-9])$') { $digit = $Matches[1] }
    if ($digit) {
        $n = [int]$digit
        if ($n -le $Options.Count) { return @{ Action = 'select'; Index = $n - 1 } }
        return @{ Action = 'wait'; Index = $Index }
    }
    $c = $Char.ToLowerInvariant()
    if ($c.Length -eq 1 -and $c.Trim()) {
        $hits = @()
        for ($i = 0; $i -lt $Options.Count; $i++) { if (@($Options[$i].Words) -contains $c) { $hits += $i } }
        if ($hits.Count -eq 1) { return @{ Action = 'select'; Index = $hits[0] } }
    }
    return @{ Action = 'wait'; Index = $Index }
}

function Test-KeyInput {
    # Czy pytania z lista czytaja jeden klawisz: nie z -LineInput, nie przy przekierowanym wejsciu ani w hoscie bez
    # konsoli (np. ISE); wynik prawdziwej konsoli jest zapamietany. Testy: atrapa $script:ReadKey = tryb klawisza,
    # sama atrapa $script:ReadLine = tryb liniowy.
    if ($script:LineInput) { return $false }
    if ($script:ReadKey) { return $true }
    if ($script:ReadLine) { return $false }
    if ($null -eq $script:KeyInput) {
        $script:KeyInput = $false
        try {
            if ($Host.Name -eq 'ConsoleHost' -and [Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
                $null = [Console]::KeyAvailable  # bez konsoli: InvalidOperationException
                $script:KeyInput = $true
            }
        } catch {
            $script:KeyInput = $false
        }
    }
    return [bool]$script:KeyInput
}

function Read-MenuKey {
    # Jeden klawisz bez Entera i bez echa: @{Key = nazwa ConsoleKey; Char = znak}; $null = odczyt niemozliwy (wtedy
    # tryb liniowy). Czekanie w petli z krotkim Start-Sleep, zeby Ctrl+C przerywal instalator jak przy Read-Host.
    if ($script:ReadKey) { return (& $script:ReadKey) }
    try {
        while (-not [Console]::KeyAvailable) { Start-Sleep -Milliseconds 40 }
        $k = [Console]::ReadKey($true)
        return @{ Key = [string]$k.Key; Char = [string]$k.KeyChar }
    } catch [System.InvalidOperationException] {
        return $null
    } catch [System.IO.IOException] {
        return $null
    }
}

function Get-MenuView {
    # Polozenie opcji w konsoli do przerysowania znacznika > w miejscu: wiersz kazdej opcji liczony wstecz od wiersza
    # pytania (kursor stoi za promptem). $null = przerysowanie niemozliwe (atrapa, przekierowane wyjscie, linia
    # dluzsza niz szerokosc okna, lista wyjechala poza bufor); wtedy strzalki nie dzialaja.
    param([string[]]$OptionLines)
    if ($script:ReadKey) { return $null }
    try {
        $width = [Console]::BufferWidth
        $row = [Console]::CursorTop
        $col = [Console]::CursorLeft
        if ($width -le 0 -or $col -ge $width - 1) { return $null }
        foreach ($l in $OptionLines) { if ($l.Length -ge $width) { return $null } }
        $first = $row - $OptionLines.Count
        if ($first -lt 0) { return $null }
        $rows = @()
        for ($i = 0; $i -lt $OptionLines.Count; $i++) { $rows += ($first + $i) }
        return @{ Rows = $rows; Row = $row; Col = $col; Width = $width; HintLen = 0 }
    } catch {
        return $null
    }
}

function Move-MenuMarker {
    # Przenosi znak > (kolumna 2) z wiersza opcji $From do $To i wraca kursorem za prompt (i podpowiedz)
    param($View, [int]$From, [int]$To)
    if ($null -eq $View) { return }
    try {
        [Console]::SetCursorPosition(2, $View.Rows[$From])
        [Console]::Write(' ')
        [Console]::SetCursorPosition(2, $View.Rows[$To])
        [Console]::Write('>')
        [Console]::SetCursorPosition($View.Col + $View.HintLen, $View.Row)
    } catch {
        return
    }
}

function Clear-KeyHint {
    # Usuwa podpowiedz z wiersza pytania przed wypisaniem wyboru; $true = usunieta (albo jej nie bylo)
    param($View, [bool]$Hinted)
    if (-not $Hinted) { return $true }
    if ($null -eq $View) { return $false }
    try {
        [Console]::SetCursorPosition($View.Col, $View.Row)
        [Console]::Write(' ' * $View.HintLen)
        [Console]::SetCursorPosition($View.Col, $View.Row)
        return $true
    } catch {
        return $false
    }
}

function Read-SelectKey {
    # Wybor jednym klawiszem (logika: Resolve-MenuKey). Wypisuje liste i wiersz pytania, a po wyborze dopisuje w tym
    # wierszu numer i opcje, np. "Press Enter or a number [1]: 2  Polski" (czytelny zapis sesji). Inny klawisz: raz
    # krotka podpowiedz w tej samej linii; to nie jest bledna odpowiedz liczona do limitu, wiec przypadkowy klawisz
    # nigdy nie wybiera opcji domyslnej (bezpiecznik: po 200 klawiszach bez wyboru opcja domyslna z informacja).
    # Strzalki dzialaja tylko, gdy znacznik da sie przerysowac w miejscu (Get-MenuView). Wynik @{Value = ...};
    # $null = odczyt klawisza niemozliwy (wtedy Read-Select pyta liniowo).
    param([object[]]$Options, [string[]]$MenuLines, [string]$Prompt, [string]$KeyHint, [string]$Lang)
    foreach ($l in $MenuLines) { Write-Host $l }
    Write-Host -NoNewline ($Prompt + ' ')
    $optionLines = @($MenuLines | Select-Object -Last $Options.Count)
    $view = Get-MenuView -OptionLines $optionLines
    $arrows = [bool]$script:ReadKey -or ($null -ne $view)
    $index = 0
    $hinted = $false
    for ($n = 0; $n -lt 200; $n++) {
        $k = Read-MenuKey
        if ($null -eq $k) {
            Write-Host ''
            return $null
        }
        $key = [string]$k.Key
        if (-not $arrows -and ($key -eq 'UpArrow' -or $key -eq 'DownArrow')) { $key = '' }
        $r = Resolve-MenuKey -Key $key -Char ([string]$k.Char) -Options $Options -Index $index
        if ($r.Action -eq 'select') {
            $sep = ''
            if (-not (Clear-KeyHint -View $view -Hinted $hinted)) { $sep = ' ' }
            Write-Host ($sep + [string]($r.Index + 1) + '  ' + $Options[$r.Index].Label)
            return @{ Value = $Options[$r.Index].Value }
        }
        if ($r.Action -eq 'move') {
            if ($r.Index -ne $index) {
                Move-MenuMarker -View $view -From $index -To $r.Index
                $index = $r.Index
            }
            continue
        }
        if (-not $hinted -and ($null -eq $view -or $view.Col + $KeyHint.Length -lt $view.Width - 1)) {
            Write-Host -NoNewline $KeyHint
            $hinted = $true
            if ($null -ne $view) { $view.HintLen = $KeyHint.Length }
        }
    }
    Write-Host ''
    Write-Host ('  ' + (TL $Lang 'invalid_default' $Options[0].Label))
    return @{ Value = $Options[0].Value }
}

function Read-Select {
    # Wybor z listy. Tryb klawisza (Test-KeyInput, do 9 opcji): Read-SelectKey, bez Entera po numerze. Tryb liniowy
    # (-LineInput, wejscie bez konsoli, blad odczytu klawisza, ponad 9 opcji): Enter = pierwsza (domyslna) opcja,
    # numer, albo slowo / pierwsza litera opcji, bez rozrozniania wielkosci liter; bledna odpowiedz = jedno zdanie
    # i ponowne pytanie (sam wiersz "Choose [1]:"); po 3 blednych opcja domyslna z informacja.
    # -Hint: dopisek przy opcji domyslnej; -KeyHint: podpowiedz trybu klawisza.
    param([string]$Title, [object[]]$Options, [string]$Lang = '', [string]$Invalid = '', [string]$Hint = '',
        [string]$KeyHint = '')
    if (-not $Lang) { $Lang = $script:Lang }
    if (-not $Invalid) { $Invalid = TL $Lang 'select_invalid' $Options.Count }
    if (-not $Hint) { $Hint = TL $Lang 'enter_default' }
    if (-not $KeyHint) { $KeyHint = TL $Lang 'key_hint' $Options.Count }
    $prompt = Format-Menu -Title $Title -Options $Options -Lang $Lang -Hint $Hint
    if ((Test-KeyInput) -and $Options.Count -le 9) {
        $lines = Get-MenuLines -Title $Title -Options $Options -Hint $Hint
        $picked = Read-SelectKey -Options $Options -MenuLines $lines -Prompt (TL $Lang 'choose_key' 1) -KeyHint $KeyHint `
            -Lang $Lang
        if ($null -ne $picked) { return $picked.Value }
        $script:KeyInput = $false  # odczyt klawisza niemozliwy: to i dalsze pytania liniowo (lista juz jest na ekranie)
        $prompt = TL $Lang 'choose' 1
    }
    $bad = 0
    while ($bad -lt 3) {
        $raw = Read-InstallerLine $prompt
        $prompt = TL $Lang 'choose' 1
        if ($null -eq $raw) { return $Options[0].Value }
        $answer = ([string]$raw).Trim().ToLowerInvariant()
        if ($answer -eq '') { return $Options[0].Value }
        $n = 0
        if ([int]::TryParse($answer, [ref]$n) -and $n -ge 1 -and $n -le $Options.Count) { return $Options[$n - 1].Value }
        foreach ($o in $Options) { if (@($o.Words) -contains $answer) { return $o.Value } }
        $bad++
        Write-Host ('  ' + $Invalid)
    }
    Write-Host ('  ' + (TL $Lang 'invalid_default' $Options[0].Label))
    return $Options[0].Value
}

function Read-YesNo {
    # Pytanie tak/nie jako lista: 1) Yes  2) No (domyslna opcja pierwsza)
    param([string]$Title, [bool]$Default = $true)
    $y = New-Option 'y' (T 'opt_yes') @('y', 'yes', 't', 'tak')
    $n = New-Option 'n' (T 'opt_no') @('n', 'no', 'nie')
    $opts = @($y, $n)
    if (-not $Default) { $opts = @($n, $y) }
    return ((Read-Select -Title $Title -Options $opts) -eq 'y')
}

function Start-Question {
    # Pusta linia przed pytaniem i tytul z licznikiem, np. "[2/3] Start ClicktoSpeak automatically ...?";
    # $script:QuestionTotal = liczba pytan tej sesji (Get-InstallChoices), $script:QuestionNo = numer ostatniego.
    param([string]$Title)
    $script:QuestionNo++
    Write-Host ''
    return ('[' + $script:QuestionNo + '/' + $script:QuestionTotal + '] ' + $Title)
}

# --- ustawienia z config.toml (proste klucze "nazwa = wartosc" w sekcji) -------------------------------------

function Read-TomlValue {
    param([string]$Text, [string]$Section, [string]$Name)
    $inSection = $false
    foreach ($line in ($Text -split "`r?`n")) {
        if ($line -match '^\s*\[([^\]]+)\]') { $inSection = ($Matches[1].Trim() -eq $Section); continue }
        if ($inSection -and $line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(?:"([^"]*)"|''([^'']*)'')')) {
            return ([string]$Matches[1] + [string]$Matches[2])
        }
    }
    return $null
}

function Set-TomlValue {
    # Zmienia jedna wartosc tekstowa w sekcji, reszta pliku (komentarze, kolejnosc, konce linii) bez zmian;
    # brak klucza = nowa linia pod naglowkiem sekcji, brak sekcji = sekcja na koncu pliku.
    param([string]$Text, [string]$Section, [string]$Name, [string]$Value)
    $nl = "`n"
    if ($Text.Contains("`r`n")) { $nl = "`r`n" }
    $lines = New-Object System.Collections.ArrayList
    foreach ($l in ($Text -split "`r?`n")) { [void]$lines.Add($l) }
    $quoted = '"' + $Value + '"'
    $header = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^\s*\[([^\]]+)\]') {
            if ($header -ge 0) { break }
            if ($Matches[1].Trim() -eq $Section) { $header = $i }
            continue
        }
        if ($header -ge 0 -and $lines[$i] -match ('^(\s*' + [regex]::Escape($Name) + '\s*=\s*)("[^"]*"|''[^'']*'')(\s*)(#.*)?$')) {
            $line = $Matches[1] + $quoted
            if ($Matches[4]) {
                $pad = [Math]::Max(1, $Matches[2].Length + $Matches[3].Length - $quoted.Length)
                $line = $line + (' ' * $pad) + $Matches[4]
            }
            $lines[$i] = $line
            return ($lines -join $nl)
        }
    }
    if ($header -ge 0) {
        $lines.Insert($header + 1, $Name + ' = ' + $quoted)
        return ($lines -join $nl)
    }
    $tail = ''
    if ($Text -and -not $Text.EndsWith("`n")) { $tail = $nl }
    return ($Text + $tail + $nl + '[' + $Section + ']' + $nl + $Name + ' = ' + $quoted + $nl)
}

function Get-CurrentSettings {
    # Wartosci domyslne pytan: z istniejacego config.toml ($Text), a bez niego wartosci nowej instalacji
    param([string]$Text)
    $c = @{ Exists = $false; Language = $DefaultUiLanguage; Key = $DefaultKey; KeyEn = ''; KeyPl = ''; Model = $DefaultModel }
    if (-not $Text) { return $c }
    $c.Exists = $true
    $lang = Read-TomlValue -Text $Text -Section 'ui' -Name 'language'
    if ($lang -and @('en', 'pl') -contains $lang.Trim().ToLowerInvariant()) { $c.Language = $lang.Trim().ToLowerInvariant() }
    foreach ($f in @(@('key', 'Key'), @('key_en', 'KeyEn'), @('key_pl', 'KeyPl'))) {
        $v = Read-TomlValue -Text $Text -Section 'hotkey' -Name $f[0]
        if ($null -ne $v) { $c[$f[1]] = $v.Trim().ToLowerInvariant() }
    }
    $m = Read-TomlValue -Text $Text -Section 'model' -Name 'default'
    if ($m) { $c.Model = $m.Trim() }
    return $c
}

function Get-ConfigChanges {
    # Klucze config.toml do zmiany: tylko te, ktorych wybrana wartosc rozni sie od obecnej; [ui] language i lzejszy
    # model dla CPU ([model] default) tylko w nowo utworzonym pliku (istniejaca konfiguracja ma juz swoje).
    param([string]$Text, [hashtable]$Choice, [bool]$IsNew)
    $cur = Get-CurrentSettings -Text $Text
    $out = New-Object System.Collections.ArrayList
    if ($Choice.Key -ne $cur.Key) { [void]$out.Add(@('hotkey', 'key', $Choice.Key)) }
    if ($Choice.KeyEn -ne $cur.KeyEn) { [void]$out.Add(@('hotkey', 'key_en', $Choice.KeyEn)) }
    if ($IsNew -and $Choice.Language -ne $cur.Language) { [void]$out.Add(@('ui', 'language', $Choice.Language)) }
    if ($IsNew -and $Choice.CpuModel -and $Choice.Model -ne $cur.Model) { [void]$out.Add(@('model', 'default', $Choice.Model)) }
    return , $out
}

# --- urzadzenie i model -------------------------------------------------------------------------------------

function Get-VideoAdapterNames {
    try {
        return @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction Stop | ForEach-Object { [string]$_.Name })
    } catch {
        return $null
    }
}

function Get-DeviceGuess {
    # @{Device = gpu|cpu; Sure = czy wykrycie jest pewne; Name = nazwa karty NVIDIA}; $null = nie udalo sie sprawdzic
    param($AdapterNames)
    if ($null -eq $AdapterNames) { return @{ Device = 'gpu'; Sure = $false; Name = '' } }
    $nv = @($AdapterNames | Where-Object { [string]$_ -match 'NVIDIA' })
    if ($nv.Count -gt 0) { return @{ Device = 'gpu'; Sure = $true; Name = [string]$nv[0] } }
    return @{ Device = 'cpu'; Sure = $true; Name = '' }
}

function Get-ModelSizeText {
    param([string]$ModelKey)
    $gb = ''
    if ($ModelKey -eq 'large-v3') { $gb = '3' } elseif ($ModelKey -eq 'large-v3-turbo') { $gb = '1.5' }
    if (-not $gb) { return (T 'size_unknown') }
    if ($script:Lang -eq 'pl') { $gb = $gb.Replace('.', ',') }
    return (T 'size_gb' $gb)
}

function Test-ModelCached {
    # Czy model jest juz w pamieci podrecznej (wtedy instalator go nie pobiera); bez .venv\Scripts\python.exe: nie wiadomo,
    # czyli $false (pobranie i tak niczego nie powtarza, download-model.py sprawdza to samo)
    param([string]$PyExe, [string]$ModelKey)
    if (-not $PyExe -or -not (Test-Path $PyExe)) { return $false }
    try {
        & $PyExe -c $ModelProbe $Base $ModelKey | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Get-ModelText {
    # Model w podsumowaniu i planie (-DryRun): pobierany w trakcie instalacji / juz pobrany / bez pobierania (-NoModel)
    param([hashtable]$Choice, [bool]$Cached)
    if (-not $Choice.DownloadModel) { return (T 'val_model_skip' $Choice.Model) }
    if ($Cached) { return (T 'val_model_cached' $Choice.Model) }
    return (T 'val_model_now' $Choice.Model (Get-ModelSizeText $Choice.Model))
}

function Get-ModelInfo {
    # Jedna linia informacji o modelu przed podsumowaniem (zamiast pytania o model)
    param([hashtable]$Choice, [bool]$Cached)
    if (-not $Choice.DownloadModel) { return (T 'model_info_skip' $Choice.Model) }
    if ($Cached) { return (T 'model_info_cached' $Choice.Model) }
    return (T 'model_info' $Choice.Model (Get-ModelSizeText $Choice.Model))
}

# --- dialog -------------------------------------------------------------------------------------------------

function Test-Administrator {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        return (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

function Get-SystemState {
    # Stan systemu dla pytan: czy zadanie autostartu i reguly zapory juz sa, czy skrypt ma uprawnienia administratora
    param([bool]$CheckTask = $true, [bool]$CheckFirewall = $true)
    $s = @{ TaskExists = $false; FirewallExists = $false; IsAdmin = (Test-Administrator) }
    if ($CheckTask) {
        try { $s.TaskExists = [bool](Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) } catch { $s.TaskExists = $false }
    }
    if ($CheckFirewall) {
        try {
            $s.FirewallExists = [bool](Get-NetFirewallRule -DisplayName 'ClicktoSpeak*' -ErrorAction SilentlyContinue)
        } catch {
            $s.FirewallExists = $false
        }
    }
    return $s
}

function Get-InstallChoices {
    # Wszystkie pytania naraz. $P = podane parametry (podany = bez pytania), $Current = Get-CurrentSettings,
    # $Device = Get-DeviceGuess, $Interactive = czy wolno pytac (inaczej parametry i wartosci domyslne),
    # $System = Get-SystemState (istniejace zadanie i reguly, uprawnienia administratora).
    # Sam Enter na kazde pytanie = zalecana instalacja; w trybie bez pytan autostart i zapora tylko z parametru.
    # O model i klawisze dialog nie pyta (model: pobierany, chyba ze -NoModel; klawisze: wzorzec albo config.toml).
    param([hashtable]$P, [hashtable]$Current, [hashtable]$Device, [bool]$Interactive, [hashtable]$System = @{})
    $c = @{}

    # pytania, ktore padna w tej sesji (licznik "[n/N]" przy tytule liczy tylko je)
    $ask = @{
        Language  = $Interactive -and -not $P.ContainsKey('Language')
        Device    = $Interactive -and -not ($P.ContainsKey('CpuOnly') -or $P.ContainsKey('Gpu') -or $Device.Sure)
        Autostart = $Interactive -and -not ($P.ContainsKey('NoTask') -or $P.ContainsKey('NoAutostart') -or $P.ContainsKey('Autostart'))
        Firewall  = $Interactive -and -not ($P.ContainsKey('Firewall') -or $P.ContainsKey('NoFirewall'))
    }
    $script:QuestionNo = 0
    $script:QuestionTotal = @($ask.Values | Where-Object { $_ }).Count

    # 1. jezyk (pierwsze pytanie, dwujezyczne; obecny jezyk na gorze listy)
    if ($P.ContainsKey('Language')) {
        $c.Language = $P.Language
    } elseif ($ask.Language) {
        $def = $Current.Language
        $en = New-Option 'en' 'English' @('en', 'e', 'eng', 'english', 'angielski')
        $pl = New-Option 'pl' 'Polski' @('pl', 'p', 'pol', 'polski', 'polish')
        $opts = @($en, $pl)
        if ($def -eq 'pl') { $opts = @($pl, $en) }
        $c.Language = Read-Select -Title (Start-Question (TL 'pl' 'q_language')) -Options $opts -Lang $def -Invalid (TL 'pl' 'lang_invalid') `
            -Hint (TL 'pl' 'enter_default_both') -KeyHint (TL 'pl' 'lang_key_hint')
    } else {
        $c.Language = $Current.Language
    }
    Set-InstallerLanguage $c.Language
    if (-not $Interactive) {
        Write-Host (T 'noninteractive')
    } elseif (Test-KeyInput) {
        Write-Host (T 'intro')
    } else {
        Write-Host (T 'intro_line')
    }

    # 2. urzadzenie: wykrycie, pytanie tylko przy niepewnym wyniku (wykryta opcja domyslna)
    if ($P.ContainsKey('CpuOnly')) {
        $c.Device = 'cpu'
    } elseif ($P.ContainsKey('Gpu')) {
        $c.Device = 'gpu'
    } elseif ($Device.Sure) {
        $c.Device = $Device.Device
        if ($Device.Device -eq 'gpu') { Write-Host (T 'device_gpu_found' $Device.Name) } else { Write-Host (T 'device_cpu_found') }
    } elseif ($ask.Device) {
        $gpu = New-Option 'gpu' (T 'val_gpu') @('gpu', 'g', 'cuda', 'nvidia', 'karta')
        $cpu = New-Option 'cpu' (T 'val_cpu') @('cpu', 'c', 'procesor')
        $opts = @($gpu, $cpu)
        if ($Device.Device -eq 'cpu') { $opts = @($cpu, $gpu) }
        $title = (Start-Question (T 'q_device')) + "`n" + (T 'device_unsure')
        $c.Device = Read-Select -Title $title -Options $opts
    } else {
        $c.Device = $Device.Device
    }

    # model: bez pytania, pobierany zawsze w trakcie instalacji, chyba ze -NoModel (informacja przed podsumowaniem).
    # CPU w nowej instalacji: lzejszy [model] default_cpu zamiast large-v3 (program na CPU i tak wybiera turbo, a 3 GB
    # pobierane na prozno to glowny koszt instalacji bez karty NVIDIA); CpuModel = ten model trafi do nowego
    # config.toml jako [model] default. -Model i istniejacy config.toml (jego [model] default) wygrywaja.
    $c.Model = $Current.Model
    $c.CpuModel = $false
    if ($P.ContainsKey('Model')) {
        $c.Model = $P.Model
    } elseif ($c.Device -eq 'cpu' -and -not $Current.Exists -and $DefaultModelCpu) {
        $c.Model = $DefaultModelCpu
        $c.CpuModel = $true
    }
    $c.DownloadModel = -not $P.ContainsKey('NoModel')

    # klawisze: bez pytania; nowa instalacja = wartosci z wzorca, istniejacy config.toml bez zmian, -Key / -KeyEn
    # dla automatow (zmiana w programie: Settings... > Keys)
    $takenByOthers = @()
    if ($Current.KeyPl) { $takenByOthers += $Current.KeyPl }
    $defKey = $DefaultKey
    if ($Current.Exists) { $defKey = $Current.Key }
    if ($P.ContainsKey('Key')) { $defKey = $P.Key }
    if ($P.ContainsKey('KeyEn')) {
        $defKeyEn = $P.KeyEn
    } else {
        $defKeyEn = $DefaultKeyEn
        if ($Current.Exists) { $defKeyEn = $Current.KeyEn }
        if ($defKeyEn -eq $defKey -or $takenByOthers -contains $defKeyEn) { $defKeyEn = '' }
    }
    $c.Key = $defKey
    $c.KeyEn = $defKeyEn

    # 3. i 4. autostart i zapora: w dialogu Enter = tak; bez pytan tylko z parametru (-Autostart, -Firewall)
    if ($P.ContainsKey('NoTask') -or $P.ContainsKey('NoAutostart')) {
        $c.Autostart = $false
    } elseif ($P.ContainsKey('Autostart')) {
        $c.Autostart = $true
    } elseif ($ask.Autostart) {
        $title = Start-Question (T 'q_autostart')
        if ($System.TaskExists) { $title = $title + "`n" + (T 'state_on') }
        $c.Autostart = Read-YesNo -Title $title -Default $true
    } else {
        $c.Autostart = $false
    }
    if ($P.ContainsKey('Firewall')) {
        $c.Firewall = $true
    } elseif ($P.ContainsKey('NoFirewall')) {
        $c.Firewall = $false
    } elseif ($ask.Firewall) {
        $title = Start-Question (T 'q_firewall')
        if (-not $System.IsAdmin) { $title = $title + "`n" + (T 'fw_admin_note') }
        if ($System.FirewallExists) { $title = $title + "`n" + (T 'state_on') }
        $c.Firewall = Read-YesNo -Title $title -Default $true
    } else {
        $c.Firewall = $false
    }
    return $c
}

function Get-ConfigSummary {
    param([hashtable]$Choice, [string]$CfgPath)
    if (-not (Test-Path $CfgPath)) { return (T 'val_config_new') }
    $changes = Get-ConfigChanges -Text ([IO.File]::ReadAllText($CfgPath, [Text.Encoding]::UTF8)) -Choice $Choice -IsNew $false
    if ($changes.Count -eq 0) { return (T 'val_config_same') }
    $names = @($changes | ForEach-Object { $_[1] + ' = ' + (Format-Answer 'key' $_[2]) })
    return (T 'val_config_change' ($names -join ', '))
}

function Show-InstallSummary {
    # Linia o modelu (zamiast pytania), pusta linia, tabela wyborow i zdanie o klawiszu dyktowania
    param([hashtable]$Choice, [string]$ConfigLine, [string]$Folder, [bool]$IsAdmin = $false, [bool]$ModelCached = $false)
    $model = Get-ModelText -Choice $Choice -Cached $ModelCached
    $firewall = T 'val_no'
    if ($Choice.Firewall) { if ($IsAdmin) { $firewall = T 'val_yes' } else { $firewall = T 'val_firewall_yes' } }
    $rows = @(
        @((T 'lbl_language'), (T ('val_lang_' + $Choice.Language))),
        @((T 'lbl_key'), (Format-KeySummary $Choice.Key)),
        @((T 'lbl_key_en'), (Format-KeySummary $Choice.KeyEn)),
        @((T 'lbl_device'), (T ('val_' + $Choice.Device))),
        @((T 'lbl_model'), $model),
        @((T 'lbl_autostart'), $(if ($Choice.Autostart) { T 'val_yes' } else { T 'val_no' })),
        @((T 'lbl_firewall'), $firewall),
        @((T 'lbl_folder'), $Folder),
        @((T 'lbl_config'), $ConfigLine)
    )
    Write-Host (Get-ModelInfo -Choice $Choice -Cached $ModelCached)
    Write-Host ''
    Write-Host (T 'summary_title')
    foreach ($r in $rows) { Write-Host ('  {0,-22} {1}' -f ($r[0] + ':'), $r[1]) }
    if ($Choice.Key) { Write-Host ('  ' + (T 'keys_note' (Get-KeyLabel $Choice.Key))) }
}

function Get-InstallPlan {
    # Plan krokow dla -DryRun (te same decyzje co instalacja); bez administratora zapora = krok z jedna zgoda UAC
    param([hashtable]$Choice, [string]$ConfigLine, [bool]$SkipVenv, [bool]$NoStart, [bool]$IsAdmin,
        [bool]$ModelCached = $false)
    $lines = @()
    $deps = T 'plan_deps_gpu'
    if ($Choice.Device -eq 'cpu') { $deps = T 'plan_deps_cpu' }
    if ($SkipVenv) { $lines += (T 'plan_venv_skip') } else { $lines += (T 'plan_venv' $deps) }
    $lines += (T 'plan_copy')
    $lines += (T 'plan_config' $ConfigLine)
    $lines += (T 'plan_model' (Get-ModelText -Choice $Choice -Cached $ModelCached))
    $planFw = T 'val_no'
    if ($Choice.Firewall) { if ($IsAdmin) { $planFw = T 'plan_fw_admin' } else { $planFw = T 'plan_fw_elevate' } }
    $lines += (T 'plan_firewall' $planFw)
    $lines += (T 'plan_autostart' (Format-Answer 'yesno' $(if ($Choice.Autostart) { 'y' } else { 'n' })))
    $lines += (T 'plan_start' (Format-Answer 'yesno' $(if ($NoStart) { 'n' } else { 'y' })))
    return $lines
}

function Confirm-Install {
    # Jedno potwierdzenie przed instalacja (1) Yes = Enter); w trybie bez pytan zawsze tak
    param([bool]$Interactive)
    if (-not $Interactive) { return $true }
    Write-Host ''
    return (Read-YesNo -Title (T 'q_proceed') -Default $true)
}

function Test-InteractiveSession {
    # Bez konsoli, z przekierowanym wejsciem albo w powershell -NonInteractive pytac nie mozna
    try {
        if (-not [Environment]::UserInteractive) { return $false }
        if ([Console]::IsInputRedirected) { return $false }
        foreach ($a in [Environment]::GetCommandLineArgs()) { if ($a -match '^-noni') { return $false } }
        return $true
    } catch {
        return $false
    }
}

function Stop-Usage {
    param([string]$Message)
    Write-Host $Message -ForegroundColor Red
    Write-Host (T 'err_hint')
    exit 2
}

$script:ReadLine = $null
$script:ReadKey = $null
$script:KeyInput = $null
$script:LineInput = [bool]$LineInput
$script:QuestionNo = 0
$script:QuestionTotal = 0
$script:Strings = Import-InstallerStrings (Join-Path $ScriptDir 'install.strings.json')
$script:Lang = 'en'

# Wczytanie kropka (". scripts\install.ps1", testy dialogu) daje same funkcje, bez instalacji
if ($MyInvocation.InvocationName -eq '.') { return }

$prevOutputEncoding = $null
try {
    $prevOutputEncoding = [Console]::OutputEncoding
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
} catch {
    $prevOutputEncoding = $null  # bez konsoli: nic do ustawienia
}
try {

# --- parametry: sprawdzenie przed pytaniami (kod wyjscia 2) --------------------------------------------------
$P = @{}
if ($Language) {
    $lang = $Language.Trim().ToLowerInvariant()
    if (@('en', 'pl') -notcontains $lang) { Stop-Usage ((TL 'en' 'err_language') + ' / -Language: en albo pl.') }
    $P.Language = $lang
    Set-InstallerLanguage $lang
}
foreach ($n in @('CpuOnly', 'Gpu', 'DownloadModel', 'NoModel', 'Autostart', 'NoAutostart', 'NoTask', 'Firewall', 'NoFirewall')) {
    if ((Get-Variable -Name $n -ValueOnly).IsPresent) { $P[$n] = $true }
}
if ($Model) { $P.Model = $Model.Trim() }
if ($DownloadModel -and $NoModel) { Stop-Usage (T 'err_both' '-DownloadModel' '-NoModel') }
if ($CpuOnly -and $Gpu) { Stop-Usage (T 'err_both' '-CpuOnly' '-Gpu') }
if ($Firewall -and $NoFirewall) { Stop-Usage (T 'err_both' '-Firewall' '-NoFirewall') }
if ($Autostart -and $NoAutostart) { Stop-Usage (T 'err_both' '-Autostart' '-NoAutostart') }

$Cfg = Join-Path $Base 'config.toml'
$cfgExisting = $null
if (Test-Path $Cfg) { $cfgExisting = [IO.File]::ReadAllText($Cfg, [Text.Encoding]::UTF8) }
$Current = Get-CurrentSettings -Text $cfgExisting

foreach ($pair in @(@('Key', $Key), @('KeyEn', $KeyEn))) {
    if (-not $pair[1]) { continue }
    $v = $pair[1].Trim().ToLowerInvariant()
    if ($pair[0] -eq 'KeyEn' -and $v -eq 'none') { $P.KeyEn = ''; continue }
    if (-not (Test-KeyName $v)) { Stop-Usage (T 'err_key' $pair[0] $v ($KeyNames -join ', ')) }
    if ($Current.KeyPl -and $v -eq $Current.KeyPl) { Stop-Usage (T 'err_key_pl' $pair[0] $v) }
    $P[$pair[0]] = $v
}
if ($P.ContainsKey('Key') -and $P.ContainsKey('KeyEn') -and $P.Key -eq $P.KeyEn) { Stop-Usage (T 'err_key_same' $P.Key) }

# --- pytania (nic jeszcze nie jest zmieniane; Ctrl+C tutaj niczego nie zostawia) -------------------------------
$interactive = (-not ($Yes -or $NonInteractive)) -and (Test-InteractiveSession)
Write-Host (T 'title')
Write-Host (T 'folder' $Base)
$deviceGuess = @{ Device = 'gpu'; Sure = $true; Name = '' }
if (-not ($P.ContainsKey('CpuOnly') -or $P.ContainsKey('Gpu'))) { $deviceGuess = Get-DeviceGuess (Get-VideoAdapterNames) }
# stan zadania i regul sprawdzany tylko, gdy padnie pytanie (Get-NetFirewallRule trwa chwile)
$askTask = $interactive -and -not ($Autostart -or $NoAutostart -or $NoTask)
$askFw = $interactive -and -not ($Firewall -or $NoFirewall)
$System = Get-SystemState -CheckTask $askTask -CheckFirewall $askFw
$IsAdmin = [bool]$System.IsAdmin
$Choice = Get-InstallChoices -P $P -Current $Current -Device $deviceGuess -Interactive $interactive -System $System
$configLine = Get-ConfigSummary -Choice $Choice -CfgPath $Cfg
# ponowne uruchomienie z gotowym .venv: model juz w pamieci podrecznej nie jest pobierany drugi raz
$modelCached = $Choice.DownloadModel -and (Test-ModelCached -PyExe $Py -ModelKey $Choice.Model)
Show-InstallSummary -Choice $Choice -ConfigLine $configLine -Folder $Base -IsAdmin $IsAdmin -ModelCached $modelCached

if ($DryRun) {
    Write-Host ''
    Write-Host (T 'dryrun_title')
    foreach ($line in (Get-InstallPlan -Choice $Choice -ConfigLine $configLine -SkipVenv ([bool]$SkipVenv) `
            -NoStart ([bool]$NoStart) -IsAdmin $IsAdmin -ModelCached $modelCached)) {
        Write-Host $line
    }
    exit 0
}
if (-not (Confirm-Install $interactive)) {
    Write-Host (T 'cancelled')
    exit 0
}

# Od tej chwili instalacja bez pytan, wedlug wyborow
$CpuOnly = [switch]($Choice.Device -eq 'cpu')
$DownloadModel = [switch]$Choice.DownloadModel
$Firewall = [switch]$Choice.Firewall
$Autostart = [switch]$Choice.Autostart
$PyHint = T 'py_hint'
Write-Host ''

if (-not $SkipVenv) {
    if (-not (Test-Path $Py)) {
        if ($Python) {
            if (-not (Test-Path $Python)) { throw (T 'err_no_file' $Python $PyHint) }
            $PyCmd = $Python
            $PyArgs = @()
        } else {
            if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw (T 'err_no_py_launcher' $PyHint) }
            $PyCmd = 'py'
            $PyArgs = @('-3.11')
        }
        & $PyCmd @PyArgs -c $Check311
        if ($LASTEXITCODE -ne 0) { throw (T 'err_no_py311' "$PyCmd $PyArgs" $PyHint) }
        Write-Host (T 'step1_create' "$PyCmd $PyArgs")
        & $PyCmd @PyArgs -m venv $Venv
        if ($LASTEXITCODE -ne 0) { throw (T 'err_venv' $PyHint) }
    } else {
        & $Py -c $Check311
        if ($LASTEXITCODE -ne 0) { throw (T 'err_venv_not311' $Venv $PyHint) }
        Write-Host (T 'step1_exists')
    }
    $Req = @('-r', (Join-Path $Base 'requirements.txt'))
    if ($CpuOnly) {
        Write-Host (T 'step2_cpu')
    } else {
        $Req += @('-r', (Join-Path $Base 'requirements-gpu.txt'))
        Write-Host (T 'step2_gpu')
    }
    & $Py -m pip install --disable-pip-version-check --quiet --upgrade pip
    & $Py -m pip install --disable-pip-version-check @Req -c (Join-Path $Base 'requirements.lock.txt')
    if ($LASTEXITCODE -ne 0) { throw (T 'err_pip') }
} else {
    if (-not (Test-Path $Py)) { throw (T 'err_skipvenv' $Py) }
    Write-Host (T 'step12_skip')
}

# --- prawdziwy interpreter w .venv\Scripts (uklad jak w virtualenv) --------------------------------------
# Standardowy venv na Windows wstawia do Scripts\ tylko male launchery (python.exe/pythonw.exe), ktore
# uruchamiaja bazowy interpreter jako proces potomny; multiprocessing dodatkowo omija launcher i startuje
# bazowy python.exe wprost. Dla nas to problem: obrazem procesu bylby wspolny Python311\python.exe, wiec
# regula zapory "po programie" objelaby wszystkie narzedzia z tego Pythona albo zadne. Dlatego kopiujemy
# tu prawdziwe python.exe/pythonw.exe wraz z DLL-ami (tak robi PyPA virtualenv) i tworzymy dwa nazwane
# obrazy: ClicktoSpeak.exe (proces glowny, tray) i clicktospeak-worker.exe (proces modelu).
# Po aktualizacji bazowego Pythona 3.11.x uruchom install.ps1 ponownie, zeby odswiezyc kopie.
$Scripts = Join-Path $Venv 'Scripts'
$cfgLine = Get-Content -Encoding UTF8 (Join-Path $Venv 'pyvenv.cfg') | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
$BaseHome = ($cfgLine -replace '^\s*home\s*=\s*', '').Trim()
if (-not (Test-Path (Join-Path $BaseHome 'python.exe'))) { throw (T 'err_base_python' $BaseHome) }
$pyDll = Get-ChildItem -Path $BaseHome -Filter 'python3*.dll' | Select-Object -ExpandProperty Name
$toCopy = @('python.exe', 'pythonw.exe', 'vcruntime140.dll', 'vcruntime140_1.dll') + $pyDll
foreach ($f in $toCopy) {
    $src = Join-Path $BaseHome $f
    if (Test-Path $src) { Copy-Item -Force $src (Join-Path $Scripts $f) } else { Write-Warning (T 'warn_missing' $src) }
}
Copy-Item -Force (Join-Path $BaseHome 'pythonw.exe') (Join-Path $Scripts 'ClicktoSpeak.exe')
Copy-Item -Force (Join-Path $BaseHome 'pythonw.exe') (Join-Path $Scripts 'clicktospeak-worker.exe')
Write-Host (T 'step3')
$exe = Join-Path $Scripts 'ClicktoSpeak.exe'
$main = Join-Path $Base 'clicktospeak.py'
if (-not (Test-Path $exe)) { throw (T 'err_no_exe' $exe) }

# --- pliki uzytkownika: tworzone z wzorcow tylko wtedy, gdy ich nie ma (nigdy nie nadpisujemy w calosci) ------
$cfgIsNew = $false
if (-not (Test-Path $Cfg)) {
    Copy-Item (Join-Path $Base 'config.example.toml') $Cfg
    $cfgIsNew = $true
    Write-Host (T 'step4_created')
} else {
    Write-Host (T 'step4_exists')
}
# wybrane w dialogu klucze: tylko te, ktorych wartosc jest inna niz w pliku (lista byla w podsumowaniu)
$cfgText = [IO.File]::ReadAllText($Cfg, [Text.Encoding]::UTF8)
$cfgChanges = Get-ConfigChanges -Text $cfgText -Choice $Choice -IsNew $cfgIsNew
if ($cfgChanges.Count -gt 0) {
    foreach ($ch in $cfgChanges) {
        $cfgText = Set-TomlValue -Text $cfgText -Section $ch[0] -Name $ch[1] -Value $ch[2]
        Write-Host (T 'step4_set' ('[' + $ch[0] + '] ' + $ch[1]) $ch[2])
    }
    [IO.File]::WriteAllText($Cfg, $cfgText, (New-Object System.Text.UTF8Encoding $false))
}
$Vocab = Join-Path $Base 'vocabulary.txt'
if (-not (Test-Path $Vocab)) {
    Copy-Item (Join-Path $Base 'vocabulary.example.txt') $Vocab
    Write-Host (T 'vocab_created')
} else {
    Write-Host (T 'vocab_exists')
}
New-Item -ItemType Directory -Force -Path (Join-Path $Base 'logs') | Out-Null

# --- model Whisper (zawsze, chyba ze -NoModel; juz pobrany model nie jest pobierany drugi raz) -------------------
$getModel = [bool]$DownloadModel
if ($getModel -and (Test-ModelCached -PyExe $Py -ModelKey $Choice.Model)) {
    Write-Host (T 'step5_cached' $Choice.Model)
} elseif ($getModel) {
    # model wybrany przed podsumowaniem (takze lzejszy dla CPU) i jezyk instalatora dla komunikatow skryptu
    $dlArgs = @((Join-Path $Base 'scripts\download-model.py'), $Choice.Model, '--language', $Choice.Language)
    Write-Host (T 'step5_get')
    & $Py @dlArgs
    if ($LASTEXITCODE -ne 0) { Write-Warning (T 'warn_model') }
} else {
    Write-Host (T 'step5_skip')
}

# --- zapora (opcjonalnie, wymaga administratora) ------------------------------------------------------------
# Bez uprawnien administratora: sam ten krok w osobnym oknie po jednej zgodzie UAC. Odmowa zgody albo blad nie
# przerywa instalacji: ostrzezenie z poleceniem na pozniej i dalsze kroki. Nic nie czeka na zgode w trybie -Yes
# bez -Firewall (tam zapora jest wylaczona, chyba ze podano ja jawnie).
# Pelna sciezka takze w podpowiedziach "dodaj pozniej": nowe okno administratora startuje w innym katalogu,
# wiec polecenie ze sciezka wzgledna by w nim nie zadzialalo.
$fw = Join-Path $Base 'scripts\firewall-block.ps1'
if ($Firewall) {
    $ps = Join-Path $PSHOME 'powershell.exe'
    try {
        if ($IsAdmin) {
            Write-Host (T 'step6_admin')
            & $ps -NoProfile -ExecutionPolicy Bypass -File $fw -Language $Choice.Language
            $fwCode = $LASTEXITCODE
        } else {
            Write-Host (T 'step6')
            # Start-Process w PowerShell 5.1 skleja ArgumentList spacjami bez cudzyslowow, wiec sciezke skryptu (moze
            # miec spacje) ujmujemy w cudzyslow jako osobny argument; poza nia doklejany jest tylko jezyk komunikatow
            # skryptu (-Language en|pl, bez spacji).
            $fwArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $fw + '"'), '-Language', $Choice.Language)
            $proc = Start-Process -FilePath $ps -ArgumentList $fwArgs -Verb RunAs -Wait -PassThru
            $fwCode = $proc.ExitCode
        }
        if ($fwCode -ne 0) { Write-Warning (T 'warn_fw' (T 'warn_fw_code' $fwCode) $fw) }
    } catch {
        Write-Warning (T 'warn_fw' $_.Exception.Message $fw)
    }
} else {
    Write-Host (T 'step6_skip' $fw)
}

# --- autostart (opcjonalnie) --------------------------------------------------------------------------------
$taskRegistered = $false
if ($Autostart -and -not $NoTask) {
    Write-Host (T 'step7' $TaskName $User)
    # Akcja uruchamia ClicktoSpeak.exe (kopia pythonw.exe, bez konsoli) wprost, bez posrednika w VBScript
    # (VBScript jest wycofywany z Windows, a antywirusy traktuja ukryty skrypt w autostarcie jako podejrzany).
    # Harmonogram widzi sam proces programu, wiec RestartCount reaguje na jego kod wyjscia.
    $action = New-ScheduledTaskAction -Execute $exe -Argument ('"' + $main + '"') -WorkingDirectory $Base
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
    $trigger.Delay = 'PT15S'
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
    # Priorytet 4 = zwykly. Domyslny priorytet zadan Harmonogramu (7) uruchamia program i proces modelu
    # ponizej zwyklego: na zajetym komputerze model wczytywal sie wtedy kilka minut zamiast kilkunastu sekund.
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -StartWhenAvailable `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew -Priority 4
    $desc = 'ClicktoSpeak - lokalne dyktowanie push-to-talk (offline Whisper). Katalog: ' + $Base
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
        -Description $desc -Force | Out-Null
    $taskRegistered = $true
} else {
    Write-Host (T 'step7_skip')
}

if (-not $NoStart) {
    if ($taskRegistered) {
        Start-ScheduledTask -TaskName $TaskName
    } else {
        Start-Process -FilePath $exe -ArgumentList @(('"' + $main + '"')) -WorkingDirectory $Base
    }
    Write-Host (T 'step8')
} else {
    Write-Host (T 'step8_skip')
}
Write-Host (T 'done')

# --- co dalej -----------------------------------------------------------------------------------------------
Write-Host ''
Write-Host (T 'next_title')
if ($taskRegistered) { Write-Host (T 'next_start_task' $TaskName) } else { Write-Host (T 'next_start_exe' $Base) }
if ($Choice.Key) { Write-Host (T 'next_dictate' (Get-KeyLabel $Choice.Key)) }
if ($Choice.KeyEn) { Write-Host (T 'next_dictate_en' (Get-KeyLabel $Choice.KeyEn)) }
Write-Host (T 'next_uninstall')

} finally {
    if ($null -ne $prevOutputEncoding) {
        try { [Console]::OutputEncoding = $prevOutputEncoding } catch { $prevOutputEncoding = $null }
    }
}
