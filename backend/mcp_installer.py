"""Auto-detect and configure the AI Council MCP bridge in the AI apps of the user."""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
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


def _app_support(name: str) -> Path:
    """Where Electron apps such as VS Code keep the settings of the user."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / name
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", "")) / name
    return Path.home() / ".config" / name


def _all_paths() -> dict[str, Path]:
    home = Path.home()
    return {
        **_detect_config_paths(),
        "claude_code": home / ".claude.json",
        "cursor": home / ".cursor" / "mcp.json",
        "vscode": _app_support("Code") / "User" / "mcp.json",
        "windsurf": home / ".codeium" / "windsurf" / "mcp_config.json",
    }


# Two programs of one agent: the window and the command line keep their servers apart
APPS_OF = {"claude": ("claude", "claude_code")}


def _root_key(app_id: str) -> str:
    return "servers" if app_id == "vscode" else "mcpServers"


def present(app_id: str) -> bool:
    """Is the app on this computer? Its folder of settings appears with its first start."""
    if app_id == "claude_code":
        return bool(shutil.which("claude")) or (Path.home() / ".claude.json").is_file()
    path = _all_paths()[app_id]
    folder = path.parent.parent if app_id in ("vscode", "antigravity") else path.parent
    return folder.is_dir()


def install_for_agent(agent: str, port: int) -> list[str]:
    """Connect every present program of the agent. Names of the ones that could not be connected are in the exception."""
    done, failed = [], []
    for app_id in APPS_OF.get(agent, (agent,)):
        if not present(app_id):
            continue
        try:
            result = install_mcp_for_app(app_id, port)
        except (OSError, ValueError) as exc:
            result = {"ok": False, "error": str(exc)}
        (done if result["ok"] else failed).append(app_id if result["ok"] else f"{app_id}: {result['error']}")
    if failed and not done:
        raise OSError("; ".join(failed))
    return done


def _claude_code(*args: str) -> None:
    """Claude Code rewrites its file all the time while it works, so the change goes through its own command."""
    from .providers import REGISTRY  # imports this module

    exe = REGISTRY["claude"].find()
    if not exe:
        raise OSError("Claude Code не найден.")
    done = subprocess.run(
        [exe, "mcp", *args, "--scope", "user"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if done.returncode:
        raise OSError((done.stderr or done.stdout).strip()[:300] or "Claude Code не принял настройку.")


def _mcp_entry_json(agent_id: str, port: int = 4317) -> dict[str, Any]:
    return {
        "command": PYTHON_EXE,
        "args": [BRIDGE_ARG, "--agent", "claude" if agent_id == "claude_code" else agent_id, "--url", f"http://127.0.0.1:{port}"],
    }


def _mcp_entry_toml(agent_id: str, port: int = 4317) -> str:
    py_esc = PYTHON_EXE.replace("\\", "\\\\")
    bridge_esc = BRIDGE_ARG.replace("\\", "\\\\")
    return (
        f"\n[mcp_servers.{SERVER_KEY}]\n"
        f'command = "{py_esc}"\n'
        f'args = ["{bridge_esc}", "--agent", "{agent_id}", "--url", "http://127.0.0.1:{port}"]\n'
    )


def _is_installed_json(path: Path, root: str = "mcpServers") -> bool:
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return SERVER_KEY in (data.get(root) or {})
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
    paths = _all_paths()
    apps: dict[str, Any] = {}

    for app_id, cfg_path in paths.items():
        if app_id == "codex":
            installed = _is_installed_toml(cfg_path)
            snippet = _mcp_entry_toml("codex", port).strip()
            fmt = "toml"
        else:
            installed = _is_installed_json(cfg_path, _root_key(app_id))
            snippet = json.dumps(
                {_root_key(app_id): {SERVER_KEY: _mcp_entry_json(app_id, port)}},
                indent=2,
                ensure_ascii=False,
            )
            fmt = "json"

        apps[app_id] = {
            "id": app_id,
            "config_path": str(cfg_path),
            "config_exists": cfg_path.is_file(),
            "present": present(app_id),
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
    paths = _all_paths()
    if app_id not in paths:
        return {"ok": False, "error": f"Неизвестное приложение: {app_id}"}

    cfg_path = paths[app_id]
    if app_id == "claude_code":
        try:
            if _is_installed_json(cfg_path):
                _claude_code("remove", SERVER_KEY)
            _claude_code("add-json", SERVER_KEY, json.dumps({"type": "stdio", **_mcp_entry_json(app_id, port)}))
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "app_id": app_id, "config_path": str(cfg_path), "message": "MCP-сервер ai-council добавлен в Claude Code. Он заработает в новых сессиях."}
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
                try:
                    data = json.loads(raw)
                except ValueError:  # comments are allowed there, and a rewrite would lose them
                    return {"ok": False, "error": f"Не понимаю {cfg_path}. Добавьте сервер туда сами, строки есть в «Подключениях»."}
        root = _root_key(app_id)
        if not isinstance(data.get(root), dict):
            data[root] = {}
        data[root][SERVER_KEY] = _mcp_entry_json(app_id, port)
        cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {
        "ok": True,
        "app_id": app_id,
        "config_path": str(cfg_path),
        "message": "MCP-сервер ai-council добавлен. Перезапустите приложение, чтобы оно подхватило инструменты.",
    }


def uninstall_mcp_for_app(app_id: str) -> dict[str, Any]:
    paths = _all_paths()
    if app_id not in paths:
        return {"ok": False, "error": f"Неизвестное приложение: {app_id}"}

    cfg_path = paths[app_id]
    if not cfg_path.is_file():
        return {"ok": True, "message": "Конфиг не найден — отключать нечего."}

    if app_id == "claude_code":
        try:
            if _is_installed_json(cfg_path):
                _claude_code("remove", SERVER_KEY)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc)}
    elif app_id == "codex":
        existing = cfg_path.read_text(encoding="utf-8")
        cleaned = re.sub(
            rf"(?ms)^\s*\[mcp_servers\.{re.escape(SERVER_KEY)}\].*?(?=^\s*\[|\Z)",
            "",
            existing,
        ).rstrip()
        cfg_path.write_text(cleaned + "\n", encoding="utf-8")
    else:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(data.get(_root_key(app_id)), dict):
            data[_root_key(app_id)].pop(SERVER_KEY, None)
        cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {"ok": True, "app_id": app_id, "message": "MCP-сервер ai-council удалён из конфига."}
