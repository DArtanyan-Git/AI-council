# Providers, Models, and MCP Connections

Providers are decoupled from seats. You can seat three members on one CLI subscription or mix CLIs with free OpenRouter `:free` models and local Ollama.

## Keys & Secrets

- All API keys and OAuth tokens live strictly in your OS keyring (Windows Credential Manager / macOS Keychain).
- Secrets are never written to `council.db`, logs, or diagnostic reports.

## MCP Connections

Under **Settings → Connections** you can:
- add preset servers (GitHub, Notion, Linear, Playwright) or any custom MCP server (stdio / HTTP / SSE);
- click **Import My Connections** from Claude Desktop, Claude Code, Codex, Antigravity, Cursor, and project `.mcp.json`;
- choose **Read-only** (available to everyone) or **Read & Send** (executor only, always behind a human approval preview card).
