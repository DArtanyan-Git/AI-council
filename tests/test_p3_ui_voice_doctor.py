"""P3 tests: Svelte 5 static bundle & character manifest, voice engine/polish/0-token commands,
1-on-1 assistant chat, Doctor diagnostics/autofix/sanitized report, unified RU/EN docs,
project save-file security, and live text_delta WebSocket streaming (SPEC §8, §10, §11, §17).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend import agents, config, doctor, server, storage, voice
from backend.providers import REGISTRY, StreamEvent, TurnRequest, TurnResult, Usage
from backend.security import permissions, vault


@pytest.fixture
def room(isolated_dirs, tmp_path):
    storage.init_db()
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "hello.py").write_text("print('hi')\n", encoding="utf-8")
    (proj / ".env").write_text("SECRET=sk-ant-1234567890abcdef1234567890\n", encoding="utf-8")
    return storage.create_room(title="P3 Room", project_dir=str(proj))


# ---------- 1. Svelte 5 bundle & characters manifest ----------

def test_built_frontend_and_characters_manifest(user):
    # Root serves the Svelte 5 index.html and /static/app.js returns 200 (required by sidecar smoke.py)
    idx = user.get("/")
    assert idx.status_code == 200 and 'id="app"' in idx.text
    js = user.get("/static/app.js")
    assert js.status_code == 200 and len(js.content) > 1000

    # Characters manifest reflects optional characters/ folder
    manifest = user.get("/api/characters/manifest").json()
    has_real = (config.RESOURCE_ROOT / "characters" / "ywon.glb").is_file()
    assert manifest["has_cast"] is has_real
    if has_real:
        assert manifest["ywon"] == "/characters/ywon.glb"
        assert user.get("/characters/skins.json").status_code == 200


def test_ui_prefs_roundtrip(user):
    defaults = user.get("/api/ui/prefs").json()
    assert defaults["theme"] == "dark" and defaults["lang"] == "ru"
    updated = user.put("/api/ui/prefs", json={"theme": "light", "lang": "en", "wizard_done": True}).json()
    assert updated["theme"] == "light" and updated["lang"] == "en" and updated["wizard_done"] is True
    assert user.get("/api/ui/prefs").json()["wizard_done"] is True


# ---------- 2. Voice, AI Polish, 0-token local commands, and 1-on-1 assistant ----------

def test_voice_polish_and_local_zero_token_commands(user):
    st = user.get("/api/voice/status").json()
    assert st["whisper_tag"] == voice.WHISPER_TAG
    assert st["recommended_model"] in st["models_catalog"]

    # AI Polish removes fillers, normalizes IT terms, capitalizes & adds Russian punctuation
    res = user.post(
        "/api/voice/polish",
        json={"text": "ну типа давай поднимем фаст апи и скл лайт, а фронт на свелт через клаудфлер"},
    ).json()
    polished = res["polished"]
    assert "ну типа" not in polished.lower()
    assert "FastAPI" in polished and "SQLite" in polished and "Svelte" in polished and "Cloudflare" in polished
    assert polished[0].isupper() and polished.endswith(".")

    # Local 0-token voice commands recognized without calling any LLM
    for phrase, expected in [
        ("замолчи!", "stop_speaking"),
        ("Собери совет.", "summon_council"),
        ("спрячься", "hide_assistant"),
        ("обычный вопрос", None),
    ]:
        got = user.post("/api/voice/command", json={"text": phrase}).json()
        assert got["command"] == expected and got["zero_tokens"] is True


def test_assistant_1on1_intercepts_local_commands_and_replies(room, user, monkeypatch):
    rid = room["id"]
    called = 0

    async def fake_stream(req: TurnRequest):
        nonlocal called
        called += 1
        yield StreamEvent("done", result=TurnResult("antigravity", content="Короткий ответ вслух.", usage=Usage(5, 0, 0, 5)))

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(REGISTRY["antigravity"], "stream", fake_stream)

    # Local command costs 0 tokens and never calls the model!
    cmd_res = user.post("/api/assistant/chat", json={"room_id": rid, "message": "собери совет"}).json()
    assert cmd_res["command"] == "summon_council" and cmd_res["zero_tokens"] is True and called == 0

    # Normal question invokes the chosen character
    chat_res = user.post("/api/assistant/chat", json={"room_id": rid, "seat_id": room["seats"][0]["id"], "message": "Привет!"}).json()
    assert chat_res["reply"] == "Короткий ответ вслух." and called == 1


# ---------- 3. Doctor diagnostics, autofix, and sanitized report ----------

def test_doctor_diagnostics_autofix_and_sanitized_report(room, user, bearer):
    diag = user.get("/api/doctor").json()
    ids = {c["id"] for c in diag["checks"]}
    assert {"git", "voice", "permissions", "sqlite"} <= ids

    # Autofix requires browser window (rejects bearer helper token)
    assert user.post("/api/doctor/fix", json={"fix_id": "rebuild_fts"}, headers=bearer).status_code == 403
    fix = user.post("/api/doctor/fix", json={"fix_id": "rebuild_fts"}).json()
    assert fix["ok"] is True

    # Sanitized report strips home path and secret keys!
    vault.remember("sk-super-secret-value-123456789")
    report = user.get("/api/doctor/report").json()["report"]
    assert "sk-super-secret-value-123456789" not in report
    assert str(Path.home()) not in report


# ---------- 4. Unified RU/EN help docs ----------

def test_unified_help_docs_ru_and_en(user):
    for lang in ("ru", "en"):
        listing = user.get(f"/api/docs?lang={lang}").json()
        assert len(listing["docs"]) >= 3
        slug = listing["docs"][0]["slug"]
        article = user.get(f"/api/docs/{slug}?lang={lang}").json()
        assert article["lang"] == lang and len(article["content"]) > 80

    assert user.get("/api/docs/..%2f..%2fSPEC?lang=ru").status_code == 404


# ---------- 5. Project save-file security & live text_delta streaming ----------

def test_save_project_file_blocks_secrets_and_traversal(room, user, bearer):
    rid = room["id"]
    proj = Path(room["project_dir"])
    assert user.post(f"/api/rooms/{rid}/project/save-file", json={"path": "notes/plan.md", "content": "# Plan\n"}).status_code == 200
    assert (proj / "notes" / "plan.md").read_text(encoding="utf-8") == "# Plan\n"

    # Secrets, traversal, and bearer-token helpers are rejected
    assert user.post(f"/api/rooms/{rid}/project/save-file", json={"path": ".env", "content": "X=1"}).status_code == 403
    assert user.post(f"/api/rooms/{rid}/project/save-file", json={"path": "../evil.txt", "content": "x"}).status_code == 400
    assert user.post(f"/api/rooms/{rid}/project/save-file", json={"path": "a.txt", "content": "x"}, headers=bearer).status_code == 403


def test_live_text_delta_is_broadcast_over_ws(room, monkeypatch):
    rid = room["id"]
    storage.update_room(rid, max_handoffs=0)
    storage.add_message(rid, "user", "Вы", "Стрим", round_num=1)

    events: list[dict] = []

    async def capture(ev):
        events.append(ev)

    async def streaming_fake(req: TurnRequest):
        yield StreamEvent("status", status="drafting")
        yield StreamEvent("text_delta", text="Часть 1. ")
        yield StreamEvent("text_delta", text="Часть 2.")
        yield StreamEvent("done", result=TurnResult("antigravity", content="Часть 1. Часть 2.", usage=Usage(5, 0, 0, 5)))

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(REGISTRY["antigravity"], "stream", streaming_fake)

    orch = agents.CouncilOrchestrator(capture)

    async def run():
        orch.start_next_round(rid, target_seats=[room["seats"][0]["id"]])
        await orch._active_tasks[rid]

    asyncio.run(run())
    deltas = "".join(e["text"] for e in events if e.get("type") == "text_delta")
    assert "Часть 1." in deltas and "Часть 2." in deltas


# ---------- 6. Character selector, reminders, auto-capture, CLI auth & voice installer ----------

def test_seat_avatar_and_color_update(room, user):
    sid = room["seats"][0]["id"]
    res = user.patch(f"/api/rooms/{room['id']}/seats/{sid}", json={"avatar_id": "frost", "color": "#35b3a6"})
    assert res.status_code == 200
    updated = next(s for s in res.json()["room"]["seats"] if s["id"] == sid)
    assert updated["avatar_id"] == "frost" and updated["color"] == "#35b3a6"


def test_reminders_crud_and_auto_capture_from_chat(room, user):
    # Manual reminder CRUD
    created = user.post(
        "/api/reminders",
        json={"title": "Проверить релиз", "remind_at": "2099-01-01T10:00:00+00:00"},
    ).json()["reminder"]
    assert created["status"] == "pending"
    assert any(r["id"] == created["id"] for r in user.get("/api/reminders").json()["reminders"])
    assert user.patch(f"/api/reminders/{created['id']}", json={"status": "done"}).status_code == 200
    assert user.delete(f"/api/reminders/{created['id']}").status_code == 200

    # Auto-capture from natural Russian chat message (preference + reminder)
    res = user.post(
        f"/api/rooms/{room['id']}/messages",
        json={"content": "Запомни, что я люблю FastAPI. И напомни через неделю к зубному.", "mode": "note"},
    )
    assert res.status_code == 200
    prefs = user.get("/api/preferences").json()["preferences"]
    assert any("FastAPI" in p["value"] for p in prefs)
    rems = user.get("/api/reminders").json()["reminders"]
    assert any("зубному" in r["title"].lower() for r in rems)


def test_cli_auth_field_and_voice_install_status(user):
    st = user.get("/api/agents/status").json()
    for info in st["cli"].values():
        assert "cli_authenticated" in info
    inst = user.get("/api/voice/install-status").json()
    assert "install" in inst and "status" in inst
    assert "can_auto_install" in inst["status"]
