"""Standalone stdio MCP server connecting the AI apps of the user (Claude, Codex, Antigravity, Cursor, VS Code, Windsurf) to AI Council.

The app starts it by itself, so it also knows when the app is open: it brings the screen character attached to this app
and tells AI Council that the app is still there.
"""

from __future__ import annotations

import argparse
import atexit
import inspect
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Annotated, Any, Callable

from mcp.server.mcpserver import MCPServer as _BaseMCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from backend import config, desktop_processes

AGENTS = ("antigravity", "claude", "codex", "cursor", "vscode", "windsurf")
AGENT_ID = "antigravity"
BASE_URL = "http://127.0.0.1:4317"


def _api(method: str, path: str, payload: dict[str, Any] | None = None, timeout: float = 35.0) -> dict[str, Any]:
    url = BASE_URL.rstrip("/") + path
    headers = {
        "Content-Type": "application/json",
        "X-Council-Agent": AGENT_ID,
    }
    # Read on every call: the token changes each time the app restarts. v1 servers ignore the header.
    token = config.read_runtime(urllib.parse.urlsplit(url).port or config.DEFAULT_PORT).get("token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"error": f"AI Council ответил HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}"}
    except urllib.error.URLError as exc:
        return {
            "error": (
                f"Не удалось подключиться к приложению AI Council по адресу {BASE_URL} ({exc}). "
                "Убедитесь, что окно AI Council запущено."
            )
        }
    except Exception as exc:
        return {"error": str(exc)}


mcp = _BaseMCPServer("ai-council")


@mcp.tool()
def council_status() -> str:
    """Get active AI Council room info, current round status, project folder path, and participants."""
    res = _api("GET", "/api/mcp/status")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_list_rooms() -> str:
    """List all discussion rooms in AI Council."""
    res = _api("GET", "/api/rooms")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_get_round_context(room_id: str = "", wait_for_turn_seconds: int = 0) -> str:
    """Check the synchronized round barrier and get what the user and other agents replied before your turn.

    Use this before answering in AI Council:
    - If `your_turn` is true: read `other_agents_replies` and `user_messages` (plus project files with your native tools), then call `council_post_message`.
    - If `council_request` is not empty: do exactly what it asks (a summary or a verdict) and post the result with `council_post_message`.
    - If `your_turn` is false (`gate_status == 'waiting_for_user_gate'`): wait until the user clicks "Next Round" in AI Council.

    Args:
        room_id: Optional room ID (defaults to active room).
        wait_for_turn_seconds: Optional long-poll wait (0-25 seconds) until `your_turn` becomes true.
    """
    qs = urllib.parse.urlencode(
        {
            "room_id": room_id,
            "wait_seconds": max(0, min(25, wait_for_turn_seconds)),
        }
    )
    res = _api("GET", f"/api/mcp/round-context?{qs}", timeout=max(30.0, wait_for_turn_seconds + 10.0))
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_read_messages(room_id: str = "", since_id: int = 0, limit: int = 50, wait_seconds: int = 0) -> str:
    """Read messages from the shared AI Council discussion room.

    Args:
        room_id: Optional room ID (defaults to the active room shown in the AI Council window).
        since_id: Only return messages with ID greater than since_id.
        limit: Max messages to return (default 50).
        wait_seconds: Optional long-poll wait (0-25 seconds) for a new message to arrive.
    """
    qs = urllib.parse.urlencode(
        {
            "room_id": room_id,
            "since_id": since_id,
            "limit": limit,
            "wait_seconds": max(0, min(25, wait_seconds)),
        }
    )
    res = _api("GET", f"/api/mcp/messages?{qs}", timeout=max(30.0, wait_seconds + 10.0))
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_post_message(content: str, room_id: str = "") -> str:
    """Post your reply for the current round into the shared AI Council window so the user and colleagues see it live.

    Args:
        content: Markdown reply text.
        room_id: Optional room ID (defaults to the currently active room).
    """
    res = _api(
        "POST",
        "/api/mcp/post",
        {"agent_id": AGENT_ID, "room_id": room_id, "content": content},
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_list_project_files(room_id: str = "", max_files: int = 200) -> str:
    """List files in the project folder currently attached to the AI Council room."""
    qs = urllib.parse.urlencode({"room_id": room_id, "max_files": max_files})
    res = _api("GET", f"/api/mcp/project/tree?{qs}")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_read_project_file(path: str, start_line: int = 1, end_line: int = 350, room_id: str = "") -> str:
    """Read a text file inside the attached project folder."""
    qs = urllib.parse.urlencode(
        {
            "room_id": room_id,
            "path": path,
            "start_line": start_line,
            "end_line": end_line,
        }
    )
    res = _api("GET", f"/api/mcp/project/file?{qs}")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_search_project(query: str, room_id: str = "", max_results: int = 40) -> str:
    """Search text or regex inside the attached project folder."""
    qs = urllib.parse.urlencode(
        {
            "room_id": room_id,
            "q": query,
            "max_results": max_results,
        }
    )
    res = _api("GET", f"/api/mcp/project/search?{qs}")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_search_history(query: str, room_id: str = "", max_results: int = 5) -> str:
    """Search past AI Council discussions and decision boards via SQLite FTS5 (hard cap <= 1500 tokens)."""
    qs = urllib.parse.urlencode({"room_id": room_id, "q": query, "max_results": max(1, min(5, max_results))})
    res = _api("GET", f"/api/mcp/memory/search?{qs}")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_read_message(message_id: int, room_id: str = "") -> str:
    """Read the full text of a specific message by ID (for pulling details behind a compact <stance> or memory hit)."""
    qs = urllib.parse.urlencode({"room_id": room_id})
    res = _api("GET", f"/api/mcp/memory/message/{int(message_id)}?{qs}")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_get_task(task_id: str) -> str:
    """Read a council task card (.council/tasks/<id>.md) and its current status."""
    res = _api("GET", f"/api/mcp/tasks/{urllib.parse.quote(task_id, safe='')}")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def council_update_task(task_id: str, status: str = "", log_entry: str = "", error: str = "") -> str:
    """Update a council task card's status or append a progress note to its log."""
    payload: dict[str, Any] = {"log_entry": log_entry}
    if status:
        payload["status"] = status
    if error:
        payload["error"] = error
    res = _api("POST", f"/api/mcp/tasks/{urllib.parse.quote(task_id, safe='')}", payload)
    return json.dumps(res, ensure_ascii=False, indent=2)


def _as_function(tool: dict[str, Any], call: Callable[[str, dict[str, Any]], str]) -> Callable[..., str]:
    """The library reads the parameters of a tool from the signature of a function, so one is made for every tool."""
    kinds = {"string": str, "integer": int, "boolean": bool, "object": dict[str, Any]}
    schema = tool["parameters"]
    needed = schema.get("required", [])

    def run(**kwargs: Any) -> str:
        return call(tool["name"], {k: v for k, v in kwargs.items() if v is not None})

    params, notes = [], {}
    for name, about in sorted(schema["properties"].items(), key=lambda p: p[0] not in needed):
        kind = kinds[about["type"]]
        note = Annotated[kind if name in needed else kind | None, Field(description=about.get("description", ""))]
        params.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=inspect.Parameter.empty if name in needed else None, annotation=note))
        notes[name] = note
    run.__name__ = tool["name"]
    run.__signature__ = inspect.Signature(params, return_annotation=str)  # type: ignore[attr-defined]
    run.__annotations__ = {**notes, "return": str}
    return run


def serve_turn(turn_file: str) -> None:
    """The connections of the user for a CLI that the council has started, for the time of one turn (SPEC §19.4)."""
    with open(turn_file, encoding="utf-8") as fh:
        turn = json.load(fh)

    def ask(path: str, payload: dict[str, Any] | None = None) -> Any:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json", "X-Council-Turn": turn["token"]}
        req = urllib.request.Request(turn["url"] + path, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=20 * 60) as resp:  # the user may be reading a card
            return json.loads(resp.read().decode("utf-8"))

    def call(name: str, args: dict[str, Any]) -> str:
        try:
            answer = ask("/api/turn/call", {"name": name, "args": args})
        except urllib.error.HTTPError as exc:
            raise ToolError("Ход уже закончен." if exc.code == 403 else f"AI Council ответил HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise ToolError(f"Нет связи с AI Council: {exc.reason}") from exc
        if not answer["ok"]:
            raise ToolError(answer["text"])
        return answer["text"]

    offer = ask("/api/turn/tools")
    server = _BaseMCPServer("council")
    # Claude in its plan mode calls only what is known to read
    reads = {"connection_tools": True, "connection_call": offer["only_reads"]}
    for tool in offer["tools"]:
        name = tool["name"]
        server.add_tool(
            _as_function(tool, call), name=name, description=tool["description"],
            annotations=ToolAnnotations(read_only_hint=reads.get(name, name.endswith(("_overview", "_read", "_settings", "_read_screen", "_doctor")))),
        )
    server.run()


# ---------- The character attached to this app ----------

def _link() -> dict[str, Any] | None:
    """Written by AI Council when the user attaches the character to an app."""
    try:
        link = json.loads((config.data_dir() / "companion.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return link if isinstance(link, dict) and link.get("agent") == AGENT_ID and isinstance(link.get("command"), list) else None


def _server_runs() -> bool:
    try:
        with urllib.request.urlopen(BASE_URL.rstrip("/") + "/api/health", timeout=2) as resp:
            return json.loads(resp.read().decode("utf-8")).get("app") == config.APP_NAME
    except (OSError, ValueError):
        return False


def _ping(visible: bool, gone: bool = False) -> None:
    _api("POST", "/api/desktop/presence", {"agent": AGENT_ID, "pid": os.getpid(), "visible": visible, "gone": gone}, timeout=3)


def _launch(command: list[str]) -> None:
    """Outside of this app: its children end with it, and in a Store app they see their own copy of the user's folders."""
    line = subprocess.list2cmdline(command)
    if sys.platform == "win32":
        script = ("Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$env:COUNCIL_COMMAND;"
                  " ProcessStartupInformation=(New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0})} | Out-Null")
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], env={**os.environ, "COUNCIL_COMMAND": line},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def keep_character() -> None:
    """The character appears once each time the app is opened. If the user has closed it, it does not come back by itself."""
    was_visible = False
    while True:
        try:
            visible = desktop_processes.host_visible()
            link = _link()
            if _server_runs():
                _ping(visible)
            elif link and visible and not was_visible:
                _launch([str(part) for part in link["command"]])  # a second copy leaves at once: the port is taken
            was_visible = visible
        except Exception:  # the tools of the app must not suffer
            pass
        time.sleep(8)


def offer_character() -> None:
    """Eyes, ears, hands and voice of the character as tools of the app it is attached to."""
    from backend import character_tools as tools

    def call(name: str, args: dict[str, Any]) -> str:
        # A card or a question to the user may wait
        res = _api("POST", "/api/desktop/agent-call", {"agent": AGENT_ID, "name": name, "arguments": args}, timeout=20 * 60)
        if res.get("error") or not res.get("ok"):
            raise ToolError(str(res.get("error") or res.get("text")))
        return str(res["text"])

    taken = {"council_read_message"}
    # The switches of the user are checked at the call: they may change while the app is open
    for tool in (*tools.AGENT_TOOLS, *tools.PC_TOOLS, tools.SHELL, *tools.COUNCIL_TOOLS):
        if tool["name"] not in taken:
            mcp.add_tool(_as_function(tool, call), name=tool["name"], description=tool["description"])


def main() -> None:
    global AGENT_ID, BASE_URL
    parser = argparse.ArgumentParser(description="AI Council MCP Bridge")
    parser.add_argument("--agent", default="antigravity", choices=AGENTS)
    parser.add_argument("--url", default="http://127.0.0.1:4317")
    parser.add_argument("--turn", default="", help="file of a running turn: serve the connections of the user instead")
    args = parser.parse_args()
    if args.turn:
        serve_turn(args.turn)
        return
    AGENT_ID = args.agent
    BASE_URL = args.url
    if not os.environ.get("COUNCIL_TURN"):  # not a CLI that AI Council itself has started
        if _link():
            offer_character()
        threading.Thread(target=keep_character, daemon=True).start()
        atexit.register(_ping, False, True)
    mcp.run()


if __name__ == "__main__":
    main()
