# AI Council 2.0

*Your personal board of AI experts. Bring your own models. Let them debate, challenge each other, and build better solutions together.*

**[Русская версия (README.ru.md)](README.ru.md)** · **[Full Technical Specification (SPEC.md)](SPEC.md)** · **[License: Apache-2.0](LICENSE)**

---

## Why AI Council?

Instead of relying on one AI model—or copy-pasting between three tabs—**AI Council 2.0** gathers **2 to 5 equal AI peers** around one shared table:

- **Bring Any Model (`Providers × Seats`):** Mix native CLI subscriptions (**Claude Code**, **OpenAI Codex**, **Antigravity**), **OpenRouter** (including `:free` models), direct **Anthropic / OpenAI / DeepSeek** keys, **Ollama / LM Studio** local models, and desktop **MCP** apps.
- **Independent Council Protocol (Anti-Anchoring):** Round 1 runs in strict isolation so models do not copy each other; Round 2 debates compact `<stance>` cards + a shared Discussion Board; minority risks are protected and preserved in the final verdict.
- **Measured Token Economy:** Cache-first prompt prefixes, compact `<stance>` summaries, lazy project reading, atomic room budget reservation, and rolling compaction (**−79% to −89% effective tokens** in our 4-round benchmark vs v1).
- **Local Cross-Chat Memory:** Built-in SQLite FTS5 memory (`council_search_history`, ≤1,500 tokens per pull), personal preferences, transparent citations, and global `Ctrl+K` search.
- **Safe 2-Level Permissions & Shadow-Git Rollback:** Read-only by default; at most one designated executor (`is_executor`) gets scoped workspace-write flags; every write round takes an isolated shadow-git snapshot with selective rollback that **never overwrites your manual edits**.
- **The Council Chamber UI (Svelte 5 + Three.js):** Real-time 3D hall with live stream states, agreement bowl, Zero-Broken-Blocks CommonMark/GFM Markdown + Artifact Cards, Work Mode (CodeMirror 6, xterm.js, Diff/Rollback, `.council/tasks/`), Voice dictation (`whisper.cpp` / cloud Whisper + AI Polish), First-Run Wizard, and self-healing Doctor.
- **Full Mobile Control (PWA + Privacy-First Telegram Bot):** QR pairing over Cloudflare Tunnel or Tailscale, wake lock, system tray keep-alive, and a Long-Polling Telegram Bot requiring no domain or open ports (privacy-first notifications & buttons by default; opt-in full mode with `.ogg` voice transcription).

---

## Quick Start

### Option 1 — Run immediately with `uvx` (macOS, Windows, Linux — zero Gatekeeper prompts)

```bash
uvx --from git+https://github.com/Gitbinder-hub/ai-council.git ai-council
```

Or from a local clone:

```bash
git clone https://github.com/Gitbinder-hub/ai-council.git
cd ai-council
python -m venv .venv
# Windows:
.venv\Scripts\python -m pip install -e .
.venv\Scripts\ai-council
# macOS / Linux:
.venv/bin/python -m pip install -e .
.venv/bin/ai-council
```

CLI options:
- `ai-council` / `ai-council --web` — starts the local server and opens your browser with a one-time bootstrap link.
- `ai-council --server-only --port 4317` — runs headless HTTP/WS server only.
- `ai-council --version` — prints the version.

### Option 2 — Desktop Installers (Windows & macOS)

Download the latest Tauri 2 desktop build from **GitHub Releases**:
- **Windows:** `.exe` (NSIS) or `.msi`. *(First launch before OSS code signing: SmartScreen → More info → Run anyway.)*
- **macOS (Apple Silicon):** `.dmg`. *(On macOS 15+ before notarization: System Settings → Privacy & Security → Open Anyway, or use `uvx ai-council` above for zero prompts.)*

---

## Building From Source

```bash
# 1. Build Svelte 5 frontend (outputs to frontend/dist/)
cd frontend
npm install
npm run check
npm run build
cd ..

# 2. Install Python backend & run full test suite
python -m pip install -e . pytest httpx
python -m pytest
```

---

## Data & Security Guarantees

- **User data lives outside git:** `%APPDATA%\AI Council\` (Windows), `~/Library/Application Support/AI Council/` (macOS), `~/.local/share/ai-council/` (Linux). Override with `AI_COUNCIL_DATA_DIR`.
- **Secrets stay in OS keyring:** API keys, Cloudflare tunnel tokens, and Telegram bot tokens are stored via `keyring` and masked in logs & Doctor reports.
- **Hardened local server:** `DynamicTrustedHostMiddleware` blocks DNS rebinding; HTTP & WebSocket enforce same-origin + `HttpOnly; SameSite=Strict` cookies; uploads and local images block path traversal (`403`).
- **Privacy-first Telegram:** Requires confirmation on your PC screen and sends only status notifications + control buttons unless you explicitly opt into full mode.

---

## Documentation

- [Getting Started](docs/en/getting-started.md)
- [Providers & Models](docs/en/providers.md)
- [Token Economy & Security](docs/en/economy-and-security.md)
- [Mobile PWA, Tunnels & Telegram](docs/en/remote-access.md)

## Licenses

- Code: **Apache-2.0** ([LICENSE](LICENSE), [NOTICE](NOTICE), [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)).
- Optional `characters/` 3D pack: [characters/CHARACTERS_LICENSE.md](characters/CHARACTERS_LICENSE.md). Removing `characters/` automatically falls back to the Apache-2.0 geometric figures in `frontend/src/hall/bodies.js`.
- Trademarks & Contributing: [TRADEMARKS.md](TRADEMARKS.md) · [CONTRIBUTING.md](CONTRIBUTING.md).
