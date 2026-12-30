"""Standalone stdio MCP Server bridge connecting Antigravity, Claude Desktop, and Codex Desktop to AI Council."""

from __future__ import annotations

import argparse
import inspect
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Annotated, Any, Callable

from mcp.server.mcpserver import MCPServer as _BaseMCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from backend import config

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


def main() -> None:
    global AGENT_ID, BASE_URL
    parser = argparse.ArgumentParser(description="AI Council MCP Bridge")
    parser.add_argument("--agent", default="antigravity", choices=["antigravity", "claude", "codex"])
    parser.add_argument("--url", default="http://127.0.0.1:4317")
    parser.add_argument("--turn", default="", help="file of a running turn: serve the connections of the user instead")
    args = parser.parse_args()
    if args.turn:
        serve_turn(args.turn)
        return
    AGENT_ID = args.agent
    BASE_URL = args.url
    mcp.run()


if __name__ == "__main__":
    main()
