# Third-Party Licenses

AI Council is licensed under the **Apache License, Version 2.0** (see [`LICENSE`](LICENSE)). Below are the core third-party libraries, fonts, and optional models used by the project.

## Python backend
- **FastAPI** — MIT
- **Starlette / Uvicorn / Pydantic / httpx** — BSD-3-Clause / MIT
- **MCP Python SDK (`mcp`)** — MIT
- **keyring** — MIT
- **anthropic** — MIT
- **pathspec** — MPL-2.0

## Frontend (Svelte 5 / TypeScript)
- **Svelte 5 / Vite / Tailwind CSS v4** — MIT
- **Three.js** — MIT
- **markdown-it / highlight.js / Mermaid / CodeMirror 6 / xterm.js** — MIT / BSD-3-Clause
- **DOMPurify** — Apache-2.0 / MPL-2.0
- **@fontsource-variable/onest**, **@fontsource-variable/unbounded** — SIL Open Font License 1.1

## Desktop shell
- **Tauri 2** — Apache-2.0 / MIT
- **Electron** — MIT (with Chromium components under their own licenses, see `LICENSES.chromium.html` next to it)
- **node-llama-cpp / llama.cpp / sherpa-onnx / ONNX Runtime** — MIT / Apache-2.0. On Windows `desktop-ywon/postinstall.cjs` changes one import of `onnxruntime.dll` so that it does not list the video cards at start
- **seek-bzip** — MIT

## Optional user-downloaded voice models (not bundled in installers)
- **whisper.cpp / OpenAI Whisper weights** — MIT
- **GigaAM** — MIT
- **sherpa-onnx / Vosk / Kokoro** — Apache-2.0 *(note: voices requiring GPL-3.0 `espeak-ng` are excluded from Apache-2.0 builds)*

Downloaded by the user for the character (Settings → Character → Downloads), each with its own license shown there:
- **Silero VAD, GigaAM v2 / v3, RUAccent** — MIT
- **Vosk (wake name, Russian voices), GigaSpeech wake name, Kokoro-82M, KittenTTS, Qwen3-4B** — Apache-2.0
- **Parakeet TDT-CTC 110M** © NVIDIA — CC-BY-4.0
- **Piper voices** — MIT; data: LJ Speech and LibriVox (public domain), Joe (CC0), Alba, University of Edinburgh (CC-BY-4.0)
- **Supertonic 3** © Supertone — OpenRAIL-M

## Optional character pack (`characters/`)
- Covered separately by [`characters/CHARACTERS_LICENSE.md`](characters/CHARACTERS_LICENSE.md) (see [`NOTICE`](NOTICE)).
