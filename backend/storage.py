"""SQLite storage layer for AI Council rooms, synchronized rounds, per-agent models, messages, and native sessions."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config, migrations

APP_ROOT = config.APP_ROOT

DEFAULT_AGENTS = ["antigravity", "claude", "codex"]
DEFAULT_AGENT_MODES = {
    "antigravity": "cli",
    "claude": "cli",
    "codex": "cli",
}
DEFAULT_AGENT_CONFIGS = {
    "antigravity": {"model": "", "effort": "high"},
    "claude": {"model": "", "effort": "high"},
    "codex": {"model": "", "effort": "medium"},
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def create_base_schema(conn: sqlite3.Connection) -> None:
    """Create or complete the v1 tables that versioned migrations build on."""
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;

            CREATE TABLE IF NOT EXISTS rooms (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                project_dir TEXT NOT NULL DEFAULT '',
                pinned_files TEXT NOT NULL DEFAULT '[]',
                discussion_mode TEXT NOT NULL DEFAULT 'sync_round',
                active_agents TEXT NOT NULL DEFAULT '["antigravity","claude","codex"]',
                agent_modes TEXT NOT NULL DEFAULT '{"antigravity":"cli","claude":"cli","codex":"cli"}',
                agent_configs TEXT NOT NULL DEFAULT '{"antigravity":{"model":"","effort":"high"},"claude":{"model":"","effort":"high"},"codex":{"model":"","effort":"medium"}}',
                current_round INTEGER NOT NULL DEFAULT 0,
                round_status TEXT NOT NULL DEFAULT 'idle',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                sender_label TEXT NOT NULL,
                via TEXT NOT NULL DEFAULT 'ui',
                content TEXT NOT NULL,
                round_num INTEGER NOT NULL DEFAULT 0,
                is_error INTEGER NOT NULL DEFAULT 0,
                meta_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY(room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_messages_room_id ON messages(room_id, id);

            CREATE TABLE IF NOT EXISTS agent_sessions (
                room_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                session_id TEXT NOT NULL DEFAULT '',
                last_seen_msg_id INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(room_id, agent_id),
                FOREIGN KEY(room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """
    )

    # Safe migrations for existing databases
    _ensure_column(
        conn,
        "rooms",
        "agent_configs",
        "TEXT NOT NULL DEFAULT '{\"antigravity\":{\"model\":\"\",\"effort\":\"high\"},\"claude\":{\"model\":\"\",\"effort\":\"high\"},\"codex\":{\"model\":\"\",\"effort\":\"medium\"}}'",
    )
    _ensure_column(conn, "rooms", "current_round", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "rooms", "round_status", "TEXT NOT NULL DEFAULT 'idle'")
    _ensure_column(conn, "rooms", "paused_agents", "TEXT NOT NULL DEFAULT '{}'")
    _ensure_column(conn, "rooms", "input_mode", "TEXT NOT NULL DEFAULT 'council'")
    _ensure_column(conn, "rooms", "max_handoffs", "INTEGER NOT NULL DEFAULT 2")
    _ensure_column(conn, "rooms", "summary_digest", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "rooms", "access_mode", "TEXT NOT NULL DEFAULT 'readonly'")
    _ensure_column(conn, "rooms", "extra_dirs", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "rooms", "summary_agent", "TEXT NOT NULL DEFAULT 'antigravity'")
    _ensure_column(conn, "agent_sessions", "last_seen_msg_id", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "agent_sessions", "delivered_ids", "TEXT NOT NULL DEFAULT '[]'")


def init_db() -> None:
    config.data_dir().mkdir(parents=True, exist_ok=True)
    if not config.db_path().exists():
        migrations.migrate_legacy()
    with get_conn() as conn:
        create_base_schema(conn)
        migrations.apply_migrations(conn)

        count = conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
        if count == 0:
            now = utc_now()
            room_id = uuid.uuid4().hex[:10]
            conn.execute(
                """
                INSERT INTO rooms (
                    id, title, project_dir, pinned_files, discussion_mode,
                    active_agents, agent_modes, agent_configs, access_mode,
                    current_round, round_status, created_at, updated_at
                )
                VALUES (?, ?, '', '[]', 'sync_round', ?, ?, ?, 'readonly', 0, 'idle', ?, ?)
                """,
                (
                    room_id,
                    "Общий совет",
                    json.dumps(DEFAULT_AGENTS),
                    json.dumps(DEFAULT_AGENT_MODES),
                    json.dumps(DEFAULT_AGENT_CONFIGS),
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO messages (room_id, sender, sender_label, via, content, round_num, is_error, meta_json, created_at)
                VALUES (?, 'system', 'AI Council', 'system', ?, 0, 0, '{}', ?)
                """,
                (
                    room_id,
                    (
                        "Добро пожаловать в **AI Council** — общий зал переговоров для **Antigravity**, **Claude** и **Codex**.\n\n"
                        "### Как устроена дискуссия по раундам:\n"
                        "1. Выберите **папку проекта** сверху и при желании настройте **модель и уровень рассуждения** для каждого агента в левой панели.\n"
                        "2. Задайте первый вопрос (текстом или голосом **🎙️**) — начнётся **Раунд 1**. Каждый агент отвечает независимо, используя свои родные инструменты, память и кэш своей сессии.\n"
                        "3. Когда все ответят, агенты **ждут вашего сигнала**. Прочитайте все три ответа и нажмите **«▶ Следующий раунд»** (со своим комментарием или без него) — каждый прочитает ответы двух коллег + ваш комментарий и даст обновлённый вывод.\n"
                        "4. Повторяйте раунды до консенсуса, а затем нажмите **«✅ Итог в работу»**, чтобы передать финальное решение выбранному приложению."
                    ),
                    now,
                ),
            )
        migrations.sync_seats_from_legacy(conn)


@contextmanager
def get_conn():
    conn = sqlite3.connect(str(config.db_path()), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _merge_agent_configs(raw: str | None) -> dict[str, dict[str, str]]:
    try:
        parsed = json.loads(raw or "{}")
    except Exception:
        parsed = {}
    merged: dict[str, dict[str, str]] = {}
    for aid, defaults in DEFAULT_AGENT_CONFIGS.items():
        cur = parsed.get(aid) if isinstance(parsed, dict) else {}
        if not isinstance(cur, dict):
            cur = {}
        merged[aid] = {
            "model": str(cur.get("model", defaults["model"])),
            "effort": str(cur.get("effort", defaults["effort"])),
        }
    return merged


def _row_to_room(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "title": row["title"],
        "project_dir": row["project_dir"],
        "pinned_files": json.loads(row["pinned_files"] or "[]"),
        "discussion_mode": row["discussion_mode"],
        "active_agents": json.loads(row["active_agents"] or "[]"),
        "agent_modes": json.loads(row["agent_modes"] or "{}"),
        "agent_configs": _merge_agent_configs(row["agent_configs"] if "agent_configs" in keys else None),
        "paused_agents": json.loads(row["paused_agents"] or "{}") if "paused_agents" in keys else {},
        "input_mode": str(row["input_mode"]) if "input_mode" in keys and row["input_mode"] else "council",
        "max_handoffs": int(row["max_handoffs"]) if "max_handoffs" in keys and row["max_handoffs"] is not None else 2,
        "summary_digest": str(row["summary_digest"] or "") if "summary_digest" in keys else "",
        "access_mode": "full" if "access_mode" in keys and row["access_mode"] == "full" else "readonly",
        "extra_dirs": json.loads(row["extra_dirs"] or "[]") if "extra_dirs" in keys else [],
        "summary_agent": str(row["summary_agent"] or "antigravity") if "summary_agent" in keys else "antigravity",
        "current_round": int(row["current_round"]) if "current_round" in keys else 0,
        "round_status": str(row["round_status"]) if "round_status" in keys else "idle",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "room_id": row["room_id"],
        "sender": row["sender"],
        "sender_label": row["sender_label"],
        "via": row["via"],
        "content": row["content"],
        "round_num": row["round_num"],
        "is_error": bool(row["is_error"]),
        "meta": json.loads(row["meta_json"] or "{}"),
        "created_at": row["created_at"],
    }


def list_rooms() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT r.*, (SELECT COUNT(*) FROM messages m WHERE m.room_id = r.id) AS message_count
            FROM rooms r
            ORDER BY r.updated_at DESC
            """
        ).fetchall()
        result = []
        for row in rows:
            item = _row_to_room(row)
            item["message_count"] = row["message_count"]
            result.append(item)
        return result


def get_room(room_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        return _row_to_room(row) if row else None


def get_active_room_id() -> str:
    val = get_setting("active_room_id", "")
    if val and get_room(val):
        return val
    rooms = list_rooms()
    if rooms:
        set_setting("active_room_id", rooms[0]["id"])
        return rooms[0]["id"]
    init_db()
    rooms = list_rooms()
    return rooms[0]["id"]


def set_active_room_id(room_id: str) -> None:
    set_setting("active_room_id", room_id)


def create_room(
    title: str = "Новая дискуссия",
    project_dir: str = "",
    discussion_mode: str = "sync_round",
) -> dict[str, Any]:
    now = utc_now()
    room_id = uuid.uuid4().hex[:10]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO rooms (
                id, title, project_dir, pinned_files, discussion_mode,
                active_agents, agent_modes, agent_configs, access_mode,
                current_round, round_status, created_at, updated_at
            )
            VALUES (?, ?, ?, '[]', ?, ?, ?, ?, 'readonly', 0, 'idle', ?, ?)
            """,
            (
                room_id,
                title.strip() or "Новая дискуссия",
                project_dir.strip(),
                discussion_mode,
                json.dumps(DEFAULT_AGENTS),
                json.dumps(DEFAULT_AGENT_MODES),
                json.dumps(DEFAULT_AGENT_CONFIGS),
                now,
                now,
            ),
        )
    if project_dir.strip():
        add_recent_project(project_dir.strip())
    set_active_room_id(room_id)
    return get_room(room_id)  # type: ignore[return-value]


def update_room(room_id: str, **fields: Any) -> dict[str, Any] | None:
    room = get_room(room_id)
    if not room:
        return None
    updates: list[str] = []
    params: list[Any] = []
    allowed_scalar = {"title", "project_dir", "discussion_mode", "round_status", "input_mode", "summary_digest", "access_mode", "summary_agent"}
    allowed_int = {"current_round", "max_handoffs"}
    allowed_json = {"pinned_files", "active_agents", "agent_modes", "agent_configs", "paused_agents", "extra_dirs"}

    for key, val in fields.items():
        if key in allowed_scalar and val is not None:
            updates.append(f"{key} = ?")
            params.append(str(val))
        elif key in allowed_int and val is not None:
            updates.append(f"{key} = ?")
            params.append(int(val))
        elif key in allowed_json and val is not None:
            updates.append(f"{key} = ?")
            params.append(json.dumps(val, ensure_ascii=False))

    if not updates:
        return room

    updates.append("updated_at = ?")
    params.append(utc_now())
    params.append(room_id)

    with get_conn() as conn:
        conn.execute(f"UPDATE rooms SET {', '.join(updates)} WHERE id = ?", params)

    if "project_dir" in fields and fields["project_dir"]:
        add_recent_project(str(fields["project_dir"]))

    return get_room(room_id)


def delete_room(room_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
        deleted = cur.rowcount > 0
    if deleted and get_setting("active_room_id") == room_id:
        rooms = list_rooms()
        if not rooms:
            init_db()
            rooms = list_rooms()
        set_active_room_id(rooms[0]["id"])
    return deleted


def add_message(
    room_id: str,
    sender: str,
    sender_label: str,
    content: str,
    via: str = "ui",
    round_num: int = 0,
    is_error: bool = False,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO messages (room_id, sender, sender_label, via, content, round_num, is_error, meta_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                room_id,
                sender,
                sender_label,
                via,
                content,
                round_num,
                1 if is_error else 0,
                json.dumps(meta or {}, ensure_ascii=False),
                now,
            ),
        )
        msg_id = cur.lastrowid
        conn.execute("UPDATE rooms SET updated_at = ? WHERE id = ?", (now, room_id))
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
    return _row_to_message(row)


def get_messages(
    room_id: str,
    since_id: int = 0,
    limit: int = 250,
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if since_id > 0:
            rows = conn.execute(
                """
                SELECT * FROM messages
                WHERE room_id = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (room_id, since_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages
                    WHERE room_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (room_id, limit),
            ).fetchall()
    return [_row_to_message(r) for r in rows]


def get_round_summary(room_id: str, round_num: int | None = None) -> dict[str, Any]:
    room = get_room(room_id)
    if not room:
        return {"round": 0, "status": "idle", "responded": [], "pending": [], "all_responded": False}

    target_round = room["current_round"] if round_num is None else round_num
    paused = room.get("paused_agents") or {}
    active = [a for a in (room.get("active_agents") or []) if a not in paused]
    if target_round <= 0:
        return {
            "round": 0,
            "status": "idle",
            "active_agents": active,
            "paused_agents": paused,
            "responded": [],
            "pending": active,
            "all_responded": False,
        }

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT sender FROM messages
            WHERE room_id = ? AND round_num = ? AND is_error = 0
              AND sender IN ('antigravity', 'claude', 'codex')
            """,
            (room_id, target_round),
        ).fetchall()
    responded = [r["sender"] for r in rows]
    pending = [a for a in active if a not in responded]
    all_done = bool(active) and len(pending) == 0
    return {
        "round": target_round,
        "status": room.get("round_status", "idle"),
        "active_agents": active,
        "paused_agents": paused,
        "responded": responded,
        "pending": pending,
        "all_responded": all_done,
    }


def pause_agent(room_id: str, agent_id: str, reason: str, pause_type: str = "quota") -> dict[str, Any] | None:
    room = get_room(room_id)
    if not room:
        return None
    paused = dict(room.get("paused_agents") or {})
    paused[agent_id] = {
        "reason": reason[:240],
        "type": pause_type,
        "paused_at": utc_now(),
    }
    return update_room(room_id, paused_agents=paused)


def resume_agent(room_id: str, agent_id: str) -> dict[str, Any] | None:
    room = get_room(room_id)
    if not room:
        return None
    paused = dict(room.get("paused_agents") or {})
    if agent_id in paused:
        paused.pop(agent_id, None)
        return update_room(room_id, paused_agents=paused)
    return room


def clear_room_messages(room_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM messages WHERE room_id = ?", (room_id,))
        conn.execute("DELETE FROM agent_sessions WHERE room_id = ?", (room_id,))
        conn.execute(
            "UPDATE rooms SET current_round = 0, round_status = 'idle', updated_at = ? WHERE id = ?",
            (utc_now(), room_id),
        )


def get_agent_session(room_id: str, agent_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT session_id, last_seen_msg_id, delivered_ids, usage_totals_json, updated_at FROM agent_sessions WHERE room_id = ? AND agent_id = ?",
            (room_id, agent_id),
        ).fetchone()
        if not row:
            return {"session_id": "", "last_seen_msg_id": 0, "delivered_ids": [], "usage_totals": {}, "updated_at": ""}
        try:
            d_ids = [int(x) for x in json.loads(row["delivered_ids"] or "[]")]
        except Exception:
            d_ids = []
        return {
            "session_id": row["session_id"] or "",
            "last_seen_msg_id": int(row["last_seen_msg_id"] or 0),
            "delivered_ids": d_ids,
            "usage_totals": json.loads(row["usage_totals_json"] or "{}"),
            "updated_at": row["updated_at"] or "",
        }


def get_room_sessions(room_id: str) -> dict[str, dict[str, Any]]:
    return {aid: get_agent_session(room_id, aid) for aid in DEFAULT_AGENTS}


def save_agent_session(
    room_id: str,
    agent_id: str,
    session_id: str,
    last_seen_msg_id: int = 0,
    delivered_ids: list[int] | None = None,
    usage_totals: dict[str, Any] | None = None,
) -> None:
    existing = get_agent_session(room_id, agent_id)
    merged_set = set(existing.get("delivered_ids") or [])
    if delivered_ids:
        merged_set.update(int(x) for x in delivered_ids)
    merged_list = sorted(merged_set)[-500:]
    eff_session_id = session_id or existing.get("session_id") or ""
    eff_totals = existing["usage_totals"] if usage_totals is None else usage_totals
    eff_last_seen = max(int(existing.get("last_seen_msg_id") or 0), int(last_seen_msg_id))

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO agent_sessions (room_id, agent_id, session_id, last_seen_msg_id, delivered_ids,
                                        usage_totals_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(room_id, agent_id) DO UPDATE SET
                session_id = excluded.session_id,
                last_seen_msg_id = excluded.last_seen_msg_id,
                delivered_ids = excluded.delivered_ids,
                usage_totals_json = excluded.usage_totals_json,
                updated_at = excluded.updated_at
            """,
            (room_id, agent_id, eff_session_id, eff_last_seen, json.dumps(merged_list), json.dumps(eff_totals), utc_now()),
        )


def reset_agent_session(room_id: str, agent_id: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM agent_sessions WHERE room_id = ? AND agent_id = ?",
            (room_id, agent_id),
        )


def add_usage(
    room_id: str,
    seat_id: str,
    provider_id: str,
    quota_group: str,
    model: str,
    usage: dict[str, Any],
    duration_ms: int = 0,
    message_id: int | None = None,
) -> None:
    """Write one run to the ledger. Only real money counts towards the room budget: a subscription is already paid for."""
    cost = float(usage.get("cost_usd") or 0)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO usage_ledger (room_id, seat_id, message_id, provider_id, quota_group, model, input_tokens,
                cache_read_tokens, cache_write_tokens, output_tokens, cost_usd, is_estimated, duration_ms, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (room_id, seat_id, message_id, provider_id, quota_group, model, usage["input_tokens"],
             usage["cache_read_tokens"], usage["cache_write_tokens"], usage["output_tokens"], cost,
             int(usage["is_estimated"]), duration_ms, utc_now()),
        )
        if usage["billing"] == "api_payg" and cost:
            conn.execute("UPDATE rooms SET budget_spent_usd = budget_spent_usd + ? WHERE id = ?", (cost, room_id))


def get_quotas() -> dict[str, dict[str, dict[str, Any]]]:
    """Last known limits: quota group -> window -> state. Members of one group share one subscription."""
    return json.loads(get_setting("quotas", "{}"))


def save_quotas(group: str, quotas: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    board = get_quotas()
    now = utc_now()
    board.setdefault(group, {}).update({q["window"]: {**q, "updated_at": now} for q in quotas})
    set_setting("quotas", json.dumps(board, ensure_ascii=False))
    return board


def get_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def get_recent_projects() -> list[str]:
    raw = get_setting("recent_projects", "[]")
    try:
        items = json.loads(raw)
        return [p for p in items if isinstance(p, str) and Path(p).is_dir()]
    except Exception:
        return []


def add_recent_project(project_dir: str) -> list[str]:
    normalized = str(Path(project_dir).resolve())
    existing = [p for p in get_recent_projects() if p.lower() != normalized.lower()]
    updated = [normalized] + existing[:9]
    set_setting("recent_projects", json.dumps(updated, ensure_ascii=False))
    return updated
