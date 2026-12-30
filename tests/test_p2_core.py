"""P2 comprehensive test suite: Independent Council, <stance>, deliveries, atomic budget, rollover,
FTS5 memory, 2-level permissions, scoped CLI flags, safe selective rollback, crash recovery,
idempotency, and task cards closed-loop execution (SPEC §5, §6, §7.2-7.3, §9.3, §14, §18).
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from backend import agents, connections, memory, seats, storage, tasks
from backend.orchestrator import (
    BudgetExceededError,
    BudgetManager,
    Stance,
    check_consensus,
    format_board,
    format_stance_compact,
    parse_stance,
    should_rollover,
    update_discussion_board,
)
from backend.providers import REGISTRY, StreamEvent, TurnRequest, TurnResult, Usage
from backend.providers.http_common import ModelInfo
from backend.providers.http_openai import OpenAiProvider
from backend.providers.local_tools import ToolBox
from backend.security import permissions
from backend.workspace.snapshots import Snapshots


async def silent(_payload):
    pass


@pytest.fixture
def room(isolated_dirs, tmp_path):
    storage.init_db()
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    return storage.create_room(title="P2 Совет", project_dir=str(proj))


# ---------- 1. <stance>, Consensus, Minority Risks, and Fallback ----------

def test_stance_xml_parsing_and_compact_limit():
    raw = (
        "Предлагаю использовать SQLite FTS5 для поиска по истории.\n"
        "<stance>\n"
        "verdict: partial\n"
        "summary: FTS5 покрывает v1.0 без внешних зависимостей, но нужна защита от пустых запросов.\n"
        "points:\n"
        "- Встроено в Python sqlite3\n"
        "- Токенайзер unicode61 работает с кириллицей\n"
        "risks:\n"
        "- Спецсимволы FTS5 в запросе могут вызвать ошибку синтаксиса\n"
        "open_questions:\n"
        "- Нужен ли стемминг в v1.1?\n"
        "</stance>"
    )
    display, st = parse_stance(raw)
    assert "<stance>" not in display and "SQLite FTS5" in display
    assert st.parsed_from_xml and st.verdict == "partial"
    assert len(st.points) == 2 and len(st.risks) == 1 and len(st.open_questions) == 1

    compact = format_stance_compact("Нокс", 1, 42, st)
    assert len(compact) <= 800
    assert "id:42" in compact and "verdict=partial" in compact and "Спецсимволы FTS5" in compact


def test_stance_heuristic_fallback_never_breaks_round():
    raw = (
        "Я не согласен с удалением кэша.\n"
        "- Кэш снижает задержку в 4 раза\n"
        "- Главный риск: потеря производительности под нагрузкой\n"
        "- Как измерять попадания?"
    )
    display, st = parse_stance(raw)
    assert display == raw
    assert not st.parsed_from_xml and st.verdict == "disagree"
    assert any("риск" in r.lower() for r in st.risks)
    assert any(q.endswith("?") for q in st.open_questions)


def test_consensus_autostop_and_minority_risk_protection():
    clean = check_consensus([
        ("s1", "Нокс", Stance(verdict="agree", summary="Ок"), False),
        ("s2", "Люмен", Stance(verdict="agree", summary="Поддерживаю"), False),
        ("s3", "Квант", None, True),  # [PASS]
    ])
    assert clean["consensus_reached"] is True and clean["minority_risks"] == []

    # Even a single minority risk MUST block autostop and be preserved!
    with_risk = check_consensus([
        ("s1", "Нокс", Stance(verdict="agree", summary="Ок"), False),
        ("s2", "Люмен", Stance(verdict="partial", summary="Почти ок", risks=["Утечка при race condition"]), False),
        ("s3", "Квант", None, True),
    ])
    assert with_risk["consensus_reached"] is False
    assert len(with_risk["minority_risks"]) == 1
    assert "race condition" in with_risk["minority_risks"][0]["risk"]


# ---------- 2. Phase 1 Anti-Anchoring Isolation (Prompt, Memory, MCP) ----------

def test_phase1_anti_anchoring_blocks_colleagues_everywhere(room, user, monkeypatch):
    rid = room["id"]
    s1, s2, s3 = room["seats"]
    storage.add_message(rid, "user", "Вы", "Сравни варианты хранения", round_num=1)

    seen_prompts: dict[str, str] = {}
    memory_checks: dict[str, tuple[dict, dict]] = {}
    s1_finished = asyncio.Event()
    s1_secret = "СЕКРЕТНЫЙ_ТЕЗИС_НОКСА_9911"

    def make_stream(app: str):
        async def stream(req: TurnRequest):
            if "Нокс" in req.prompt.splitlines()[0] or "Твоё имя в совете: Нокс" in req.prompt:
                seen_prompts["s1"] = req.prompt
                res = TurnResult(app, content=f"Мой ответ: {s1_secret}\n<stance>\nverdict: propose\nsummary: {s1_secret}\n</stance>",
                                 session_id="sess-1", usage=Usage(10, 0, 0, 10))
                yield StreamEvent("done", result=res)
                s1_finished.set()
            else:
                # Deliberately wait until s1 has already saved its Round 1 reply to SQLite!
                await asyncio.wait_for(s1_finished.wait(), timeout=5)
                await asyncio.sleep(0.05)
                # Find s1's saved message id
                s1_msg = next((m for m in storage.get_messages(rid) if m["sender"] == s1["id"]), None)
                search_res = memory.search_history(s1_secret, room_id=rid)
                read_res = memory.read_message(s1_msg["id"], caller_room_id=rid, caller_seat_id=s2["id"]) if s1_msg else {}
                memory_checks[app] = (search_res, read_res)
                seen_prompts[app] = req.prompt
                res = TurnResult(app, content="Независимый ответ\n<stance>\nverdict: propose\nsummary: Свой вариант\n</stance>",
                                 session_id=f"sess-{app}", usage=Usage(10, 0, 0, 10))
                yield StreamEvent("done", result=res)
        return stream

    async def no_q(*_):
        return None

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", no_q)
    for app, prov in REGISTRY.items():
        monkeypatch.setattr(prov, "stream", make_stream(app))

    orch = agents.CouncilOrchestrator(silent)

    async def run():
        assert orch.start_next_round(rid, user_text="Сравни варианты хранения")["started"]
        await orch._active_tasks[rid]

    asyncio.run(run())

    # Neither prompt nor FTS5 search nor read_message saw s1's secret during Round 1!
    for key in ("claude", "codex"):
        assert s1_secret not in seen_prompts[key]
        search_res, read_res = memory_checks[key]
        assert search_res["hits"] == []
        assert read_res.get("ok") is False and read_res.get("blocked") is True

    # Also verify MCP endpoint hides colleagues' Round 1 replies while collecting
    storage.update_room(rid, current_round=1, round_status="collecting")
    ctx = user.get(f"/api/mcp/round-context?room_id={rid}", headers={"X-Council-Agent": "claude"}).json()
    assert ctx["other_agents_previous_round_replies"] == []
    mcp_msgs = user.get(f"/api/mcp/messages?room_id={rid}", headers={"X-Council-Agent": "claude"}).json()["messages"]
    assert not any(s1_secret in m["content"] for m in mcp_msgs)


# ---------- 3. Profiles (Economy / Balance), Autostop, Debate Model, Strict Deliveries ----------

def test_economy_profile_skips_third_seat_on_clean_agreement(room, monkeypatch):
    rid = room["id"]
    storage.update_room(rid, discussion_profile="economy", max_handoffs=0)
    storage.add_message(rid, "user", "Вы", "Простой вопрос", round_num=1)

    called: list[str] = []

    def make_stream(app: str):
        async def stream(req: TurnRequest):
            called.append(app)
            if len(called) == 1:
                text = "Черновик решения.\n<stance>\nverdict: propose\nsummary: Сделаем просто\n</stance>"
            else:
                text = "Всё чисто.\n<stance>\nverdict: agree\nsummary: Полностью согласен\n</stance>"
            yield StreamEvent("done", result=TurnResult(app, content=text, session_id=f"s-{len(called)}", usage=Usage(5, 0, 0, 5)))
        return stream

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    for app, prov in REGISTRY.items():
        monkeypatch.setattr(prov, "stream", make_stream(app))

    orch = agents.CouncilOrchestrator(silent)

    async def run():
        orch.start_next_round(rid, user_text="Простой вопрос")
        await orch._active_tasks[rid]

    asyncio.run(run())
    assert len(called) == 2  # 3rd seat was NOT called!
    assert storage.get_room(rid)["round_status"] == "consensus_reached"


def test_balance_profile_delivers_compact_stances_records_exact_deliveries_and_uses_debate_model(room, monkeypatch):
    rid = room["id"]
    s1, s2, s3 = room["seats"]
    storage.update_room(rid, discussion_profile="balance", max_handoffs=0)
    storage.update_seat(rid, s2["id"], model="opus", debate_model="haiku")
    storage.add_message(rid, "user", "Вы", "Выбери архитектуру", round_num=1)

    seen_reqs: list[tuple[str, TurnRequest]] = []

    def make_stream(app: str):
        async def stream(req: TurnRequest):
            seen_reqs.append((app, req))
            long_body = "Детальный архитектурный анализ " + ("подробности " * 120)
            if len(seen_reqs) <= 3:
                txt = (
                    f"{long_body}\n<stance>\nverdict: propose\n"
                    f"summary: Позиция {app} по архитектуре\n"
                    f"points:\n- Тезис {app}\n"
                    f"risks:\n- Риск {app}\n</stance>"
                )
            else:
                txt = "Согласен после правки.\n<stance>\nverdict: agree\nsummary: Все согласны\n</stance>"
            yield StreamEvent("done", result=TurnResult(app, content=txt, session_id=req.session_id or f"s-{app}", usage=Usage(100, 0, 0, 50)))
        return stream

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    for app, prov in REGISTRY.items():
        monkeypatch.setattr(prov, "stream", make_stream(app))

    orch = agents.CouncilOrchestrator(silent)

    async def run():
        orch.start_next_round(rid, user_text="Выбери архитектуру")
        await orch._active_tasks[rid]
        orch.start_next_round(rid)
        await orch._active_tasks[rid]

    asyncio.run(run())

    # Round 2 used debate_model for s2 (claude), not opus
    r2_claude = next(req for app, req in seen_reqs[3:] if app == "claude")
    assert r2_claude.model == "haiku"
    # Round 2 received compact stances + Discussion Board, NOT the 1500-char verbose body!
    assert "=== ДОСКА ДИСКУССИИ ===" in r2_claude.prompt
    assert "Позиция antigravity" in r2_claude.prompt
    assert "подробности подробности подробности" not in r2_claude.prompt
    # Exact delivery modes recorded in seat_message_deliveries
    deliveries = storage.get_deliveries(rid, s2["id"])
    assert "stance" in deliveries.values() and "full" in deliveries.values()
    # Round 2 had all agree with no risks -> autostop consensus_reached!
    assert storage.get_room(rid)["round_status"] == "consensus_reached"
    # Minority risks from Round 1 survived into the Discussion Board & Handoff Brief!
    board = storage.get_room(rid)["summary_board"]
    assert len(board["minority_risks"]) >= 1
    assert "Риски меньшинства" in agents.build_handoff_brief(rid)["content"]


def test_delivered_ids_never_marks_dropped_messages(room):
    rid = room["id"]
    msgs = [storage.add_message(rid, "user", "Вы", f"Сообщение {i}", round_num=1) for i in range(10)]
    text, delivered = agents._format_messages_tracked(msgs, max_count=3)
    assert len(delivered) == 3
    assert [mid for mid, _ in delivered] == [m["id"] for m in msgs[-3:]]
    assert "Сообщение 0" not in text and "Сообщение 9" in text


# ---------- 4. Centralized Atomic Budget Reservation & Session Rollover ----------

def test_atomic_budget_blocks_parallel_overspend(room, monkeypatch):
    rid = room["id"]
    # Paid API provider with known prices
    paid = OpenAiProvider(
        "paid", "PaidAPI", "https://api.example.com/v1",
        catalog=[ModelInfo("m-paid", "Paid", context=64000, max_output=4096, price_in=0.00001, price_out=0.00005)],
        key=lambda: "sk-test-1234567890",
    )
    with storage.get_conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO providers (id, name, kind, base_url, default_model, created_at) VALUES (?,?,?,?,?,?)",
            ("http_paid", "PaidAPI", "openai_compat", "https://api.example.com/v1", "m-paid", storage.utc_now()),
        )
    for s in room["seats"]:
        storage.update_seat(rid, s["id"], provider_id="http_paid", model="m-paid")
    # Each seat reserves > $0.20 (4096 * 0.00005 = $0.2048); 3 seats > $0.61. Budget limit is $0.30!
    storage.update_room(rid, budget_limit_usd=0.30)
    storage.add_message(rid, "user", "Вы", "Дорогой запрос", round_num=1)

    called = 0

    async def boom_stream(req):
        nonlocal called
        called += 1
        yield StreamEvent("done", result=TurnResult("paid", "ok"))

    monkeypatch.setattr(paid, "stream", boom_stream)
    monkeypatch.setattr(connections, "resolve", lambda pid: paid)

    events: list[dict] = []

    async def capture(ev):
        events.append(ev)

    orch = agents.CouncilOrchestrator(capture)

    async def run():
        orch.start_next_round(rid, user_text="Дорогой запрос")
        await orch._active_tasks[rid]

    asyncio.run(run())
    assert called == 0  # NO API calls fired!
    assert any(e["type"] == "budget_exceeded" for e in events)
    assert storage.get_room(rid)["round_status"] == "waiting_gate"


def test_session_rollover_resets_session_and_marks_summary_covered(room, monkeypatch):
    rid = room["id"]
    s1 = room["seats"][0]
    storage.update_room(rid, discussion_profile="balance", max_handoffs=0)
    for r in range(1, 7):
        storage.add_message(rid, "user", "Вы", f"Вопрос раунда {r}", round_num=r)
        storage.add_message(rid, s1["id"], s1["name"], f"Ответ {r}", round_num=r)
    storage.update_room(rid, current_round=6, summary_board={"goal": "Большая задача", "agreed": ["Решение 1"], "minority_risks": ["Риск X"], "disagreements": [], "open_questions": [], "rounds_covered": 6, "decisions_by_round": []})
    storage.save_seat_session(rid, s1["id"], "old-sess-1", last_seen_msg_id=10, delivered_ids=[1, 2], context_tokens_est=90_000)

    assert should_rollover(90_000, 128_000, 6) is True

    captured_reqs: list[TurnRequest] = []

    async def fake_stream(req: TurnRequest):
        captured_reqs.append(req)
        yield StreamEvent("done", result=TurnResult("antigravity", "Новый ответ после ролловера", session_id="fresh-sess-2", usage=Usage(50, 0, 0, 20)))

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    monkeypatch.setattr(REGISTRY["antigravity"], "stream", fake_stream)

    orch = agents.CouncilOrchestrator(silent)

    async def run():
        orch.start_next_round(rid, target_seats=[s1["id"]])
        await orch._active_tasks[rid]

    asyncio.run(run())
    assert captured_reqs[0].session_id == ""  # rolled over to fresh session!
    assert "=== ДОСКА ДИСКУССИИ ===" in captured_reqs[0].prompt
    assert "Риск X" in captured_reqs[0].prompt
    sess = storage.get_seat_session(rid, s1["id"])
    assert sess["rollover_count"] == 1 and sess["session_id"] == "fresh-sess-2"
    deliveries = storage.get_deliveries(rid, s1["id"])
    assert "summary_covered" in deliveries.values()


# ---------- 5. FTS5 Memory, Citations, Ctrl+K Search, Preferences ----------

def test_fts5_memory_token_budget_citations_ctrl_k_and_preferences(room, user):
    r1 = room["id"]
    r2 = storage.create_room(title="Архитектура кэша", project_dir=room["project_dir"])["id"]
    storage.update_room(r2, summary_board={
        "goal": "Выбрать стратегию кэширования Redis",
        "agreed": ["Использовать Redis с TTL 20 минут"],
        "minority_risks": ["Прогрев кэша после перезапуска"],
        "disagreements": [], "open_questions": [], "rounds_covered": 2, "decisions_by_round": [],
    })
    for i in range(6):
        storage.add_message(r2, "user", "Вы", f"Обсуждаем Redis кэширование и кластеризацию #{i} " + ("детали " * 150), round_num=1)

    res = memory.search_history("Redis кэширование", room_id=r1, max_results=5, max_tokens=1500)
    assert len(res["hits"]) <= 5
    assert res["tokens_est"] <= 1500
    assert res["hits"][0]["kind"] == "summary_board"  # room summary ranked above raw messages!

    # ToolBox memory pull records citations
    box = ToolBox(r1, room["project_dir"], enable_memory=True)
    text, use = asyncio.run(box.run("council_search_history", {"query": "Redis"}))
    assert use.ok and "Redis" in text and len(box.citations) >= 1
    msg = storage.add_message(r1, room["seats"][0]["id"], "Нокс", "Ссылаюсь на прошлое решение", round_num=1)
    memory.record_citations(msg["id"], box.citations)
    got_cit = user.get(f"/api/messages/{msg['id']}/citations").json()["citations"]
    assert len(got_cit) >= 1 and got_cit[0]["source_room_id"] == r2

    # Ctrl+K global search finds rooms, messages, and project files
    found = user.get(f"/api/search?q=Redis&room_id={r1}").json()
    assert any(r["id"] == r2 for r in found["rooms"])
    assert len(found["messages"]) >= 1
    file_found = user.get(f"/api/search?q=app.py&room_id={r1}").json()
    assert any(f["path"] == "app.py" for f in file_found["files"])

    # Level 4 Personal Preferences injected into Cache-First prefix
    assert user.put("/api/preferences", json={"key": "Стек", "value": "Python 3.12 + FastAPI"}).status_code == 200
    sys_blocks = agents.build_api_system(storage.get_room(r1))
    assert "ПРЕДПОЧТЕНИЯ ПОЛЬЗОВАТЕЛЯ" in sys_blocks[0] and "Python 3.12 + FastAPI" in sys_blocks[0]
    assert user.delete("/api/preferences/Стек").status_code == 200


# ---------- 6. Two-Level Folder Permissions & Scoped CLI Write Flags ----------

def test_scoped_cli_write_flags_no_yolo_by_default():
    # Level 2 (full, yolo=False): scoped flags, NEVER --dangerously-*
    c_cmd = REGISTRY["claude"].command("claude", TurnRequest("p", access_mode="full", yolo=False))
    assert "--permission-mode" in c_cmd and "acceptEdits" in c_cmd
    assert "--dangerously-skip-permissions" not in c_cmd
    # Claude MUST NOT pass bare Write or Edit in --allowedTools (P0 hole!)
    if "--allowedTools" in c_cmd:
        allowed = c_cmd[c_cmd.index("--allowedTools") + 1]
        assert "Write" not in allowed and "Edit" not in allowed

    # Reviewers in readonly get hard --disallowedTools Edit,Write,NotebookEdit
    c_ro = REGISTRY["claude"].command("claude", TurnRequest("p", access_mode="readonly"))
    assert "--disallowedTools" in c_ro and "Write" in c_ro[c_ro.index("--disallowedTools") + 1]

    # Codex Level 2 fresh and resumed
    x_fresh = REGISTRY["codex"].command("codex", TurnRequest("p", access_mode="full", yolo=False))
    assert "--sandbox" in x_fresh and "workspace-write" in x_fresh and "--dangerously-bypass-approvals-and-sandbox" not in x_fresh
    x_res = REGISTRY["codex"].command("codex", TurnRequest("p", access_mode="full", session_id="t1", yolo=False))
    assert 'sandbox_mode="workspace-write"' in x_res and "--sandbox" not in x_res

    # Antigravity Level 2
    a_cmd = REGISTRY["antigravity"].command("agy", TurnRequest("p", access_mode="full", yolo=False))
    assert "--mode" in a_cmd and "accept-edits" in a_cmd and "--dangerously-skip-permissions" not in a_cmd

    # Explicit YOLO opt-in enables unrestricted flags
    assert "--dangerously-skip-permissions" in REGISTRY["claude"].command("claude", TurnRequest("p", access_mode="full", yolo=True))
    assert "--dangerously-bypass-approvals-and-sandbox" in REGISTRY["codex"].command("codex", TurnRequest("p", access_mode="full", yolo=True))
    assert "--dangerously-skip-permissions" in REGISTRY["antigravity"].command("agy", TurnRequest("p", access_mode="full", yolo=True))


def test_folder_permissions_revoke_and_temp_warning(room, user):
    rid = room["id"]
    proj = room["project_dir"]
    # YOLO without confirmation is rejected
    assert user.patch(f"/api/rooms/{rid}", json={"access_mode": "full", "yolo_mode": True}).status_code == 400
    assert user.patch(f"/api/rooms/{rid}", json={"access_mode": "full", "yolo_mode": True, "yolo_confirmed": True}).status_code == 200
    assert storage.get_room(rid)["yolo_mode"] is True

    # Revoking permission immediately downgrades the room to readonly and clears yolo_mode
    res = user.post("/api/permissions/revoke", json={"path": proj})
    assert res.status_code == 200
    fresh = storage.get_room(rid)
    assert fresh["access_mode"] == "readonly" and fresh["yolo_mode"] is False

    # %TEMP% warning detection
    with tempfile.TemporaryDirectory() as td:
        assert permissions.is_inside_temp(td) is True
        assert len(permissions.folder_warnings(td)) == 1


# ---------- 7. Safe Selective Rollback Preserving User Manual Edits ----------

def test_selective_rollback_preserves_user_manual_edits(room, user):
    rid = room["id"]
    proj = Path(room["project_dir"])
    (proj / "a.py").write_text("line1\nline2\nline3\n", encoding="utf-8")
    (proj / "b.py").write_text("orig_b = 1\n", encoding="utf-8")

    shots = Snapshots(str(proj))
    before = shots.take()

    # Agent edits a.py and b.py and adds c.py
    (proj / "a.py").write_text("line1_agent\nline2\nline3\n", encoding="utf-8")
    (proj / "b.py").write_text("agent_b = 2\n", encoding="utf-8")
    (proj / "c.py").write_text("new_by_agent = True\n", encoding="utf-8")
    after = shots.take()
    changed = shots.changes(before, after)
    post_hashes = shots.file_hashes([f["path"] for f in changed])
    snap = storage.add_round_snapshot(rid, 1, str(proj), before, after, changed, post_hashes)

    # User manually edits a.py AFTER the round!
    (proj / "a.py").write_text("line1_agent\nline2\nline3_user_manual\n", encoding="utf-8")

    # Default rollback MUST restore b.py and delete c.py, while NOT overwriting user's a.py!
    res = user.post(f"/api/rooms/{rid}/snapshots/{snap['id']}/rollback", json={}).json()
    assert "b.py" in res["restored"] and "c.py" in res["deleted"]
    assert (proj / "b.py").read_text(encoding="utf-8") == "orig_b = 1\n"
    assert not (proj / "c.py").exists()
    assert any(s["path"] == "a.py" for s in res["skipped_modified"])
    assert "line3_user_manual" in (proj / "a.py").read_text(encoding="utf-8")

    # With merge=True, clean 3-way merge reverts agent's line1 while KEEPING user's line3!
    res_merge = user.post(
        f"/api/rooms/{rid}/snapshots/{snap['id']}/rollback",
        json={"files": ["a.py"], "merge": True},
    ).json()
    assert "a.py" in res_merge["merged"]
    merged_text = (proj / "a.py").read_text(encoding="utf-8")
    assert "line1\n" in merged_text and "line3_user_manual" in merged_text


# ---------- 8. Idempotency (client_request_id) & Crash Recovery ----------

def test_idempotent_client_request_id_prevents_duplicates(room, user):
    rid = room["id"]
    payload = {"content": "Заметка без дубля", "mode": "note", "client_request_id": "req-uuid-123"}
    r1 = user.post(f"/api/rooms/{rid}/messages", json=payload).json()
    r2 = user.post(f"/api/rooms/{rid}/messages", json=payload).json()
    assert r1["message"]["id"] == r2["message"]["id"]
    assert r2.get("deduplicated") is True
    assert len([m for m in storage.get_messages(rid) if m["sender"] == "user"]) == 1


def test_crash_recovery_marks_interrupted_and_resumes_only_pending(room, monkeypatch):
    rid = room["id"]
    s1, s2, s3 = room["seats"]
    storage.update_room(rid, current_round=1, round_status="collecting", max_handoffs=0)
    u_msg = storage.add_message(rid, "user", "Вы", "Вопрос до падения", round_num=1)
    # Simulate s1 finished before crash, s2 and s3 did not
    storage.add_message(rid, s1["id"], s1["name"], "Уже полученный ответ Нокса", round_num=1)
    storage.save_round_state(
        rid, 1, "independent_draft", "collecting",
        [s1["id"], s2["id"], s3["id"]], [s1["id"]],
        snapshot_msg_id=u_msg["id"], user_text="Вопрос до падения",
    )

    # Server restarts
    interrupted = storage.mark_interrupted_rounds()
    assert rid in interrupted
    assert storage.get_room(rid)["round_status"] == "interrupted"

    invoked: list[str] = []

    def make_stream(app: str):
        async def stream(req: TurnRequest):
            invoked.append(app)
            yield StreamEvent("done", result=TurnResult(app, content=f"Догнал {app}", session_id=f"r-{app}", usage=Usage(5, 0, 0, 5)))
        return stream

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    for app, prov in REGISTRY.items():
        monkeypatch.setattr(prov, "stream", make_stream(app))

    orch = agents.CouncilOrchestrator(silent)

    async def run():
        res = orch.resume_interrupted_round(rid)
        assert res["started"] and res["resumed"] and set(res["pending_seats"]) == {s2["id"], s3["id"]}
        await orch._active_tasks[rid]

    asyncio.run(run())
    # s1 (antigravity) was NOT re-run; its previous reply was preserved!
    assert set(invoked) == {"claude", "codex"}
    assert storage.get_room(rid)["round_status"] == "waiting_gate"
    assert len([m for m in storage.get_messages(rid) if m["sender_type"] == "seat"]) == 3


# ---------- 9. Task Cards (.council/tasks/<id>.md) & Closed-Loop Review ----------

def test_task_card_closed_loop_exec_review_fix_and_limits(room, user, monkeypatch):
    rid = room["id"]
    s_exec, s_rev1, s_rev2 = room["seats"]
    storage.update_room(rid, access_mode="readonly", max_handoffs=0)

    created = user.post(f"/api/rooms/{rid}/tasks", json={
        "title": "Добавить кэш",
        "goal": "Реализовать LRU кэш",
        "decision": "Использовать functools.lru_cache",
        "executor_seat_id": s_exec["id"],
        "max_iterations": 3,
    }).json()["task"]
    assert created["status"] == "draft"
    card_path = Path(created["file_path"])
    assert card_path.is_file() and card_path.parent.name == "tasks" and card_path.parent.parent.name == ".council"

    # Cannot run before approval!
    assert user.post(f"/api/tasks/{created['id']}/run").status_code == 400

    # Approve task
    approved = user.post(f"/api/tasks/{created['id']}/approve", json={}).json()["task"]
    assert approved["status"] == "approved"

    # Iteration 1: reviewer finds a bug; Iteration 2: executor fixes -> reviewers agree -> done!
    calls: dict[str, int] = {"antigravity": 0, "claude": 0, "codex": 0}

    def make_stream(app: str):
        async def stream(req: TurnRequest):
            calls[app] += 1
            if app == "antigravity":
                txt = f"Реализовал правку (итерация {calls[app]}).\n<stance>\nverdict: propose\nsummary: Готово\n</stance>"
            elif calls[app] == 1:
                txt = "Нашёл баг в граничном случае.\n<stance>\nverdict: disagree\nsummary: Нужен фикс\nrisks:\n- Не обработан maxsize=0\n</stance>"
            else:
                txt = "Проверил, всё чисто.\n<stance>\nverdict: agree\nsummary: Принято\n</stance>"
            yield StreamEvent("done", result=TurnResult(app, content=txt, session_id=f"t-{app}-{calls[app]}", usage=Usage(10, 0, 0, 10)))
        return stream

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    for app, prov in REGISTRY.items():
        monkeypatch.setattr(prov, "stream", make_stream(app))

    done = user.post(f"/api/tasks/{created['id']}/run").json()["task"]
    assert done["status"] == "done" and done["iteration"] == 2
    assert calls["antigravity"] == 2 and calls["claude"] == 2 and calls["codex"] == 2
    assert "готово" in card_path.read_text(encoding="utf-8").lower()

    # Verify iteration limit stops cleanly when reviewers keep rejecting
    t2 = user.post(f"/api/rooms/{rid}/tasks", json={
        "title": "Сложная правка", "executor_seat_id": s_exec["id"], "max_iterations": 2,
    }).json()["task"]
    user.post(f"/api/tasks/{t2['id']}/approve", json={})

    def always_reject(app: str):
        async def stream(req: TurnRequest):
            txt = (
                "Правка.\n<stance>\nverdict: propose\nsummary: Попытка\n</stance>"
                if app == "antigravity"
                else "Не принято.\n<stance>\nverdict: disagree\nsummary: Тест падает\nrisks:\n- Падает test_edge\n</stance>"
            )
            yield StreamEvent("done", result=TurnResult(app, content=txt, session_id="x", usage=Usage(5, 0, 0, 5)))
        return stream

    for app, prov in REGISTRY.items():
        monkeypatch.setattr(prov, "stream", always_reject(app))

    stopped = user.post(f"/api/tasks/{t2['id']}/run").json()["task"]
    assert stopped["status"] == "error" and stopped["iteration"] == 2
    assert "лимит итераций" in stopped["error"].lower() and "test_edge" in stopped["error"]

    # MCP endpoints for external apps
    mcp_get = user.get(f"/api/mcp/tasks/{created['id']}", headers={"X-Council-Agent": "claude"}).json()["task"]
    assert mcp_get["id"] == created["id"] and "Добавить кэш" in mcp_get["content"]
