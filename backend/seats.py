"""Members of a room (SPEC §4.2): 2-5 equal seats, each with its own name, model and connection.

`is_executor` is only the technical right to write files. It never gives weight in the discussion.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from typing import Any, Iterable

from .providers import REGISTRY

MIN_SEATS, MAX_SEATS, NAME_LIMIT = 2, 5, 18
STANDARD_NAMES_RU = ["Нокс", "Люмен", "Квант", "Эхо", "Призма", "Вектор", "Тензор", "Фотон", "Сигма", "Дельта"]
STANDARD_NAMES_EN = ["Nox", "Lumen", "Quant", "Echo", "Prism", "Vector", "Tensor", "Photon", "Sigma", "Delta"]
STANDARD_NAMES = STANDARD_NAMES_RU
# The five bodies and colours of the approved hall design.
AVATARS = ["ywon", "ignis", "sunny", "frost", "rose"]
COLORS = ["#9a7be0", "#f0773f", "#f2b632", "#35b3a6", "#e86a9c"]
DEFAULT_EFFORTS = {"antigravity": "high", "claude": "high", "codex": "medium"}
EVERYONE = ("all", "все", "совет")
RESERVED_NAMES = {*EVERYONE, "вы", "пользователь", "user", "system", "ai_council"}


class SeatError(ValueError):
    """The change breaks a rule of the table. The text is shown to the user."""


def split_provider(provider_id: str) -> tuple[str, str]:
    """`cli_claude` -> ("cli", "claude"): the app itself is called, its open window answers through MCP, or an API over HTTP."""
    transport, _, app = provider_id.partition("_")
    if transport == "http" and re.fullmatch(r"[a-z0-9]+", app):
        return transport, app
    if transport not in ("cli", "mcp") or app not in REGISTRY:
        raise SeatError("Такого подключения нет.")
    return transport, app


def _to_seat(row: sqlite3.Row) -> dict[str, Any]:
    transport, app = split_provider(row["provider_id"])
    return {
        "id": row["id"], "name": row["name"], "mention_handle": row["mention_handle"],
        "avatar_id": row["avatar_id"], "color": row["color"],
        "provider_id": row["provider_id"], "transport": transport, "app": app,
        "model": row["model"], "debate_model": row["debate_model"] or "", "effort": row["effort"],
        "is_executor": bool(row["is_executor"]), "enabled": bool(row["enabled"]), "paused_reason": row["paused_reason"],
        # Connections with tools: None is the choice of the room
        "integrations": None if row["integrations_json"] is None else json.loads(row["integrations_json"]),
    }


# ---------- Rules ----------

def handle_of(name: str) -> str:
    return "@" + re.sub(r"_+", "_", re.sub(r"[^\w-]", "_", name)).strip("_")


def clean_name(raw: str, others: Iterable[dict[str, Any]]) -> str:
    text = unicodedata.normalize("NFC", raw or "")
    text = "".join(" " if ch.isspace() else ch for ch in text if ch.isspace() or unicodedata.category(ch)[0] != "C")
    name = " ".join(text.split())
    handle = handle_of(name).casefold()
    if not any(ch.isalnum() for ch in name):
        raise SeatError("В имени нужна хотя бы одна буква или цифра.")
    if len(name) > NAME_LIMIT:
        raise SeatError(f"Имя длиннее {NAME_LIMIT} знаков.")
    if handle[1:] in RESERVED_NAMES:
        raise SeatError("Это имя занято приложением.")
    if any(handle == s["mention_handle"].casefold() for s in others):
        raise SeatError("Такое имя в комнате уже есть.")
    return name


def is_available(seat: dict[str, Any]) -> bool:
    return seat["enabled"] and not seat["paused_reason"]


def next_after(seats: list[dict[str, Any]], seat_id: str) -> str:
    """Duties go round the table, so nobody owns them."""
    ids = [s["id"] for s in seats]
    start = ids.index(seat_id) + 1 if seat_id in ids else 0
    order = seats[start:] + seats[:start]
    return next((s["id"] for s in order if is_available(s)), order[0]["id"])


def base_model(seat: dict[str, Any]) -> str:
    """One name for the same model under different CLIs: `opus` in Claude is `claude-opus-…` in Antigravity."""
    default = REGISTRY[seat["app"]].default_model if seat["app"] in REGISTRY else ""
    model = (seat["model"] or default).lower().rsplit("/", 1)[-1].removesuffix(":free")
    family = re.search(r"\b(opus|sonnet|haiku|fable)\b", model)
    return f"claude-{family[1]}" if family else model or f"{seat['app']} по умолчанию"


def same_model_groups(seats: list[dict[str, Any]]) -> list[list[str]]:
    groups: dict[str, list[str]] = {}
    for s in seats:
        if s["enabled"]:
            groups.setdefault(base_model(s), []).append(s["id"])
    return [ids for ids in groups.values() if len(ids) > 1]


# ---------- Addressing ----------

def find_mentions(text: str, handles: Iterable[str]) -> list[str]:
    """Handles found in the text, casefolded, in order of appearance. `@нокс2` is not `@нокс`."""
    options = "|".join(re.escape(h) for h in sorted(handles, key=len, reverse=True))
    if not options:
        return []
    found = re.findall(rf"(?<![\w.])(?:{options})(?!\w)", unicodedata.normalize("NFC", text or ""), re.IGNORECASE)
    return list(dict.fromkeys(h.casefold() for h in found))


def mentioned(text: str, seats: Iterable[dict[str, Any]]) -> list[str]:
    ids = {s["mention_handle"].casefold(): s["id"] for s in seats}
    return [ids[h] for h in find_mentions(text, ids)]


# ---------- Storage (the caller owns the transaction) ----------

def load(conn: sqlite3.Connection, room_id: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """Members by room, in table order."""
    where, args = ("WHERE room_id = ?", (room_id,)) if room_id else ("", ())
    out: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(f"SELECT * FROM room_seats {where} ORDER BY room_id, seat_order", args).fetchall():
        out.setdefault(row["room_id"], []).append(_to_seat(row))
    return out


def _get(seats: list[dict[str, Any]], seat_id: str) -> dict[str, Any]:
    seat = next((s for s in seats if s["id"] == seat_id), None)
    if not seat:
        raise SeatError("Такого участника в комнате нет.")
    return seat


def _check_provider(conn: sqlite3.Connection, provider_id: str, others: list[dict[str, Any]]) -> tuple[str, str, str]:
    """Transport, app and the model a new member of this connection starts with."""
    transport, app = split_provider(provider_id)
    row = conn.execute("SELECT default_model FROM providers WHERE id = ?", (provider_id,)).fetchone()
    if not row:
        raise SeatError("Такого подключения нет.")
    # The bridge only knows which app is calling, so two members in one app could not be told apart.
    if transport == "mcp" and any(s["provider_id"] == provider_id for s in others):
        raise SeatError(f"Приложение {REGISTRY[app].name} уже отвечает по MCP за другого участника.")
    return transport, app, row["default_model"]


def add(conn: sqlite3.Connection, room_id: str, provider_id: str = "", name: str = "", lang: str = "ru") -> str:
    seats = load(conn, room_id).get(room_id, [])
    if len(seats) >= MAX_SEATS:
        raise SeatError(f"За столом не больше {MAX_SEATS} участников.")
    if not provider_id:  # a CLI that is installed and least used at this table
        used = [s["app"] for s in seats]
        provider_id = "cli_" + min(REGISTRY.values(), key=lambda p: (not p.find(), used.count(p.id))).id
    _, app, model = _check_provider(conn, provider_id, seats)
    if not name:
        taken = {s["mention_handle"].casefold() for s in seats}
        pool = STANDARD_NAMES_EN if str(lang).lower().startswith("en") else STANDARD_NAMES_RU
        name = next((n for n in pool if handle_of(n).casefold() not in taken), f"Agent {len(seats) + 1}")
    name = clean_name(name, seats)
    seat_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO room_seats (id, room_id, seat_order, name, mention_handle, avatar_id, color, provider_id,
                                model, effort)
        VALUES (?, ?, (SELECT COALESCE(MAX(seat_order), -1) + 1 FROM room_seats WHERE room_id = ?), ?, ?, ?, ?, ?, ?, ?)
        """,
        (seat_id, room_id, room_id, name, handle_of(name),
         next((a for a in AVATARS if a not in {s["avatar_id"] for s in seats}), AVATARS[0]),
         next((c for c in COLORS if c not in {s["color"] for s in seats}), COLORS[0]),
         provider_id, model, DEFAULT_EFFORTS.get(app, "")),
    )
    return seat_id


def update(conn: sqlite3.Connection, room_id: str, seat_id: str, changes: dict[str, Any]) -> None:
    """Apply any of: name, avatar_id, color, provider_id, model, debate_model, effort, is_executor, enabled."""
    seats = load(conn, room_id).get(room_id, [])
    seat = _get(seats, seat_id)
    others = [s for s in seats if s is not seat]
    new = {
        k: changes.get(k, seat[k])
        for k in ("name", "avatar_id", "color", "provider_id", "model", "debate_model", "effort", "is_executor", "enabled")
    }
    if new["avatar_id"] not in AVATARS:
        new["avatar_id"] = seat["avatar_id"] if seat["avatar_id"] in AVATARS else AVATARS[0]
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(new["color"] or "")):
        new["color"] = seat["color"] or COLORS[0]

    if new["name"] != seat["name"]:
        new["name"] = clean_name(new["name"], others)
    transport = seat["transport"]
    if new["provider_id"] != seat["provider_id"]:
        transport, app, model = _check_provider(conn, new["provider_id"], others)
        if app != seat["app"]:  # another product: neither its models nor the old session fit
            new["model"], new["effort"] = changes.get("model", model), changes.get("effort", DEFAULT_EFFORTS.get(app, ""))
            new["debate_model"] = changes.get("debate_model", "")
            conn.execute("DELETE FROM seat_sessions WHERE room_id = ? AND seat_id = ?", (room_id, seat_id))
    if transport == "mcp" and new["is_executor"]:
        if changes.get("is_executor"):
            raise SeatError("Правами приложения, подключённого по MCP, управляет оно само. Выберите участника с CLI или моделью по API.")
        new["is_executor"] = False
    if new["is_executor"]:
        conn.execute("UPDATE room_seats SET is_executor = 0 WHERE room_id = ?", (room_id,))
    # A limit belongs to the old model: with another one the member can answer again.
    same_brain = (new["provider_id"], new["model"]) == (seat["provider_id"], seat["model"])
    debate_model = (new["debate_model"] or "").strip() or None
    conn.execute(
        """
        UPDATE room_seats SET name=?, mention_handle=?, avatar_id=?, color=?, provider_id=?, model=?, debate_model=?,
            effort=?, is_executor=?, enabled=?, paused_reason=? WHERE room_id=? AND id=?
        """,
        (new["name"], handle_of(new["name"]), new["avatar_id"], new["color"], new["provider_id"], new["model"].strip(),
         debate_model, new["effort"].strip(), int(new["is_executor"]), int(new["enabled"]),
         seat["paused_reason"] if same_brain else "", room_id, seat_id),
    )
    if new["name"] != seat["name"]:  # messages belong to the seat, so the whole conversation shows the new name
        conn.execute("UPDATE messages SET sender_label = ? WHERE room_id = ? AND seat_id = ?", (new["name"], room_id, seat_id))


def remove(conn: sqlite3.Connection, room_id: str, seat_id: str) -> None:
    """Free the seat. What the member wrote and spent stays in the room."""
    seats = load(conn, room_id).get(room_id, [])
    _get(seats, seat_id)
    if len(seats) <= MIN_SEATS:
        raise SeatError(f"В совете не меньше {MIN_SEATS} участников.")
    for table, column in (("room_seats", "id"), ("seat_sessions", "seat_id"), ("seat_message_deliveries", "seat_id")):
        conn.execute(f"DELETE FROM {table} WHERE room_id = ? AND {column} = ?", (room_id, seat_id))


def set_pause(conn: sqlite3.Connection, room_id: str, seat_id: str, reason: str) -> None:
    conn.execute("UPDATE room_seats SET paused_reason = ? WHERE room_id = ? AND id = ?", (reason[:240], room_id, seat_id))
