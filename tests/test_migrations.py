from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from backend import config, migrations, storage

NOW = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    """A v1 folder with two rooms, messages, a session and an upload."""
    root = tmp_path / "legacy"
    (root / "uploads" / "r1").mkdir(parents=True)
    image = root / "uploads" / "r1" / "a.png"
    image.write_bytes(b"img")
    with closing(sqlite3.connect(root / "council.db")) as c:
        storage.create_base_schema(c)
        for rid, model in (("r1", "opus"), ("r2", "")):
            c.execute(
                "INSERT INTO rooms (id, title, project_dir, agent_configs, access_mode, current_round, created_at, updated_at)"
                " VALUES (?,?,?,?,'full',3,?,?)",
                (rid, f"Комната {rid}", str(tmp_path), json.dumps({"claude": {"model": model, "effort": "high"}}), NOW, NOW),
            )
        rows = [
            ("r1", "user", "Вы", "Сравни кэширование", json.dumps({"images": [{"path": str(image.resolve()), "url": "/api/uploads/r1/a.png"}]})),
            ("r1", "claude", "Claude", "Предлагаю Redis", "{}"),
            ("r2", "codex", "Codex", "Согласен", json.dumps({"is_pass": True})),
        ]
        c.executemany(
            "INSERT INTO messages (room_id, sender, sender_label, content, meta_json, created_at) VALUES (?,?,?,?,?,?)",
            [(*r, NOW) for r in rows],
        )
        c.execute("INSERT INTO agent_sessions (room_id, agent_id, session_id, updated_at) VALUES ('r1','claude','s-1',?)", (NOW,))
        c.commit()
    monkeypatch.setenv("AI_COUNCIL_LEGACY_DIR", str(root))
    return root


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def query(sql):
    with closing(sqlite3.connect(config.db_path())) as c:
        return c.execute(sql).fetchall()


def test_nothing_is_lost_and_v1_is_untouched(legacy):
    before = digest(legacy / "council.db")
    report = migrations.migrate_legacy()
    assert (report["status"], report["rooms"], report["messages"], report["sessions"], report["seats"]) == ("migrated", 2, 3, 1, 6)
    assert digest(legacy / "council.db") == before
    assert list((config.data_dir() / "backups").glob("council_v1_backup_*.db"))
    assert not list(config.data_dir().glob("*migrating*"))
    assert query("SELECT content FROM messages ORDER BY id") == [("Сравни кэширование",), ("Предлагаю Redis",), ("Согласен",)]


def test_v2_shape(legacy):
    migrations.migrate_legacy()
    assert query("SELECT id FROM providers ORDER BY id") == [
        (f"{kind}_{app}",) for kind in ("cli", "mcp") for app in ("antigravity", "claude", "codex")]
    assert query("SELECT model, effort FROM room_seats WHERE room_id='r1' AND id='claude'") == [("opus", "high")]
    assert query("SELECT provider_session_id FROM seat_sessions") == [("s-1",)]
    assert query("SELECT DISTINCT access_mode FROM rooms") == [("readonly",)]
    assert query("SELECT DISTINCT trust_level FROM folder_permissions") == [(1,)]
    assert query("SELECT sender_type, seat_id, is_pass FROM messages ORDER BY id") == [("user", None, 0), ("seat", "claude", 0), ("seat", "codex", 1)]
    assert query("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'кэширование'") == [(1,)]


def test_uploads_are_copied_and_paths_follow(legacy):
    migrations.migrate_legacy()
    meta = json.loads(query("SELECT meta_json FROM messages WHERE id=1")[0][0])
    copied = config.uploads_dir() / "r1" / "a.png"
    assert meta["images"][0]["path"] == str(copied.resolve()) and copied.read_bytes() == b"img"


def test_app_runs_on_migrated_db_and_restart_keeps_user_choices(legacy):
    storage.init_db()
    assert len(storage.list_rooms()) == 2
    assert storage.create_room("Новая")["access_mode"] == "readonly"  # v1 column default was 'full'
    storage.update_room("r1", access_mode="full")
    storage.update_seat("r1", "claude", name="Эхо", model="sonnet", effort="low", is_executor=True)
    message = storage.add_message("r1", "user", "Вы", "проверка индекса")
    storage.init_db()  # restart
    assert storage.get_room("r1")["access_mode"] == "full"
    assert query("SELECT name, model, is_executor FROM room_seats WHERE room_id='r1' AND id='claude'") == [("Эхо", "sonnet", 1)]
    assert query("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'индекса'") == [(message["id"],)]
    storage.clear_room_messages("r1")
    assert query("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'индекса'") == []
    storage.delete_room("r1")
    assert query("SELECT COUNT(*) FROM room_seats WHERE room_id='r1'") == [(0,)]


def test_second_run_does_not_overwrite(legacy):
    storage.init_db()
    storage.create_room("Только в v2")
    assert migrations.migrate_legacy()["status"] == "already_migrated"
    assert len(storage.list_rooms()) == 3


def test_failed_migration_leaves_no_half_made_database(legacy, monkeypatch):
    def broken(conn):
        conn.execute("DELETE FROM messages")
        raise RuntimeError("boom")

    monkeypatch.setitem(migrations.MIGRATIONS, 2, broken)
    with pytest.raises(RuntimeError):
        migrations.migrate_legacy()
    assert not config.db_path().exists() and not list(config.data_dir().glob("*migrating*"))
    assert (legacy / "council.db").is_file()


def test_lost_rows_are_detected(legacy, monkeypatch):
    original = migrations.MIGRATIONS[2]

    def lossy(conn):
        original(conn)
        conn.execute("DELETE FROM messages WHERE id = 2")

    monkeypatch.setitem(migrations.MIGRATIONS, 2, lossy)
    with pytest.raises(migrations.MigrationError):
        migrations.migrate_legacy()
    assert not config.db_path().exists()


def test_fresh_install_and_newer_schema(isolated_dirs):
    storage.init_db()
    assert len(storage.list_rooms()) == 1 and storage.list_rooms()[0]["access_mode"] == "readonly"
    with storage.get_conn() as c:
        c.execute("INSERT INTO schema_migrations VALUES (99, ?)", (NOW,))
    with pytest.raises(migrations.MigrationError):
        storage.init_db()


def test_v1_agents_become_seats_once(isolated_dirs, monkeypatch):
    """A room used before seats existed keeps its models, pauses, MCP mode and sessions; later choices are not overwritten."""
    monkeypatch.setattr(migrations, "MIGRATIONS", {n: m for n, m in migrations.MIGRATIONS.items() if n < 4})
    with closing(sqlite3.connect(config.db_path())) as c:
        storage.create_base_schema(c)
        migrations.apply_migrations(c)
        c.execute(
            "INSERT INTO rooms (id, title, active_agents, agent_modes, agent_configs, paused_agents, summary_agent, created_at, updated_at)"
            " VALUES ('r', 'r', ?, ?, ?, ?, 'codex', ?, ?)",
            (json.dumps(["claude", "codex"]), json.dumps({"antigravity": "cli", "claude": "mcp", "codex": "cli"}),
             json.dumps({"claude": {"model": "opus", "effort": ""}}), json.dumps({"codex": {"reason": "лимит до 18:00"}}), NOW, NOW),
        )
        c.execute("INSERT INTO agent_sessions VALUES ('r', 'codex', 's-9', 7, ?, '[5, 7]', ?)", (NOW, '{"input": 10}'))
        c.execute("INSERT INTO messages (room_id, sender, sender_label, content, meta_json, created_at)"
                  " VALUES ('r', 'codex', 'Codex', 'ок', '{\"is_pass\": true}', ?)", (NOW,))
        c.commit()
    monkeypatch.undo()
    monkeypatch.setenv("AI_COUNCIL_DATA_DIR", str(isolated_dirs))

    storage.init_db()
    room = storage.get_room("r")
    assert [(s["name"], s["mention_handle"], s["provider_id"], s["model"], s["effort"], s["enabled"], s["paused_reason"])
            for s in room["seats"]] == [
        ("Antigravity", "@Antigravity", "cli_antigravity", "", "high", False, ""),
        ("Claude", "@Claude", "mcp_claude", "opus", "", True, ""),
        ("Codex", "@Codex", "cli_codex", "", "medium", True, "лимит до 18:00"),
    ]
    assert room["summary_seat_id"] == "codex" and not any(s["is_executor"] for s in room["seats"])
    session = storage.get_seat_session("r", "codex")
    assert (session["session_id"], session["last_seen_msg_id"], session["delivered_ids"], session["usage_totals"]) == (
        "s-9", 7, [5, 7], {"input": 10})
    assert query("SELECT sender_type, seat_id, is_pass FROM messages") == [("seat", "codex", 1)]

    storage.remove_seat("r", "antigravity")
    storage.resume_seat("r", "codex")
    storage.init_db()  # restart
    assert [(s["id"], s["paused_reason"]) for s in storage.get_room("r")["seats"]] == [("claude", ""), ("codex", "")]
