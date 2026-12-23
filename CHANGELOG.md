# Changelog

All notable changes to ClicktoSpeak are listed here, newest first.

## 1.0.1

### Dictation languages
- Languages other than Polish and English: the README describes how to add one in `config.toml`
  (`[language] allowed`, optional style example in `[language.prompt]`). Measured for German.
- The Auto entry in the tray menu and in Settings lists the languages from `[language] allowed` (for example
  "PL/EN/DE") in place of a fixed "PL/EN". German is shown by its name.

## 1.0.0 — first public release

First public release under the MIT License.

### Dictation
- Push-to-talk dictation from the system tray: hold a key (Right Ctrl by default) and speak; a short tap locks
  recording until the next tap. The Menu key (next to Right Ctrl) dictates in English by default
  (`[hotkey] key_en = "menu"`); an optional Polish key is available too. An existing `config.toml` keeps its own keys.
- Fully local transcription with Whisper (faster-whisper / CTranslate2): `large-v3` by default, `large-v3-turbo`
  as a faster option.
- Text goes to the clipboard and an editable result window (*Copy*, *Copy and close*), or with *Quick add* straight
  into the active window.
- Polish and English with automatic language choice and a cross-check when detection is unsure, so English speech
  is not "translated" into Polish.
- Style examples per language for better punctuation.
- Long recordings (up to 10 minutes by default) are cut at pauses and transcribed piece by piece, without losing
  speech or cutting words.
- Live preview: finished pieces are transcribed while you speak, in a window that does not take the focus, so the
  final text of a long dictation appears a few seconds after releasing the key. Older "draft" mode available.
- Hallucination filters for background noise: trimmed silent tail, removed prompt echoes, loops, filler phrases
  after the end of speech and text in a foreign alphabet; quiet background pieces are skipped.
- Names vocabulary (`vocabulary.txt`): names the model should spell correctly, edited in a file or in the settings
  panel.

### File transcription
- *Transcribe a file* in the tray menu: choose the language (auto, Polish, English) and an audio or video file; the
  result window opens at once with the progress in percent, the estimated time left and the draft text; the final
  text is saved as a `.txt` file next to the recording (an existing file is never overwritten). The file is read and transcribed locally. One file at a time, with *Stop transcribing the file*.
  The clipboard is left alone and nothing is pasted. Logs record only the file type, length and times, never the
  file name.

### Dictation keys
- Keys are changed at any time in *Settings… → Keys* (main, Polish and English key): *Change…* takes the next key
  you press, *Clear* switches off the Polish or English key, and the change works at once without a restart and is
  remembered. Left and right Ctrl/Shift/Alt are told apart.
- Any key can be a dictation key, also a letter, a digit or Space, with a one-sentence warning that it stops working
  in other programs until you clear or change it. Shift/Ctrl/Alt/Windows get a warning, Right Alt a separate one
  about AltGr (accented letters). The panel refuses a key used twice, an empty main key, Esc (it closes the
  program's windows), an unknown key name and a Polish or English key whose language is not allowed.
- A newly chosen key starts working after you release it: choosing a key never starts a recording and never leaves
  the key "held down" in Windows. The keyboard listener swallows a key release only after it swallowed the press,
  and nothing is injected into Windows.
- Keys have readable names in English and Polish in the tray, *Settings… → Keys*, *How to use…* and the
  first-start tip: Space, Enter, Tab, letters, digits (numeric keypad as `Num 0`…), F1–F12, arrows and so on.
  Punctuation keys whose character depends on the keyboard layout show as `OEM key 0xNN`. `config.toml` keeps
  its own names (`"0xNN"`).

### Hardware
- Automatic device choice (`[model] device = "auto"`): NVIDIA GPU with CUDA when available, otherwise the CPU,
  without a failed CUDA attempt on computers without an NVIDIA card.
- Precision tried in order on the GPU and the CPU (`compute_type_* = "auto"`), automatic number of CPU threads.
- Lighter model (`large-v3-turbo`) in the CPU fallback mode when it is downloaded.
- Automatic fallback from GPU to CPU when CUDA fails during loading or transcription.
- *Free GPU* in the tray and optional unloading after 10, 20 or 60 minutes without dictation.
- Model process watchdog: a hung model process is restarted and the waiting recordings are sent again.

### Microphone and media
- Microphone volume guard (off by default): restores the level of the default Windows microphone when other apps
  lower it.
- Built-in media pause (off by default): pauses music and video while any app uses the microphone and resumes only
  what it paused; optionally also while dictating in ClicktoSpeak.
- Media pause, second trigger (off by default): pauses the earlier player when another app starts playing and
  resumes it when that app stops, about 0.3–0.6 s after the other player starts (`[audio] media_pause_other_delay`,
  0.3 s by default, at least 0.2 s); apps without a media session keep a longer 2 s threshold that ignores
  notification sounds. Shares the register of own pauses with the microphone trigger.
- Fading (`[audio] media_pause_fade`, on by default, also in *Settings…*): when another app starts playing, the
  earlier player fades out at once (its app volume in the Windows mixer), is paused once the new sound is confirmed
  and fades back in after resuming; a short false alarm only fades it back. Resuming after the microphone pause also
  fades in (the pause itself is instant). The app volume is saved before fading and always restored: on quit, when
  the option is turned off, after an error and, after a crash, at the next start; a volume you change yourself in
  the mixer wins. Check script: `bench/media_fade_check.py`.

### Interface
- Tray menu with *Features* and *Tools* submenus, *Settings…* and *About…*, coloured status icon, recent texts kept
  in memory.
- Settings panel: dictation language, model, switches, microphone volume level, dictation keys, names vocabulary,
  interface language, paths.
- Interface in English (default) or Polish.
- First steps for new users: a *How to use…* window (in *Tools* and as a link in *About…*) with the keys from the
  configuration, and a one-time notification after the first start once the model is ready.
- The configuration template `config.example.toml` is commented in English, and *How to use…* says where the text
  goes by default (clipboard and result window) and with *Quick add* (active window).
- A missing Whisper model and a model that cannot be loaded are reported in the interface language, with the
  fix: run `scripts\download-model.py` or the installer again.
- When a recording waits for the model to load (after the model was unloaded), the icon and tooltip show
  *loading model…* instead of *processing…*.

### Optional AI correction (experimental, off by default)
- Local correction of punctuation, letter case, obvious mishearings and stutters with a GGUF model through
  llama.cpp, with a safeguard that rejects large changes and keeps only safe edits; the original is always
  available. Works with any GGUF model. The example model is licensed for non-commercial use only.
- Local Ollama server as an alternative backend.
- The local correction switch accepts only local backends (`llama_cpp`, `ollama`): a cloud backend written into
  `config.toml` is refused, so the dictated text can reach the cloud only through the separate cloud switch.
- Cloud correction (Anthropic) behind an explicit, never remembered switch with a warning: the dictated text leaves
  the computer. The optional firewall rules block it.
- Correction that cannot start shows one plain sentence with advice (not installed, model file missing, cannot run
  on this computer, not enough graphics card memory; for cloud correction also no API key, refused or limit
  reached, no connection) instead of a raw system error. The technical detail stays in the log.
- Installed separately with `scripts\install-correction.ps1`: llama-cpp-python 0.3.36 by default (another version
  with `-LlamaVersion`), and a self-check after installation that explains what to try and exits with a non-zero
  code when it fails.

### Privacy and installation
- Start at sign-in runs the program at normal priority (the Task Scheduler default is below normal, which can make
  the model load very slowly on a busy computer).
- Audio stays in memory, transcripts are not written to disk, logs contain no dictated text, no telemetry. The
  clipboard entry stays out of the Win+V history and the cloud clipboard by default.
- Installer without administrator rights (`scripts\install.ps1`) in English or Polish: a short dialog at the start
  with three questions (language, start at sign-in, firewall rules; the device only when the graphics card cannot
  be checked), each a numbered list answered with one key press (the option's number, Enter for the default, arrow
  keys), and line-by-line answers with `-LineInput` or when single keys cannot be read. Pressing only Enter gives
  the recommended installation (start at sign-in and firewall rules: yes). Then a summary with one confirmation,
  and the installation runs without questions. A refused administrator consent does not stop the installation.
- The installer does not ask about the Whisper model or the keys: the model is downloaded during the installation
  (not again if it is already there; `-NoModel` skips it), and the keys are the defaults or those in an existing
  `config.toml` (`-Key` / `-KeyEn` set them).
- Every question has an option (for example `-Language`, `-NoAutostart`, `-Firewall`); `-Yes` installs without
  questions and adds autostart and firewall rules only with `-Autostart` / `-Firewall`; `-DryRun` shows the plan
  without changes. Python 3.11 check, dependencies pinned by `requirements.lock.txt`, optional CPU-only
  installation. Uninstaller: `scripts\uninstall.ps1`.
- On a computer without an NVIDIA card the installer downloads the lighter `large-v3-turbo` (about 1.5 GB instead
  of 3 GB, `[model] default_cpu`) and sets it as `[model] default` in a new `config.toml`, so the program starts
  without extra steps; the summary shows this model. `-Model` and an existing `config.toml` keep their model.
- The other scripts (`install-correction.ps1`, `uninstall.ps1`, `firewall-block.ps1`, `download-model.py`) print
  their messages in English or Polish: `-Language en|pl` (`--language` for `download-model.py`), otherwise
  `[ui] language` from an existing `config.toml`, otherwise English. The installer passes its language to the
  scripts it runs.
- Optional Windows Firewall rules that block all network traffic for the program (`scripts\firewall-block.ps1`).
- Command-line checks (`--selftest`, `--transcribe-file`, `--record`): a Whisper model that is not downloaded is
  reported in the console with the way to download it; `--selftest` lists it as missing and checks the rest.
