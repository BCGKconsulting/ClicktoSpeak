# ClicktoSpeak

English · [Polski](README.pl.md)

Local dictation for Windows: hold a key, speak, and the text is ready in the active window or in the clipboard.

**Requirements:** Windows 11, Python 3.11 (64-bit), about 4 GB of disk space; an NVIDIA GPU is recommended, the
CPU works too (slower).

**Quick start:**

1. Install Python 3.11: `winget install -e --id Python.Python.3.11`
2. Download the repository (*Code → Download ZIP*) and unpack it, for example to `%LOCALAPPDATA%\ClicktoSpeak`.
3. In that folder run `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1` and press Enter at
   every question.

Built by Mateusz Kaczmarek · [BCGK](https://bcgkconsulting.com) (Business Consulting Mateusz Kaczmarek).
Free under the MIT License.

> Need this tailored to your team? [Get in touch](https://bcgkconsulting.com/clicktospeak/#contact).
> [Notify me about what's new](https://bcgkconsulting.com/clicktospeak/#updates)

## Contents

[What it is](#what-it-is) · [Features](#features) · [Hardware requirements](#hardware-requirements) ·
[Installation](#installation) · [First run and keys](#first-run-and-keys) · [Names vocabulary](#names-vocabulary) ·
[Configuration](#configuration) · [Privacy and firewall](#privacy-and-firewall) ·
[AI correction (optional)](#ai-correction-optional) · [Troubleshooting](#troubleshooting) ·
[Uninstalling](#uninstalling) · [Licenses](#licenses) · [Contributing](#contributing)

## What it is

ClicktoSpeak is push-to-talk dictation that runs entirely on your computer. It records from the microphone into
memory, transcribes the speech with Whisper ([faster-whisper](https://github.com/SYSTRAN/faster-whisper) /
CTranslate2) and puts the text into the clipboard and a small result window, or pastes it straight into the
active window. It lives in the system tray.

It is made for people who dictate a lot on Windows (e-mails, notes, documents, chat) and do not want their voice
or text to leave the computer. It is tuned for **Polish and English**, including mixed sentences; other Whisper
languages can be enabled in `config.toml`, but the interface, the style examples and some filters cover only
these two languages.

The repository is published **as is**: issues and suggestions are welcome, but there is no guarantee of support.

## Features

- **Push-to-talk dictation**: hold a key and speak; a short tap locks recording until the next tap.
- **Long recordings**: up to 10 minutes per recording by default. Long recordings are cut at pauses in speech
  and transcribed piece by piece, so no minutes of speech get lost and no word is cut in half.
- **File transcription**: *Transcribe a file* in the tray menu turns an audio or video file (MP3, WAV, M4A, OGG,
  MP4 and others) into text. Choose the language in the menu, then the file. The result window opens at once and shows the
  progress in percent, the estimated time left and the draft text as it is transcribed. The final text is also
  saved as a `.txt` file next to the recording. The file is processed locally, like dictation. One file at a
  time; *Stop transcribing the file* cancels it. Transcription took a third to a half of the recording's length
  on the GPU used for development; expect longer on a CPU.
- **Live preview**: while you speak, a small window that does not take the focus shows finished pieces of text.
  Pieces are transcribed while you are still talking, so the final text of a long dictation appears a few
  seconds after you release the key.
- **Automatic language choice** between Polish and English, with a cross-check when the detection is unsure
  (it prevents English speech from being "translated" into Polish). You can also force a language.
- **Names vocabulary**: your own list of names (people, customers, tools) that the model should spell correctly.
- **Automatic GPU/CPU choice**: an NVIDIA GPU (CUDA) when it is available, otherwise the CPU, with a lighter model
  on the CPU and automatic fallback when the GPU fails.
- **Microphone volume guard** (off by default): restores the microphone level when another app (a messenger with
  automatic gain control, for example) keeps lowering it.
- **Built-in media pause** (off by default): pauses music and video in the browser or Spotify while any app uses
  the microphone (a call, dictation), and resumes only what it paused itself. A separate switch also pauses the
  earlier player when another app starts playing and resumes it afterwards (two tabs of one browser count as one app).
  By default the earlier player fades out at once (its app volume in the Windows mixer, not the main volume), is
  paused once the new sound is confirmed, and fades back in after resuming; a false alarm only fades it back. The
  app volume is always restored, even after a crash (at the next start). Turn it off in *Settings…* or with
  `[audio] media_pause_fade = false`.
- **Frees the GPU when idle** (optional): unloads the model after 10, 20 or 60 minutes without dictation, so games
  and other programs get the video memory back. "Free GPU" in the tray does the same at any time.
- **Settings panel**: the most common options, the names vocabulary and the interface language in one window.
- **Interface in English or Polish** (English by default).
- **Hallucination filters**: removes typical Whisper artefacts on background noise ("Thank you", repeated
  prompts, loops, text in a foreign alphabet).
- **Privacy**: by default audio and transcripts stay on the computer; the only exception is the optional cloud
  correction, which has its own switch and shows a warning when you turn it on. Logs contain no dictated text, no
  telemetry.
- **Optional AI correction** of punctuation and obvious mishearings with a local language model (experimental,
  off by default).

## Hardware requirements

Supported setup: **Windows 11 with an NVIDIA graphics card**. The CPU alone works as a fallback mode (slower),
without performance promises. AMD and Intel graphics cards are not accelerated: on them ClicktoSpeak runs on the
CPU.

The "Source" column says where a number comes from: "measured" means a result file in `bench/` of this
repository; "informal measurement" means the author's informal measurement on one laptop with a 6 GB NVIDIA card,
without a result file; "estimate" values have not been measured.

| Item | Minimum | Recommended | Source |
|---|---|---|---|
| System | Windows 11 x64 | Windows 11 x64 | Windows 11: tested. Windows 10: not tested |
| Python | 3.11, 64-bit (the installer looks for exactly 3.11; use the 64-bit build) | 3.11 | `scripts\install.ps1` |
| NVIDIA GPU, model `large-v3` (default, `int8_float16`) | 4 GB VRAM, Turing generation or newer, driver supporting CUDA 12 | 6 GB VRAM | Model uses about 1.6 GB VRAM: measured. 6 GB card: informal measurement. 4 GB and generation: estimate |
| NVIDIA GPU, `large-v3` with `float16` | 6 GB VRAM | — | About 2.9 GB VRAM: measured |
| NVIDIA GPU, `large-v3-turbo` | about 2–3 GB VRAM | 4 GB VRAM | Estimate (turbo VRAM was not measured) |
| NVIDIA GPU with local AI correction | 6 GB VRAM (Whisper 1.6 GB + correction model 2.4 GB) | 8 GB VRAM | +2.4 GB for the correction model and a 6 GB card: informal measurement. 8 GB: estimate |
| CPU only (fallback) | 4 cores with AVX2, 8 GB RAM, model `large-v3-turbo` (the installer downloads it on such a computer) | 8 cores, 16 GB RAM | Requirements: estimate. Speed: informal measurement, see below |
| AMD / Intel GPU | as "CPU only" | — | No acceleration |
| Disk | about 0.9 GB for `.venv` (with CUDA libraries) + about 1.5 GB (`large-v3-turbo`) or about 3 GB (`large-v3`) | + 2.1–2.5 GB correction model + about 0.5 GB for its library | `.venv`: informal measurement. Models and correction library: sizes given by the download scripts |
| Microphone | any microphone that works in Windows | — | — |

Speed of the default `large-v3` (`int8_float16`), measured: a 10.4 s recording is transcribed in about 2.1–2.2 s,
loading the model takes about 8.4 s, and long recordings take about 0.2 s per second of speech. `large-v3-turbo`
is about twice as fast (informal measurement: 11 s of audio in 0.9 s instead of 1.9 s with `large-v3`); its loading
time was not measured. With the live preview, the final text of a long dictation appears within about 2.3 s after
releasing the key (95th percentile; informal measurement). On the CPU it is much slower: a 49 s recording was
transcribed in about 70 s with `large-v3-turbo` (informal measurement on a 6-core laptop CPU, with other programs
running), and the live preview turns itself off.

## Installation

Everything below runs **without administrator rights**, except the optional firewall rules.

1. **Install Python 3.11 (64-bit)** with the `py` launcher, from [python.org](https://www.python.org/downloads/)
   or with:

   ```powershell
   winget install -e --id Python.Python.3.11
   ```

   If you do not have the `py` launcher, pass the interpreter to the installer with `-Python <folder>\python.exe`.

2. **Get the code**: on the repository page choose *Code → Download ZIP* and unpack it, or clone it with git.
   Put it in `%LOCALAPPDATA%\ClicktoSpeak` (recommended: a folder you can write to without administrator rights).

3. **Run the installer** in PowerShell, in the program folder:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1
   ```

   `-ExecutionPolicy Bypass` applies only to this one command; it does not change the system policy.

   **Usually three questions (four when the installer cannot check the graphics card); Enter is enough.** The
   installer asks everything at the start and then runs without questions. Pressing only Enter gives the
   recommended installation:

   1. Language: English (or Polski): the installer language and, in a new `config.toml`, the program interface
      (`[ui] language`). This first question is bilingual, because no language is chosen yet.
   2. Device: an NVIDIA graphics card is detected automatically; the installer asks only when it cannot check.
   3. Start at sign-in: *Yes*.
   4. Firewall rules that block network access for the program: *Yes*. They need administrator rights: Windows asks
      once for consent (one UAC window) just for this step. If you refuse, the installation still finishes and
      tells you the one command to add the rules later. The rules also block the optional cloud correction (see
      [AI correction](#ai-correction-optional)).

   Each question is a numbered list with the default first, marked with `>`; a single key answers it (Enter, the
   option's number, a letter or the arrow keys), and with `-LineInput` (for screen readers) or when single keys
   cannot be read you type the answer and press Enter. A session where only Enter was pressed looks like this
   (the chosen option is written after each question):

   ```text
   [1/3] Language / Język
     > 1) English   (Enter = default / domyślne)
       2) Polski
   Graphics card: NVIDIA GeForce RTX 3060. The program will use it (NVIDIA CUDA).

   [2/3] Start ClicktoSpeak automatically when you sign in?
     > 1) Yes   (Enter = default)
       2) No

   [3/3] Add firewall rules that block network access for the program?
     > 1) Yes   (Enter = default)
       2) No
   Whisper model large-v3 (about 3 GB) will be downloaded during the installation.

   Summary:
     ...
   Start installation?
     > 1) Yes   (Enter = default)
       2) No
   ```

   The installer does not ask about the Whisper model or the dictation keys. The model is downloaded during the
   installation, before the firewall rules are added (one that is already downloaded is not downloaded again). A
   new installation gets the default keys (Right Ctrl, and the Menu key for English), an existing `config.toml`
   keeps its own; you change them in the program, *Settings… → Keys*.

   After the questions you get a summary and one confirmation, *Start installation?* (*No* ends without any
   change). When `config.toml` already exists, its values are the defaults and only the values you change are
   written. Then the installer creates `.venv` with Python 3.11; installs the dependencies from PyPI with versions
   pinned by `requirements.lock.txt` (with the NVIDIA CUDA libraries unless the CPU was chosen); copies the Python
   interpreter to `.venv\Scripts` as `ClicktoSpeak.exe` (main process) and `clicktospeak-worker.exe` (model
   process); creates `config.toml` and `vocabulary.txt` from the templates (existing files are never
   overwritten); downloads the model (unless `-NoModel`); starts the program; and ends with *What next*.

   Options for scripts and repeated runs; an option you pass replaces its question:

   | Option | What it does |
   |---|---|
   | `-Language en\|pl` | installer language (language question) |
   | `-CpuOnly` | no CUDA libraries (computer without an NVIDIA card); the program runs on the CPU, and a new installation gets the lighter `large-v3-turbo` model. When switching an existing installation from GPU to CPU, delete `.venv` and install again |
   | `-Gpu` | with the CUDA libraries for an NVIDIA card, without detection (device question) |
   | `-DownloadModel` | download the Whisper model (the default) |
   | `-NoModel` | do not download the model; the summary says how to download it yourself before the firewall rules are added |
   | `-Model <key>` | which model to download: a key from `[model.repos]` in `config.toml` (default: `[model] default`, that is `large-v3`; on a computer without an NVIDIA card, in a new installation: `[model] default_cpu`, that is `large-v3-turbo`) |
   | `-Key <name>` | dictation key, for example `right_ctrl` (without this option: the default or the existing `config.toml`) |
   | `-KeyEn <name>` | second key that forces English; `none` = no key |
   | `-Autostart` | register the Task Scheduler task "ClicktoSpeak" (start at logon, restart after a crash, normal user rights) (autostart question) |
   | `-NoAutostart` | do not register the task (autostart question) |
   | `-NoTask` | do not register the task even with `-Autostart` |
   | `-Firewall` | add firewall rules that block network access for the program (without administrator rights: one consent window, UAC) (firewall question) |
   | `-NoFirewall` | no firewall rules (firewall question) |
   | `-Yes` | no questions: options and defaults, summary without confirmation (same as `-NonInteractive`); the model is downloaded unless `-NoModel`; start at sign-in and firewall rules only with `-Autostart` / `-Firewall` |
   | `-DryRun` | questions and summary, then the plan of steps; changes nothing |
   | `-LineInput` | answer the questions line by line (type, then Enter) instead of single keys, for example with a screen reader |
   | `-Python <file>` | use this Python 3.11 interpreter (when there is no `py` launcher) |
   | `-NoStart` | do not start the program at the end |
   | `-SkipVenv` | do not create `.venv` or install dependencies (`.venv` must exist) |

   **Without questions** (scripts, remote sessions): add `-Yes`. The installer also switches to this mode by
   itself when its input is not interactive (redirected input, a session without a console). Without questions
   the system changes stay careful: the autostart task and the firewall rules are added only when you pass
   `-Autostart` / `-Firewall` (the *Yes* defaults apply to the dialog with a person), and nothing waits for a
   consent window unless you pass `-Firewall`. For example:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -Yes -Language pl -Key f13 -NoModel
   ```

   Exit codes: `0` done or cancelled at the confirmation, `1` installation error (the message says what to do),
   `2` wrong options.

   **Language of the other scripts.** `install-correction.ps1`, `uninstall.ps1`, `firewall-block.ps1` and
   `download-model.py` print their messages in English or Polish: in the language given with `-Language en|pl`
   (`--language en|pl` for `download-model.py`), otherwise in `[ui] language` from an existing `config.toml`,
   otherwise in English. The installer passes its own language to the scripts it runs (model download, firewall
   rules).

4. **The Whisper model** (about 3 GB for `large-v3`, 1.5 GB for `large-v3-turbo`) is downloaded once from
   huggingface.co into the local Hugging Face cache (`%USERPROFILE%\.cache\huggingface\hub`). The program itself
   never downloads anything. If you skipped it with `-NoModel`, download it before the firewall rules are
   added (they cut the program's Python off from the network):

   ```powershell
   .venv\Scripts\python.exe scripts\download-model.py              # model from [model] default in config.toml
   .venv\Scripts\python.exe scripts\download-model.py large-v3-turbo
   ```

   **Computer without an NVIDIA card:** the installer detects it (or use `-CpuOnly`) and, in a new installation,
   downloads the lighter `large-v3-turbo` (about 1.5 GB, `[model] default_cpu`) instead of `large-v3` (about 3 GB).
   It also sets this model as `[model] default` in the new `config.toml`, so the program starts with it without any
   extra step; the summary before the confirmation shows the model and its size. To get `large-v3` anyway, pass
   `-Model large-v3`. An existing `config.toml` keeps its model.

5. **Antivirus.** `ClicktoSpeak.exe` and `clicktospeak-worker.exe` are renamed, unsigned copies of `pythonw.exe`
   (that is how the firewall rules can target exactly this program). Some antivirus products may block them on
   first use. If that happens, add an exception for the program's `.venv\Scripts` folder (for the optional AI
   correction: the whole `.venv` folder).

The installer is safe to run again: it keeps `config.toml`, `vocabulary.txt` and the downloaded models. After
updating Python 3.11 run `scripts\install.ps1 -SkipVenv -NoModel -Yes` to refresh the interpreter copies in
`.venv\Scripts`.

## First run and keys

A microphone icon appears in the tray. Its colour shows the state: **blue** loading the model, **green** ready,
**red** recording, **yellow and pulsing** processing, **grey** model unloaded (GPU free), **purple** error.
Hovering shows the details (model, GPU/CPU, language). After the first start, once the model is ready, a single
notification reminds you how to dictate. *Tools → How to use…* (also a link in *About…*) shows a short guide with
the keys from your configuration.

- **Hold Right Ctrl and speak**, release it: after a moment the text appears. The **Menu key** (next to Right Ctrl)
  works the same way but always dictates in English.
- **Tap** the key (shorter than 0.4 s) to lock recording and speak hands-free; the next tap finishes.
- A recording ends by itself after 10 minutes (`[hotkey] max_recording_seconds`).

The program **swallows** its keys, so other programs do not see them (use Left Ctrl for shortcuts).

**Changing the keys**: *Settings… → Keys* has three rows: the main key (language from the menu), the Polish key and
the English key. *Change…* opens a small "Press a key…" window that takes the next key you press (Esc cancels);
*Clear* switches off the Polish or English key. The change works at once, without a restart, and is remembered in
`state.json`; the keys line in the tray, *How to use…* and the welcome tip follow it. You can choose any key, also a
letter, a digit or Space: a swallowed key stops working in other programs until you clear or change it here, and the
panel says so in one sentence. Shift, Ctrl, Alt and Windows get a short warning; Right Alt gets a separate one,
because on layouts with AltGr (such as Polish) it stops accented letters. The panel refuses a key used twice, an
empty main key, Esc (it closes the "Press a key…" window and the program's windows), an unknown key name, and a
Polish or English key whose language is not in `[language] allowed`. Left and right
Ctrl/Shift/Alt are different keys. Keys cannot be changed while recording. A newly chosen key starts working after
you release it, so choosing a key never starts a recording and never leaves the key "held down" in Windows.

In `config.toml` the same keys are `[hotkey] key`, `key_pl` and `key_en` (`right_ctrl`, `left_ctrl`, `right_shift`,
`left_shift`, `right_alt`, `left_alt`, `caps_lock`, `menu`, `scroll_lock`, `pause`, `print_screen`, `insert`,
`f13`..`f24` or any virtual-key code `"0xNN"`; empty = off). Defaults: `key = "right_ctrl"`, `key_en = "menu"`,
`key_pl = ""`. An existing `config.toml` keeps its own keys; once you change the keys in the panel, the panel's
choice wins.

**Result window**: the text (you can edit it) with *Copy*, *Copy and close* and *Close*. The text is already in
the clipboard when the window appears, so Ctrl+V works right away. Esc closes the window, Ctrl+Enter copies and
closes.

**Tray menu** (right click; left click shows the last text):

- status and keys;
- *Show last text…*, *Recent texts* (the last five transcriptions, in memory only; a click copies);
- *Dictation language*: Auto (detect PL/EN), Polish, English (more:
  [Other dictation languages](#other-dictation-languages));
- *Model*: `large-v3` (best quality, default) or `large-v3-turbo` (faster, see [Hardware requirements](#hardware-requirements));
- *Features*: *Quick add* (paste into the active window without the result window), *Live preview*, *AI correction
  (local model)*, *AI correction in the CLOUD*, *Mic volume guard*, *Pause media when the microphone is in use*
  with *…also while dictating here*, *Pause media when another app starts playing*, and *Free GPU when idle*
  (never / 10 / 20 / 60 min);
- *Tools*: *Free GPU (unload model)* / *Load model*, *Open program folder…*, *Open log…*, *How to use…*;
- *Settings…*, *About…*, *Quit*.

With **Quick add**, Ctrl+V goes wherever your cursor is, including a terminal or a chat, so mind the focus. If no
other window has the focus, the result window is shown instead.

**Interface language**: English by default; switch to Polish in *Settings… → General → Interface language* or with
`[ui] language = "pl"` in `config.toml`. The change takes effect after restarting the program.

**Autostart**: the installer registers the Task Scheduler task "ClicktoSpeak" (15 s after logon) when you answer
*Yes* to the start-at-sign-in question (the default); without questions (`-Yes`) only with `-Autostart`. Without
the task, start the program with `.venv\Scripts\ClicktoSpeak.exe clicktospeak.py` in the program folder (or
`Start-ScheduledTask ClicktoSpeak` when the task exists). A second instance closes by itself.

## Names vocabulary

`vocabulary.txt` in the program folder lists names the model tends to get wrong: people, customers, products,
tools. One name per line, `#` starts a comment, written exactly as it should be spelled. The installer creates the
file from `vocabulary.example.txt`.

Edit it in *Settings… → Names vocabulary* (*Save and reload model* makes new names work from the next dictation)
or in a text editor (then *Tools → Free GPU*, *Load model*, or restart the program).

The list is a **hint** added to the model's prompt, not a find-and-replace: correct spelling becomes much more
likely, but it is not guaranteed, and the list is shared by all languages. Keep it short (a few dozen names at
most): the panel warns above 60 names, because a long list pushes the punctuation style example out of the prompt.
A name cannot contain `#`. The vocabulary content never goes to the logs (only the number of names).

## Configuration

- **Tray menu and Settings panel**: changes work right away and are remembered in `state.json`; the exceptions
  are the interface language (after a restart) and the model and the names vocabulary (the model reloads).
- **`config.toml`**: everything else; each option is described in the file (template: `config.example.toml`).
  Changes need a program restart (*Quit*, then start again). Some keys are only start values: once the menu or the
  panel has changed them, the value in `state.json` wins. Deleting `state.json` restores the values from
  `config.toml`.

Common settings:

| Setting | What it does |
|---|---|
| `[hotkey] key`, `key_pl`, `key_en` | push-to-talk keys (start values; easier in *Settings… → Keys*) |
| `[audio] device` | `"default"` or part of the microphone name from Windows Sound settings |
| `[model] default`, `default_cpu` | model on the GPU and the lighter model for the CPU fallback |
| `[model] device` | `auto` (default: NVIDIA GPU when available, otherwise CPU), `cuda` or `cpu` |
| `[model] compute_type_cuda`, `compute_type_cpu` | `auto` tries the precisions in order; or a fixed value such as `"int8_float16"` |
| `[model] cpu_threads` | `0` = automatic |
| `[model.repos]`, `[model.paths]` | other models: a repository in the local Hugging Face cache or a folder with `model.bin` |
| `[language] allowed`, `mode`, `cross_check` | languages for Auto, start language, cross-check when detection is unsure |
| `[language.prompt]` | style examples that set punctuation, per language (empty = none) |
| `[live] mode` | `chunks` (default), `draft` (older quick draft) or `off` |
| `[ui] language`, `quick_add`, `pulse_processing` | interface language, start value of Quick add, pulsing icon |
| `[privacy] clipboard_history` | `false` (default) = keep the text out of the Win+V history and cloud clipboard |

### Other dictation languages

Polish and English are set up out of the box. The Whisper model knows more languages. To add one:

1. In `config.toml`, section `[language]`, add the language code to `allowed`. For German:
   `allowed = ["pl", "en", "de"]`.
2. Optional: in `[language.prompt]`, add a style example in that language (a few short sentences, as for `pl`
   and `en`). The template `config.example.toml` has one for German.
3. Restart the program (*Quit*, then start again).

The language then appears in the tray menu under *Dictation language* and *Transcribe a file*, and in
*Settings…*. Auto chooses among all the languages in `allowed`.

German was measured on 20 public test recordings (FLEURS, 4 minutes of speech, `large-v3` on the GPU). Without
a style example 3.3% of the words were wrong, with the example 2.8%. In Auto with `pl`, `en` and `de` the program
chose the right language in 40 of 40 recordings (20 German, 10 Polish, 10 English). Other languages were not
measured.

Limits:

- The interface stays in English or Polish.
- The separate keys that force a language exist only for Polish and English. Choose another language in the tray
  menu or leave Auto.
- The filter for stock phrases that the model adds after speech ("Thank you") knows only Polish and English
  phrases. In the German test, silence or quiet noise left at the end of a recording did not add any text.
- A language other than Polish, English and German is shown in the menu as its code.

Command-line diagnostics (in the program folder, with a console):

```powershell
.venv\Scripts\python.exe clicktospeak.py --selftest
.venv\Scripts\python.exe clicktospeak.py --transcribe-file recording.wav --language en
.venv\Scripts\python.exe clicktospeak.py --record 5
```

## Privacy and firewall

- **Audio** stays in memory: microphone → RAM → a Windows named pipe to the model process → text. No temporary
  files. The only exception is the diagnostic option `[privacy] keep_last_recording = true`, which overwrites one
  file, `debug\last.wav` (off by default).
- **Text** goes to the clipboard, the result window and the in-memory history of the last five texts. Nothing is
  written to disk. By default the clipboard entry is marked "do not keep in clipboard history (Win+V), do not sync
  to the cloud".
- **Logs** in `logs\` contain times, lengths, counts, device names and errors, never dictated text and never the
  vocabulary content. Log messages are in Polish.
- **No telemetry.** The program turns off the Hugging Face libraries' network access and telemetry
  (`HF_HUB_OFFLINE`, `HF_HUB_DISABLE_TELEMETRY`) and loads the model from disk.
- **When the network is used**: only by the installation scripts (PyPI packages, the Whisper model from
  huggingface.co; for the optional AI correction also the llama-cpp-python wheel index and the correction model)
  and by the optional cloud correction, which is off by default and sends the dictated text to Anthropic. The
  optional local correction through Ollama talks only to a server on the same computer (`127.0.0.1`). Details:
  [SECURITY.md](SECURITY.md).

**Firewall (optional, extra protection).** `scripts\firewall-block.ps1` (run as administrator, or `install.ps1
-Firewall`) adds Windows Firewall rules that block all incoming and outgoing traffic for `ClicktoSpeak.exe`,
`clicktospeak-worker.exe`, `python.exe` and `pythonw.exe` in `.venv\Scripts`. The rules apply to these four files
by their path: they do not cover other programs on the computer or name lookups (DNS) done by Windows itself. Add
the rules after downloading the model, because `pip` and `download-model.py` from `.venv` lose network access too.
Remove them in PowerShell opened as administrator in the program folder (a new administrator window starts in
another folder, so go to the program folder first with `cd`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\firewall-block.ps1 -Remove
```

`install-correction.ps1` works with the rules in place: it downloads with the base Python 3.11, not the one in
`.venv`. The rules **also block the optional cloud correction**, because it runs in the program's model process: to
use it, remove the rules with the command above.

## AI correction (optional)

**Experimental and off by default.** After transcription, a small local language model fixes punctuation, letter
case, obvious mishearings and stutters ("the the") without changing the content or style. A safeguard rejects a
correction that changes more than 15% of the words, and from an accepted correction the program keeps only
punctuation, letter case, similar-sounding word swaps and removed stutters. The original is available in the
result window (*Show original (no correction)*); with *Quick add* there is no result window, so the original is not
shown. Correction adds time (author's informal measurement on one laptop
with a 6 GB NVIDIA card: 0.6–1.4 s for 15–80 words, 2–3.5 s for about 130 words) and about 2.4 GB of VRAM.

Installation (no administrator rights; downloads with the base Python 3.11):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-correction.ps1
```

| Option | What it does |
|---|---|
| `-Cpu` | llama-cpp-python wheel without CUDA (no NVIDIA card, or an installation made with `-CpuOnly`) |
| `-Gemma` | download Gemma 3 4B instead of the example Qwen model, then set `[correction] model_path = "models/google_gemma-3-4b-it-Q4_K_M.gguf"` in `config.toml` (its license was not checked: check it before use) |
| `-Cloud` | also install the `anthropic` package for the optional cloud correction |
| `-LlamaVersion X.Y.Z` | install a different llama-cpp-python version without editing the script (default `0.3.36`) |
| `-SkipWheels`, `-SkipModel` | skip that step (for example with your own model) |
| `-Language en\|pl` | language of the script's messages (without it: `[ui] language` from `config.toml`, otherwise English) |

The default llama-cpp-python version is **0.3.36**, the last one with measurements. Version 0.3.37 stops while
loading on processors without AVX-512 (an unsupported processor instruction). After installing, the script runs a
**self-check** with the Python from `.venv`: it imports and initialises the library the same way the program does
and, unless you used `-SkipModel`, loads the model on the CPU. If the check fails, the script says what to try
(`-Cpu`, or a different version with `-LlamaVersion`) and exits with a non-zero code.

The script downloads llama-cpp-python and, by default, the **example model Qwen2.5-3B-Instruct (Q4_K_M, 2.1 GB)**,
checking its size and SHA-256. **The example model is licensed for non-commercial use only** (Qwen RESEARCH
LICENSE AGREEMENT); commercial use requires a separate license from Alibaba Cloud. You can use **any GGUF model of
your choice** instead: run the script with `-SkipModel`, put the file in `models\` and set
`[correction] model_path = "models/your-model.gguf"` in `config.toml`. You are responsible for complying with the
license of the model you choose. Use GGUF files only from a source you trust: the file is read by native code, and
a crafted file can harm the program that loads it. A local Ollama server (`127.0.0.1` only) is also supported:
`[correction] backend = "ollama"`.

Then restart the program and turn on *Features → AI correction (local model)*.

**Cloud correction** (*Features → AI correction in the CLOUD*): **the dictated text leaves your computer** and is
sent to the Anthropic API. It needs `install-correction.ps1 -Cloud` and your own API key in
`secrets\anthropic.key` (one line). It is off by default, shows a warning when you turn it on, appears in the status
line as "correction: CLOUD", and is never remembered between runs. **The firewall rules block it** (the
installer adds them by default): to use cloud correction, remove the rules first (see
[Privacy and firewall](#privacy-and-firewall)).

## Troubleshooting

- **"AI correction is unavailable"**: the window says what happened in one sentence, dictation keeps working and the
  *AI correction* switch is turned off. The technical detail is in the log (*Tools → Open log…*,
  `logs\worker.log`). What the messages mean:
  - *not installed* / *model file missing*: run `scripts\install-correction.ps1` (command in
    [AI correction](#ai-correction-optional)); it also downloads the model;
  - *the component can't run on this computer*: the library does not load or start on this processor or system.
    Run the script again; if that does not help, run it with `-Cpu`, or try another version with
    `-LlamaVersion X.Y.Z`;
  - *not enough graphics card memory*: close programs that use the graphics card or choose a smaller dictation
    model (*Model* → `large-v3-turbo`);
  - cloud correction: *not installed* (`-Cloud`), *no API key* (`secrets\anthropic.key`), *the service refused the
    request or the limit was reached*, *no connection*. These appear in the result window; the text comes
    without correction. *No connection* with the firewall rules in place means the rules block it: remove them
    (`scripts\firewall-block.ps1 -Remove`, see [Privacy and firewall](#privacy-and-firewall)).
- **An error at start says the model is missing** ("The … model is not on this computer"):
  download it with `.venv\Scripts\python.exe scripts\download-model.py` (if you added the firewall rules, remove
  them first).
- **The program runs on the CPU although you have an NVIDIA card**: you get a notification. Check that `.venv`
  was installed without `-CpuOnly`, that the NVIDIA driver supports CUDA 12, and that another program is not using
  all the video memory; then *Tools → Free GPU* and *Load model*. Details in `logs\worker.log`.
- **The key does nothing in some windows**: windows of programs running as administrator do not pass keys to a
  normal-user program. Run the other program without elevation.
- **Antivirus blocked `clicktospeak-worker.exe`**: see [Installation](#installation), step 5.
- **Wrong language on very short phrases**: choose the language in *Dictation language* or set a Polish or English
  key in *Settings… → Keys*.
- **English speech came out as Polish (or the other way round)**: Whisper can write speech in the forced
  language, which looks like a translation. Use Auto or the right language; `[language] cross_check` is on by
  default.
- **Text without punctuation**: short pauses between sentences help. Over 30 s, a later part may lose capital
  letters; `[model] context = true` makes punctuation continuous at about 3× the transcription time.
- **Words seem to get lost**: set `[privacy] keep_last_recording = true`, dictate again and listen to
  `debug\last.wav` to see whether the words were recorded. Turn the option off afterwards and delete `debug\`.
- **Media pause items are greyed out**: the menu item says why. "PyWinRT packages missing": run
  `scripts\install.ps1` again without `-SkipVenv` (that option skips installing packages).
- **Something else**: `.venv\Scripts\python.exe clicktospeak.py --selftest` checks the configuration,
  microphone, keyboard hook, clipboard and model. Logs: *Tools → Open log…* and `logs\worker.log`.

## Uninstalling

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -RemoveVenv -RemoveLogs
```

This stops the program, removes the Task Scheduler task, tries to remove the firewall rules (without administrator
rights it prints a warning: then run `scripts\firewall-block.ps1 -Remove` as administrator) and deletes `.venv`,
`logs\` and `state.json`. Then delete the program folder (with `config.toml`, `vocabulary.txt` and, if you
installed AI correction, `models\` and `wheelhouse\`). The Whisper models stay in
`%USERPROFILE%\.cache\huggingface\hub` (folders `models--Systran--faster-whisper-large-v3` and
`models--mobiuslabsgmbh--faster-whisper-large-v3-turbo`), because other programs may share that cache; delete them
by hand if you do not need them. Remove any antivirus exception you added.

## Licenses

ClicktoSpeak's own code is released under the MIT License: see [LICENSE](LICENSE).

The repository contains no third-party libraries and no model weights. You install the Python packages and
download the models yourself, and each comes with its own license; the list is in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). In short: `pystray` is LGPL-3.0, `tqdm` is
(partly) MPL-2.0, the NVIDIA CUDA packages are proprietary (NVIDIA CUDA EULA, needed only for the GPU), and PyAV
bundles FFmpeg. The speech model `Systran/faster-whisper-large-v3` and Silero VAD are MIT; the license of
`large-v3-turbo` and of Gemma 3 4B was not checked. The example correction model Qwen2.5-3B-Instruct is
**non-commercial only**.

## Contributing

Tests run without Windows, a GPU, the model or a microphone. How to run the checks, the privacy rules and the code
conventions: [CONTRIBUTING.md](CONTRIBUTING.md). The architecture (in Polish): [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
Security issues: [SECURITY.md](SECURITY.md). Changes: [CHANGELOG.md](CHANGELOG.md).
