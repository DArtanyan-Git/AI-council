"""«Импортировать мои подключения» (SPEC §19.2): servers from the configs of other apps. Those files are only read."""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path
from typing import Any, Iterator

from .. import mcp_installer
from . import store
from .store import Server

# ${VAR}, ${VAR:-default} of Claude Code and ${env:VAR} of Cursor
VARIABLE = re.compile(r"\$\{(?:env:)?([A-Za-z_]\w*)(?::-([^}]*))?\}")


def _expand(value: Any) -> str:
    return VARIABLE.sub(lambda m: os.environ.get(m[1]) or m[2] or "", str(value))


def _to_server(raw: dict[str, Any]) -> Server | None:
    """One entry in any of the dialects. None: neither a command nor an address."""
    env = {str(k): _expand(v) for k, v in (raw.get("env") or {}).items()}
    env |= {str(k): os.environ[k] for k in raw.get("env_vars") or [] if isinstance(k, str) and k in os.environ}
    if raw.get("command"):
        command = raw["command"]
        first, *rest = command if isinstance(command, list) else [command]
        return Server("stdio", _expand(first), [_expand(a) for a in [*rest, *(raw.get("args") or [])]], env, cwd=_expand(raw.get("cwd") or ""))
    url = raw.get("url") or raw.get("serverUrl") or raw.get("httpUrl")
    if not url:
        return None
    headers = {str(k): _expand(v) for k, v in (raw.get("headers") or raw.get("http_headers") or {}).items()}
    headers |= {str(k): os.environ[v] for k, v in (raw.get("env_http_headers") or {}).items() if v in os.environ}
    if token := os.environ.get(raw.get("bearer_token_env_var") or ""):
        headers["Authorization"] = f"Bearer {token}"
    return Server("sse" if raw.get("type") == "sse" or raw.get("transport") == "sse" else "http", _expand(url), headers=headers)


def _read(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8-sig")
        data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text or "{}")
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):  # not installed, or being edited right now
        return {}


def _sections(project_dir: str) -> Iterator[tuple[str, Any]]:
    paths, home = mcp_installer._detect_config_paths(), Path.home()
    claude_code = _read(home / ".claude.json")
    yield "Claude Desktop", _read(paths["claude"]).get("mcpServers")
    yield "Claude Code", claude_code.get("mcpServers")
    yield "Codex", _read(paths["codex"]).get("mcp_servers")
    yield "Antigravity", _read(paths["antigravity"]).get("mcpServers")
    yield "Cursor", _read(home / ".cursor" / "mcp.json").get("mcpServers")
    if project_dir:
        here = os.path.normcase(os.path.abspath(project_dir))
        for folder, settings in (claude_code.get("projects") or {}).items():
            if os.path.normcase(os.path.abspath(folder)) == here and isinstance(settings, dict):
                yield "Claude Code, этот проект", settings.get("mcpServers")
        yield "Папка проекта, .mcp.json", _read(Path(project_dir) / ".mcp.json").get("mcpServers")


def _found(project_dir: str) -> Iterator[tuple[str, str, Server]]:
    for app, servers in _sections(project_dir):
        for name, raw in (servers if isinstance(servers, dict) else {}).items():
            if not isinstance(raw, dict) or name == mcp_installer.SERVER_KEY:  # the bridge of this very app
                continue
            try:
                server = _to_server(raw)
            except (TypeError, ValueError, AttributeError):  # written by hand, with a list in place of a table or the like
                continue
            if server:
                yield app, str(name), server


def candidates(project_dir: str = "") -> list[dict[str, Any]]:
    """The list to tick. Keys in it are hidden."""
    have = {r["source"] for r in store.rows()}
    out = []
    for app, name, server in _found(project_dir):
        public, _ = store.hide(server)
        out.append({
            "source": f"{app}: {name}", "app": app, "name": name, "transport": server.transport,
            "how": store.shown(" ".join([public["target"], *public["args"]])), "secrets": [*server.env, *server.headers],
            "added": f"{app}: {name}" in have,
        })
    return out


def take(sources: list[str], project_dir: str = "") -> tuple[list[str], list[str]]:
    """Add the ticked ones. Returns the new ids and what could not be added."""
    have, ids, problems = {r["source"] for r in store.rows()}, [], []
    for app, name, server in _found(project_dir):
        source = f"{app}: {name}"
        if source not in sources or source in have:
            continue
        have.add(source)
        try:
            ids.append(store.add(name, server, source))
        except store.IntegrationProblem as exc:
            problems.append(f"{name}: {exc}")
    return ids, problems
