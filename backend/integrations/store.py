"""Connections to MCP servers: rows of `integrations`, secrets in the system store, the choice of rooms and members (SPEC §19).

A secret never gets into the database or onto the page: its place in the command, the address, the environment or
the headers is taken by a mark `${secret:name}`, and the values lie together in one record `mcp_<id>` of the vault.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qsl, urlsplit

from .. import migrations, storage
from ..providers.http_common import is_local_url
from ..security import vault

Level = Literal["read", "send"]
NAME_LIMIT = 40
MARK = re.compile(r"\$\{secret:([\w.-]+)\}")
SECRET_NAME = re.compile(r"key|token|secret|passw|pwd|auth|bearer|credential|cookie|session|signature|^-?-?(h|header|sig)$", re.I)
# A long run of letters and digits together: not a path, not a package name
LOOKS_RANDOM = re.compile(r"(?=\S*\d)(?=\S*[A-Za-z])[A-Za-z0-9_+=-]{24,}|eyJ[A-Za-z0-9_-]+\.[\w.-]+")


class IntegrationProblem(ValueError):
    """The text is shown to the user."""


@dataclass
class Server:
    """How to reach a server, with real secrets. Lives in memory only."""

    transport: Literal["stdio", "http", "sse"]
    target: str  # the program or the address
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    cwd: str = ""


# ---------- Secrets ----------

def _is_secret(text: str) -> bool:
    if vault.looks_like_key(text) or LOOKS_RANDOM.fullmatch(text):
        return True
    if "://" not in text:
        return False
    parts = urlsplit(text)
    return parts.password is not None or any(SECRET_NAME.search(k) or LOOKS_RANDOM.fullmatch(v) for k, v in parse_qsl(parts.query))


def hide(server: Server) -> tuple[dict[str, Any], dict[str, str]]:
    """What may be stored and shown, and the secrets taken out of it. Every variable and header counts as a secret."""
    secrets: dict[str, str] = {}

    def mark(name: str, value: str) -> str:
        secrets[name] = value
        return f"${{secret:{name}}}"

    args: list[str] = []
    for n, arg in enumerate(server.args):
        flag, eq, value = arg.partition("=")
        after = server.args[n - 1] if n else ""
        if eq and value and re.fullmatch(r"-{0,2}[\w.-]+", flag) and (SECRET_NAME.search(flag) or _is_secret(value)):
            args.append(f"{flag}={mark(f'arg{n}', value)}")
        elif _is_secret(arg) or (after.startswith("-") and "=" not in after and SECRET_NAME.search(after) and not arg.startswith("-")):
            args.append(mark(f"arg{n}", arg))
        else:
            args.append(arg)

    target = server.target
    if server.transport != "stdio":
        base, q, query = target.partition("?")
        segments = [mark(f"path{n}", s) if LOOKS_RANDOM.fullmatch(s) else s for n, s in enumerate(base.split("/"))]
        target = "/".join(segments) + (q + mark("query", query) if query else "")
    public = {
        "target": target, "args": args, "cwd": server.cwd,
        "env": {k: mark(f"env.{n}", v) for n, (k, v) in enumerate(server.env.items())},
        "headers": {k: mark(f"header.{n}", v) for n, (k, v) in enumerate(server.headers.items())},
    }
    return public, secrets


def reveal(row: dict[str, Any]) -> Server:
    try:
        secrets = json.loads(vault.get_secret(f"mcp_{row['id']}") or "{}") if row["has_secrets"] else {}
    except vault.VaultUnavailable as exc:
        raise IntegrationProblem(str(exc)) from exc
    for value in secrets.values():
        vault.remember(value)

    def fill(text: str) -> str:
        def value(m: re.Match[str]) -> str:
            if m[1] not in secrets:
                raise IntegrationProblem(f"{row['name']}: ключа нет в системном хранилище. Удалите подключение и добавьте его снова.")
            return secrets[m[1]]
        return MARK.sub(value, text)

    return Server(row["transport"], fill(row["target"]), [fill(a) for a in row["args"]],
                  {k: fill(v) for k, v in row["env"].items()}, {k: fill(v) for k, v in row["headers"].items()}, row["cwd"])


def shown(text: str) -> str:
    return MARK.sub("•••", text)


# ---------- Reading ----------

def _to_row(raw: Any) -> dict[str, Any]:
    how = json.loads(raw["args_json"])
    return {
        "id": raw["id"], "name": raw["name"], "transport": raw["transport"], "target": raw["command_or_url"],
        "args": how.get("args", []), "env": how.get("env", {}), "headers": how.get("headers", {}), "cwd": how.get("cwd", ""),
        "has_secrets": bool(how.get("has_secrets")), "auth_kind": raw["auth_kind"], "level": raw["level"],
        "enabled": bool(raw["enabled"]), "source": raw["source"], "tools": json.loads(raw["tools_json"]), "error": raw["error"],
    }


def rows() -> list[dict[str, Any]]:
    with storage.get_conn() as conn:
        return [_to_row(r) for r in conn.execute("SELECT * FROM integrations ORDER BY created_at, name").fetchall()]


def get(integration_id: str) -> dict[str, Any]:
    with storage.get_conn() as conn:
        raw = conn.execute("SELECT * FROM integrations WHERE id = ?", (integration_id,)).fetchone()
    if not raw:
        raise IntegrationProblem("Такого подключения нет.")
    return _to_row(raw)


def handle(name: str) -> str:
    """The name of a connection as the models write it: `Мой сервер` is `Мой_сервер`."""
    return re.sub(r"[^\w-]+", "_", name).strip("_")


def for_seat(room: dict[str, Any], seat: dict[str, Any]) -> list[dict[str, Any]]:
    """Connections a member may use. Its own choice, when there is one, replaces the choice of the room."""
    chosen = room["integrations"] if seat["integrations"] is None else seat["integrations"]
    return [r for r in rows() if r["enabled"] and r["id"] in chosen] if chosen else []


def open_tools(row: dict[str, Any], may_send: bool) -> list[dict[str, Any]]:
    """The rule of SPEC §19.4: everybody reads; only the one with the right to write sends, and only where the user allows it."""
    return [t for t in row["tools"] if t["reads"] or (may_send and row["level"] == "send")]


def overview() -> list[dict[str, Any]]:
    """For the page: where a secret stands, only a mark is shown."""
    return [{
        "id": r["id"], "name": r["name"], "transport": r["transport"], "level": r["level"], "enabled": r["enabled"],
        "source": r["source"], "error": r["error"], "auth_kind": r["auth_kind"],
        "how": shown(" ".join([r["target"], *r["args"]])), "secrets": [*r["env"], *r["headers"]],
        "tools": [{k: t[k] for k in ("name", "title", "description", "reads", "set_by_user")} for t in r["tools"]],
    } for r in rows()]


# ---------- Changing ----------

def _check(server: Server) -> None:
    if server.transport == "stdio":
        if not server.target.strip():
            raise IntegrationProblem("Укажите команду, которая запускает сервер.")
        return
    parts = urlsplit(server.target)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None or parts.fragment:
        raise IntegrationProblem("Адрес должен выглядеть как https://сервер/mcp.")
    if parts.scheme == "http" and not is_local_url(server.target):
        raise IntegrationProblem("Для сервера в интернете нужен https: иначе ключ и данные пойдут открытым текстом.")


def add(name: str, server: Server, source: str = "") -> str:
    name = " ".join(name.split())[:NAME_LIMIT]
    if not handle(name):
        raise IntegrationProblem("Дайте подключению название.")
    _check(server)
    taken = {handle(r["name"]).casefold() for r in rows()}
    unique, n = name, 2
    while handle(unique).casefold() in taken:
        if not source:
            raise IntegrationProblem("Подключение с таким названием уже есть.")
        unique, n = f"{name} {n}", n + 1
    integration_id = uuid.uuid4().hex[:12]
    public, secrets = hide(server)
    if secrets:
        vault.set_secret(f"mcp_{integration_id}", json.dumps(secrets, ensure_ascii=False))
    target = public.pop("target")
    with storage.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO integrations (id, name, kind, transport, command_or_url, args_json, auth_kind, source, created_at)
            VALUES (?,?,'mcp',?,?,?,?,?,?)
            """,
            (integration_id, unique, server.transport, target, json.dumps({**public, "has_secrets": bool(secrets)}, ensure_ascii=False),
             "keys" if secrets else "none", source, migrations._now()),
        )
    return integration_id


def _set(integration_id: str, **fields: Any) -> None:
    with storage.get_conn() as conn:
        names = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE integrations SET {names} WHERE id = ?", (*fields.values(), integration_id))


def set_level(integration_id: str, level: Level) -> None:
    get(integration_id)
    _set(integration_id, level=level)


def set_enabled(integration_id: str, on: bool) -> None:
    get(integration_id)
    _set(integration_id, enabled=int(on))


def set_error(integration_id: str, error: str, auth_kind: str | None = None) -> None:
    _set(integration_id, error=error, **({"auth_kind": auth_kind} if auth_kind else {}))


def _fingerprint(tool: dict[str, Any]) -> str:
    text = json.dumps([tool["name"], tool["description"], tool["schema"]], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def save_tools(integration_id: str, found: list[dict[str, Any]]) -> None:
    """The list the server has just given. The word of the user about a tool holds while the tool stays the same.

    `reads` comes from the server's own hint, and only an explicit "read only" counts. A tool that was known to send
    does not become harmless because the server has changed its mind: that needs the user.
    """
    known = {t["name"]: t for t in get(integration_id)["tools"]}
    tools = []
    for tool in found:
        old, mark = known.get(tool["name"]), _fingerprint(tool)
        reads, by_user = tool["reads"], False
        if old and old["set_by_user"] and old["fingerprint"] == mark:
            reads, by_user = old["reads"], True
        elif old and not old["reads"]:
            reads = False
        tools.append({**tool, "reads": reads, "set_by_user": by_user, "fingerprint": mark})
    _set(integration_id, tools_json=json.dumps(tools, ensure_ascii=False), error="")


def set_reads(integration_id: str, tool_name: str, reads: bool) -> None:
    tools = get(integration_id)["tools"]
    tool = next((t for t in tools if t["name"] == tool_name), None)
    if not tool:
        raise IntegrationProblem("Такого инструмента у сервера нет.")
    tool["reads"], tool["set_by_user"] = reads, True
    _set(integration_id, tools_json=json.dumps(tools, ensure_ascii=False))


def remove(integration_id: str) -> None:
    row = get(integration_id)
    for secret in (f"mcp_{row['id']}", f"mcp_{row['id']}_oauth"):
        if row["has_secrets"] or row["auth_kind"] == "oauth":
            vault.delete_secret(secret)
    with storage.get_conn() as conn:
        conn.execute("DELETE FROM integrations WHERE id = ?", (integration_id,))


def choose(room_id: str, chosen: list[str] | None, seat_id: str = "") -> None:
    """Connections of a room, or of one member. None gives the member back the choice of the room."""
    value = None if chosen is None else json.dumps(sorted({r["id"] for r in rows()} & set(chosen)))
    with storage.get_conn() as conn:
        if seat_id:
            conn.execute("UPDATE room_seats SET integrations_json = ? WHERE room_id = ? AND id = ?", (value, room_id, seat_id))
        else:
            conn.execute("UPDATE rooms SET integrations_json = ? WHERE id = ?", (value or "[]", room_id))
