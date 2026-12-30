# AI Council 2.0

*Your personal board of AI experts — and a complete local AI workspace. Bring any models (CLI subscriptions, APIs, or 100% local models), let them debate independently, execute real code safely, talk to your personal assistant, and control everything from your phone.*

**[Русская версия (README.ru.md)](README.ru.md)** · **[Full Technical Specification (SPEC.md)](SPEC.md)** · **[License: Apache-2.0](LICENSE)**

---

## What Makes AI Council Different?

Most AI tools lock you into **one vendor**, encourage models to **agree with the first answer**, or force you to copy-paste between five tabs. **AI Council 2.0** is an open-source, local-first desktop & mobile workspace built around five pillars:

1. **Any AI Model, Any Combination (`Bring Your Own Models`)** — combine CLI subscriptions, OpenRouter (including `:free`), direct API keys, **100% offline local models (Ollama / LM Studio)**, and desktop MCP apps around the same table.
2. **Two Full Modes in One App: Multi-AI Council *and* Full Project Workspace** — debate complex ideas with 2–5 equal AI peers in the 3D **Council Chamber**, then switch straight into **Work Mode** (code editor, terminal, live diff/rollback, task cards, peer-reviewed execution) without leaving the app.
3. **YouWon desktop assistant** — a transparent always-on-top character with a speech bubble, voice and approval cards.
4. **Full Control From Your Phone** — responsive **Mobile PWA** (QR pairing via Cloudflare Tunnel or Tailscale) and a **Privacy-First Telegram Bot** (no domain or open ports required, `.ogg` voice messages supported).
5. **Measured Token Economy & Real Safety** — **−79% to −89% effective tokens** vs naive multi-agent chat, SQLite FTS5 cross-chat memory, 2-level folder permissions, OS keyring vault, and shadow-git rollback that **never overwrites your manual edits**.

---

## 1. Bring Any Model: Subscriptions, APIs, Free & 100% Local

Providers are completely decoupled from council seats (**2 to 5 equal seats**, custom names & avatars, zero hardcoded vendor roles):

| Connection Type | Supported Providers | Highlights |
|---|---|---|
| **CLI Subscriptions** | **Claude Code**, **OpenAI Codex**, **Antigravity CLI** | Uses your existing subscription + native tools, real token/cache tracking, and **shared quota display** when multiple seats share one subscription |
| **Aggregators & Free Models** | **OpenRouter** (built-in catalog + `:free` filter) | Pick 3 free `:free` models in 1 click from the First-Run Wizard; automatic prompt caching & per-room USD budget guard |
| **Direct Cloud APIs** | **Anthropic**, **OpenAI**, **DeepSeek**, **Groq**, **Mistral**, **Together**, any OpenAI-compatible URL | Native Anthropic `cache_control` breakpoints, OpenAI/DeepSeek cache keys, built-in read-only file tools + web search |
| **Local / Offline Models** | **Ollama**, **LM Studio** (auto-detected on `127.0.0.1`) | Run councils **100% locally and privately** with zero cloud cost; mix local models with cloud models in the same room |
| **Desktop Apps via MCP** | Claude Desktop, Codex Desktop, Antigravity App | Connect live desktop apps as seats through the built-in stdio MCP bridge (`mcp_bridge.py`) |

> **Mix freely:** Run 3 seats on one CLI subscription, run 3 free OpenRouter models, run 100% offline on Ollama, or mix `Claude CLI + OpenRouter + Ollama` in a single synchronized round.

---

## 2. Two Ways to Work: Council Chamber *and* Full Project Workspace

### A. The Council Chamber (Independent Multi-AI Debate)
- **True Anti-Anchoring (Round 1 Isolation):** In Round 1, every participant receives the exact same project snapshot and physically cannot see colleagues' drafts (neither in prompts nor via memory search).
- **Compact `<stance>` Debate & Discussion Board:** From Round 2 onward, models debate structured `<stance>` cards (`verdict`, `summary`, `points`, `risks`, `open_questions`) plus a shared Discussion Board instead of re-reading 50 KB walls of text. Full messages remain available on demand via `council_read_message`.
- **Consensus Auto-Stop & Minority Risk Protection:** Rounds automatically stop when everyone agrees without new risks; if even one seat flags a risk, auto-stop pauses and the risk is preserved in the **Final Verdict** seal.
- **3D Council Chamber (Svelte 5 + Three.js):** Real-time stream states (`thinking`, `reading file`, `searching web`, `speaking`, `handoff`), agreement bowl morphing by votes, 3-column comparison view, timeline rail (`Alt+↑/↓`), and Zero-Broken-Blocks CommonMark/GFM Markdown (nested 4-backtick fences, CSV/Markdown tables, Mermaid diagrams, Artifact Cards, 1-click copy & save to project).

### B. Work Mode (Build Projects End-to-End Inside AI Council)
Turn any council verdict—or a 1-on-1 chat—into real code changes without switching tools:
- **6 Integrated Tabs:** **Chat** · **Files** (CodeMirror 6 editor) · **Changes** (live Diff + selective rollback + 3-way merge) · **Terminal** (`xterm.js` streaming command output) · **Tasks** (`.council/tasks/<id>.md` cards) · **Preview**.
- **Any Model Can Be an Executor:** Both CLI agents and API/local models (via Workspace Tools) can edit files, run commands/tests, and inspect diffs.
- **Closed-Loop Peer Review (`▶ Start Work`):** One designated executor implements the task → other models independently review the diff & test results in read-only mode → executor fixes issues → final verification, bounded by iteration & budget caps.

---

## 3. Personal Voice & Screen Assistant

- **1-on-1 Character Chat (Available Now in v2.0):** Talk directly with your chosen 3D character outside a full council round, with spoken voice replies.
- **Local & Cloud Dictation + AI Polish:**
  - Local **`whisper.cpp`** (auto-recommends model size for your RAM; pinned release tag `b5907`) or cloud **Groq / OpenAI Whisper**, with browser fallback.
  - **✨ AI Polish:** fixes punctuation, paragraphs, and IT terms (*FastAPI, Cloudflare, OpenRouter, GitHub*) without altering your meaning.
  - **0-Token Local Voice Commands:** *"be quiet"* (`замолчи`), *"gather the council"* (`собери совет`), *"hide"* (`спрячься`) trigger locally at zero token cost.
- **YouWon desktop assistant** answers to its name, speaks, controls windows, programs and sound, opens any section of AI Council, changes its settings and starts discussions. Everything is in Settings → Character: [how to use it](docs/en/character.md), [build and checks](desktop-ywon/README.md).
  - **Lives with the app or with your IDE.** Attach it to Claude, Codex, Antigravity, Cursor, VS Code or Windsurf, and it appears together with that program even while AI Council is closed.
  - **No keys or subscriptions needed:** hearing, voices and a built-in model are downloaded in the setup wizard and run on your computer.

---

## 4. Full Mobile Control (PWA + Privacy-First Telegram Bot)

Keep AI Council running in your desktop system tray (with automatic **Wake Lock** preventing PC sleep while active and idle auto-off) and run full councils from your phone:

| Channel | Domain Needed? | Capabilities | Security |
|---|---|---|---|
| **Mobile PWA** (Cloudflare Tunnel or Tailscale) | Tailscale: No (`*.ts.net`); Cloudflare: Custom domain or Quick `*.trycloudflare.com` | **100% of desktop UI**, installable Home Screen icon, WebSocket live updates | One-time **QR code** on PC → `HttpOnly; Secure; SameSite=Strict` cookie + short-lived WS token + instant 1-click revoke |
| **Telegram Bot** (Long Polling) | **No** (works behind any NAT/firewall) | Round notifications, inline buttons (`Next Round`, `Verdict`, `Stop`, `Status`), text & **`.ogg` voice messages via Whisper** | Owner **must confirm 6-digit code on PC screen**; **Privacy-First by default** (status & buttons only — source code never leaves your PC unless you explicitly opt into full mode) |
| **Telegram Mini App** | HTTPS tunnel | Full PWA inside Telegram (contract prepared in v2.0, full UX in v2.1) | Cryptographic `Telegram.WebApp.initData` **HMAC-SHA256** + owner ID verification |

- **Crash & Reconnect Safety:** Every phone/Telegram action uses an idempotent `client_request_id` (UUID) so network drops never duplicate messages or double-start rounds. Interrupted rounds recover cleanly with **Resume Round**.

---

## 5. Token Economy, Local Memory, MCP Hub & Security

- **Measured Token Economy:** Cache-first prompt prefixes, `<stance>` compression, lazy project file reading, rolling compaction + Session Rollover, and atomic room USD budget reservation (**−79.1% cost / −89.9% effective tokens** in our 4-round benchmark vs v1).
- **4-Level Local Memory (SQLite FTS5):** Current round → Rolling Discussion Board → Cross-chat FTS5 search (`council_search_history`, strictly capped at ≤1,500 tokens with clickable citations) → Personal preferences (up to 10 rules), plus instant global **`Ctrl+K`** search.
- **Built-in MCP Client & Importer:** Connect GitHub, Google, Notion, Slack, Linear, Figma, Playwright, or custom stdio/HTTP/SSE MCP servers—or **import existing servers in 1 click** from Claude Desktop, Claude Code, Codex, Antigravity, and Cursor. Secrets are migrated automatically into your OS keyring. Outbound/write actions always require a single preview confirmation card enforced in the backend core.
- **Simple 2-Level Security & Safe Rollback:**
  - **Level 1 (Read-Only, default)** vs **Level 2 (Read & Write for 1 executor only)** using scoped provider flags (`acceptEdits`, `workspace-write`, `accept-edits`) — never `--dangerously-skip-permissions` by default.
  - **Shadow-Git Snapshots:** Every write round snapshots your folder into `<DATA_DIR>/snapshots/` without touching your project's `.git`. Selective rollback verifies file hashes and **never overwrites your manual edits** (offers skip + diff or 3-way merge).
  - **Hardened Local Server:** `DynamicTrustedHostMiddleware` (blocks DNS rebinding), same-origin HTTP/WS enforcement, strict path-traversal protection (`403`), OS `keyring` secret vault, and masked logs.
- **60-Second Onboarding & Self-Healing "Doctor":** Built-in First-Run Wizard auto-detects installed CLIs & Ollama/LM Studio, sets up OpenRouter `:free` in 1 click, and **Doctor** checks CLIs, APIs, Git, Whisper, tunnels, permissions, and SQLite/FTS5 with 1-click fixes and a secret-stripped diagnostic report.

---

## Quick Start

### Option 1 — Run Immediately via `uvx` or Python (macOS, Windows, Linux)

Zero OS signing prompts on macOS and works everywhere Python 3.11+ is installed:

```bash
uvx --from git+https://github.com/DArtanyan-Git/AI-council.git ai-council
```

Or from a local clone:

```bash
git clone https://github.com/DArtanyan-Git/AI-council.git
cd AI-council
python -m venv .venv

# Windows:
.venv\Scripts\python -m pip install -e .
.venv\Scripts\ai-council

# macOS / Linux:
.venv/bin/python -m pip install -e .
.venv/bin/ai-council
```

CLI flags:
- `ai-council` / `ai-council --web` — starts the local server and opens your browser with a one-time bootstrap link.
- `ai-council --server-only --port 4317` — runs headless local server only.
- `ai-council --version` — prints the version.

### Option 2 — Desktop Installers (Tauri 2 — Windows & macOS)

Download from **GitHub Releases**:
- **Windows:** `.exe` (NSIS) or `.msi` *(before OSS code signing: SmartScreen → More info → Run anyway)*.
- **macOS (Apple Silicon):** `.dmg` *(on macOS 15+ before notarization: System Settings → Privacy & Security → Open Anyway, or use `uvx` above for zero prompts)*.

---

## Building From Source & Testing

```bash
# 1. Build Svelte 5 frontend -> frontend/dist/
cd frontend
npm install
npm run check
npm run build
cd ..
npm ci --prefix desktop-ywon

# 2. Install Python backend & run full test suite (345 tests)
python -m pip install -e . pytest httpx
python -m pytest
```

---

## Documentation & Licenses

- **Built-in & GitHub Guides:** [Getting Started](docs/en/getting-started.md) · [Providers & Models](docs/en/providers.md) · [Token Economy & Security](docs/en/economy-and-security.md) · [Mobile PWA, Tunnels & Telegram](docs/en/remote-access.md) · [The Character](docs/en/character.md)
- **Code License:** Apache-2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE), [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md))
- **Optional 3D Character Pack (`characters/`):** [characters/CHARACTERS_LICENSE.md](characters/CHARACTERS_LICENSE.md). Removing `characters/` automatically falls back to the Apache-2.0 geometric figures in `frontend/src/hall/bodies.js`.
- **Trademarks & Contributing:** [TRADEMARKS.md](TRADEMARKS.md) · [CONTRIBUTING.md](CONTRIBUTING.md)
