# Third-party notices

ClicktoSpeak's own source code is licensed under the MIT License (see `LICENSE`).

**This repository contains no third-party libraries and no model weights.** Python packages are installed by you
with pip (`scripts\install.ps1`), and speech and correction models are downloaded by you. Each of them is covered
by its own license, which you accept when you install or download it. The list below is informational and is not
legal advice. Licenses were read from PyPI metadata and project pages for the versions pinned in
`requirements.lock.txt` (checked 2026-12-11); re-check them after updating the lock file.

## Python packages with licenses other than MIT / BSD / Apache-2.0 / PSF

| Package | License | Notes |
|---|---|---|
| `pystray` | LGPL-3.0 | Imported as a separate, replaceable package installed from PyPI. |
| `tqdm` | MPL-2.0 AND MIT | Indirect dependency (via faster-whisper and huggingface_hub). |
| `nvidia-cublas-cu12`, `nvidia-cuda-runtime-cu12`, `nvidia-cuda-nvrtc-cu12` | NVIDIA proprietary license (NVIDIA CUDA EULA) | Needed only for GPU acceleration (`requirements-gpu.txt`). Not installed with `install.ps1 -CpuOnly`. |
| `av` (PyAV) | BSD-3-Clause (PyAV code) | Required by faster-whisper. The binary wheels bundle FFmpeg, which may be covered by the GPL or LGPL depending on how it was built. |
| `numpy` | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | All permissive. |

All other packages in `requirements.lock.txt` use MIT, BSD, Apache-2.0, PSF-2.0 or HPND-family licenses.

Optional packages installed only by `scripts\install-correction.ps1`:

| Package | License | Notes |
|---|---|---|
| `llama-cpp-python` | MIT | Local AI correction (optional). Its own dependencies are downloaded from PyPI. |
| `anthropic` | see the package on PyPI | Only with `-Cloud` (optional cloud correction). |

The Windows wheels of `sounddevice` probably include the PortAudio library; its license was not confirmed.

PyWinRT packages for pausing media while the microphone is in use (`winrt-runtime`, `winrt-Windows.Foundation`,
`winrt-Windows.Foundation.Collections`, `winrt-Windows.Media.Control`): active dependency in `requirements.txt`,
MIT license (confirmed in the package metadata of `winrt-runtime` 3.2.1; the other packages are part of the same
PyWinRT project). Without them the media pause switches are
disabled and the rest of the program works as before.

## Models

| Model | License | Notes |
|---|---|---|
| Speech recognition: `Systran/faster-whisper-large-v3` | MIT (Hugging Face license tag) | CTranslate2 conversion of `openai/whisper-large-v3`, which is tagged Apache-2.0 on Hugging Face. Both are permissive. Downloaded by `scripts\download-model.py`. |
| Speech recognition (optional): `mobiuslabsgmbh/faster-whisper-large-v3-turbo` | not checked | Check the model's license before use. |
| Voice activity detection: Silero VAD | MIT (LICENSE file of the Silero VAD repository) | Shipped inside the faster-whisper package, not in this repository. The Silero VAD project page also shows a "CC BY-NC 4.0" badge that contradicts its LICENSE file; the LICENSE file is treated as authoritative. |
| AI correction (optional, example default): `Qwen/Qwen2.5-3B-Instruct-GGUF` (`qwen2.5-3b-instruct-q4_k_m.gguf`) | **Qwen RESEARCH LICENSE AGREEMENT: non-commercial use only** | Not Apache-2.0. Commercial use requires a separate license from Alibaba Cloud. Redistribution requires including the agreement and the notice "Qwen is licensed under the Qwen RESEARCH LICENSE AGREEMENT, Copyright (c) Alibaba Cloud. All Rights Reserved." The Ollama model `qwen2.5:3b` is probably covered by the same license. |
| AI correction (optional alternative): Gemma 3 4B (`bartowski/google_gemma-3-4b-it-GGUF`) | not checked | Check the model's license before use. |

AI correction is optional, experimental and disabled by default. You can point `[correction] model_path` in
`config.toml` at any GGUF model you choose; you are responsible for complying with that model's license.

## Binary distribution

If ClicktoSpeak is ever distributed together with its dependencies (for example a ZIP with `.venv`, an installer
or a frozen executable), the obligations of the licenses above apply to that distribution (LGPL for pystray,
possibly GPL for FFmpeg in PyAV, MPL-2.0 for tqdm, the NVIDIA EULA for CUDA libraries, and the model
licenses). That case needs a separate review and a file with the full license texts.
