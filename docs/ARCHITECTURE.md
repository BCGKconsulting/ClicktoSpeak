# Architektura ClicktoSpeak

Dokument dla osób, które zmieniają kod, także bez dostępu do Windowsa, GPU i mikrofonu. Opisuje stan gałęzi
`main`. Źródłem prawdy jest kod: przy rozbieżności wygrywa kod, a dokument trzeba poprawić.
Ścieżki plików są zapisane z `/` (na Windows separator to `\`); bez zmian zostają tylko nazwy obiektów systemu
(np. mutex `Local\ClicktoSpeak.SingleInstance`).

Spis: 0. Mapa plików · 1. Procesy i wątki · 2. Protokół · 3. Tor transkrypcji · 4. Podgląd na żywo ·
5. Konfiguracja · 6. Prywatność · 7. Testy.

---

## 0. Mapa plików

| plik | rola |
|---|---|
| `clicktospeak.py` | proces główny: `main()` (CLI i start), `App` (Tk, tray, klawisz, okna, kolejka zdarzeń), `WorkerManager` (proces modelu) |
| `cts_i18n.py` | teksty interfejsu EN/PL: `STRINGS`, `t(klucz, **pola)`, `setup` (język wybierany raz przy starcie); czytelne nazwy klawiszy `key_label` (nazwy z `config.toml`, kody `"0xNN"` przez `VK_LABELS`/`VK_TEXTS`, klawisze OEM zależne od układu jako „OEM key 0xNN”) — jedyne źródło nazw dla traya, panelu, okna „Jak używać”, podpowiedzi powitalnej i logu |
| `cts_worker.py` | proces modelu: `main()` (pętla poleceń), tor transkrypcji `_transcribe`, tryb kawałków `_chunk_scan`/`_transcribe_chunks`, podgląd `_partial`, `_drain` |
| `cts_live.py` | tryb kawałków po stronie procesu głównego, bez Tk: `ChunkSession`, `normalize_mode`/`live_mode`, `SAMPLE_RATE` |
| `cts_config.py` | `DEFAULTS`, `load_config`, `load_state`/`save_state`, `load_vocabulary`, `hotkey_names`/`hotkey_map`, `normalize_other_delay`, `resolve_model_dir`, `cpu_model` |
| `cts_audio.py` | `Recorder`: mikrofon (sounddevice) do RAM, `snapshot()` i `samples()` dla podglądu (snapshot jest prefiksem wyniku `stop()`) |
| `cts_window.py` | `ResultWindow` (wynik), `LiveWindow` (podgląd bez aktywacji) |
| `cts_hotkey.py` | `PushToTalkHook`: hook `WH_KEYBOARD_LL` w osobnym wątku; `set_keys` przepina klawisze bez zdejmowania hooka |
| `cts_help.py` | pierwsze kroki: dane okna „How to use / Jak używać” (`help_info`, bez Tk; nazwy klawiszy z `key_label`), jednorazowa podpowiedź po pierwszym starcie (`first_run_tip`; decyzja `tip_already_shown`/`should_show_first_run_tip`, znacznik `first_run_tip_shown` w `state.json`) i cienki widok `HelpWindow` (niemodalny, jeden naraz, `refresh()` po zmianie klawiszy) |
| `cts_clipboard.py` | schowek z flagami prywatności (`set_text`) |
| `cts_paste.py` | quick add: Ctrl+V do aktywnego okna (`paste_to_foreground`) |
| `cts_watchdog.py` | strażnik procesu modelu, bez Tk: `Watchdog` (limit czekania na wynik, restarty), `parse_seconds`, `hang_limit` |
| `cts_idle.py` | zwalnianie karty po bezczynności, bez Tk: `IdleUnloader`, etykiety podmenu |
| `cts_logs.py` | rotacja `logs/worker.log` i `logs/worker-hang.log` (1 MB, kopie `.1`, `.2`) |
| `cts_micguard.py` | pilnowanie głośności mikrofonu: logika `MicGuard`/`MicGuardThread` + warstwa Windows (ctypes, Core Audio) |
| `cts_mediapause.py` | pauza multimediów przy zajętym mikrofonie i (osobno) gdy inna aplikacja zaczyna grać: logika `MediaPauseCore`/`MediaPause`/`PlaybackTracker` + warstwa Windows (sesje nagrywania i poziomy sesji odtwarzania WASAPI w ctypes, sesje multimediów przez PyWinRT) |
| `cts_settings.py`, `cts_settings_window.py` | panel „Ustawienia…”: logika `SettingsModel` i `KeysModel` (zakładka „Klawisze”, bez Tk) i cienki widok Tk |
| `cts_correct.py` | korekta AI: `Corrector`, backendy `LlamaCppBackend`, `OllamaBackend`, `AnthropicBackend`, `merge_correction` |
| `scripts/` | tylko Windows: instalacja (`install.ps1` z dialogiem: język, urządzenie tylko przy niepewnym wykryciu, autostart, zapora, podsumowanie i potwierdzenie; teksty EN/PL w `install.strings.json`; flagi i `-Yes` bez pytań), pobranie modelu Whisper (`download-model.py`), korekta (`install-correction.ps1`, pobieranie z sumą kontrolną `download.py`), zapora (`firewall-block.ps1`), deinstalacja (`uninstall.ps1`) |
| `bench/` | testy jakości i czasu na prawdziwym modelu i sprzęcie (lokalnie, GPU, mikrofon) |
| `tests/` | pytest bez GPU (atrapy) |
| `tools/hygiene/scan.py`, `.githooks/` | skan prywatności przed commitem (`--public` dokłada wzorce dla kopii publicznej: ogólne i z lokalnego `local_patterns.txt` właściciela) |
| `tools/public/export.py`, `tools/public/exclude.txt` | kopia repo do publikacji (bez plików z `exclude.txt`, sprawdzana skanem `--public`) |
| `config.example.toml`, `vocabulary.example.txt` | wzorce konfiguracji i słownika (prawdziwych nie ma w repo) |

---

## 1. Model procesów

```
 proces główny (clicktospeak.py, pythonw / ClicktoSpeak.exe)                proces modelu (cts_worker.main)
 ┌───────────────────────────────────────────────────────────┐            ┌──────────────────────────────┐
 │ wątek Tk (mainloop):  App._pump co 50 ms ← self.events    │            │ pętla main(): _drain → cmd    │
 │   App._tick co 1 s, App._live_tick co tick_seconds        │            │   transcribe → _transcribe    │
 │ wątek pystray (icon.run_detached): menu → events ("ui")   │  Pipe      │   partial    → _partial       │
 │ wątek cts-hook (WH_KEYBOARD_LL) → events ("key")          │ ◄────────► │   quit       → koniec         │
 │ wątek audio (sounddevice callback) → Recorder._frames     │ (nazwany   │ model Whisper (CTranslate2)   │
 │ wątek cts-worker-sender: _send_q → conn.send              │  potok)    │ opcjonalnie korektor GGUF     │
 │ wątek cts-worker-reader: conn.recv → events ("worker")    │            └──────────────────────────────┘
 └───────────────────────────────────────────────────────────┘
```

### 1.1. Proces główny (`clicktospeak.py`)
- Na samej górze modułu (przed importami bibliotek) pętla `for` po parach nazwa–wartość ustawia zmienne offline (`HF_HUB_OFFLINE`, `HF_HUB_DISABLE_TELEMETRY`,
  `TRANSFORMERS_OFFLINE`, `DO_NOT_TRACK`) przez `os.environ.setdefault`, zanim cokolwiek zaimportuje biblioteki HF.
- `main()` → `C.load_config()`, `C.load_state()`, `cts_i18n.setup` (język interfejsu: `ui_language` ze `state.json`,
  potem `[ui] language`, w końcu `en`; zmiana działa po restarcie), tryby diagnostyczne (`--selftest`,
  `--transcribe-file`, `--record`) albo `acquire_single_instance()` (mutex `Local\ClicktoSpeak.SingleInstance`)
  i `App(cfg, state).run()`.
- `App.__init__`: ukryte `tk.Tk()`, okna `cts_window.ResultWindow` (wynik, Kopiuj / Kopiuj i zamknij, Esc,
  Ctrl+Enter) i `cts_window.LiveWindow` (podgląd bez aktywacji: `WS_EX_NOACTIVATE`, `SW_SHOWNOACTIVATE`),
  `cts_audio.Recorder` (16 kHz mono float32 w RAM), `WorkerManager`, `cts_watchdog.Watchdog`,
  `cts_idle.IdleUnloader`, `cts_micguard.MicGuardThread`, `cts_mediapause.MediaPause`, `cts_hotkey.PushToTalkHook`.
- **Pilnowanie głośności mikrofonu** (`cts_micguard`): własny wątek odpytuje poziom domyślnego mikrofonu co ok. 0,3 s
  i podnosi go do celu (`mic_guard_level`), gdy spadł poniżej; śledzi zmianę domyślnego mikrofonu. Działa niezależnie
  od procesu modelu. Log: tylko poziomy, najwyżej raz na sekundę.
- **Pauza multimediów** (`cts_mediapause`): własny wątek sprawdza aktywne sesje nagrywania WASAPI (kto trzyma
  mikrofon, z pominięciem `media_pause_ignored_apps`) i pauzuje systemowe sesje multimediów pasujące do
  `media_pause_sources`; po zwolnieniu mikrofonu (2 s ciszy) wznawia tylko to, co sam zapauzował. App zgłasza własne
  nagrywanie (`dictation_started`/`dictation_stopped`), które liczy się tylko przy `media_pause_dictation`. Bez
  pakietów PyWinRT `available()` zwraca fałsz, a pozycje menu są nieaktywne z powodem w podpisie. `App.quit`
  zatrzymuje wątek, który wznawia to, co zapauzował. Drugi, niezależny wyzwalacz (`media_pause_other`, domyślnie
  wyłączony): `PlaybackTracker` rozpoznaje nowe źródło B (druga sesja multimediów w „playing” bez przerwy przez
  `[audio] media_pause_other_delay`, domyślnie 0,3 s, najmniej 0,2 s, albo proces bez sesji z niezerowym poziomem
  sesji wyjściowej WASAPI przez 2 s), automat pauzuje źródła grające wcześniej
  i wznawia je 1,5 s po końcu B. Oba wyzwalacze dzielą rejestr własnych pauz (`paused` i `other_paused`): źródło
  wraca, gdy nie trzyma go żaden. Wybór źródeł do pauzy (`_earlier_targets`) idzie po sesjach: dwie grające sesje
  tej samej aplikacji są pauzowane obie, a rejestr trzyma aplikację raz. Dwie karty jednej przeglądarki w jednej
  sesji systemowej to dla programu jedno źródło (poza zasięgiem). Obieg co
  `POLL_S` (0,3 s); tylko gdy kandydat na B gra krócej niż próg (`MediaPauseCore.confirming()`), co `CONFIRM_POLL_S`
  (0,1 s), więc pauza A przychodzi ok. 0,3–0,6 s od startu B, bez dodatkowych wywołań poza potwierdzaniem.
  Płynne wyciszanie (`[audio] media_pause_fade`, domyślnie włączone; `fade` w `MediaPauseCore`): przy pierwszym
  odczycie, w którym kandydat na B gra (`PlaybackTracker.candidates`), automat ścisza głośność sesji aplikacji A
  (`WasapiVolume`, ISimpleAudioVolume w ctypes) do zera w `FADE_OUT_S` (0,4 s, kroki co `FADE_STEP_S`); pauza po
  progu i po ściszeniu, a `FADE_RESTORE_AFTER_PAUSE_S` po pauzie głośność wraca do zapisanej. Fałszywy alarm
  (kandydat ucichł przed progiem): powrót w `FADE_IN_S` bez pauzy. Wznowienie (oba wyzwalacze): A rusza z zerem
  i wraca w `FADE_IN_S`. Pauza przy mikrofonie zostaje natychmiastowa (ściszanie przed nią przedłużyłoby muzykę
  w trakcie rozmowy). Dopasowanie sesji multimediów do sesji wyjściowej: `_same_app` (nazwa procesu w AUMID), tylko
  gdy pasuje dokładnie jeden proces, a jego sesje mają tę samą głośność; inaczej bez wyciszania. Wartość sprzed
  ściszenia: najpierw zapis trwały (`persist` -> `App._save_fade_volumes` -> `state["media_pause_fade_saved"]`),
  kasowany po przywróceniu; zapis bez trwającego ściszania (awaria, poprzednie uruchomienie) przywraca
  `_recover_volumes` (co `FADE_RECOVER_S`, tylko gdy jest ciszej niż zapis). Głośność inna niż nasz ostatni krok
  (o więcej niż `VOLUME_EPS`) = zmiana użytkownika: zostaje jego. Wątek woła `fade_tick()` między obiegami, gdy
  `fading()`; `state.json` zapisują dwa wątki (główny i wątek pauzy), więc `cts_config.save_state` ma blokadę.
- **Bezczynność** (`App._idle_tick` co `cts_idle.CHECK_SECONDS`): po `unload_after_minutes` bez dyktowania (nigdy
  w trakcie nagrywania, przetwarzania ani podglądu) ta sama ścieżka co „Zwolnij GPU”; `idle.touch` przy każdym
  nagraniu, wyniku i świeżo załadowanym modelu.
- **Jedna kolejka zdarzeń** `App.events` (`queue.Queue`) zbiera wszystko z innych wątków jako krotki
  `(rodzaj, dane)`: `("key", ("press"|"release", czas, vk))`, `("worker", słownik)`, `("ui", funkcja)`.
  Obsługuje ją wyłącznie wątek Tk w `App._pump` → `App._dispatch` (Tk nie jest wielowątkowe).
- **Hook klawiatury** (`cts_hotkey.PushToTalkHook`): własny wątek z pętlą `GetMessageW`; połyka tylko
  skonfigurowane klawisze, ignoruje autorepeat i zdarzenia wstrzyknięte (`LLKHF_INJECTED`). Czas zdarzenia
  pochodzi z wątku hooka, nie z obsługi w Tk (otwarcie mikrofonu trwa 0,1–0,2 s i zjadałoby okno stuknięcia).
  Zasada pary naciśnięcie–puszczenie: system widzi albo oba zdarzenia klawisza, albo żadne. Hook połyka puszczenie
  tylko po połkniętym naciśnięciu (zbiór `_down`); puszczenie klawisza, którego naciśnięcie przeszło do systemu,
  zawsze przechodzi dalej i nie rusza nagrywania, więc klawisz dodany do listy w trakcie trzymania działa dopiero
  od następnego naciśnięcia. Do systemu nic nie jest wstrzykiwane. Klawiszem dyktowania może być każdy klawisz
  oprócz Esc, także zwykły klawisz do pisania (wtedy przestaje on działać w innych programach).
  Zmiana klawiszy w panelu (`App.set_hotkeys`) podmienia zbiór kodów w działającym hooku (`set_keys`), zapisuje
  wybór w `state["hotkeys"]` i odświeża wiersz klawiszy w trayu, okno „Jak używać” i podpowiedź powitalną; w trakcie
  nagrywania zmiana jest odrzucana (puszczenie zdjętego klawisza nie dotarłoby do programu). Na czas okna
  przechwycenia („Naciśnij klawisz…”) `App.suspend_hotkeys` zawiesza połykanie.
- **Pierwsze kroki** (`cts_help`): okno „How to use / Jak używać” (Narzędzia → „How to use…”, także z okna
  „O programie”) budowane z bieżących klawiszy; po pierwszym starcie, gdy model jest gotowy (`ready`), jeden dymek
  z podpowiedzią (`App._first_run_tip`), potem znacznik `first_run_tip_shown` w `state.json`.
- **Klawisz** (`App._on_key`): naciśnięcie → `_start_recording`; puszczenie po czasie krótszym niż
  `[hotkey] tap_lock_seconds` → blokada nagrywania (kolejne stuknięcie kończy); dłużej → `_stop_and_transcribe`.
  `App._tick` kończy nagranie po `max_recording_seconds`.
- **Wynik** (`App._show_result`): schowek z flagami prywatności (`cts_clipboard.set_text`), historia
  w RAM (`deque`, `[ui] history_size`), okno wyniku albo quick add (`cts_paste.paste_to_foreground`: Ctrl+V
  przez `SendInput`). Ostrzeżenie o niezgodności języka (`mismatch`) zawsze pokazuje okno.
- **Ikona** (`App._refresh_icon`, `_icon_state`): kolory `COLORS`, pulsowanie przy przetwarzaniu
  (`PULSE_*`); menu przebudowywane tylko przy zmianie podpisu stanu. `_allow_windows_shutdown` dopisuje obsługę
  `WM_QUERYENDSESSION`/`WM_ENDSESSION`, żeby tray nie blokował zamykania Windows.

### 1.2. `WorkerManager` (proces główny)
- `__init__`: `mp.get_context("spawn")`; jeśli obok interpretera jest `clicktospeak-worker.exe`, `mp.set_executable`
  na niego (proces modelu widoczny pod własną nazwą, reguła zapory po programie, bez ucieczki do bazowego
  `python.exe`), inaczej ostrzeżenie w logu.
- `start(model_key, correction_on_start)`: `Pipe()`, `Process(target=cts_worker.main, args=(child, wcfg), daemon=True)`,
  wątki `_reader` i `_sender`. Słownik `wcfg` to jedyna droga ustawień do procesu modelu (§5).
- `correction(enabled)`: komenda `correction` (przełącznik „Korekta AI” ładuje albo zwalnia lokalny model korekty bez
  restartu procesu); `correction_loaded` pamięta stan zażądany, żeby wysyłać komendę tylko przy rozjeździe.
- `_sender`: wątek wysyłki z `_send_q` — potok Windows blokuje nadawcę, dopóki odbiorca nie odczyta, więc wysyłka
  z wątku Tk zamroziłaby interfejs. Błąd wysyłki → zdarzenie `send_failed`.
- `_reader`: `conn.recv()` w pętli, każdemu zdarzeniu dopisuje `_pid`; po `EOFError`/`OSError` → `exited`.
- `stop()`: `quit` do kolejki, `join(2)`, `terminate()`; modelu na GPU nie zwalniamy w procesie (destruktor
  CTranslate2 bywa niestabilny), tylko kończymy proces — to jest „Zwolnij GPU”.
- `state`: `off | loading | ready | error`, `info`: model, urządzenie, typ obliczeń.

### 1.3. Stan procesu modelu po stronie `App`
- App ignoruje zdarzenia z innym `_pid` niż bieżący proces (`App._on_worker`) — po „Zwolnij GPU” czy zmianie
  modelu stare zdarzenia, w tym `exited`, nie zmieniają stanu.
- `_ready_pids`: procesy, które przysłały `ready`. `exited` procesu spoza tego zbioru = nieudany start
  (`_start_failures += 1`); `MAX_START_FAILURES = 2` nieudanych startów z rzędu i program przestaje próbować sam
  (`App._start_worker`, okienko z błędem). `ready` zeruje licznik.
- `_fatal_pids`: procesy, które zgłosiły `error` z `fatal: True`; ich `exited` jest oczekiwane (bez komunikatu
  „zakończył się nieoczekiwanie” i bez automatycznego restartu).
- **Teksty dla użytkownika z procesu modelu**: proces modelu nie zna języka interfejsu, więc okno błędu składa tekst
  w procesie głównym (`worker_error_text`): `error` z `error_kind: "load_failed"` → „Cannot load the model / Nie
  mogę załadować modelu” ze szczegółem `detail`; inne `error` → błąd transkrypcji z surowym `message`. Brak modelu
  na dysku wykrywa już proces główny (`C.resolve_model_dir` w `WorkerManager.start`) z tekstem z `cts_i18n`.
  Niepowodzenie korekty (`correction` z `error`): App cofa przełącznik i pokazuje zdanie z rady dla `error_kind`
  (`correction_error_text`); przy dyktowaniu opis w oknie wyniku (`correction_error_short`). Logi zostają po polsku.
- **Strażnik** (`cts_watchdog.Watchdog`, `App.watch`): pamięta każde wysłane `transcribe` razem z audio. Gdy wynik
  nie przychodzi w `hang_limit` = max(`watchdog_seconds`, 3 × długość audio; na CPU 4 ×, z korektą +
  `CORRECTION_EXTRA_SECONDS`), App restartuje proces modelu i wysyła czekające nagrania jeszcze raz; po
  `MAX_RESTARTS_PER_RECORDING` restartach na tym samym nagraniu — okienko z błędem. `watchdog_seconds = 0` wyłącza
  restarty. Proces modelu przy zawieszeniu zapisuje stos (`faulthandler`, `hang_dump`) do `logs/worker-hang.log`
  (bez treści, rotacja `cts_logs.rotate_if_large`).
- Kolejka nagrań `App.pending` — krotki `(audio, język)`, czekają na gotowy model (`_flush_pending`) — i licznik
  `App.inflight` (wysłane bez wyniku).

### 1.4. Proces modelu (`cts_worker.py`)
- `main(conn, cfg)`: zmienne offline (`OFFLINE_ENV`, ustawiane tu ponownie, bo proces startuje od zera), log
  `logs/worker.log` (`_setup_logging`, rotacja `cts_logs`, także dla `cts.correct`), wartości z `cfg` do `SPLIT`,
  `FILTER`, `CHUNKS` i `HANG`, `_preload_cuda_dlls` (cuBLAS/cuDNN z pakietów `nvidia-*` po pełnej ścieżce; bez
  pakietów — nic), `_load_with_fallback`, zdarzenie `ready`, `_startup_correction` (wstępne ładowanie korektora,
  gdy `correction_on_start` i model na CUDA).
- **Urządzenie** (`_devices`): `device = "auto"` → `["cuda", "cpu"]`, gdy `_cuda_usable` (wczytany cuBLAS i co
  najmniej jedna karta według `ctranslate2.get_cuda_device_count`), inaczej samo `["cpu"]` — bez nieudanej próby CUDA
  na komputerze bez karty NVIDIA; jawne `cpu` = tylko CPU; jawne inne = ono, potem CPU. Przed CPU `_use_cpu_model`
  podmienia model na lżejszy (`cpu_model` z `C.cpu_model`: `[model] default_cpu`, tylko przy `auto`, modelu domyślnym
  i lżejszym modelu w cache).
- **Typ obliczeń** (`_load_device`, `_compute_types`): `compute_type_* = "auto"` → kolejne typy z
  `AUTO_COMPUTE_TYPES` (CUDA: `int8_float16`, `float16`, `int8`, `float32`; CPU: `int8`, `float32`), następny tylko
  przy błędzie z `CTYPE_RETRY_MARKERS`; jawna wartość albo lista = dokładnie ona. Rozgrzewka 1 s ciszy w
  `_load_model`, żeby błąd cuBLAS wyszedł przy starcie, nie przy pierwszym dyktowaniu. Wątki CPU: `cpu_threads`
  (`0` = połowa wątków logicznych).
- Pętla: `_drain(conn, conn.recv())` zbiera wszystko z potoku (§2.3), polecenia wykonywane po kolei.
- Błąd CUDA w trakcie transkrypcji (`_is_cuda_error`, `CUDA_ERROR_MARKERS`) → `fallback`, przeładowanie na CPU,
  ponowienie tego samego polecenia. Inny błąd → `error` (`fatal: False`).
- Koniec: `os._exit(0)` (pomija destruktory CUDA).

---

## 2. Protokół (`multiprocessing.Pipe`, słowniki)

Zasada: polecenie ma `cmd`, odpowiedź ma `event`; stare pola zostają (kompatybilność). Audio to `numpy.float32`
16 kHz w polu `audio`.

### 2.1. Polecenia (proces główny → proces modelu)
| `cmd` | pola | nadawca | obsługa |
|---|---|---|---|
| `transcribe` | `language` (`auto`/`pl`/`en`), `allowed` (lista), `correction` (`{"enabled", "cloud"}`), `audio` **albo** `file` (ścieżka; tylko CLI); po sesji kawałków także `CHUNK_FIELDS`: `chunks_text`, `audio_seconds_total`, `detected`, `language_probability`, `forced_language`, `session`, `last_language`, `t_release` (wtedy `audio` = ogon) | `WorkerManager.transcribe` | `_handle_transcribe` → `_transcribe` albo, z `chunks_text`, `_transcribe_chunks` |
| `partial` | `seq`, `session`, `base` (próbki od początku nagrania), `audio` (bufor od `base`), `language` (`None` = wykryj), `allowed` | `WorkerManager.partial` | `_partial` (tryb `draft`) |
| `chunk_scan` | `session`, `seq`, `base`, `audio` (bufor od `base`), `language`, `allowed` | `WorkerManager.chunk_scan` | `_chunk_scan` (tryb `chunks`) |
| `correction` | `enabled` | `WorkerManager.correction` | ładuje albo zamyka lokalny korektor |
| `quit` | — | `WorkerManager.stop` | koniec pętli, zamknięcie korektora |

### 2.2. Zdarzenia (proces modelu → proces główny; `_pid` dopisuje `_reader`)
| `event` | pola | kiedy |
|---|---|---|
| `ready` | `model`, `device` (`cuda`/`cpu`), `compute_type`, `load_seconds`, `pid` | model załadowany |
| `fallback` | `message` | CUDA zawiodła (przy ładowaniu lub transkrypcji), przejście na CPU |
| `error` | `fatal` (bool), `message` (dla logu); przy nieudanym ładowaniu także `error_kind: "load_failed"` i `detail` (szczegół do okna błędu w języku interfejsu) | `fatal: True` — model się nie załaduje (import, ładowanie); `False` — błąd jednej transkrypcji |
| `result` | `text`, `language`, `language_probability`, `seconds`, `audio_seconds` (audio **po** `_trim_tail`), `forced_language` (język skorygowany względem detektora), `mismatch` (język, na który brzmi nagranie przy wymuszonym, albo `None`), `corrected` (tekst po korekcie albo `None`), `correction` (`{"applied", "text", "backend", "seconds", "reason", "change"}`, przy niepowodzeniu także `error_kind`, albo `None`), `device`; po sesji kawałków także `chunks` (liczba), `tail_skipped` (powód pominięcia ogona albo `None`) i `t_release` (bez zmian, do pomiaru) | po `transcribe` |
| `partial` | `seq`, `session`, `committed`, `committed_until` (`base` + miejsce zatwierdzenia albo `None`), `tail`, `language`, `seconds`; opcjonalnie `suspect: True` albo `error` | po `partial` |
| `chunk` | `session`, `seq`, `base`, `text` (`None` = kawałek niezamknięty, `""` = zamknięty bez mowy albo cichy), `until`; przy zamknięciu z modelem także `language`, `language_locked`, `language_probability`, `forced_language`, `seconds`, `audio_seconds`; opcjonalnie `dropped: True` (wyrzucony w `_drain`) albo `error` | po `chunk_scan` |
| `correction` | `enabled`, `seconds`, `error` (albo `None`); przy błędzie `error_kind` (rodzaj niepowodzenia z `cts_correct.error_kind`, np. `not_installed`, `no_model`, `vram`, `no_key`, `other`: proces główny pokazuje zamiast `error` zrozumiałe zdanie z `cts_i18n`); opcjonalnie `skipped: True` (nic do zrobienia) | po `correction` i po starcie z `correction_on_start` |

Zdarzenia tworzone w procesie głównym (nie przez potok):
- `exited` (`exitcode`, `_pid`) — `_reader` po zamknięciu potoku;
- `send_failed` (`msg` = niewysłane polecenie, `_pid`) — `_sender`. App ustawia `worker.state = "error"`; dla
  `chunk_scan` przerywa sesję kawałków (`_chunks_abort`); dla `transcribe` zmniejsza `inflight` i wkłada nagranie na
  początek `pending` jako `(audio, język, pola CHUNK_FIELDS | None)` — ponowiony ogon zachowuje kawałki, ale poziom
  „tło” sesji (w procesie modelu) ginie z restartem. Niewysłany `partial` niczego nie zmienia.

### 2.3. Kolejka poleceń w procesie modelu (`_drain`)
- Z kilku `partial` zostaje ostatni (dopisany na koniec); gdy czeka `transcribe` albo `quit`, wszystkie `partial`
  wypadają. Pozostałe polecenia zachowują kolejność — `quit` nie wyprzedza czekającej transkrypcji.
- Z `chunk_scan` zostaje najnowszy, o ile stoi za ostatnim `transcribe`/`quit` (dopisany na koniec); każdy wyrzucony
  dostaje od razu odpowiedź `chunk` z `dropped: True`, żeby `ChunkSession` nie czekała na nią.

---

## 3. Tor transkrypcji (`cts_worker._transcribe`)

`_transcribe` = rdzeń `_transcribe_audio(model, audio, msg, cfg, log, final=True, lid_audio=None)` + korekta AI
(`_correct`, raz, na całym tekście). Kawałek trybu `chunks` idzie tym samym rdzeniem z `final=False` (§4.1).
Kolejność kroków na całym nagraniu. Progi są nazwanymi stałymi u góry modułu; do `wcfg` (i dalej do `SPLIT` /
`FILTER`) trafiają tylko: `split_on_pauses`, `split_max_seconds`, `split_min_pause_ms`, `split_late_window_seconds`,
`hallucination_filter`, `trim_tail` oraz `beam_size`, `vad_filter`, `context`, `cross_check`, `mismatch_warning`.
Pozostałe (`LID_*`, `XCHECK_MARGIN`, `COVERAGE_TOLERANCE`, `MISMATCH_*`, `SPLIT["slack_seconds"]`,
`SPLIT["quiet_ratio"]`, progi `FILTER` poza `enabled`/`trim_tail`, `ECHO_*`) są tylko w kodzie.

1. **Audio**: `msg["audio"]` albo `decode_audio(msg["file"])`; `_reset_caches()` czyści cache odcinków mowy
   (`_TS_CACHE`) i granic (`_SPLIT_CACHE`) — oba trzymają **referencję** do tablicy (`is`), nie `id()`, bo zwolniona
   tablica numpy zwalnia adres.
2. **Ucięcie ogona** `_trim_tail` (`FILTER["enabled"]` i `FILTER["trim_tail"]`): odcinki mowy Silero
   (`_speech_timestamps`, `VadOptions(min_silence_duration_ms=SPLIT["min_pause_ms"], speech_pad_ms=0)`); gdy po
   ostatniej mowie + `FILTER["tail_margin_s"]` zostaje ponad 0,5 s, ogon jest ucinany. Koniec mowy
   (`speech_end_s`) idzie dalej do filtrów.
3. **Język**:
   - wymuszony (klawisz `key_pl`/`key_en` albo menu) → bez detekcji; przy `[language] mismatch_warning`
     (domyślnie `False`) sprawdzenie `model.detect_language` i progi `MISMATCH_FORCED_MAX`/`MISMATCH_OTHER_MIN`
     → pole `mismatch`;
   - auto → `_pick_language`: okna od 0, 1/3 i 2/3 nagrania (od `LID_WINDOWS_MIN_SECONDS` = 8 s), średnie
     prawdopodobieństwa dozwolonych języków; początek wygrywa, chyba że reszta przebija o `LID_OVERRIDE_MARGIN`;
     język spoza `allowed` → najlepszy dozwolony. Wyjątek detekcji → język zostaje Whisperowi, a gdy ten wskaże
     język spoza `allowed`, przepisanie od nowa w najlepszym dozwolonym.
4. **Kontrola krzyżowa** (gdy detektor niepewny: `< LID_SURE_BEST` albo drugi `> LID_SURE_SECOND`, i
   `[language] cross_check`): `_run` w każdym dozwolonym języku, `_filter_segments` na każdej wersji, `_quality`
   → (pewność = średni `avg_logprob` ważony długością, pokrycie = część nagrania w segmentach). Najpierw odpadają
   wersje z pokryciem gorszym od najlepszego o więcej niż `COVERAGE_TOLERANCE`, potem wygrywa pewność. Zmiana
   decyzji detektora: gdy jego język odpadł przez pokrycie — **bez marginesu**; gdy został — tylko przy przewadze
   pewności większej niż `XCHECK_MARGIN`. Chroni przed „tłumaczeniem” angielskiej mowy na polski.
5. **Przepisanie** `_run(model, audio, language, kw, _model_prompt(cfg, language))`:
   - `kw`: `beam_size`, `vad_filter`, `condition_on_previous_text` (`[model] context`), `without_timestamps=False`
     (bez znaczników faster-whisper przewija okno o pełne 30 s i gubi końcówkę); przy `context = true` także
     `no_repeat_ngram_size=8` (bez tego kontekst potrafi zapętlić model na powtarzanym zdaniu);
   - **podpowiedź** `_model_prompt`: słownik nazw (`_vocabulary_hint`, z `vocabulary.txt`) **przed** wzorcem stylu
     `[language.prompt]` — biblioteka zachowuje tylko ostatnie ~223 tokeny, więc ucięty byłby słownik, nie wzorzec;
     przez `initial_prompt`, a `hotwords` tylko dla fragmentu dłuższego niż okno albo przy `FILTER["hotwords"]`
     (w podglądzie odwrotnie: tylko `hotwords`, bez `initial_prompt` — §4);
   - **cięcie po pauzach** `_chunk_bounds` (`SPLIT`): nagranie dłuższe niż `max_seconds + slack_seconds` (28 + 2 s)
     tnie w środku najdłuższej pauzy w ostatnich `late_window_seconds` przed limitem (pauza przecinająca limit też
     się liczy), bez takiej — wcześniejsza tylko przy kawałku co najmniej pół limitu, inaczej cięcie twarde; VAD
     niedostępny → cięcie twarde co limit;
   - **ciche kawałki** (tylko przy cięciu na więcej niż jeden kawałek): RMS (`_rms`) kawałka poniżej
     `SPLIT["quiet_ratio"]` (30%) najgłośniejszego = tło (telewizor, rozmowa obok) → kawałek pominięty;
   - kawałki przepisywane osobno, czasy segmentów przesunięte o początek kawałka (`_shift_segment`, `_replace`);
     język z pierwszego kawałka obowiązuje w kolejnych.
6. **Filtry halucynacji** `_filter_segments(segments, language, cfg, log, speech_end_s, final=True)` (`FILTER`):
   zapętlenie (`max_compression`), bez mowy (`no_speech_hard` + słaba pewność albo ≤ 3 słowa — `no_speech_prob`
   jest liczone raz na okno), niepewny i bez mowy (`min_logprob` + `no_speech`), echo słownika (`_vocab_echo`:
   kolejne pozycje listy, `vocab_echo_share`), zapchajdziura na końcu (`TAIL_PHRASES`, tylko `final=True`, po końcu
   mowy albo przy bardzo słabych metrykach), obcy alfabet (`NONLATIN_RE`; pojedynczy symbol zostaje). Log: liczby
   i powody, bez treści.
7. **Echo wzorca** `_join_without_echo` (`_echo_patterns`, `_strip_echo_run`): z początku każdego segmentu ucinany
   ciąg zdań wzorca stylu, jeśli zawiera zdanie charakterystyczne (≥ `ECHO_DISTINCT_WORDS`) albo jest długi
   (≥ `ECHO_RUN_WORDS`); zwykłe zwroty („Okay.”) zostają. Filtr dostaje sam wzorzec, nie słownik.
8. **Korekta AI** (opcjonalna, `msg["correction"]["enabled"]`): `_corrector(cfg).correct(text, language, cloud)` —
   `cts_correct.Corrector` (`BACKENDS`: `llama_cpp` = GGUF w procesie modelu, `ollama` = tylko adres lokalny,
   `anthropic` = tylko przełącznik „w CHMURZE”). Długi tekst dzielony na porcje (`chunk_words`, domyślnie 160),
   krótszy niż `min_words` nie jest poprawiany. Bezpiecznik: zmiana słów ponad `max_change` albo stosunek długości
   poza 0,5–2,0 → odrzucenie; z wiernej propozycji `merge_correction` przeszczepia tylko interpunkcję, wielkość
   liter, podobnie brzmiące słowa i usunięte zacięcia. Surowy tekst zawsze wraca obok.
9. **Wynik**: słownik `result` (§2.2), `audio_seconds` liczone z audio po `_trim_tail`, `seconds` od kroku 3 do
   końca korekty; log `transkrypcja: audio X s, czas Y s, język …, N znaków`.

---

## 4. Podgląd na żywo

Przełącznik w trayu „Podgląd na żywo” (`state["live_preview"]`) włącza i wyłącza podgląd, a **jak** działa, mówi
`[live] mode` (`cts_live.live_mode`: przełącznik wyłączony = `off`; nieznana wartość → `chunks` z jednym ostrzeżeniem
przy starcie, `normalize_mode`). Podgląd startuje tylko przy modelu gotowym na CUDA (`App._live_start`:
`worker.info["device"] == "cuda"`), na CPU byłby za wolny.

### 4.1. Tryb `chunks` (domyślny): kawałki przepisywane na czysto
- `App._live_start` tworzy `cts_live.ChunkSession` (`self._chunks`); `App._chunks_tick(sess)` co `tick_seconds`
  (jedna pętla na sesję) woła `sess.on_tick(recorder.samples())` i dopiero przy decyzji o skanie robi `snapshot()`
  → `WorkerManager.chunk_scan`. W locie jest najwyżej jeden skan.
- `cts_worker._chunk_scan`: stan sesji `_CHUNK_SESSIONS` (2 ostatnie: `until` i `loudest`); skan zaczynający się przed
  `until` jest docinany (bez dubli). VAD na CPU; `_chunk_cut`: **pierwsza** pauza ≥ `chunk_pause_seconds` (0,7 s)
  z początkiem za `min_chunk_seconds` (10 s), w granicach `max + slack` (28 + 2 s), cięcie = koniec mowy + 0,12 s,
  nie dalej niż środek pauzy; bez takiej pauzy reguła limitu `_limit_cut` (wspólna z `_chunk_bounds`). Bez
  zamknięcia model nie jest wołany. Zamknięty kawałek: `_transcribe_audio(..., final=False, lid_audio=bufor)` —
  bez `_trim_tail` i bez reguły końcówki; kawałek cichszy niż `quiet_ratio` × `loudest` (poziom `_speech_level` =
  RMS samych odcinków mowy) idzie bez modelu jako `""`. Język auto wykrywany na całym buforze skanu; proces główny
  blokuje go dopiero przy `language_locked` (pewny detektor albo kontrola krzyżowa).
- `ChunkSession.on_chunk`: strażnik `base` (odpowiedź z innym `base` niż `until` → sesja przerwana), dokleja tekst,
  przesuwa `until`. Po puszczeniu klawisza `App._chunks_stop`: czeka na skan w locie najwyżej
  `wait_seconds = max(10 s, 3 × czas ostatniego kawałka)`, potem `_chunks_finish(plan)`: plan `chunks` → do
  `pending` sam ogon `audio[base:]` z polami `CHUNK_FIELDS`; plan `full` → całe nagranie pełną ścieżką.
- `cts_worker._transcribe_chunks`: ogon z `final=True` i `_trim_tail`; bez mowy albo cichy → bez modelu (awaria VAD
  = do modelu); przy cichym ogonie i niezablokowanym języku auto bierze `last_language`; tekst = kawałki + ogon,
  korekta raz na całości; stan sesji zdejmowany po udanym wyniku.
- **Każdy błąd = pełna ścieżka:** przejście na CPU, błąd kawałka, koniec procesu modelu, nieudana wysyłka, limit
  czekania → `_chunks_abort` i całe nagranie przez `_transcribe`. Zatrzymania na żądanie idą przez
  `App._stop_worker` (przerywa sesję, bo `exited` starego pid jest pomijane); „Zwolnij GPU” i błąd fatalny
  odrzucają kolejkę, także nagranie czekające na ostatni skan. Kolejność wyników = kolejność nagrań (nagranie bez
  kawałków najpierw rozstrzyga czekające). `_show_result` loguje „puszczenie klawisza → wynik X s” z `t_release`.

### 4.2. Tryb `draft`: brudnopis
- `App._live_start` → sesja `self._live` (`id`, `seq`, `inflight`, `committed`, `until`, `tail`, `language`).
- `App._live_tick` co `[live] tick_seconds`: gdy nic nie jest w locie i bufor od `until` ma co najmniej
  `min_audio_seconds`, `WorkerManager.partial(buf, seq, session, base=until, ...)`.
- `cts_worker._partial`: detekcja języka (gdy nie wymuszony), VAD z pauzą `live_pause_seconds`, jedno przejście
  modelu (`live_beam`, `word_timestamps=True`, bez filtra VAD Whispera; podpowiedź = słownik + wzorzec
  (`_model_prompt`) przez `hotwords`, bez `initial_prompt`), podział po końcach słów na `committed` (przed ostatnią
  pauzą, punkt = koniec mowy + 0,12 s) i `tail`; mowa bez pauz dłuższa niż `live_max_window_seconds` → zatwierdzenie
  wszystkiego starszego niż 3 s; wynik podejrzany (≥ 2,5 s mowy i ≤ 2 słowa albo cały tekst równy jednemu zdaniu
  podpowiedzi) → `suspect`, nic nie zatwierdzane.
- `App._on_partial`: dokleja `committed`, przesuwa `until`, pokazuje `tail` na szaro (`LiveWindow.set_text`).
- Po puszczeniu klawisza całe nagranie idzie pełną ścieżką (§3), brudnopis jest wyrzucany.

`pending` w `App` to krotki `(audio, język, pola CHUNK_FIELDS | None)` — `None` = pełna ścieżka.

---

## 5. Konfiguracja: skąd biorą się wartości

```
cts_config.DEFAULTS ──_merge──► config.toml (albo config.example.toml, gdy brak) ──► cfg   (C.load_config)
cfg + state.json ─────────────────────────────────────────────────────────────────► state (C.load_state)
cfg ──WorkerManager.start──► wcfg (płaski słownik) ──► cts_worker.main: SPLIT, FILTER, cfg.get(...)
```

- **`DEFAULTS`** (`cts_config.py`): każdy klucz ma wartość domyślną; `_merge` scala rekurencyjnie, więc brak klucza
  w `config.toml` nie psuje startu. Nowe ustawienie = klucz w `DEFAULTS` **i** w `config.example.toml` z komentarzem.
- **`config.toml`** (nie ma go w repo; wzorzec `config.example.toml`): czytany raz przy starcie, zmiana wymaga
  restartu programu. `cfg["_source"]` mówi, który plik wczytano.
- **`state.json`** (`load_state`/`save_state`, nie ma go w repo): przełączniki z trayu, nadpisują wartości startowe
  z `cfg`. Walidacja: nieznany język → `auto`, nieznany model → `[model] default`. `correction_cloud` **nigdy** nie
  jest pamiętane (zawsze startuje wyłączone). Opcje `--model`/`--language` z wiersza poleceń wyłączają zapis stanu
  (`persist_state=False`).
- **`wcfg`** (`WorkerManager.start`): jedyna droga ustawień do procesu modelu — `model_key`, `model_dir`
  (`C.resolve_model_dir`: `[model.paths]` albo lokalny cache Hugging Face, bez pobierania), `device`,
  `compute_type_cuda`, `compute_type_cpu`, `cpu_threads`, `beam_size`, `vad_filter`, `context`, `split_*`,
  `hallucination_filter`, `trim_tail`, `cross_check`, `prompts`, `vocabulary` (`C.load_vocabulary` — czytany przy
  każdym starcie procesu modelu), `mismatch_warning`, `live_pause_seconds`, `live_beam`, `live_max_window_seconds`,
  `live_min_chunk_seconds`, `live_chunk_pause_seconds` (`[live] min_chunk_seconds`, `chunk_pause_seconds`; `[live] mode`
  zostaje w procesie głównym), `cpu_model`, `hang_dump`, `watchdog_seconds`,
  `correction`, `correction_on_start`, `log_dir`, `log_level`.
- **Klawisze** (`C.hotkey_names` → `C.hotkey_map`): `[hotkey] key` (język z menu; domyślnie `right_ctrl`), `key_pl`
  (domyślnie puste = wyłączony) i `key_en` (domyślnie `menu`), wymuszony język; nazwy z `VK_CODES` albo `"0xNN"`;
  ten sam klawisz dwa razy albo język spoza `allowed` → błąd startu. Wybór z panelu („Klawisze”) jest w
  `state["hotkeys"]` i wygrywa z `[hotkey]`; bez niego (albo gdy jest niepoprawny: ostrzeżenie w logu) liczy się
  `config.toml`. Zakładka „Keys / Klawisze” (`KeysModel.propose`, przechwycenie `key_from_event`) odrzuca duplikat,
  pusty klawisz główny i Esc (`C.BLOCKED_VKS`: zamyka okna programu); każdy inny klawisz jest dozwolony, z
  ostrzeżeniem przy klawiszach do pisania (`C.TYPING_VKS`), modyfikatorach (`C.MODIFIER_VKS`) i prawym Alt (AltGr,
  `C.ALTGR_VK`). Zwykły klawisz bez nazwy w `VK_CODES` zapisuje się jako `"0xNN"`; nazwę do wyświetlenia daje
  `cts_i18n.key_label`. Zmiana działa od razu (`App.set_hotkeys`), w trakcie nagrywania jest zablokowana.
- **Słownik nazw** `vocabulary.txt` (`[language] vocabulary_file`, ścieżka względna od katalogu programu albo
  bezwzględna): UTF-8 (BOM dozwolony), jedna nazwa w linii, `#` zaczyna komentarz (także w środku linii), puste
  linie i duplikaty są pomijane; brak pliku = pusty słownik. Wzorzec: `vocabulary.example.txt`.

Menu (`App._build_menu`, teksty z `cts_i18n`): stan, klawisze, „Pokaż ostatni tekst” (domyślna akcja, lewy klik),
„Ostatnie teksty” (historia z RAM), Język dyktowania, Model, podmenu **Funkcje** (przełączniki), podmenu **Narzędzia**
(Zwolnij GPU / Załaduj model, Otwórz katalog programu, Otwórz log, Jak używać…), „Ustawienia…”, „O programie…”,
„Zakończ” (domyślny język interfejsu to angielski: „Settings…”, „About…”, „Quit” itd.). Panel „Ustawienia…”
zmienia ten sam `state` przez te same metody `App` co tray (`cts_settings.TOGGLES`, `CHOICES`, `NUMBERS`).

| ustawienie (tray / panel) | klucz w `state` | wartość startowa z `cfg` |
|---|---|---|
| Funkcje: Quick add | `quick_add` | `[ui] quick_add` |
| Funkcje: Podgląd na żywo | `live_preview` | `[live] enabled` |
| Funkcje: Korekta AI (lokalny model) | `correction` | `[correction] enabled` |
| Funkcje: Korekta AI w CHMURZE | `correction_cloud` | zawsze `False` (nigdy nie pamiętane) |
| Funkcje: Pilnowanie głośności mikrofonu; panel: poziom | `mic_guard`, `mic_guard_level` | `[audio] mic_guard`, `mic_guard_level` |
| Funkcje: Pauza multimediów / …także podczas dyktowania | `media_pause_mic`, `media_pause_dictation` | `[audio] media_pause_mic`, `media_pause_dictation` |
| Funkcje: Pauza multimediów, gdy inna aplikacja zaczyna grać | `media_pause_other` | `[audio] media_pause_other` |
| panel: …płynne wyciszanie i powrót muzyki (bez pozycji w trayu) | `media_pause_fade` (+ `media_pause_fade_saved`: głośność sprzed ściszenia) | `[audio] media_pause_fade` |
| panel: Klawisze (główny, polski, angielski) | `hotkeys` (`None` = z `config.toml`) | `[hotkey] key`, `key_pl`, `key_en` |
| Funkcje: Zwalniaj GPU po bezczynności | `unload_after_minutes` | `[model] unload_after_minutes` |
| Język dyktowania: Auto / Polski / Angielski | `language_mode` | `[language] mode` |
| Model | `model` | `[model] default` |
| Narzędzia: Załaduj model / Zwolnij GPU | `gpu_loaded` | `True` |
| panel: Język interfejsu (po restarcie) | `ui_language` | `[ui] language` |

---

## 6. Prywatność

- **Audio** tylko w RAM (`Recorder._frames`), do procesu modelu przez potok. Wyjątek diagnostyczny:
  `[privacy] keep_last_recording = true` nadpisuje jeden plik `debug/last.wav` (`Recorder._save`).
- **Tekst**: schowek z flagami „bez historii Win+V i bez synchronizacji” (`cts_clipboard.PRIVACY_FORMATS`, wyłącza
  `[privacy] clipboard_history = true`), okno, historia w RAM. Nic na dysku.
- **Logi** (`logs/clicktospeak.log`, `logs/worker.log`): czasy, długości, liczby, powody odrzuceń, nazwy urządzeń,
  błędy — **nigdy treść** dyktowania (filtry i podgląd logują tylko liczby; zasada obowiązuje każdy nowy wpis).
- **Sieć**: dwa miejsca ustawiają tryb offline i wyłączenie telemetrii bibliotek Hugging Face — pętla na górze
  `clicktospeak.py` (proces główny) i `OFFLINE_ENV` w `cts_worker.main` (proces modelu). Model tylko z dysku.
  Jedyne połączenia sieciowe programu to opcjonalna korekta w chmurze (jedyne wyjście z komputera; jawny przełącznik,
  nigdy pamiętany) i lokalna Ollama na `127.0.0.1` (`OllamaBackend` odrzuca adres inny niż lokalny). Sieci używają
  poza tym tylko skrypty instalacyjne (PyPI, huggingface.co, indeks kół llama-cpp-python). Opcjonalna blokada zapory:
  `scripts/firewall-block.ps1`.
- **Pilnowanie mikrofonu i pauza multimediów** logują tylko poziomy, liczby i nazwy procesów trzymających mikrofon
  albo źródeł odtwarzania — bez treści.
- **Repo**: bez danych prywatnych i sekretów. Nigdy `config.toml`, `vocabulary.txt`, `state.json`, `secrets/`,
  `logs/`, `models/`, nagrań `.wav`, kluczy. Skan `tools/hygiene/scan.py` (hook pre-commit `.githooks/pre-commit`)
  sprawdza ścieżki zakazane i treść (adresy e-mail, ścieżki profili, sekrety). Przykłady w testach są fikcyjne.

---

## 7. Strategia testów

| gdzie | co | jak |
|---|---|---|
| CI i lokalnie: `python -m pytest -q` | czysta logika: `tests/test_smoke.py` (domyślne klucze, `_merge`, podpowiedź, filtry, echo), `tests/test_worker_logic.py` (cięcie po pauzach z atrapą VAD, cache po tożsamości tablicy, filtry, ciche kawałki), `tests/test_live_chunks.py` (tryb kawałków: cięcie, strażniki `until`/`base`, ogon, `ChunkSession`, App bez Tk) | atrapy: `_speech_timestamps` podmienione w module albo moduł `faster_whisper.vad` w `sys.modules` (syntetyczne odcinki mowy w próbkach 16 kHz), `model.transcribe`/`detect_language` (segmenty z polami `text, start, end, avg_logprob, no_speech_prob, compression_ratio, words`), kolejka zdarzeń zamiast prawdziwego procesu, `App.__new__` bez Tk |
| CI i lokalnie: logika nowych modułów | `tests/test_watchdog.py`, `test_idle_unload.py`, `test_micguard.py`, `test_mediapause.py`, `test_mediapause_wiring.py`, `test_mediapause_fade.py`, `test_settings_model.py`, `test_hotkeys_panel.py`, `test_help.py`, `test_install_dialog.py`, `test_i18n.py`, `test_hardware_auto.py`, `test_tray_menu.py`, `test_public_export.py`, `test_hygiene_scan.py`, `test_lint.py` (ruff) | atrapy końca audio, zegara, źródła „kto trzyma mikrofon” i sterowania odtwarzaniem; warstwy Windows importowane leniwie |
| tylko Windows | `cts_hotkey`, `cts_clipboard`, `cts_paste`, `cts_window`, warstwy Windows `cts_micguard` i `cts_mediapause` | `pytest.mark.skipif(sys.platform != "win32")`; kodu zależnego od Windowsa nie przerabiamy pod Linuksa |
| lokalnie na GPU: `bench/` | jakość i czasy na prawdziwym modelu | nagrania syntetyczne SAPI (`synth*.ps1`, `.wav` nie ma w repo) i teksty wzorcowe `ref_*.txt`; `verify_split.py` (produkcja = wariant z `ab_results_2026-10-20_chunking.json`), `ab_chunking.py`, `ab_precision.py`, `hallu_check.py`, `vocab_check.py`, `live_chunks_sim.py` (tryb kawałków: WER bez efektów cięcia, wywołania modelu, p95 czekania); `live_chunks_mutations.py` to sam pytest (mutacje M/R/N), bez GPU; `mic_guard_check.py`, `media_pause_check.py`, `media_pause_other_check.py` (podgląd „B zaczął / B skończył” bez sterowania) i `media_fade_check.py` (podgląd dopasowania sesji i próba ściszenia z przywróceniem na wskazanej aplikacji) sprawdzają pilnowanie mikrofonu i pauzę multimediów na prawdziwym sprzęcie (przy zamkniętym programie albo wyłączonej w nim funkcji) |

Zasady: każda zmiana zachowania ma test, który bez niej pada (kontrola odwrotna: celowa mutacja, test pada,
mutacja nazwana w pull requeście). Zgodność z atrapą nie dowodzi jakości na modelu — to sprawdza `bench/` lokalnie.
Przed pull requestem: `python -m pytest -q`, `python -m py_compile *.py`, `python tools/hygiene/scan.py`
(szczegóły: `CONTRIBUTING.md`).

