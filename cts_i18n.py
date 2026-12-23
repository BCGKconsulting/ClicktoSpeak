"""Teksty interfejsu w dwóch językach (angielski domyślnie, polski do wyboru) — czysty Python, bez zależności.

Każdy tekst widoczny dla użytkownika (menu i dymek ikony w trayu, statusy, powiadomienia, okno wyniku, panel ustawień,
podgląd na żywo, komunikaty błędów, wyjście diagnostyki w konsoli) idzie przez `t(klucz, **pola)`. Logi zostają
po polsku (poza tekstami, które trafiają też do interfejsu, np. treść powiadomienia).

Język wybierany raz, przy starcie (`setup`): najpierw wybór z panelu ustawień zapisany w state.json (`ui_language`),
potem `[ui] language` z config.toml, w końcu "en". Okna, menu i przyciski są budowane raz, więc zmiana języka
w panelu działa po ponownym uruchomieniu programu — dzięki temu interfejs nigdy nie jest w połowie przetłumaczony.

Brak klucza w `pl` -> tekst `en`; brak w `en` -> sam klucz (bez wyjątku): literówka w kluczu nie może zamknąć programu.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger("cts.i18n")

DEFAULT = "en"
SUPPORTED = ("en", "pl")
# Nazwa języka w nim samym: lista w panelu wygląda tak samo niezależnie od bieżącego języka.
LANGUAGE_LABELS = {"en": "English", "pl": "Polski"}

STRINGS: dict[str, dict[str, str]] = {
    "en": {
        # --- tray: menu, dymek, statusy ---
        "app.starting": "starting",
        "tray.show_last": "Show last text…",
        "tray.settings": "Settings…",
        "tray.about": "About…",
        "tray.recent": "Recent texts",
        "tray.empty": "(empty)",
        "tray.features": "Features",
        "tray.tools": "Tools",
        "tray.quick_add": "Quick add (paste without a popup)",
        "tray.live_preview": "Live preview",
        "tray.media_pause_mic": "Pause media when the microphone is in use",
        "tray.media_pause_dictation": "…also while dictating here",
        "tray.media_pause_other": "Pause media when another app starts playing",
        "tray.media_pause_no_packages": " (unavailable: PyWinRT packages missing)",
        "tray.media_pause_no_system": " (unavailable on this system)",
        "tray.correction": "AI correction (local model)",
        "tray.correction_cloud": "AI correction in the CLOUD (text leaves this computer)",
        "tray.mic_guard": "Mic volume guard ({level}%)",
        "tray.language": "Dictation language",
        "tray.model": "Model",
        "tray.model_menu": "Model: {model}",
        "tray.model_loaded": "Running now: {model} (lighter model on the CPU)",
        "tray.open_folder": "Open program folder…",
        "tray.open_log": "Open log…",
        "tray.how_to_use": "How to use…",
        "tray.quit": "Quit",
        "tray.load_model": "Load model",
        "tray.unload_model": "Free GPU (unload model)",
        "tray.lang_auto": "Auto (detect {langs})",
        "tray.keys": "Keys: {keys}",
        "tray.key_menu_language": "menu language ({lang})",
        "tray.file": "Transcribe a file",
        "tray.file_cancel": "Stop transcribing the file",
        "status.file": "transcribing a file…",
        "status.file_len": "transcribing a file ({minutes} min {seconds} s of audio)…",
        "status.file_progress": "transcribing a file: {percent}%",
        "file.progress_loading": "Transcribing the file: 0% · loading the model…",
        "file.progress_reading": "Transcribing the file: 0% · reading the file…",
        "file.progress_start": "Transcribing the file: 0% · {length} of audio",
        "file.progress": "Transcribing the file: {percent}% · about {remaining} left · draft text below",
        "file.cancelled": "Transcription stopped.",
        "file.seconds": "{n} s",
        "file.minutes": "{n} min",
        "file.dialog_title": "Choose an audio or video file to transcribe",
        "file.types_audio": "Audio and video",
        "file.types_all": "All files",
        "file.saved": "\nSaved as: {path}",
        "file.not_saved": "\nCould not save a text file next to the recording. Copy the text from this window.",
        "file.error_decode": "This file could not be read as a recording.\n"
                             "Choose an audio or video file (for example MP3, WAV, M4A, OGG, MP4).",
        "file.error": "The file was not transcribed:\n{error}",
        "file.error_stopped": "The model process stopped while it was transcribing the file. The file was not "
                              "transcribed. Try again; for a very long file choose a lighter model.",
        "file.error_hang": "The model process did not answer in time while transcribing the file. "
                           "It was restarted; the file was not transcribed.",
        "status.recording": "recording…",
        "status.recording_locked": "recording (locked, tap to finish)",
        "status.processing": "processing…",
        "status.ready": "ready · {model} @ {device} · language: {lang}{extra}",
        "status.quick_add": " · quick add",
        "status.correction_cloud": " · correction: CLOUD",
        "status.correction": " · AI correction",
        "status.loading": "loading model…",
        "status.loading_pending": "loading model… (your recording is waiting)",
        "status.off": "model unloaded (GPU free)",
        "status.error": "model error",
        # --- języki dyktowania i klawisze ---
        "lang.pl": "Polish",
        "lang.en": "English",
        "lang.de": "German",
        "lang.auto": "auto ({langs})",
        "key.right_ctrl": "Right Ctrl",
        "key.left_ctrl": "Left Ctrl",
        "key.right_shift": "Right Shift",
        "key.left_shift": "Left Shift",
        "key.menu": "Menu key",
        "key.right_alt": "Right Alt",
        "key.left_alt": "Left Alt",
        "key.none": "(none)",
        "key.code": "key {code}",
        "vk.space": "Space",
        "vk.left": "Left arrow",
        "vk.up": "Up arrow",
        "vk.right": "Right arrow",
        "vk.down": "Down arrow",
        "vk.oem_plus": "+ (plus)",
        "vk.oem_comma": ", (comma)",
        "vk.oem_minus": "- (minus)",
        "vk.oem_period": ". (period)",
        "vk.oem": "OEM key {code}",
        # --- zwalnianie karty po bezczynności ---
        "idle.never": "Never",
        "idle.after": "After {minutes} min",
        "idle.menu": "Free GPU when idle: {value}",
        "idle.menu_never": "never",
        "idle.menu_after": "after {minutes} min",
        # --- podgląd na żywo ---
        "live.title": "ClicktoSpeak · live",
        "live.chunks_ready": "recording… chunks ready: {n}",
        "live.preview": "recording… (preview; final text after you release the key)",
        "live.preview_aborted": "recording… (preview stopped; final text after you release the key)",
        "live.finishing_chunk": "finishing the last chunk…",
        "live.processing_full": "processing the whole recording… (the final text will replace the preview)",
        # --- okno wyniku ---
        "result.copy": "Copy",
        "result.copied": "Copied ✓",
        "result.copy_close": "Copy and close",
        "result.show_original": "Show original (no correction)",
        "result.show_corrected": "Show corrected (AI)",
        "result.close": "Close",
        "result.hint": "Esc closes · Ctrl+Enter copies and closes",
        "result.meta": "{lang} ({prob:.0%}) · audio {audio:.1f} s · transcription {secs:.2f} s · {model} @ {device}",
        "result.meta_chunks": " · ready while recording: {n} chunks",
        "result.no_speech": "(no speech recognized)",
        "result.backend_cloud": "CLOUD",
        "result.backend_local": "local",
        "result.meta_corrected": " · AI correction ({backend}) {secs:.1f} s, change {change:.0%}",
        "result.meta_not_corrected": " · AI correction: {reason}",
        "result.reason_none": "none",
        "result.mismatch": "WARNING: the recording sounds like {heard}, but you forced {forced}. "
                           "This may be a TRANSLATION, not a transcription. ",
        "result.in_clipboard": " · in clipboard ✓",
        "result.clipboard_unavailable": " · clipboard unavailable, use Copy",
        "result.last": "last transcription",
        "result.none_yet": "(no transcription in this session)",
        "result.from_history": "from history",
        "history.error_prefix": "[error]",
        "history.not_transcribed": "{prefix} recording {seconds:.1f} s was not transcribed",
        # --- powiadomienia ---
        "notify.cpu": "The model is running on the CPU (GPU unavailable). It will be slower.",
        "notify.cpu_auto": "No usable GPU: the model ({model}) is running on the CPU. Dictation will be slower.",
        "notify.fallback": "GPU unavailable, switching to CPU.",
        "notify.exited": "The model process exited (code {code}). It will be loaded again on your next dictation.",
        "notify.hang": "The model process stopped responding. Restarting it; the recording will be sent again.",
        "notify.cloud_on": "WARNING: AI correction in the cloud is on. Dictated text is sent to Anthropic.",
        "notify.mismatch": "The recording sounds like {heard}. Check the text, it may be a translation.",
        # --- błędy pokazywane użytkownikowi ---
        "error.title": "error",
        "error.hook": "Could not register the global hotkey:\n{error}\n\n"
                      "The program is running, but without push-to-talk. Check whether antivirus software "
                      "blocked the hook, then restart the program.",
        "error.hook_title": "keyboard hook error",
        "error.hook_failed": "SetWindowsHookEx(WH_KEYBOARD_LL) failed (code {code})",
        "error.mic": "Cannot start the microphone:\n{error}",
        "error.audio_title": "audio error",
        "error.worker_restarts": "The model process exits right after starting (several times in a row), "
                                 "so I stopped trying.\nCheck logs\\worker.log, then choose “Tools › Load model” "
                                 "in the tray menu.",
        "error.model_title": "model error",
        "error.load_model": "Cannot load the model:\n{error}",
        "error.model_missing": "The {repo} model is not on this computer (looked in {path}). Download it with "
                               "scripts\\download-model.py (using the program's .venv Python) or run the installer "
                               "again. You can also point to its folder in [model.paths] in config.toml. ClicktoSpeak "
                               "never downloads anything by itself.",
        "error.model_no_bin": "[model.paths] {model} = {path}: model.bin not found in this folder",
        "error.transcription": "Transcription error:\n{error}",
        "error.hang_twice": "Cannot transcribe the recording: the model process hung on it twice.\n"
                            "A state dump is in logs\\worker-hang.log (without dictated text).",
        "error.fatal": "ClicktoSpeak cannot run:\n\n{error}\n\nDetails in {log}",
        # --- korekta AI niedostępna: jedno zrozumiałe zdanie, bez kodów systemowych (szczegół w logu) ---
        "correction_err.title": "AI correction is unavailable",
        "correction_err.not_installed": "AI correction is not installed on this computer. To install it, run "
                                        "this in the program folder:\n{command}",
        "correction_err.no_model": "The AI correction model file is missing. This command, run in the program folder, "
                                   "installs the component and downloads the model (about 2 GB):\n{command}",
        "correction_err.cant_run": "The AI correction component can't run on this computer. Install it again by "
                                   "running this in the program folder:\n{command}\n"
                                   "If that doesn't help, install the version without graphics card support:\n"
                                   "{command} -Cpu",
        "correction_err.vram": "There is not enough graphics card memory for AI correction. Close programs that use "
                               "the graphics card, or choose a smaller dictation model in the tray menu (Model).",
        "correction_err.cloud_not_installed": "Cloud AI correction is not installed. To install it, run this in the "
                                              "program folder:\n{command} -Cloud",
        "correction_err.no_key": "Cloud AI correction has no API key. Put your key in the file "
                                 "secrets\\anthropic.key in the program folder (one line).",
        "correction_err.refused": "The cloud service refused the request or its usage limit was reached. "
                                  "Check your API key and account, or try again later.",
        "correction_err.network": "There is no connection to the cloud service. Check your internet connection.",
        "correction_err.other": "AI correction could not start.",
        "correction_err.tail": "Dictation works as usual; the “AI correction” switch has been turned off. "
                               "Details: Tools → Open log…",
        "correction_err.short": "{reason} The text was not corrected; details: Tools → Open log…",
        "correction_err.short_not_installed": "not installed.",
        "correction_err.short_no_model": "model file missing.",
        "correction_err.short_cant_run": "the component can't run on this computer.",
        "correction_err.short_vram": "not enough graphics card memory.",
        "correction_err.short_cloud_not_installed": "cloud correction is not installed.",
        "correction_err.short_no_key": "no API key for cloud correction.",
        "correction_err.short_refused": "the cloud service refused the request or the limit was reached.",
        "correction_err.short_network": "no connection to the cloud service.",
        "correction_err.short_other": "it could not start.",
        # --- panel ustawień ---
        "settings.title": "ClicktoSpeak · Settings",
        "settings.tab_general": "General",
        "settings.tab_vocabulary": "Names vocabulary",
        "settings.tab_advanced": "Advanced",
        "settings.language": "Dictation language",
        "settings.model": "Model",
        "settings.correction": "AI correction (local model)",
        "settings.media_pause_fade": "…fade media out and back in smoothly (instead of an abrupt cut)",
        "settings.mic_guard": "Mic volume guard (restore any lowering)",
        "settings.mic_guard_level": "Mic volume guard level, %",
        "settings.ui_language": "Interface language",
        "settings.ui_language_note": "takes effect after restarting the program",
        "settings.save": "Save",
        "settings.vocab_help": "One name per line, # starts a comment. Names go into the prompt for the model.",
        "settings.vocab_save": "Save and reload model",
        "settings.disabled": "(disabled)",
        "settings.advanced_note": "Other settings are in config.toml (each option is described there); "
                                  "changing them requires restarting the program.",
        "settings.open_config": "Open config.toml in editor",
        "settings.no_changes": "no changes",
        "settings.not_saved": "not saved: {reason}",
        "settings.try_again": "try again",
        "settings.saved": "saved",
        "settings.saved_reload": " · reloading the model (from a few to over ten seconds)",
        "settings.saved_restart": " · the interface language changes after restarting the program",
        "settings.vocab_count": "names: {n}",
        "settings.vocab_warning": " · WARNING: {warn}",
        "settings.no_config": "no config.toml: scripts\\install.ps1 creates it (the program runs on the template)",
        "settings.editor_failed": "cannot open the editor: {error}",
        "settings.path_app_dir": "program folder",
        "settings.path_config": "config.toml",
        "settings.path_logs": "logs",
        "settings.path_vocabulary": "vocabulary",
        "settings.err_language": "unknown language: {value} (allowed: {allowed})",
        "settings.err_model": "unknown model: {value} (available: {available})",
        "settings.err_level": "microphone volume: enter a whole number {lo}–{hi} (got {value})",
        "settings.err_ui_language": "unknown interface language: {value} (allowed: {allowed})",
        "settings.err_unknown": "unknown settings: {keys}",
        "settings.lock_recording": "recording in progress: save after it ends",
        "settings.lock_busy": "transcription in progress: save after the result",
        "settings.vocab_warn": "{n} names: above {limit} the vocabulary pushes the style example out of the prompt "
                               "and the text may lose punctuation",
        "settings.vocab_disabled": "vocabulary disabled: [language] vocabulary_file is empty in config.toml",
        # --- panel: zakładka „Klawisze” ---
        "settings.tab_keys": "Keys",
        "settings.keys_help": "Dictation keys. A change works at once, without restarting the program.",
        "settings.key_key": "Main key (language from the menu)",
        "settings.key_key_pl": "Polish key",
        "settings.key_key_en": "English key",
        "settings.key_change": "Change…",
        "settings.key_clear": "Clear",
        "settings.key_press_title": "Press a key…",
        "settings.key_press": "Press a key for: {field}",
        "settings.key_press_hint": "Esc cancels",
        "settings.key_saved": "{field}: {name} · works now",
        "settings.key_cleared": "{field}: cleared · works now",
        "settings.key_unchanged": "{field}: no change",
        "settings.key_err_empty": "the main key cannot be empty",
        "settings.key_err_duplicate": "{name} is already assigned to: {other}",
        "settings.key_err_escape": "{name} cannot be a dictation key: it closes this window and the program's "
                                   "windows, so taking it away could lock you out of changing the keys",
        "settings.key_err_unknown": "unknown key: {name}",
        "settings.key_err_language": "{field}: language {lang} is not in [language] allowed in config.toml",
        "settings.key_warn_modifier": "note: the program swallows its key, so {name} stops working in other "
                                      "programs (also in shortcuts)",
        "settings.key_warn_typing": "This key will stop working in other programs until you clear or change it here.",
        "settings.key_warn_altgr": "note: {name} is AltGr on layouts such as Polish; while it is a dictation key, "
                                   "characters typed with AltGr (for example accented letters) cannot be typed",
        "settings.key_lock_recording": "recording in progress: change the key after it ends",
        "settings.key_failed": "key not changed: {error}",
        "vocab.unchanged": "no changes: the model is not reloaded",
        "vocab.comments_only": "saved · only comments changed, the model is not reloaded",
        "vocab.saved_next_start": "saved {n} names · the model will load them on next start",
        "vocab.saved_reload": "saved {n} names · reloading the model",
        # --- okno About: jedyne miejsce z autorem i firmą (bez zdania ofertowego i adresu e-mail) ---
        "about.title": "About {name}",
        "about.version": "Version {version}",
        "about.description": "Local dictation for Windows: hold a key and speak.",
        "about.license_label": "License",
        "about.license": "MIT, free and open source",
        "about.author_label": "Author",
        "about.author": "Built by Mateusz Kaczmarek · BCGK",
        "about.author_note": "Business Consulting Mateusz Kaczmarek",
        "about.repo_label": "Repository",
        "about.notify": "Notify me about what's new",
        "about.close": "Close",
        "about.help": "How to use",
        # --- okno „Jak używać” i podpowiedź po pierwszym uruchomieniu (nazwy klawiszy z konfiguracji) ---
        "help.title": "How to use {name}",
        "help.hold": "Hold {hotkey} and speak, then release it: the text is copied to the clipboard and shown in a "
                     "small window (with Quick add it is pasted into the active window instead).",
        "help.tap": "Tap {hotkey} (shorter than {seconds} s) to speak without holding it; tap it again to finish.",
        "help.second_key": "{hotkey} dictates in {lang} in the same way.",
        "help.keys": "Change the keys in Settings… → Keys. Any key except Esc can be chosen; it stops working in other "
                     "programs until you clear or change it there.",
        "help.tray": "Right-click the icon next to the clock for features and settings.",
        "help.icon_colors": "The icon colour shows the state: green ready, red recording, yellow processing.",
        "help.local": "Everything happens on this computer (cloud AI correction only if you turn it on).",
        "help.close": "Close",
        "help.tip": "{name} is ready. Hold {hotkey} and speak, or tap it to dictate hands-free.",
        "help.tip_hold_only": "{name} is ready. Hold {hotkey} and speak.",
        # --- diagnostyka w konsoli (--selftest, --transcribe-file, --record) ---
        "cli.description": "ClicktoSpeak: local push-to-talk dictation (offline Whisper)",
        "cli.help_selftest": "diagnostics: configuration, microphone, hook, clipboard, model",
        "cli.help_transcribe": "transcribe an audio file and print the result (test)",
        "cli.help_record": "record SEC seconds from the microphone, transcribe and print (test)",
        "cli.help_model": "model key from [model.repos] (this run only)",
        "cli.help_language": "auto or a language from [language] allowed, e.g. pl, en (this run only)",
        "cli.metavar_file": "FILE",
        "cli.metavar_seconds": "SEC",
        "cli.err_model": "unknown model '{model}', available: {available}",
        "cli.err_language": "unknown language '{language}', available: auto, {available}",
        "cli.timeout": "  [timeout {timeout:.0f} s waiting for '{wanted}']",
        "cli.fallback": "  [CPU fallback] {message}",
        "cli.error": "  [error] {message}",
        "cli.send_failed": "  [sending to the model process failed]",
        "cli.exited": "  [model process exited, code {code}]",
        "cli.ready": "ready: {device}/{compute}, loading {load} s (including process start {total:.1f} s)",
        "cli.no_result": "no result",
        "cli.result": "language: {lang} (p={prob:.2f}){forced} · audio {audio} s · transcription {secs} s · {device}",
        "cli.forced": " forced",
        "cli.text": "TEXT:",
        "cli.config": "configuration: {source}",
        "cli.key": "key: {name} (vk=0x{vk:02X}) -> {target}",
        "cli.key_menu_language": "tray menu language",
        "cli.menu": "menu language: {lang} · model: {model}",
        "cli.model_missing": "model {key}: MISSING ({error})",
        "cli.mics": "microphones:",
        "cli.audio_error": "audio: ERROR {error}",
        "cli.hook_ok": "keyboard hook: OK",
        "cli.hook_error": "keyboard hook: ERROR {error}",
        "cli.clipboard_ok": "clipboard (with privacy flags): OK",
        "cli.clipboard_error": "clipboard: ERROR {error}",
        "cli.model_error": "model: ERROR",
        "cli.silence": "transcribing 1 s of silence:",
        "cli.silence_detail": "({secs} s, text={text})",
        "cli.error_word": "ERROR",
        "cli.summary": "RESULT:",
        "cli.has_errors": "ERRORS FOUND",
        "cli.recording": "RECORDING {seconds:.0f} s from: {device} … speak now",
        "cli.recorded": "recorded {seconds:.1f} s, transcribing…",
    },
    "pl": {
        "app.starting": "start",
        "tray.show_last": "Pokaż ostatni tekst…",
        "tray.settings": "Ustawienia…",
        "tray.about": "O programie…",
        "tray.recent": "Ostatnie teksty",
        "tray.empty": "(pusto)",
        "tray.features": "Funkcje",
        "tray.tools": "Narzędzia",
        "tray.quick_add": "Szybkie wklejanie (bez okienka)",
        "tray.live_preview": "Podgląd na żywo",
        "tray.media_pause_mic": "Pauza multimediów, gdy mikrofon jest w użyciu",
        "tray.media_pause_dictation": "…także podczas dyktowania tutaj",
        "tray.media_pause_other": "Pauza multimediów, gdy inna aplikacja zaczyna grać",
        "tray.media_pause_no_packages": " (niedostępne: brak pakietów PyWinRT)",
        "tray.media_pause_no_system": " (niedostępne w tym systemie)",
        "tray.correction": "Korekta AI (lokalny model)",
        "tray.correction_cloud": "Korekta AI w CHMURZE (tekst opuszcza komputer)",
        "tray.mic_guard": "Pilnowanie głośności mikrofonu ({level}%)",
        "tray.language": "Język dyktowania",
        "tray.model": "Model",
        "tray.model_menu": "Model: {model}",
        "tray.model_loaded": "Teraz pracuje: {model} (lżejszy model na CPU)",
        "tray.open_folder": "Otwórz katalog programu…",
        "tray.open_log": "Otwórz log…",
        "tray.how_to_use": "Jak używać…",
        "tray.quit": "Zakończ",
        "tray.load_model": "Załaduj model",
        "tray.unload_model": "Zwolnij GPU (wyładuj model)",
        "tray.lang_auto": "Auto (wykrywanie {langs})",
        "tray.keys": "Klawisze: {keys}",
        "tray.key_menu_language": "język z menu ({lang})",
        "tray.file": "Transkrybuj plik",
        "tray.file_cancel": "Przerwij transkrypcję pliku",
        "status.file": "przepisuję plik…",
        "status.file_len": "przepisuję plik ({minutes} min {seconds} s nagrania)…",
        "status.file_progress": "przepisuję plik: {percent}%",
        "file.progress_loading": "Przepisuję plik: 0% · ładuję model…",
        "file.progress_reading": "Przepisuję plik: 0% · odczytuję plik…",
        "file.progress_start": "Przepisuję plik: 0% · {length} nagrania",
        "file.progress": "Przepisuję plik: {percent}% · zostało ok. {remaining} · poniżej tekst roboczy",
        "file.cancelled": "Transkrypcja przerwana.",
        "file.seconds": "{n} s",
        "file.minutes": "{n} min",
        "file.dialog_title": "Wybierz plik audio lub wideo do transkrypcji",
        "file.types_audio": "Audio i wideo",
        "file.types_all": "Wszystkie pliki",
        "file.saved": "\nZapisano jako: {path}",
        "file.not_saved": "\nNie udało się zapisać pliku tekstowego obok nagrania. Skopiuj tekst z tego okna.",
        "file.error_decode": "Tego pliku nie da się odczytać jako nagrania.\n"
                             "Wybierz plik audio lub wideo (na przykład MP3, WAV, M4A, OGG, MP4).",
        "file.error": "Plik nie został przepisany:\n{error}",
        "file.error_stopped": "Proces modelu zakończył się w trakcie przepisywania pliku. Plik nie został "
                              "przepisany. Spróbuj ponownie; dla bardzo długiego pliku wybierz lżejszy model.",
        "file.error_hang": "Proces modelu nie odpowiedział w limicie czasu podczas przepisywania pliku. "
                           "Został uruchomiony ponownie; plik nie został przepisany.",
        "status.recording": "nagrywanie…",
        "status.recording_locked": "nagrywanie (zablokowane, stuknij aby zakończyć)",
        "status.processing": "przetwarzanie…",
        "status.ready": "gotowy · {model} @ {device} · język: {lang}{extra}",
        "status.quick_add": " · szybkie wklejanie",
        "status.correction_cloud": " · korekta: CHMURA",
        "status.correction": " · korekta AI",
        "status.loading": "ładowanie modelu…",
        "status.loading_pending": "ładowanie modelu… (nagranie czeka)",
        "status.off": "model wyładowany (GPU wolne)",
        "status.error": "błąd modelu",
        "lang.pl": "polski",
        "lang.en": "angielski",
        "lang.de": "niemiecki",
        "lang.auto": "auto ({langs})",
        "key.right_ctrl": "prawy Ctrl",
        "key.left_ctrl": "lewy Ctrl",
        "key.right_shift": "prawy Shift",
        "key.left_shift": "lewy Shift",
        "key.menu": "klawisz menu",
        "key.right_alt": "prawy Alt",
        "key.left_alt": "lewy Alt",
        "key.none": "(brak)",
        "key.code": "klawisz {code}",
        "vk.space": "spacja",
        "vk.left": "strzałka w lewo",
        "vk.up": "strzałka w górę",
        "vk.right": "strzałka w prawo",
        "vk.down": "strzałka w dół",
        "vk.oem_plus": "+ (plus)",
        "vk.oem_comma": ", (przecinek)",
        "vk.oem_minus": "- (minus)",
        "vk.oem_period": ". (kropka)",
        "vk.oem": "klawisz OEM {code}",
        "idle.never": "Nigdy",
        "idle.after": "Po {minutes} min",
        "idle.menu": "Zwalniaj GPU po bezczynności: {value}",
        "idle.menu_never": "nigdy",
        "idle.menu_after": "po {minutes} min",
        "live.title": "ClicktoSpeak · na żywo",
        "live.chunks_ready": "nagrywanie… gotowe kawałki: {n}",
        "live.preview": "nagrywanie… (podgląd, tekst końcowy po puszczeniu klawisza)",
        "live.preview_aborted": "nagrywanie… (podgląd przerwany, tekst końcowy po puszczeniu klawisza)",
        "live.finishing_chunk": "kończę ostatni kawałek…",
        "live.processing_full": "przetwarzanie całości… (tekst końcowy zaraz zastąpi podgląd)",
        "result.copy": "Kopiuj",
        "result.copied": "Skopiowano ✓",
        "result.copy_close": "Kopiuj i zamknij",
        "result.show_original": "Pokaż oryginał (bez korekty)",
        "result.show_corrected": "Pokaż poprawiony (AI)",
        "result.close": "Zamknij",
        "result.hint": "Esc zamyka · Ctrl+Enter kopiuje i zamyka",
        "result.meta": "{lang} ({prob:.0%}) · audio {audio:.1f} s · transkrypcja {secs:.2f} s · {model} @ {device}",
        "result.meta_chunks": " · gotowe w trakcie: {n} kawałków",
        "result.no_speech": "(nie rozpoznano mowy)",
        "result.backend_cloud": "CHMURA",
        "result.backend_local": "lokalnie",
        "result.meta_corrected": " · korekta AI ({backend}) {secs:.1f} s, zmiana {change:.0%}",
        "result.meta_not_corrected": " · korekta AI: {reason}",
        "result.reason_none": "brak",
        "result.mismatch": "UWAGA: nagranie brzmi na {heard}, a wymusiłeś {forced} — to może być TŁUMACZENIE, "
                           "nie transkrypcja. ",
        "result.in_clipboard": " · w schowku ✓",
        "result.clipboard_unavailable": " · schowek niedostępny, użyj Kopiuj",
        "result.last": "ostatnia transkrypcja",
        "result.none_yet": "(brak transkrypcji w tej sesji)",
        "result.from_history": "z historii",
        "history.error_prefix": "[błąd]",
        "history.not_transcribed": "{prefix} nagranie {seconds:.1f} s nie zostało przepisane",
        "notify.cpu": "Model działa na CPU (GPU niedostępne). Będzie wolniej.",
        "notify.cpu_auto": "Brak dostępnego GPU: model ({model}) działa na CPU. Dyktowanie będzie wolniejsze.",
        "notify.fallback": "GPU niedostępne, przechodzę na CPU.",
        "notify.exited": "Proces modelu zakończył się (kod {code}). Załaduję go ponownie przy następnym dyktowaniu.",
        "notify.hang": "Proces modelu przestał odpowiadać — uruchamiam go ponownie, nagranie pójdzie jeszcze raz.",
        "notify.cloud_on": "UWAGA: korekta AI w chmurze włączona. Tekst dyktowania jest wysyłany do Anthropic.",
        "notify.mismatch": "Nagranie brzmi na {heard} — sprawdź tekst, to może być tłumaczenie.",
        "error.title": "błąd",
        "error.hook": "Nie udało się założyć globalnego klawisza:\n{error}\n\n"
                      "Program działa, ale bez push-to-talk. Sprawdź, czy antywirus nie zablokował hooka, "
                      "i uruchom ponownie.",
        "error.hook_title": "błąd hooka klawiatury",
        "error.hook_failed": "SetWindowsHookEx(WH_KEYBOARD_LL) nie powiódł się (kod {code})",
        "error.mic": "Nie mogę uruchomić mikrofonu:\n{error}",
        "error.audio_title": "błąd audio",
        "error.worker_restarts": "Proces modelu kończy się zaraz po starcie (kilka razy z rzędu), więc przestałem "
                                 "próbować.\nZajrzyj do logs\\worker.log, a potem wybierz w menu tray "
                                 "„Narzędzia › Załaduj model”.",
        "error.model_title": "błąd modelu",
        "error.load_model": "Nie mogę załadować modelu:\n{error}",
        "error.model_missing": "Modelu {repo} nie ma na tym komputerze (szukano w {path}). Pobierz go skryptem "
                               "scripts\\download-model.py (Pythonem z .venv programu) albo uruchom ponownie "
                               "instalator. Możesz też wskazać jego katalog w [model.paths] w config.toml. "
                               "ClicktoSpeak sam niczego nie pobiera.",
        "error.model_no_bin": "[model.paths] {model} = {path}: w tym katalogu nie ma model.bin",
        "error.transcription": "Błąd transkrypcji:\n{error}",
        "error.hang_twice": "Nie mogę przepisać nagrania: proces modelu zawiesił się na nim dwa razy.\n"
                            "Zrzut stanu jest w logs\\worker-hang.log (bez treści dyktowania).",
        "error.fatal": "ClicktoSpeak nie może działać:\n\n{error}\n\nSzczegóły w {log}",
        "correction_err.title": "Korekta AI jest niedostępna",
        "correction_err.not_installed": "Korekta AI nie jest zainstalowana na tym komputerze. Żeby ją zainstalować, "
                                        "uruchom w katalogu programu:\n{command}",
        "correction_err.no_model": "Brakuje pliku modelu korekty AI. To polecenie, uruchomione w katalogu programu, "
                                   "zainstaluje składnik i pobierze model (ok. 2 GB):\n{command}",
        "correction_err.cant_run": "Składnik korekty AI nie może działać na tym komputerze. Zainstaluj go ponownie, "
                                   "uruchamiając w katalogu programu:\n{command}\n"
                                   "Jeśli to nie pomoże, zainstaluj wersję bez obsługi karty graficznej:\n"
                                   "{command} -Cpu",
        "correction_err.vram": "Za mało pamięci karty graficznej dla korekty AI. Zamknij programy, które używają "
                               "karty, albo wybierz mniejszy model dyktowania w menu tray (Model).",
        "correction_err.cloud_not_installed": "Korekta AI w chmurze nie jest zainstalowana. Żeby ją zainstalować, "
                                              "uruchom w katalogu programu:\n{command} -Cloud",
        "correction_err.no_key": "Korekta AI w chmurze nie ma klucza API. Wpisz klucz do pliku "
                                 "secrets\\anthropic.key w katalogu programu (jedna linia).",
        "correction_err.refused": "Usługa w chmurze odrzuciła zapytanie albo wyczerpano limit. "
                                  "Sprawdź klucz API i konto albo spróbuj później.",
        "correction_err.network": "Brak połączenia z usługą w chmurze. Sprawdź połączenie z internetem.",
        "correction_err.other": "Nie udało się uruchomić korekty AI.",
        "correction_err.tail": "Dyktowanie działa normalnie, a przełącznik „Korekta AI” został wyłączony. "
                               "Szczegóły: Narzędzia → Otwórz log…",
        "correction_err.short": "{reason} Tekst bez korekty; szczegóły: Narzędzia → Otwórz log…",
        "correction_err.short_not_installed": "nie jest zainstalowana.",
        "correction_err.short_no_model": "brak pliku modelu.",
        "correction_err.short_cant_run": "składnik nie może działać na tym komputerze.",
        "correction_err.short_vram": "za mało pamięci karty graficznej.",
        "correction_err.short_cloud_not_installed": "korekta w chmurze nie jest zainstalowana.",
        "correction_err.short_no_key": "brak klucza API dla korekty w chmurze.",
        "correction_err.short_refused": "usługa w chmurze odrzuciła zapytanie albo wyczerpano limit.",
        "correction_err.short_network": "brak połączenia z usługą w chmurze.",
        "correction_err.short_other": "nie udało się jej uruchomić.",
        "settings.title": "ClicktoSpeak · Ustawienia",
        "settings.tab_general": "Ogólne",
        "settings.tab_vocabulary": "Słownik nazw",
        "settings.tab_advanced": "Zaawansowane",
        "settings.language": "Język dyktowania",
        "settings.model": "Model",
        "settings.correction": "Korekta AI (lokalny model)",
        "settings.media_pause_fade": "…płynne wyciszanie i powrót muzyki (zamiast nagłego cięcia)",
        "settings.mic_guard": "Pilnowanie głośności mikrofonu (przywracaj każde obniżenie)",
        "settings.mic_guard_level": "Poziom pilnowania głośności mikrofonu, %",
        "settings.ui_language": "Język interfejsu",
        "settings.ui_language_note": "zmiana po ponownym uruchomieniu programu",
        "settings.save": "Zapisz",
        "settings.vocab_help": "Jedna nazwa w linii, # zaczyna komentarz. Nazwy trafiają do podpowiedzi dla modelu.",
        "settings.vocab_save": "Zapisz i przeładuj model",
        "settings.disabled": "(wyłączony)",
        "settings.advanced_note": "Pozostałe ustawienia są w config.toml (opis przy każdej opcji); "
                                  "zmiana wymaga restartu programu.",
        "settings.open_config": "Otwórz config.toml w edytorze",
        "settings.no_changes": "bez zmian",
        "settings.not_saved": "nie zapisano: {reason}",
        "settings.try_again": "spróbuj ponownie",
        "settings.saved": "zapisano",
        "settings.saved_reload": " · przeładowanie modelu (kilka–kilkanaście sekund)",
        "settings.saved_restart": " · język interfejsu zmieni się po ponownym uruchomieniu programu",
        "settings.vocab_count": "nazw: {n}",
        "settings.vocab_warning": " · UWAGA: {warn}",
        "settings.no_config": "brak config.toml — utworzy go scripts\\install.ps1 (program działa na wzorcu)",
        "settings.editor_failed": "nie mogę otworzyć edytora: {error}",
        "settings.path_app_dir": "katalog programu",
        "settings.path_config": "config.toml",
        "settings.path_logs": "logi",
        "settings.path_vocabulary": "słownik",
        "settings.err_language": "nieznany język: {value} (dozwolone: {allowed})",
        "settings.err_model": "nieznany model: {value} (dostępne: {available})",
        "settings.err_level": "głośność mikrofonu: podaj liczbę całkowitą {lo}–{hi} (jest {value})",
        "settings.err_ui_language": "nieznany język interfejsu: {value} (dozwolone: {allowed})",
        "settings.err_unknown": "nieznane ustawienia: {keys}",
        "settings.lock_recording": "trwa nagrywanie — zapis po jego zakończeniu",
        "settings.lock_busy": "trwa przepisywanie — zapis po wyniku",
        "settings.vocab_warn": "{n} nazw: powyżej {limit} słownik wypiera z podpowiedzi wzorzec stylu "
                               "i tekst może stracić interpunkcję",
        "settings.vocab_disabled": "słownik wyłączony: [language] vocabulary_file jest pusty w config.toml",
        # --- panel: zakładka „Klawisze” ---
        "settings.tab_keys": "Klawisze",
        "settings.keys_help": "Klawisze dyktowania. Zmiana działa od razu, bez ponownego uruchamiania programu.",
        "settings.key_key": "Klawisz główny (język według menu)",
        "settings.key_key_pl": "Klawisz polski",
        "settings.key_key_en": "Klawisz angielski",
        "settings.key_change": "Zmień…",
        "settings.key_clear": "Wyczyść",
        "settings.key_press_title": "Naciśnij klawisz…",
        "settings.key_press": "Naciśnij klawisz dla: {field}",
        "settings.key_press_hint": "Esc anuluje",
        "settings.key_saved": "{field}: {name} · działa od razu",
        "settings.key_cleared": "{field}: wyczyszczony · działa od razu",
        "settings.key_unchanged": "{field}: bez zmian",
        "settings.key_err_empty": "klawisz główny nie może być pusty",
        "settings.key_err_duplicate": "{name} jest już przypisany: {other}",
        "settings.key_err_escape": "{name} nie może być klawiszem dyktowania: zamyka to okno i okna programu, więc "
                                   "jego odebranie mogłoby uniemożliwić zmianę klawiszy",
        "settings.key_err_unknown": "nieznany klawisz: {name}",
        "settings.key_err_language": "{field}: języka {lang} nie ma w [language] allowed w config.toml",
        "settings.key_warn_modifier": "uwaga: program połyka swój klawisz, więc {name} przestaje działać w innych "
                                      "programach (także w skrótach)",
        "settings.key_warn_typing": "Ten klawisz przestanie działać w innych programach, dopóki go tu nie wyczyścisz "
                                    "albo nie zmienisz.",
        "settings.key_warn_altgr": "uwaga: {name} to AltGr na układach takich jak polski; dopóki jest klawiszem "
                                   "dyktowania, nie wpiszesz znaków z AltGr (np. liter z ogonkami)",
        "settings.key_lock_recording": "trwa nagrywanie — zmień klawisz po jego zakończeniu",
        "settings.key_failed": "nie zmieniono klawisza: {error}",
        "vocab.unchanged": "bez zmian — model nie jest przeładowywany",
        "vocab.comments_only": "zapisano · zmieniły się tylko komentarze, model nie jest przeładowywany",
        "vocab.saved_next_start": "zapisano {n} nazw · model wczyta je przy następnym starcie",
        "vocab.saved_reload": "zapisano {n} nazw · przeładowanie modelu",
        # --- okno About ---
        "about.title": "O programie {name}",
        "about.version": "Wersja {version}",
        "about.description": "Dyktowanie w Windows, lokalnie na Twoim komputerze: przytrzymaj klawisz i mów.",
        "about.license_label": "Licencja",
        "about.license": "MIT, darmowy i otwarty kod",
        "about.author_label": "Autor",
        "about.author": "Zbudował Mateusz Kaczmarek · BCGK",
        "about.author_note": "Business Consulting Mateusz Kaczmarek",
        "about.repo_label": "Repozytorium",
        "about.notify": "Powiadom mnie o nowościach",
        "about.close": "Zamknij",
        "about.help": "Jak używać",
        "help.title": "Jak używać programu {name}",
        "help.hold": "Przytrzymaj {hotkey} i mów, potem puść: tekst trafi do schowka i do małego okienka "
                     "(gdy włączysz „Szybkie wklejanie”, od razu do aktywnego okna).",
        "help.tap": "Stuknij {hotkey} (krócej niż {seconds} s), żeby mówić bez trzymania; drugie stuknięcie kończy.",
        "help.second_key": "{hotkey} dyktuje w ten sam sposób, w języku: {lang}.",
        "help.keys": "Klawisze zmienisz w Ustawienia… → Klawisze. Można wybrać każdy klawisz oprócz Esc; przestaje on "
                     "działać w innych programach, dopóki go tam nie wyczyścisz albo nie zmienisz.",
        "help.tray": "Prawy przycisk na ikonie przy zegarze: funkcje i ustawienia.",
        "help.icon_colors": "Kolor ikony pokazuje stan: zielony gotowy, czerwony nagrywanie, żółty przetwarzanie.",
        "help.local": "Wszystko dzieje się na tym komputerze (korekta AI w chmurze tylko, jeśli ją włączysz).",
        "help.close": "Zamknij",
        "help.tip": "{name} jest gotowy. Przytrzymaj {hotkey} i mów albo stuknij go, żeby dyktować bez trzymania.",
        "help.tip_hold_only": "{name} jest gotowy. Przytrzymaj {hotkey} i mów.",
        "cli.description": "ClicktoSpeak — lokalne dyktowanie push-to-talk (offline Whisper)",
        "cli.help_selftest": "diagnostyka: konfiguracja, mikrofon, hook, schowek, model",
        "cli.help_transcribe": "transkrybuj plik audio i wypisz wynik (test)",
        "cli.help_record": "nagraj SEK sekund z mikrofonu, transkrybuj i wypisz (test)",
        "cli.help_model": "klucz modelu z [model.repos] (tylko na czas tego uruchomienia)",
        "cli.help_language": "auto albo język z listy [language] allowed, np. pl, en (tylko na czas tego uruchomienia)",
        "cli.metavar_file": "PLIK",
        "cli.metavar_seconds": "SEK",
        "cli.err_model": "nieznany model '{model}', dostępne: {available}",
        "cli.err_language": "nieznany język '{language}', dostępne: auto, {available}",
        "cli.timeout": "  [timeout {timeout:.0f} s czekając na '{wanted}']",
        "cli.fallback": "  [fallback na CPU] {message}",
        "cli.error": "  [błąd] {message}",
        "cli.send_failed": "  [wysyłka do procesu modelu nie powiodła się]",
        "cli.exited": "  [proces modelu zakończony, kod {code}]",
        "cli.ready": "gotowy: {device}/{compute}, ładowanie {load} s (łącznie ze startem procesu {total:.1f} s)",
        "cli.no_result": "brak wyniku",
        "cli.result": "język: {lang} (p={prob:.2f}){forced} · audio {audio} s · transkrypcja {secs} s · {device}",
        "cli.forced": " wymuszony",
        "cli.text": "TEKST:",
        "cli.config": "konfiguracja: {source}",
        "cli.key": "klawisz: {name} (vk=0x{vk:02X}) -> {target}",
        "cli.key_menu_language": "język z menu tray",
        "cli.menu": "język w menu: {lang} · model: {model}",
        "cli.model_missing": "model {key}: BRAK ({error})",
        "cli.mics": "mikrofony:",
        "cli.audio_error": "audio: BŁĄD {error}",
        "cli.hook_ok": "hook klawiatury: OK",
        "cli.hook_error": "hook klawiatury: BŁĄD {error}",
        "cli.clipboard_ok": "schowek (z flagami prywatności): OK",
        "cli.clipboard_error": "schowek: BŁĄD {error}",
        "cli.model_error": "model: BŁĄD",
        "cli.silence": "transkrypcja 1 s ciszy:",
        "cli.silence_detail": "({secs} s, tekst={text})",
        "cli.error_word": "BŁĄD",
        "cli.summary": "WYNIK:",
        "cli.has_errors": "SĄ BŁĘDY",
        "cli.recording": "NAGRYWAM {seconds:.0f} s z: {device} … mów teraz",
        "cli.recorded": "nagrano {seconds:.1f} s, transkrybuję…",
    },
}

_current = DEFAULT
# Języki dyktowania z [language] allowed. Podpisy trybu Auto wyliczają je w polu {langs}: listę można rozszerzyć
# w config.toml (np. o "de"), a stały napis „PL/EN” mówiłby wtedy nieprawdę o tym, spośród czego program wybiera.
_dictation_langs: tuple[str, ...] = ("pl", "en")


def normalize(value, warn: bool = True) -> str:
    """Kod języka interfejsu: "en" albo "pl"; cokolwiek innego -> "en" (z jednym ostrzeżeniem w logu)."""
    lang = str(value).strip().lower() if isinstance(value, str) else None
    if lang in SUPPORTED:
        return lang
    if warn:
        log.warning("[ui] language = %r nieznany (dozwolone: %s), używam '%s'", value, ", ".join(SUPPORTED), DEFAULT)
    return DEFAULT


def set_language(lang: str) -> str:
    global _current
    _current = normalize(lang)
    return _current


def get_language() -> str:
    return _current


def saved_language(state_path: Path) -> str | None:
    """Wybór z panelu ustawień zapisany w state.json (`ui_language`); brak albo zła wartość -> None.

    Czytane osobno, bo cts_config.load_state bierze z pliku tylko klucze, które sam zna."""
    try:
        data = json.loads(Path(state_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("ui_language") if isinstance(data, dict) else None
    return value if value in SUPPORTED else None


def language_from(cfg: dict, saved: str | None = None) -> str:
    """Język przy starcie: wybór z panelu (state.json), potem `[ui] language` z config.toml, potem "en"."""
    if saved in SUPPORTED:
        return saved
    return normalize((cfg.get("ui") or {}).get("language", DEFAULT))


def set_dictation_languages(codes) -> None:
    """Języki dyktowania do podpisów trybu Auto (pole {langs}). Brak listy albo pusta: zostają dotychczasowe."""
    global _dictation_langs
    if not isinstance(codes, (list, tuple)):
        return
    langs = tuple(str(c).strip().lower() for c in codes if str(c).strip())
    if langs:
        _dictation_langs = langs


def setup(cfg: dict, saved: str | None = None) -> str:
    """Ustawia język interfejsu na cały czas działania programu i go zwraca."""
    set_dictation_languages((cfg.get("language") or {}).get("allowed"))
    return set_language(language_from(cfg, saved))


def has(key: str) -> bool:
    return key in STRINGS[DEFAULT]


def t(key: str, /, **kw) -> str:  # klucz tylko pozycyjnie: pole tekstu może się nazywać {key}
    """Tekst w bieżącym języku, z polami w stylu str.format. Brak w bieżącym języku -> en; brak w en -> klucz."""
    for lang in (_current, DEFAULT):
        text = STRINGS.get(lang, {}).get(key)
        if text is None:
            continue
        if "{langs}" in text:
            kw = {"langs": "/".join(c.upper() for c in _dictation_langs), **kw}
        if not kw:
            return text
        try:
            return text.format(**kw)
        except (KeyError, IndexError, ValueError):
            log.warning("tekst %r (%s): złe pola formatowania", key, lang)
    return key


def variants(key: str) -> tuple[str, ...]:
    """Ten sam tekst we wszystkich językach (np. przedrostek wpisu o błędzie w historii)."""
    return tuple(dict.fromkeys(STRINGS[lang][key] for lang in SUPPORTED if key in STRINGS[lang]))


# Nazwy klawiszy jednakowe w każdym języku; pozostałe (prawy/lewy, klawisz menu) mają teksty "key.<nazwa>" w słownikach.
KEY_LABELS = {
    "caps_lock": "Caps Lock",
    "scroll_lock": "Scroll Lock",
    "pause": "Pause",
    "print_screen": "PrtSc",
    "insert": "Insert",
}


# Klawisze bez nazwy w config.toml (zapisywane tam jako "0xNN", np. spacja = "0x20"): nazwa do wyświetlenia po kodzie
# Virtual-Key. Nazwy jednakowe w każdym języku tutaj, zależne od języka w słownikach ("vk.<nazwa>").
VK_LABELS = {
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter",
    0x21: "Page Up", 0x22: "Page Down", 0x23: "End", 0x24: "Home", 0x2D: "Insert", 0x2E: "Delete",
    **{0x30 + n: str(n) for n in range(10)},  # cyfry w górnym rzędzie
    **{0x41 + n: chr(0x41 + n) for n in range(26)},  # litery A–Z
    **{0x60 + n: f"Num {n}" for n in range(10)},  # cyfry na klawiaturze numerycznej
    **{0x70 + n: f"F{n + 1}" for n in range(12)},  # F1–F12 (F13–F24 mają nazwy w config.toml)
}
VK_TEXTS = {
    0x20: "vk.space", 0x25: "vk.left", 0x26: "vk.up", 0x27: "vk.right", 0x28: "vk.down",
    # znaki OEM, które Windows przypisuje temu samemu znakowi w każdym układzie klawiatury
    0xBB: "vk.oem_plus", 0xBC: "vk.oem_comma", 0xBD: "vk.oem_minus", 0xBE: "vk.oem_period",
}
# Pozostałe klawisze OEM: znak zależy od układu (np. 0xBA to „;” w układzie US, a co innego w innych), więc nazwa
# mówi tylko, że to klawisz znaku, i podaje kod.
OEM_LAYOUT_VKS = frozenset([0xBA, 0xBF, 0xC0, 0xDB, 0xDC, 0xDD, 0xDE, 0xDF, 0xE2])


def vk_label(code: int) -> str | None:
    """Nazwa klawisza po kodzie Virtual-Key dla klawiszy bez nazwy w config.toml; None = brak nazwy."""
    if code in VK_LABELS:
        return VK_LABELS[code]
    if code in VK_TEXTS:
        return t(VK_TEXTS[code])
    if code in OEM_LAYOUT_VKS:
        return t("vk.oem", code=f"0x{code:02X}")
    return None


def key_label(name: str, names: dict | None = None) -> str:
    """Czytelna nazwa klawisza z konfiguracji — jedno miejsce dla wiersza w trayu, panelu ustawień, okna „Jak używać”,
    podpowiedzi powitalnej i wpisu w logu o klawiszach z panelu.

    names: {nazwa: kod} (cts_config.VK_CODES), żeby kod "0xNN" znanego klawisza pokazać jego nazwą; kod bez nazwy
    w konfiguracji według VK_LABELS / VK_TEXTS; F13–F24 wielkimi literami; nieznany kod jako „klawisz 0xNN”."""
    low = str(name).lower().strip()
    if not low:
        return t("key.none")
    code = None
    if low.startswith("0x"):
        try:
            code = int(low, 16)
        except ValueError:
            code = None
    if code is not None and names:
        known = next((n for n, vk in names.items() if vk == code), None)
        if known is not None:
            return key_label(known)
    if has(f"key.{low}"):
        return t(f"key.{low}")
    if low in KEY_LABELS:
        return KEY_LABELS[low]
    if low[:1] == "f" and low[1:].isdigit():
        return low.upper()
    if code is not None:
        label = vk_label(code)
        if label is not None:
            return label
    if low.startswith("0x"):
        return t("key.code", code="0x" + low[2:].upper())
    return str(name)


def lang_name(code) -> str:
    """Nazwa języka dyktowania (pl, en, de, auto) w języku interfejsu; inne kody bez tłumaczenia (np. "fr")."""
    key = f"lang.{code}"
    return t(key) if has(key) else str(code)
