"""Auto-detect and configure the AI Council MCP bridge in Antigravity, Claude Desktop, and Codex."""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parent.parent
MCP_BRIDGE_PATH = str((APP_ROOT / "mcp_bridge.py").resolve())
PYTHON_EXE = str(Path(sys.executable).resolve())
SERVER_KEY = "ai-council"
# In the packaged app sys.executable is the app itself, which runs the bridge when given --mcp-bridge
BRIDGE_ARG = "--mcp-bridge" if getattr(sys, "frozen", False) else MCP_BRIDGE_PATH


def _detect_claude_desktop_config_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    local_app = os.environ.get("LOCALAPPDATA", "")
    roaming_app = os.environ.get("APPDATA", "")

    if local_app:
        msix_matches = glob.glob(str(Path(local_app) / "Packages" / "Claude_*" / "LocalCache" / "Roaming" / "Claude"))
        if msix_matches:
            return Path(msix_matches[0]) / "claude_desktop_config.json"

    return Path(roaming_app) / "Claude" / "claude_desktop_config.json"


def _detect_config_paths() -> dict[str, Path]:
    home = Path.home()
    return {
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
        "claude": _detect_claude_desktop_config_path(),
        "codex": home / ".codex" / "config.toml",
    }


def _mcp_entry_json(agent_id: str, port: int = 4317) -> dict[str, Any]:
    return {
        "command": PYTHON_EXE,
        "args": [BRIDGE_ARG, "--agent", agent_id, "--url", f"http://127.0.0.1:{port}"],
    }


def _mcp_entry_toml(agent_id: str, port: int = 4317) -> str:
    py_esc = PYTHON_EXE.replace("\\", "\\\\")
    bridge_esc = BRIDGE_ARG.replace("\\", "\\\\")
    return (
        f"\n[mcp_servers.{SERVER_KEY}]\n"
        f'command = "{py_esc}"\n'
        f'args = ["{bridge_esc}", "--agent", "{agent_id}", "--url", "http://127.0.0.1:{port}"]\n'
    )


def _is_installed_json(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return SERVER_KEY in (data.get("mcpServers") or {})
    except Exception:
        return False


def _is_installed_toml(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        txt = path.read_text(encoding="utf-8", errors="ignore")
        return bool(re.search(rf"^\s*\[mcp_servers\.{re.escape(SERVER_KEY)}\]", txt, re.MULTILINE))
    except Exception:
        return False


def get_mcp_setup_status(port: int = 4317) -> dict[str, Any]:
    paths = _detect_config_paths()
    apps: dict[str, Any] = {}

    for app_id, cfg_path in paths.items():
        if app_id == "codex":
            installed = _is_installed_toml(cfg_path)
            snippet = _mcp_entry_toml("codex", port).strip()
            fmt = "toml"
        else:
            installed = _is_installed_json(cfg_path)
            snippet = json.dumps(
                {"mcpServers": {SERVER_KEY: _mcp_entry_json(app_id, port)}},
                indent=2,
                ensure_ascii=False,
            )
            fmt = "json"

        apps[app_id] = {
            "id": app_id,
            "config_path": str(cfg_path),
            "config_exists": cfg_path.is_file(),
            "installed": installed,
            "format": fmt,
            "snippet": snippet,
            "ping_prompt": (
                f"Подключись к активной дискуссии AI Council через MCP ({SERVER_KEY}):\n"
                "1. Вызови `council_get_round_context` — посмотри номер раунда, папку проекта, вопрос пользователя и ответы коллег.\n"
                "2. При необходимости прочитай нужные файлы проекта своими родными инструментами (без изменения файлов).\n"
                "3. Если `your_turn` = true, опубликуй свой ответ в общую дискуссию через `council_post_message`.\n"
                "4. Дальше жди, пока я нажму «Следующий раунд» (или вызывай `council_get_round_context(wait_for_turn_seconds=25)`)."
            ),
        }

    return {
        "python_exe": PYTHON_EXE,
        "bridge_script": MCP_BRIDGE_PATH,
        "server_url": f"http://127.0.0.1:{port}",
        "apps": apps,
    }


def _backup_file(path: Path) -> None:
    if path.is_file():
        bak = path.with_name(path.name + ".bak-ai-council")
        if not bak.exists():
            shutil.copy2(path, bak)


def install_mcp_for_app(app_id: str, port: int = 4317) -> dict[str, Any]:
    paths = _detect_config_paths()
    if app_id not in paths:
        return {"ok": False, "error": f"Неизвестное приложение: {app_id}"}

    cfg_path = paths[app_id]
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    _backup_file(cfg_path)

    if app_id == "codex":
        existing = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else ""
        cleaned = re.sub(
            rf"(?ms)^\s*\[mcp_servers\.{re.escape(SERVER_KEY)}\].*?(?=^\s*\[|\Z)",
            "",
            existing,
        ).rstrip()
        updated = cleaned + "\n" + _mcp_entry_toml("codex", port).lstrip()
        cfg_path.write_text(updated, encoding="utf-8")
    else:
        data: dict[str, Any] = {}
        if cfg_path.is_file():
            raw = cfg_path.read_text(encoding="utf-8").strip()
            if raw:
                data = json.loads(raw)
        if not isinstance(data.get("mcpServers"), dict):
            data["mcpServers"] = {}
        data["mcpServers"][SERVER_KEY] = _mcp_entry_json(app_id, port)
        cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {
        "ok": True,
        "app_id": app_id,
        "config_path": str(cfg_path),
        "message": "MCP-сервер ai-council добавлен. Перезапустите приложение, чтобы оно подхватило инструменты.",
    }


def uninstall_mcp_for_app(app_id: str) -> dict[str, Any]:
    paths = _detect_config_paths()
    if app_id not in paths:
        return {"ok": False, "error": f"Неизвестное приложение: {app_id}"}

    cfg_path = paths[app_id]
    if not cfg_path.is_file():
        return {"ok": True, "message": "Конфиг не найден — отключать нечего."}

    if app_id == "codex":
        existing = cfg_path.read_text(encoding="utf-8")
        cleaned = re.sub(
            rf"(?ms)^\s*\[mcp_servers\.{re.escape(SERVER_KEY)}\].*?(?=^\s*\[|\Z)",
            "",
            existing,
        ).rstrip()
        cfg_path.write_text(cleaned + "\n", encoding="utf-8")
    else:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(data.get("mcpServers"), dict):
            data["mcpServers"].pop(SERVER_KEY, None)
        cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {"ok": True, "app_id": app_id, "message": "MCP-сервер ai-council удалён из конфига."}
