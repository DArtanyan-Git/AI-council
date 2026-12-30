"""Versioned, additive SQLite migrations and the one-time v1 -> v2 data move (SPEC §12).

Migrations only ADD tables and columns. Since migration 4 the members of a room live in room_seats and
seat_sessions; the v1 columns and agent_sessions stay as they were and are no longer read.

    python -m backend.migrations --dry-run    # rehearse on a temporary copy, print a report
    python -m backend.migrations              # perform the move (no-op if already done)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import config


class MigrationError(RuntimeError):
    pass


STANDARD_PROVIDERS = [
    ("cli_antigravity", "Antigravity CLI", "cli:antigravity:default"),
    ("cli_claude", "Claude CLI", "cli:claude:default"),
    ("cli_codex", "Codex CLI", "cli:codex:default"),
]

# Agents of v1, in table order. Seats are equal: no roles and no personal instructions (SPEC §4.2).
LEGACY_SEATS = [
    ("antigravity", "Antigravity", "#60a5fa", "high"),
    ("claude", "Claude", "#f59e0b", "high"),
    ("codex", "Codex", "#10b981", "medium"),
]

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
    base_url TEXT NOT NULL DEFAULT '', default_model TEXT NOT NULL DEFAULT '',
    capabilities_json TEXT NOT NULL DEFAULT '{}', quota_group TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}', enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS room_seats (
    id TEXT NOT NULL, room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    seat_order INTEGER NOT NULL, name TEXT NOT NULL, mention_handle TEXT NOT NULL,
    avatar_id TEXT NOT NULL DEFAULT '', color TEXT NOT NULL DEFAULT '',
    provider_id TEXT NOT NULL REFERENCES providers(id), model TEXT NOT NULL DEFAULT '',
    debate_model TEXT, effort TEXT NOT NULL DEFAULT '',
    is_executor INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
    paused_reason TEXT NOT NULL DEFAULT '', paused_until TEXT,
    PRIMARY KEY (room_id, id), UNIQUE (room_id, mention_handle)
);
CREATE TABLE IF NOT EXISTS seat_sessions (
    room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, seat_id TEXT NOT NULL,
    provider_session_id TEXT NOT NULL DEFAULT '', rollover_count INTEGER NOT NULL DEFAULT 0,
    context_tokens_est INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
    PRIMARY KEY (room_id, seat_id)
);
CREATE TABLE IF NOT EXISTS seat_message_deliveries (
    room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE, seat_id TEXT NOT NULL,
    message_id INTEGER NOT NULL, delivery_mode TEXT NOT NULL, delivered_at TEXT NOT NULL,
    PRIMARY KEY (room_id, seat_id, message_id)
);
CREATE TABLE IF NOT EXISTS usage_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT, room_id TEXT NOT NULL, seat_id TEXT NOT NULL,
    message_id INTEGER, provider_id TEXT NOT NULL, quota_group TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '', input_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0, cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0,
    is_estimated INTEGER NOT NULL DEFAULT 0, duration_ms INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_room ON usage_ledger(room_id, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_quota ON usage_ledger(quota_group, created_at);
CREATE TABLE IF NOT EXISTS folder_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, path_normalized TEXT NOT NULL UNIQUE,
    trust_level INTEGER NOT NULL DEFAULT 1, allow_remote_write INTEGER NOT NULL DEFAULT 0,
    remember INTEGER NOT NULL DEFAULT 0, granted_at TEXT NOT NULL, revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS round_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, room_id TEXT NOT NULL, round_num INTEGER NOT NULL,
    project_dir TEXT NOT NULL, pre_commit TEXT NOT NULL DEFAULT '', post_commit TEXT NOT NULL DEFAULT '',
    changed_files_json TEXT NOT NULL DEFAULT '[]', rolled_back_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paired_devices (
    id TEXT PRIMARY KEY, device_name TEXT NOT NULL, channel TEXT NOT NULL,
    token_hash TEXT NOT NULL DEFAULT '', telegram_user_id TEXT, allow_write INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, last_seen_at TEXT, revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS memory_citations (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    source_room_id TEXT NOT NULL, source_message_id INTEGER, snippet TEXT NOT NULL DEFAULT ''
);
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, stance_json, content='messages', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content, stance_json) VALUES (new.id, new.content, new.stance_json);
END;
CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, stance_json)
    VALUES ('delete', old.id, old.content, old.stance_json);
END;
CREATE TRIGGER IF NOT EXISTS messages_fts_au AFTER UPDATE OF content, stance_json ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, stance_json)
    VALUES ('delete', old.id, old.content, old.stance_json);
    INSERT INTO messages_fts(rowid, content, stance_json) VALUES (new.id, new.content, new.stance_json);
END;
"""

ROOM_COLUMNS = {
    "discussion_profile": "TEXT NOT NULL DEFAULT 'balance'",
    "web_search_enabled": "INTEGER NOT NULL DEFAULT 1",
    "budget_limit_usd": "REAL",
    "budget_spent_usd": "REAL NOT NULL DEFAULT 0",
    "summary_board_json": "TEXT NOT NULL DEFAULT '{}'",
}
MESSAGE_COLUMNS = {
    "client_request_id": "TEXT",
    "sender_type": "TEXT NOT NULL DEFAULT ''",
    "seat_id": "TEXT",
    "stance_json": "TEXT NOT NULL DEFAULT ''",
    "phase": "TEXT NOT NULL DEFAULT ''",
    "is_pass": "INTEGER NOT NULL DEFAULT 0",
}
MESSAGE_AUTHORS = """
UPDATE messages SET
    sender_type = CASE sender WHEN 'user' THEN 'user' WHEN 'system' THEN 'system' ELSE 'seat' END,
    seat_id = CASE WHEN sender IN ('user', 'system') THEN NULL ELSE sender END,
    is_pass = COALESCE(json_extract(meta_json, '$.is_pass'), 0)
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _add_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl in columns.items():
        if name not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _exec_script(conn: sqlite3.Connection, script: str) -> None:
    """Like executescript(), but without its implicit COMMIT, so a failed migration rolls back whole."""
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            conn.execute(buf)
            buf = ""


def _json(raw: Any, fallback: Any) -> Any:
    try:
        val = json.loads(raw or "")
        return val if isinstance(val, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _migration_2(conn: sqlite3.Connection) -> None:
    now = _now()
    _add_columns(conn, "rooms", ROOM_COLUMNS)
    _add_columns(conn, "messages", MESSAGE_COLUMNS)
    _exec_script(conn, SCHEMA_V2)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_client_request "
        "ON messages(client_request_id) WHERE client_request_id IS NOT NULL"
    )
    conn.executemany(
        "INSERT OR IGNORE INTO providers (id, name, kind, quota_group, created_at) VALUES (?,?,?,?,?)",
        [(pid, name, pid, quota, now) for pid, name, quota in STANDARD_PROVIDERS],
    )
    conn.execute(MESSAGE_AUTHORS)
    # SPEC §12.2: nobody keeps write access silently. The user has to grant it again.
    conn.execute("UPDATE rooms SET access_mode = 'readonly'")
    conn.row_factory = sqlite3.Row
    for room in conn.execute("SELECT project_dir, extra_dirs FROM rooms").fetchall():
        for folder in [room["project_dir"], *_json(room["extra_dirs"], [])]:
            if folder:
                conn.execute(
                    "INSERT OR IGNORE INTO folder_permissions (path_normalized, trust_level, granted_at) VALUES (?,1,?)",
                    (os.path.normcase(os.path.abspath(folder)), now),
                )
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")


def _migration_3(conn: sqlite3.Connection) -> None:
    # Some CLIs report usage of the whole session: the last seen totals are needed to get one turn's share.
    _add_columns(conn, "agent_sessions", {"usage_totals_json": "TEXT NOT NULL DEFAULT '{}'"})


def _migration_4(conn: sqlite3.Connection) -> None:
    """Members become real: the three agents of v1 turn into seats that can be renamed, added and removed."""
    now = _now()
    _add_columns(conn, "seat_sessions", {
        "last_seen_msg_id": "INTEGER NOT NULL DEFAULT 0",
        "delivered_ids": "TEXT NOT NULL DEFAULT '[]'",
        "usage_totals_json": "TEXT NOT NULL DEFAULT '{}'",
    })
    conn.executemany(
        "INSERT OR IGNORE INTO providers (id, name, kind, created_at) VALUES (?,?,'mcp',?)",
        [(f"mcp_{aid}", f"{name} (MCP)", now) for aid, name, *_ in LEGACY_SEATS],
    )
    conn.row_factory = sqlite3.Row
    conn.execute("DELETE FROM room_seats")  # until now only a mirror of the v1 columns, rebuilt on every start
    for room in conn.execute("SELECT * FROM rooms").fetchall():
        configs, modes = _json(room["agent_configs"], {}), _json(room["agent_modes"], {})
        active, paused = _json(room["active_agents"], []), _json(room["paused_agents"], {})
        for order, (aid, name, color, effort) in enumerate(LEGACY_SEATS):
            cfg = configs.get(aid) if isinstance(configs.get(aid), dict) else {}
            pause = paused.get(aid) if isinstance(paused.get(aid), dict) else {}
            # The seat keeps the agent id: messages, sessions and the ledger already point at it.
            conn.execute(
                """
                INSERT INTO room_seats (id, room_id, seat_order, name, mention_handle, avatar_id, color,
                                        provider_id, model, effort, enabled, paused_reason)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (aid, room["id"], order, name, f"@{name}", ("ywon", "ignis", "sunny")[order], color,
                 f"{'mcp' if modes.get(aid) == 'mcp' else 'cli'}_{aid}",
                 str(cfg.get("model") or ""), str(cfg.get("effort", effort) or ""), int(aid in active),
                 str(pause.get("reason") or "Лимит") if aid in paused else ""),
            )
    # Two members must never write to one folder at the same time.
    conn.execute("CREATE UNIQUE INDEX idx_one_executor ON room_seats(room_id) WHERE is_executor = 1")
    conn.execute(
        """
        INSERT OR REPLACE INTO seat_sessions (room_id, seat_id, provider_session_id, last_seen_msg_id, delivered_ids,
                                              usage_totals_json, updated_at)
        SELECT room_id, agent_id, session_id, last_seen_msg_id, delivered_ids, usage_totals_json, updated_at
        FROM agent_sessions
        """
    )
    # Messages written since migration 2 did not fill these columns yet.
    conn.execute(MESSAGE_AUTHORS + " WHERE sender_type = ''")


def _migration_5(conn: sqlite3.Connection) -> None:
    # An API keeps no session of its own: the conversation of such a member is stored here and sent again each turn.
    _add_columns(conn, "seat_sessions", {"history_json": "TEXT NOT NULL DEFAULT '{}'"})


def _migration_6(conn: sqlite3.Connection) -> None:
    # Servers of tools (MCP). Secrets stay in the system store: the columns hold only marks in their place.
    _exec_script(conn, """
CREATE TABLE IF NOT EXISTS integrations (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, transport TEXT NOT NULL,
    command_or_url TEXT NOT NULL, args_json TEXT NOT NULL DEFAULT '{}', auth_kind TEXT NOT NULL DEFAULT 'none',
    level TEXT NOT NULL DEFAULT 'read', enabled INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL DEFAULT '',
    tools_json TEXT NOT NULL DEFAULT '[]', error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
);
""")
    _add_columns(conn, "rooms", {"integrations_json": "TEXT NOT NULL DEFAULT '[]'"})
    _add_columns(conn, "room_seats", {"integrations_json": "TEXT"})  # NULL: the same as the room


def _migration_7(conn: sqlite3.Connection) -> None:
    """P2: personal preferences, tasks, crash-recovery round state, YOLO opt-in, and snapshot hashes for safe rollback."""
    _exec_script(conn, """
CREATE TABLE IF NOT EXISTS user_preferences (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    project_dir TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    executor_seat_id TEXT NOT NULL DEFAULT '',
    launch_path TEXT NOT NULL DEFAULT 'internal',
    iteration INTEGER NOT NULL DEFAULT 0,
    max_iterations INTEGER NOT NULL DEFAULT 3,
    budget_limit_usd REAL,
    budget_spent_usd REAL NOT NULL DEFAULT 0,
    snapshot_id INTEGER,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_room ON tasks(room_id, updated_at);
CREATE TABLE IF NOT EXISTS round_state (
    room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
    round_num INTEGER NOT NULL DEFAULT 0,
    phase TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'idle',
    target_seats_json TEXT NOT NULL DEFAULT '[]',
    completed_seats_json TEXT NOT NULL DEFAULT '[]',
    snapshot_msg_id INTEGER NOT NULL DEFAULT 0,
    user_text TEXT NOT NULL DEFAULT '',
    force_sequential INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
""")
    _add_columns(conn, "rooms", {
        "yolo_mode": "INTEGER NOT NULL DEFAULT 0",
        "round1_snapshot_id": "INTEGER NOT NULL DEFAULT 0",
    })
    _add_columns(conn, "round_snapshots", {
        "seat_id": "TEXT NOT NULL DEFAULT ''",
        "message_id": "INTEGER",
        "post_hashes_json": "TEXT NOT NULL DEFAULT '{}'",
    })


def _migration_8(conn: sqlite3.Connection) -> None:
    """User reminders created manually or automatically from chat/assistant conversations."""
    _exec_script(conn, """
CREATE TABLE IF NOT EXISTS reminders (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    remind_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    fired_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, remind_at);
""")


def _migration_9(conn: sqlite3.Connection) -> None:
    """Room kinds (council/work/chat/assistant), flexible task editing/reviewers, and persistent rolling assistant state."""
    _add_columns(conn, "rooms", {
        "room_kind": "TEXT NOT NULL DEFAULT 'council'",
    })
    _add_columns(conn, "tasks", {
        "reviewer_seat_id": "TEXT NOT NULL DEFAULT ''",
        "review_mode": "TEXT NOT NULL DEFAULT 'peer'",
        "goal": "TEXT NOT NULL DEFAULT ''",
        "content_md": "TEXT NOT NULL DEFAULT ''",
    })
    _exec_script(conn, """
CREATE TABLE IF NOT EXISTS assistant_memory (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    rolling_summary TEXT NOT NULL DEFAULT '',
    summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT ''
);
""")


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    2: _migration_2, 3: _migration_3, 4: _migration_4, 5: _migration_5,
    6: _migration_6, 7: _migration_7, 8: _migration_8, 9: _migration_9,
}
LATEST = max(MIGRATIONS)


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    return conn.execute("SELECT COALESCE(MAX(version), 1) FROM schema_migrations").fetchone()[0]


def apply_migrations(conn: sqlite3.Connection) -> list[int]:
    """Apply pending migrations, each in its own transaction. Expects the v1 tables to exist."""
    applied: list[int] = []
    version = current_version(conn)
    conn.commit()
    if version > LATEST:
        raise MigrationError(
            f"База создана более новой версией AI Council (схема {version}, поддерживается до {LATEST}). Обновите приложение."
        )
    for num in sorted(n for n in MIGRATIONS if n > version):
        conn.execute("BEGIN IMMEDIATE")
        try:
            MIGRATIONS[num](conn)
            conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (num, _now()))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        applied.append(num)
    return applied


# ---------- One-time move of ./data into <DATA_DIR> ----------

def _backup_db(src: Path, dst: Path) -> None:
    """Consistent copy through SQLite's backup API: safe even while v1 is running. Source is opened read-only."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True, timeout=15)) as s:
        with closing(sqlite3.connect(str(dst))) as d:
            s.backup(d)


def _fingerprint(path: Path) -> dict[str, Any]:
    """Row counts plus every room id and message text: what must survive the migration unchanged."""
    with closing(sqlite3.connect(str(path))) as c:
        return {
            "rooms": c.execute("SELECT id, title, project_dir, current_round FROM rooms ORDER BY id").fetchall(),
            "messages": c.execute(
                "SELECT id, room_id, sender, content, round_num, created_at FROM messages ORDER BY id"
            ).fetchall(),
            "sessions": c.execute(
                "SELECT room_id, agent_id, session_id FROM agent_sessions ORDER BY room_id, agent_id"
            ).fetchall(),
        }


def _rebase_upload_paths(conn: sqlite3.Connection, old_root: Path, new_root: Path) -> int:
    """Point attachment paths stored in messages at the copied uploads."""
    changed = 0
    for mid, raw in conn.execute("SELECT id, meta_json FROM messages WHERE meta_json LIKE '%\"images\"%'").fetchall():
        meta = _json(raw, {})
        dirty = False
        for im in meta.get("images") or []:
            path = im.get("path") if isinstance(im, dict) else None
            if path and Path(path).is_relative_to(old_root):
                im["path"] = str(new_root / Path(path).relative_to(old_root))
                dirty = True
        if dirty:
            conn.execute("UPDATE messages SET meta_json = ? WHERE id = ?", (json.dumps(meta, ensure_ascii=False), mid))
            changed += 1
    return changed


def migrate_legacy(target_dir: Path | None = None, legacy_dir: Path | None = None) -> dict[str, Any]:
    """Copy a v1 database into <DATA_DIR> and upgrade it. The v1 folder is never modified."""
    from . import storage  # storage imports this module

    target_dir = target_dir or config.data_dir()
    legacy_dir = legacy_dir or config.legacy_data_dir()
    src, dst = legacy_dir / "council.db", target_dir / "council.db"
    if dst.exists():
        return {"status": "already_migrated", "db": str(dst)}
    if not src.is_file():
        return {"status": "no_legacy_db", "db": str(dst)}

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = target_dir / "backups" / f"council_v1_backup_{stamp}.db"
    tmp = target_dir / f"council.migrating-{os.getpid()}.db"
    try:
        _backup_db(src, backup)
        _backup_db(backup, tmp)
        with closing(sqlite3.connect(str(tmp), timeout=15)) as conn:
            storage.create_base_schema(conn)  # brings older v1 databases up to the last v1 shape
            conn.commit()
        before = _fingerprint(tmp)

        old_uploads, new_uploads = legacy_dir / "uploads", target_dir / "uploads"
        if old_uploads.is_dir():
            shutil.copytree(old_uploads, new_uploads, dirs_exist_ok=True)

        with closing(sqlite3.connect(str(tmp), timeout=15)) as conn:
            apply_migrations(conn)
            _rebase_upload_paths(conn, old_uploads.resolve(), new_uploads.resolve())
            conn.commit()
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            foreign = conn.execute("PRAGMA foreign_key_check").fetchall()
            indexed = conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
            seats = conn.execute("SELECT COUNT(*) FROM room_seats").fetchone()[0]
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        after = _fingerprint(tmp)

        if before != after or integrity != "ok" or foreign:
            lost = [k for k in before if before[k] != after[k]]
            raise MigrationError(f"Проверка не пройдена: integrity={integrity}, foreign_keys={len(foreign)}, отличия={lost}")
        os.replace(tmp, dst)
    finally:
        for leftover in (tmp, Path(f"{tmp}-wal"), Path(f"{tmp}-shm")):
            leftover.unlink(missing_ok=True)

    return {
        "status": "migrated", "db": str(dst), "backup": str(backup),
        "rooms": len(after["rooms"]), "messages": len(after["messages"]), "sessions": len(after["sessions"]),
        "seats": seats, "fts_rows": indexed, "schema": LATEST,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Перенос данных AI Council v1 → v2")
    parser.add_argument("--dry-run", action="store_true", help="Отрепетировать на временной копии и показать отчёт.")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.dry_run:
        with tempfile.TemporaryDirectory(prefix="ai-council-dry-") as tmp:
            report = {**migrate_legacy(Path(tmp)), "dry_run": True}
            report.pop("db", None), report.pop("backup", None)
    else:
        report = migrate_legacy()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
