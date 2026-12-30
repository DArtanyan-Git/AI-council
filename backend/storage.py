"""SQLite storage layer for AI Council rooms, synchronized rounds, members, messages, and native sessions."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config, migrations, seats

APP_ROOT = config.APP_ROOT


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
            room_id = _insert_room(conn, "Общий совет", "", "sync_round")
            conn.execute(
                """
                INSERT INTO messages (room_id, sender, sender_type, sender_label, via, content, created_at)
                VALUES (?, 'system', 'system', 'AI Council', 'system', ?, ?)
                """,
                (
                    room_id,
                    (
                        "Добро пожаловать в **AI Council** — совет из двух–пяти равных участников на ваших CLI.\n\n"
                        "### Как устроена дискуссия по раундам:\n"
                        "1. Выберите **папку проекта** сверху и соберите совет в левой панели: имена, CLI, модель и уровень рассуждения каждого.\n"
                        "2. Задайте первый вопрос (текстом или голосом **🎙️**) — начнётся **Раунд 1**. Каждый отвечает независимо, используя свои родные инструменты, память и кэш своей сессии.\n"
                        "3. Когда все ответят, совет **ждёт вашего сигнала**. Прочитайте ответы и нажмите **«▶ Следующий раунд»** (со своим комментарием или без него) — каждый прочитает ответы коллег и ваш комментарий и даст обновлённый вывод.\n"
                        "4. Повторяйте раунды до консенсуса, а затем нажмите **«✅ Итог в работу»**, чтобы передать финальное решение выбранному приложению."
                    ),
                    now,
                ),
            )


def _ui_lang(conn: sqlite3.Connection) -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = 'ui_prefs'").fetchone()
        if row and row["value"]:
            return str(json.loads(row["value"]).get("lang", "ru"))
    except Exception:
        pass
    return "ru"


def _insert_room(
    conn: sqlite3.Connection,
    title: str,
    project_dir: str,
    discussion_mode: str,
    room_kind: str = "council",
) -> str:
    """A room starts with three members, one on each CLI (names follow UI language, starting with Ywon/Ювон)."""
    now = utc_now()
    room_id = uuid.uuid4().hex[:10]
    kind = room_kind if room_kind in ("council", "work", "chat", "assistant") else "council"
    lang = _ui_lang(conn)
    conn.execute(
        """
        INSERT INTO rooms (id, title, project_dir, discussion_mode, room_kind, access_mode, summary_agent, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 'readonly', '', ?, ?)
        """,
        (room_id, title, project_dir, discussion_mode, kind, now, now),
    )
    for app in seats.REGISTRY:
        seats.add(conn, room_id, f"cli_{app}", lang=lang)
    return room_id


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


def _row_to_room(row: sqlite3.Row, members: list[dict[str, Any]]) -> dict[str, Any]:
    keys = row.keys()
    ids = [s["id"] for s in members]
    try:
        board = json.loads(row["summary_board_json"] or "{}") if "summary_board_json" in keys else {}
        if not isinstance(board, dict):
            board = {}
    except ValueError:
        board = {}
    return {
        "id": row["id"],
        "title": row["title"],
        "room_kind": str(row["room_kind"] or "council") if "room_kind" in keys else "council",
        "project_dir": row["project_dir"],
        "pinned_files": json.loads(row["pinned_files"] or "[]"),
        "discussion_mode": row["discussion_mode"],
        "discussion_profile": str(row["discussion_profile"] or "balance") if "discussion_profile" in keys else "balance",
        "seats": members,
        "same_model_groups": seats.same_model_groups(members),
        "input_mode": str(row["input_mode"]) if "input_mode" in keys and row["input_mode"] else "council",
        "max_handoffs": int(row["max_handoffs"]) if "max_handoffs" in keys and row["max_handoffs"] is not None else 2,
        "summary_digest": str(row["summary_digest"] or "") if "summary_digest" in keys else "",
        "summary_board": board,
        "access_mode": "full" if "access_mode" in keys and row["access_mode"] == "full" else "readonly",
        "yolo_mode": bool(row["yolo_mode"]) if "yolo_mode" in keys else False,
        "extra_dirs": json.loads(row["extra_dirs"] or "[]") if "extra_dirs" in keys else [],
        "web_search_enabled": bool(row["web_search_enabled"]),
        "integrations": json.loads(row["integrations_json"]),
        "budget_spent_usd": row["budget_spent_usd"],
        "budget_limit_usd": row["budget_limit_usd"],
        "summary_seat_id": row["summary_agent"] if row["summary_agent"] in ids else seats.next_after(members, ""),
        "current_round": int(row["current_round"]) if "current_round" in keys else 0,
        "round_status": str(row["round_status"]) if "round_status" in keys else "idle",
        "round1_snapshot_id": int(row["round1_snapshot_id"] or 0) if "round1_snapshot_id" in keys else 0,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    raw_stance = row["stance_json"] if "stance_json" in keys else ""
    try:
        stance = json.loads(raw_stance) if raw_stance else None
    except ValueError:
        stance = None
    return {
        "id": row["id"],
        "room_id": row["room_id"],
        "client_request_id": row["client_request_id"] if "client_request_id" in keys else None,
        "sender": row["sender"],
        "sender_label": row["sender_label"],
        "via": row["via"],
        "content": row["content"],
        "sender_type": row["sender_type"],
        "stance": stance,
        "phase": row["phase"] if "phase" in keys else "",
        "round_num": row["round_num"],
        "is_error": bool(row["is_error"]),
        "is_pass": bool(row["is_pass"]) if "is_pass" in keys else False,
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
        members = seats.load(conn)
        result = []
        for row in rows:
            item = _row_to_room(row, members[row["id"]])
            item["message_count"] = row["message_count"]
            result.append(item)
        return result


def get_room(room_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        return _row_to_room(row, seats.load(conn, room_id)[room_id]) if row else None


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
    room_kind: str = "council",
) -> dict[str, Any]:
    with get_conn() as conn:
        room_id = _insert_room(conn, title.strip() or "Новая дискуссия", project_dir.strip(), discussion_mode, room_kind=room_kind)
    if project_dir.strip():
        add_recent_project(project_dir.strip())
    if room_kind != "assistant":
        set_active_room_id(room_id)
    return get_room(room_id)  # type: ignore[return-value]


def ensure_assistant_room() -> dict[str, Any]:
    """Return (or create) the single persistent unified Assistant chat room (room_kind='assistant')."""
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM rooms WHERE room_kind = 'assistant' ORDER BY created_at ASC LIMIT 1").fetchone()
        if row:
            rid = row["id"]
        else:
            rid = _insert_room(conn, "Помощник Ювон", "", "live", room_kind="assistant")
            conn.execute("UPDATE rooms SET input_mode = 'live' WHERE id = ?", (rid,))
    return get_room(rid)  # type: ignore[return-value]


def update_room(room_id: str, **fields: Any) -> dict[str, Any] | None:
    room = get_room(room_id)
    if not room:
        return None
    updates: list[str] = []
    params: list[Any] = []
    allowed_scalar = {
        "title", "room_kind", "project_dir", "discussion_mode", "discussion_profile", "round_status",
        "input_mode", "summary_digest", "access_mode",
    }
    allowed_int = {"current_round", "max_handoffs", "web_search_enabled", "yolo_mode", "round1_snapshot_id"}
    allowed_json = {"pinned_files", "extra_dirs"}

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
        elif key == "summary_board" and val is not None:
            updates.append("summary_board_json = ?")
            params.append(json.dumps(val, ensure_ascii=False))
        elif key == "budget_limit_usd":
            # Explicit None clears the limit when passed via clear_budget_limit=True; numeric sets it
            if val is not None:
                updates.append("budget_limit_usd = ?")
                params.append(float(val))
        elif key == "clear_budget_limit" and val:
            updates.append("budget_limit_usd = NULL")
        elif key == "summary_seat_id" and val is not None:
            updates.append("summary_agent = ?")  # the v1 name of the column
            params.append(str(val))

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
    client_request_id: str | None = None,
    stance: dict[str, Any] | None = None,
    phase: str = "",
) -> dict[str, Any]:
    """`sender` is "user", "system" or a seat id. A seat signs with the name it has now, not at the start of the turn.

    If `client_request_id` was already saved, returns the existing message instead of creating a duplicate (SPEC §9.3).
    """
    now = utc_now()
    seat_id = None if sender in ("user", "system") else sender
    req_id = (client_request_id or "").strip() or None
    stance_str = json.dumps(stance, ensure_ascii=False) if stance else ""
    with get_conn() as conn:
        if req_id:
            existing = conn.execute(
                "SELECT * FROM messages WHERE client_request_id = ?", (req_id,)
            ).fetchone()
            if existing:
                return _row_to_message(existing)
        if seat_id:
            row = conn.execute("SELECT name FROM room_seats WHERE room_id = ? AND id = ?", (room_id, seat_id)).fetchone()
            sender_label = row["name"] if row else sender_label
        cur = conn.execute(
            """
            INSERT INTO messages (room_id, client_request_id, sender, sender_type, seat_id, is_pass, sender_label,
                                  via, content, stance_json, phase, round_num, is_error, meta_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                room_id,
                req_id,
                sender,
                "seat" if seat_id else sender,
                seat_id,
                int(bool((meta or {}).get("is_pass"))),
                sender_label,
                via,
                content,
                stance_str,
                phase,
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


def get_message_by_client_request_id(client_request_id: str) -> dict[str, Any] | None:
    req_id = (client_request_id or "").strip()
    if not req_id:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM messages WHERE client_request_id = ?", (req_id,)).fetchone()
    return _row_to_message(row) if row else None


def get_message(room_id: str, message_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM messages WHERE room_id = ? AND id = ?", (room_id, message_id)).fetchone()
    return _row_to_message(row) if row else None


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
    """Which seats are expected in the round and which have answered."""
    room = get_room(room_id)
    if not room:
        return {"round": 0, "status": "idle", "active": [], "responded": [], "pending": [], "all_responded": False}

    target_round = room["current_round"] if round_num is None else round_num
    active = [s["id"] for s in room["seats"] if seats.is_available(s)]
    responded: list[str] = []
    if target_round > 0:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT seat_id FROM messages WHERE room_id = ? AND round_num = ? AND is_error = 0 AND seat_id IS NOT NULL",
                (room_id, target_round),
            ).fetchall()
        responded = [r["seat_id"] for r in rows]
    pending = [sid for sid in active if sid not in responded]
    return {
        "round": max(0, target_round),
        "status": room["round_status"] if target_round > 0 else "idle",
        "active": active,
        "responded": responded,
        "pending": pending,
        "all_responded": target_round > 0 and bool(active) and not pending,
    }


def get_seat(room_id: str, seat_id: str) -> dict[str, Any] | None:
    room = get_room(room_id)
    return next((s for s in room["seats"] if s["id"] == seat_id), None) if room else None


def add_seat(room_id: str, provider_id: str = "", name: str = "") -> dict[str, Any]:
    with get_conn() as conn:
        seat_id = seats.add(conn, room_id, provider_id, name)
    return get_seat(room_id, seat_id)  # type: ignore[return-value]


def update_seat(room_id: str, seat_id: str, **changes: Any) -> None:
    with get_conn() as conn:
        seats.update(conn, room_id, seat_id, changes)


def remove_seat(room_id: str, seat_id: str) -> None:
    with get_conn() as conn:
        seats.remove(conn, room_id, seat_id)


def pause_seat(room_id: str, seat_id: str, reason: str) -> None:
    with get_conn() as conn:
        seats.set_pause(conn, room_id, seat_id, reason or "Лимит")


def resume_seat(room_id: str, seat_id: str) -> None:
    with get_conn() as conn:
        seats.set_pause(conn, room_id, seat_id, "")


def clear_room_messages(room_id: str) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE room_seats SET paused_reason = '' WHERE room_id = ?", (room_id,))
        conn.execute("DELETE FROM seat_message_deliveries WHERE room_id = ?", (room_id,))
        conn.execute("DELETE FROM messages WHERE room_id = ?", (room_id,))
        conn.execute("DELETE FROM seat_sessions WHERE room_id = ?", (room_id,))
        conn.execute("DELETE FROM round_state WHERE room_id = ?", (room_id,))
        conn.execute(
            "UPDATE rooms SET current_round = 0, round_status = 'idle', round1_snapshot_id = 0, "
            "summary_board_json = '{}', updated_at = ? WHERE id = ?",
            (utc_now(), room_id),
        )


def get_seat_session(room_id: str, seat_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM seat_sessions WHERE room_id = ? AND seat_id = ?", (room_id, seat_id)
        ).fetchone()
    if not row:
        return {
            "session_id": "", "last_seen_msg_id": 0, "delivered_ids": [], "usage_totals": {},
            "rollover_count": 0, "context_tokens_est": 0, "updated_at": "",
        }
    return {
        "session_id": row["provider_session_id"],
        "last_seen_msg_id": row["last_seen_msg_id"],
        "delivered_ids": json.loads(row["delivered_ids"] or "[]"),
        "usage_totals": json.loads(row["usage_totals_json"] or "{}"),
        "rollover_count": int(row["rollover_count"] or 0),
        "context_tokens_est": int(row["context_tokens_est"] or 0),
        "updated_at": row["updated_at"],
    }


def get_seat_history(room_id: str, seat_id: str) -> dict[str, Any]:
    """The conversation of a member without a native session. Apart from get_seat_session: that one goes to the page."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT history_json FROM seat_sessions WHERE room_id = ? AND seat_id = ?", (room_id, seat_id)
        ).fetchone()
    return json.loads(row["history_json"]) if row else {}


def get_room_sessions(room_id: str) -> dict[str, dict[str, Any]]:
    room = get_room(room_id)
    return {s["id"]: get_seat_session(room_id, s["id"]) for s in (room["seats"] if room else [])}


def save_seat_session(
    room_id: str,
    seat_id: str,
    session_id: str,
    last_seen_msg_id: int = 0,
    delivered_ids: list[int] | None = None,
    usage_totals: dict[str, Any] | None = None,
    history: dict[str, Any] | None = None,
    rollover_count: int | None = None,
    context_tokens_est: int | None = None,
    reset_session: bool = False,
) -> None:
    existing = get_seat_session(room_id, seat_id)
    delivered = sorted({*existing["delivered_ids"], *(delivered_ids or [])})[-500:]
    totals = existing["usage_totals"] if usage_totals is None else usage_totals
    new_sid = session_id if reset_session else (session_id or existing["session_id"])
    new_rollover = existing["rollover_count"] if rollover_count is None else rollover_count
    new_ctx = existing["context_tokens_est"] if context_tokens_est is None else context_tokens_est
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO seat_sessions (room_id, seat_id, provider_session_id, last_seen_msg_id, delivered_ids,
                                       usage_totals_json, rollover_count, context_tokens_est, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(room_id, seat_id) DO UPDATE SET
                provider_session_id = excluded.provider_session_id,
                last_seen_msg_id = excluded.last_seen_msg_id,
                delivered_ids = excluded.delivered_ids,
                usage_totals_json = excluded.usage_totals_json,
                rollover_count = excluded.rollover_count,
                context_tokens_est = excluded.context_tokens_est,
                updated_at = excluded.updated_at
            """,
            (room_id, seat_id, new_sid, max(existing["last_seen_msg_id"], last_seen_msg_id),
             json.dumps(delivered), json.dumps(totals), new_rollover, new_ctx, utc_now()),
        )
        if history is not None:
            conn.execute(
                "UPDATE seat_sessions SET history_json = ? WHERE room_id = ? AND seat_id = ?",
                (json.dumps(history, ensure_ascii=False), room_id, seat_id),
            )


def record_deliveries(room_id: str, seat_id: str, deliveries: list[tuple[int, str]]) -> None:
    """Record strictly the message IDs that actually entered a seat's prompt and their delivery mode (SPEC §5.4)."""
    if not deliveries:
        return
    now = utc_now()
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO seat_message_deliveries (room_id, seat_id, message_id, delivery_mode, delivered_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(room_id, seat_id, message_id) DO UPDATE SET
                delivery_mode = excluded.delivery_mode,
                delivered_at = excluded.delivered_at
            """,
            [(room_id, seat_id, int(mid), mode, now) for mid, mode in deliveries],
        )


def get_deliveries(room_id: str, seat_id: str) -> dict[int, str]:
    """Return {message_id: delivery_mode} actually delivered to this seat."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT message_id, delivery_mode FROM seat_message_deliveries WHERE room_id = ? AND seat_id = ?",
            (room_id, seat_id),
        ).fetchall()
    return {int(r["message_id"]): str(r["delivery_mode"]) for r in rows}


def reset_seat_session(room_id: str, seat_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM seat_sessions WHERE room_id = ? AND seat_id = ?", (room_id, seat_id))
        conn.execute("DELETE FROM seat_message_deliveries WHERE room_id = ? AND seat_id = ?", (room_id, seat_id))


# ---------- Crash recovery state (SPEC §9.3) ----------

def save_round_state(
    room_id: str,
    round_num: int,
    phase: str,
    status: str,
    target_seats: list[str],
    completed_seats: list[str],
    snapshot_msg_id: int = 0,
    user_text: str = "",
    force_sequential: bool = False,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO round_state (room_id, round_num, phase, status, target_seats_json, completed_seats_json,
                                     snapshot_msg_id, user_text, force_sequential, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(room_id) DO UPDATE SET
                round_num = excluded.round_num,
                phase = excluded.phase,
                status = excluded.status,
                target_seats_json = excluded.target_seats_json,
                completed_seats_json = excluded.completed_seats_json,
                snapshot_msg_id = excluded.snapshot_msg_id,
                user_text = excluded.user_text,
                force_sequential = excluded.force_sequential,
                updated_at = excluded.updated_at
            """,
            (room_id, round_num, phase, status, json.dumps(target_seats), json.dumps(completed_seats),
             snapshot_msg_id, user_text, int(force_sequential), utc_now()),
        )


def get_round_state(room_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM round_state WHERE room_id = ?", (room_id,)).fetchone()
    if not row:
        return None
    return {
        "room_id": row["room_id"],
        "round_num": int(row["round_num"]),
        "phase": row["phase"],
        "status": row["status"],
        "target_seats": json.loads(row["target_seats_json"] or "[]"),
        "completed_seats": json.loads(row["completed_seats_json"] or "[]"),
        "snapshot_msg_id": int(row["snapshot_msg_id"] or 0),
        "user_text": row["user_text"],
        "force_sequential": bool(row["force_sequential"]),
        "updated_at": row["updated_at"],
    }


def clear_round_state(room_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM round_state WHERE room_id = ?", (room_id,))


def mark_interrupted_rounds() -> list[str]:
    """On startup, any room left 'collecting' becomes 'interrupted' so the user can resume without losing replies."""
    now = utc_now()
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM rooms WHERE round_status = 'collecting'").fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            conn.execute("UPDATE rooms SET round_status = 'interrupted', updated_at = ? WHERE round_status = 'collecting'", (now,))
            conn.execute("UPDATE round_state SET status = 'interrupted', updated_at = ? WHERE status = 'collecting'", (now,))
    return ids


# ---------- Round snapshots (SPEC §7.3) ----------

def add_round_snapshot(
    room_id: str,
    round_num: int,
    project_dir: str,
    pre_commit: str,
    post_commit: str,
    changed_files: list[dict[str, Any]],
    post_hashes: dict[str, str],
    seat_id: str = "",
    message_id: int | None = None,
) -> dict[str, Any]:
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO round_snapshots (room_id, round_num, project_dir, pre_commit, post_commit,
                                         changed_files_json, seat_id, message_id, post_hashes_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (room_id, round_num, project_dir, pre_commit, post_commit,
             json.dumps(changed_files, ensure_ascii=False), seat_id, message_id,
             json.dumps(post_hashes, ensure_ascii=False), now),
        )
        row = conn.execute("SELECT * FROM round_snapshots WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_snapshot(row)


def _row_to_snapshot(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "room_id": row["room_id"],
        "round_num": row["round_num"],
        "project_dir": row["project_dir"],
        "pre_commit": row["pre_commit"],
        "post_commit": row["post_commit"],
        "changed_files": json.loads(row["changed_files_json"] or "[]"),
        "post_hashes": json.loads(row["post_hashes_json"] or "{}"),
        "seat_id": row["seat_id"],
        "message_id": row["message_id"],
        "rolled_back_at": row["rolled_back_at"],
        "created_at": row["created_at"],
    }


def list_round_snapshots(room_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM round_snapshots WHERE room_id = ? ORDER BY id DESC LIMIT ?", (room_id, limit)
        ).fetchall()
    return [_row_to_snapshot(r) for r in rows]


def get_round_snapshot(room_id: str, snapshot_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM round_snapshots WHERE room_id = ? AND id = ?", (room_id, snapshot_id)
        ).fetchone()
    return _row_to_snapshot(row) if row else None


def mark_snapshot_rolled_back(snapshot_id: int) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE round_snapshots SET rolled_back_at = ? WHERE id = ?", (utc_now(), snapshot_id))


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
