# Security policy

ClicktoSpeak is published as is, without a guarantee of support. Security reports are welcome and are read, but
there is no promised response time.

## Reporting a vulnerability

Please do not report security problems in public issues.

- **Preferred:** report it privately on GitHub: open the **Security** tab of this repository and choose
  *Report a vulnerability*. Only the maintainers see the report.
- **Alternative:** if you cannot use GitHub's private reporting, email `kontakt@bcgkconsulting.com`.

Please include: the ClicktoSpeak version or commit, Windows version, the steps to reproduce and what you expected.
Never attach `config.toml`, `vocabulary.txt`, `state.json`, the `logs\` folder without reviewing it, recordings or
API keys.

Only the latest version on the main branch is supported.

## What the program does with the network

ClicktoSpeak transcribes speech locally. By default audio and transcripts do not leave the computer (the only
exception is the optional cloud correction below), and there is **no
telemetry**: the program sets `HF_HUB_OFFLINE=1` and `HF_HUB_DISABLE_TELEMETRY=1` for the Hugging Face libraries
and loads the speech model from the local disk only.

The network is used only in these cases:

| When | What is contacted | What is sent |
|---|---|---|
| Installation: `scripts\install.ps1` | PyPI (pip) | package downloads only |
| Model download: `scripts\download-model.py` (also run by `install.ps1`, unless you pass `-NoModel`) | huggingface.co over HTTPS | model downloads only |
| Optional AI correction setup: `scripts\install-correction.ps1` | the llama-cpp-python wheel index (`abetlen.github.io`), PyPI, huggingface.co | downloads only; the correction model is checked against a fixed size and SHA-256 |
| Optional local correction with Ollama (`[correction] backend = "ollama"`) | a server on the same computer; only local addresses are accepted | the dictated text, to the local server |
| **Optional cloud correction** (tray: *AI correction in the CLOUD*) | the Anthropic API | **the dictated text leaves the computer** |

Cloud correction is off by default, is turned on only with an explicit tray switch that shows a warning, is shown
in the status line as "correction: CLOUD" and is never remembered between runs. It needs your own API key in
`secrets\anthropic.key`.

For extra protection, `scripts\firewall-block.ps1` (run as administrator) adds Windows Firewall rules that block all
traffic for the program's executables in `.venv\Scripts`. With these rules in place the cloud correction cannot
work either. The rules match those four files by path; they do not cover other programs or the name lookups (DNS)
done by Windows itself.

## Local data

- Audio is kept in memory and passed to the model process over a Windows named pipe. Nothing is written to disk,
  except the diagnostic option `[privacy] keep_last_recording = true` (off by default), which overwrites
  `debug\last.wav`.
- Transcripts go to the clipboard (by default marked to stay out of the Win+V history and the cloud clipboard),
  the result window and an in-memory history.
- Logs in `logs\` contain times, lengths, counts, device names and errors, never dictated text or vocabulary
  content.
- The program runs with normal user rights. The optional autostart task uses the current user and the "Limited"
  run level.
