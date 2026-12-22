# Contributing to ClicktoSpeak

ClicktoSpeak runs on Windows 11 with an optional NVIDIA GPU, but its tests do not need Windows, a GPU, the Whisper
model or a microphone. Background: [README.md](README.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
The repository is maintained as is: issues and pull requests are welcome, without a guarantee of review or support.
Security problems: follow [SECURITY.md](SECURITY.md) instead of posting details in a public issue.

## Checks

Install the test dependencies (no GPU packages) and run the same checks as CI
(`.github/workflows/ci.yml`):

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m py_compile *.py
python tools/hygiene/scan.py
```

All of them must pass before you open a pull request; paste their output into the description.

- **Lint:** `python -m ruff check .` (configuration in `pyproject.toml`). It also runs inside `pytest`
  (`tests/test_lint.py`) whenever ruff is installed.
- **Privacy scan:** `tools/hygiene/scan.py` blocks files that must never be committed (configuration, vocabulary,
  logs, recordings, keys) and content that looks like a secret, an e-mail address or a path from someone's machine.
  Turn it on as a pre-commit hook once: `git config core.hooksPath .githooks`. Do not bypass it (`--no-verify`).
  If you publish your own copy with `tools/public/export.py`, put the names you do not want in it (folders,
  internal tools) in the untracked `tools/hygiene/local_patterns.txt`; the format is in
  `local_patterns.example.txt`.
- **Bug reports:** use the issue form (*Issues → New issue → Bug report*). Do not paste dictated text,
  recordings or your configuration files.

## Tests without a GPU

- Code that needs the model, Windows or audio hardware imports it lazily (inside functions). Keep it that way and
  put the logic you change into plain Python that can be tested with fakes (VAD, `model.transcribe`, the event
  queue); see `tests/fakes.py`.
- Windows-only code is not rewritten for Linux; skip its tests with
  `pytest.mark.skipif(sys.platform != "win32")`.
- Every behaviour change comes with a test that fails without it. Check this once: break the change on purpose,
  see the test fail, restore the change, and name that mutation in the pull request.
- Tests that need a GPU, the model or a microphone are skipped in CI; list them in the pull request as
  "added, not run". The `bench/` scripts are meant to be run locally on a GPU.

## Recordings for `bench/`

The transcription scripts in `bench/` need `.wav` recordings that are **not in the repository** (`bench/*.wav` is
ignored by git). Put them in `bench/` yourself, as 16 kHz, 16-bit, mono WAV files, under these names:

| File | Language | Reference text in `bench/` | Used by |
|---|---|---|---|
| `pl_short.wav`, `pl_urzad.wav` | Polish | `ref_pl_short.txt`, `ref_pl_urzad.txt` | `ab_chunking.py`, `ab_precision.py`, `verify_split.py` |
| `pl_long.wav`, `en_long.wav` | Polish, English | `ref_pl_long.txt`, `ref_en_long.txt` | the above, `live_chunks_sim.py`, `hallu_check.py` (`pl_long.wav`) |
| `pl_xlong.wav`, `en_xlong.wav` | Polish, English | `ref_pl_xlong.txt`, `ref_en_xlong.txt` | `ab_chunking.py`, `verify_split.py`, `live_chunks_sim.py` |
| `vocab_pl.wav`, `vocab_en.wav` | Polish, English | none (sentences with names from your own `vocabulary.txt`) | `vocab_check.py`; `hallu_check.py` also uses `vocab_en.wav` as background speech |

How to prepare them:

- **Your own recordings:** read the reference text aloud (word error rates are computed against it) and save the
  recording in the format above. Use only your own voice or voices you have permission to use, and fictional
  content.
- **Synthetic speech:** `bench\synth.ps1 -Dir bench` (short and long files) and `bench\synth2.ps1 -Dir bench`
  (extra long files) read the reference texts with the Windows speech voices "Microsoft Paulina Desktop" (Polish)
  and "Microsoft Zira Desktop" (English) and write 16 kHz mono WAV files. `bench\synth3.ps1 -Dir bench` does the
  same for the vocabulary files, from `ref_vocab_pl.txt` and `ref_vocab_en.txt` that you write yourself (they are
  ignored by git, because they contain names from your vocabulary).

Never commit the recordings or the vocabulary texts.

## Privacy rules

- **Logs never contain dictated text**: only times, lengths, counts and reasons. Every new log entry follows this.
- **Examples are fictional only**: no real people, customers, vocabulary entries, dictated text, e-mail addresses
  or paths from a real machine, in code, tests, comments, commits and pull requests.
- Never commit `config.toml`, `vocabulary.txt`, `state.json`, `secrets/` or anything in `logs/`; the templates are
  `config.example.toml` and `vocabulary.example.txt`.
- No secrets or tokens in the repository or in pull requests.

## Code

- New settings get a key in `cts_config.DEFAULTS` **and** a commented entry in `config.example.toml`.
- Thresholds are named constants at the top of a module, not numbers inside functions.
- The inter-process protocol is dictionaries over `multiprocessing.Pipe`: every command has `cmd`, every reply has
  `event`, and existing fields stay for compatibility.
