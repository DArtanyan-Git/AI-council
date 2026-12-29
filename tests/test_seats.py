"""Members of a room: 2-5 equal seats with names, one of them may write files."""

from __future__ import annotations

import asyncio
import sqlite3
import uuid

import pytest

from backend import agents, seats, server, storage
from backend.providers import REGISTRY, StreamEvent, TurnResult, Usage


@pytest.fixture
def room(isolated_dirs):
    storage.init_db()
    return storage.create_room(title="t")


@pytest.fixture
def played(monkeypatch):
    """Every CLI answers at once. Returns the requests it got."""
    asked = []

    def fake(app):
        async def stream(req):
            asked.append((app, req))
            result = TurnResult(app, content=f"ответ {len(asked)}", session_id=req.session_id or f"{app}-{len(asked)}",
                                usage=Usage(1, 0, 0, 1), model_used=req.model)
            yield StreamEvent("done", result=result)
        return stream

    async def nothing(*_):
        return None

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", nothing)
    for app, provider in REGISTRY.items():
        monkeypatch.setattr(provider, "stream", fake(app))
    return asked


async def silent(_payload):
    pass


def play(room_id: str, rounds: int = 1, **kwargs) -> agents.CouncilOrchestrator:
    orchestrator = agents.CouncilOrchestrator(silent)

    async def run():
        for _ in range(rounds):
            assert orchestrator.start_next_round(room_id, **kwargs)["started"]
            await orchestrator._active_tasks[room_id]

    asyncio.run(run())
    return orchestrator


def names(room_id: str) -> list[str]:
    return [s["name"] for s in storage.get_room(room_id)["seats"]]


# ---------- Who is at the table ----------

def test_new_room_has_three_neutral_members(room):
    assert names(room["id"]) == ["Нокс", "Люмен", "Квант"]
    assert [s["provider_id"] for s in room["seats"]] == ["cli_antigravity", "cli_claude", "cli_codex"]
    assert all(uuid.UUID(s["id"]) for s in room["seats"]) and not any(s["is_executor"] for s in room["seats"])


def test_from_two_to_five(room):
    rid = room["id"]
    storage.add_seat(rid, "cli_claude")
    fifth = storage.add_seat(rid, "cli_claude", "Скептик 2")
    assert names(rid) == ["Нокс", "Люмен", "Квант", "Эхо", "Скептик 2"] and fifth["mention_handle"] == "@Скептик_2"
    members = storage.get_room(rid)["seats"]
    assert len({s["avatar_id"] for s in members}) == len({s["color"] for s in members}) == 5
    with pytest.raises(seats.SeatError, match="не больше 5"):
        storage.add_seat(rid)
    for s in members[:3]:
        storage.remove_seat(rid, s["id"])
    with pytest.raises(seats.SeatError, match="не меньше 2"):
        storage.remove_seat(rid, fifth["id"])
    assert storage.add_seat(rid)["name"] == "Нокс"  # the first free name again


@pytest.mark.parametrize("bad", ["", "  ", "---", "а" * 19, "люмен", "Все", "all", "Пользователь"])
def test_bad_names(room, bad):
    with pytest.raises(seats.SeatError):
        storage.update_seat(room["id"], room["seats"][0]["id"], name=bad)
    assert names(room["id"])[0] == "Нокс"


def test_names_that_give_one_handle_clash(room):
    first, second, _ = room["seats"]
    storage.update_seat(room["id"], first["id"], name="Мой  друг\n")
    assert storage.get_seat(room["id"], first["id"])["name"] == "Мой друг"
    with pytest.raises(seats.SeatError):
        storage.update_seat(room["id"], second["id"], name="Мой_друг")


def test_new_name_appears_in_the_whole_conversation(room):
    rid, seat = room["id"], room["seats"][0]
    storage.add_message(rid, seat["id"], "Нокс", "раз", round_num=1)
    storage.update_seat(rid, seat["id"], name="Аргус")
    storage.add_message(rid, seat["id"], "Нокс", "два", round_num=1)  # the turn began under the old name
    assert [m["sender_label"] for m in storage.get_messages(rid)] == ["Аргус", "Аргус"]
    assert agents.parse_user_addressing("@аргус, что скажешь?", storage.get_room(rid)) == ("mentions", [seat["id"]])
    storage.remove_seat(rid, seat["id"])
    assert storage.get_messages(rid)[0]["sender_label"] == "Аргус"


def test_only_one_member_writes(room):
    rid, (first, second, third) = room["id"], room["seats"]
    storage.update_seat(rid, first["id"], is_executor=True)
    storage.update_seat(rid, second["id"], is_executor=True)
    assert [s["is_executor"] for s in storage.get_room(rid)["seats"]] == [False, True, False]
    with pytest.raises(sqlite3.IntegrityError), storage.get_conn() as c:
        c.execute("UPDATE room_seats SET is_executor = 1 WHERE room_id = ?", (rid,))
    storage.update_seat(rid, second["id"], provider_id="mcp_claude")  # an open app has its own permissions
    assert not any(s["is_executor"] for s in storage.get_room(rid)["seats"])
    with pytest.raises(seats.SeatError):
        storage.update_seat(rid, second["id"], is_executor=True)


def test_another_cli_starts_clean(room):
    rid, seat = room["id"], room["seats"][1]
    storage.update_seat(rid, seat["id"], model="opus", effort="low")
    storage.save_seat_session(rid, seat["id"], "s-1")
    storage.pause_seat(rid, seat["id"], "лимит")
    storage.update_seat(rid, seat["id"], effort="max")
    assert storage.get_seat(rid, seat["id"])["paused_reason"] == "лимит"
    storage.update_seat(rid, seat["id"], provider_id="cli_codex")
    now = storage.get_seat(rid, seat["id"])
    assert (now["model"], now["effort"], now["paused_reason"]) == ("", "medium", "")
    assert storage.get_seat_session(rid, seat["id"])["session_id"] == ""


def test_same_model_is_noticed(room, monkeypatch):
    rid, (first, second, third) = room["id"], room["seats"]
    monkeypatch.setattr(REGISTRY["codex"], "default_model", "gpt-9")
    assert storage.get_room(rid)["same_model_groups"] == []
    storage.update_seat(rid, first["id"], model="claude-opus-5-5")  # Opus inside Antigravity
    storage.update_seat(rid, second["id"], model="opus")
    fourth = storage.add_seat(rid, "cli_codex")
    storage.update_seat(rid, fourth["id"], model="gpt-9")
    assert storage.get_room(rid)["same_model_groups"] == [[first["id"], second["id"]], [third["id"], fourth["id"]]]
    storage.update_seat(rid, second["id"], enabled=False)
    assert storage.get_room(rid)["same_model_groups"] == [[third["id"], fourth["id"]]]


# ---------- Addressing ----------

def test_addressing(room):
    rid, (nox, lumen, quant) = room["id"], room["seats"]
    longer = storage.add_seat(rid, "cli_claude", "Нокс-2")
    storage.pause_seat(rid, quant["id"], "лимит")
    room = storage.get_room(rid)

    def ask(text):
        kind, ids = agents.parse_user_addressing(text, room)
        return kind, [s["name"] for i in ids for s in room["seats"] if s["id"] == i]

    assert ask("@Люмен и @нокс, сравните") == ("mentions", ["Люмен", "Нокс"])
    assert ask("@Нокс-2: да?") == ("mentions", ["Нокс-2"])
    assert ask("@Квант, ты вернулся?") == ("mentions", ["Квант"])  # the user may call a paused member
    assert ask("@все, начинаем") == ("all", ["Нокс", "Люмен", "Нокс-2"])
    for plain in ("пишите на x@люмен.рф", "@нокситан", "@всегда", "Нокс молчит"):
        assert ask(plain)[0] == "none", plain
    assert agents.parse_agent_handoff_mention("`@Люмен` и @Нокс, а @Нокс-2 проверит", nox["id"], room["seats"]) == longer["id"]


# ---------- Rounds ----------

def test_three_members_on_one_cli(room, played):
    """P1 DoD."""
    rid = room["id"]
    for s in room["seats"]:
        storage.update_seat(rid, s["id"], provider_id="cli_claude")
    storage.add_message(rid, "user", "Вы", "Вопрос", round_num=1)
    play(rid, rounds=2)

    answers = [m for m in storage.get_messages(rid) if m["sender_type"] == "seat"]
    assert [m["sender_label"] for m in answers] == ["Нокс", "Люмен", "Квант"] * 2
    assert storage.get_room(rid)["round_status"] == "waiting_gate" and storage.get_round_summary(rid)["all_responded"]
    first, second = [r for _, r in played[:3]], [r for _, r in played[3:]]
    assert [r.session_id for r in second] == ["claude-1", "claude-2", "claude-3"] and not any(r.session_id for r in first)
    assert "[Люмен (Раунд 1)]:\nответ 2" in second[0].prompt and "ответ 1" not in second[0].prompt
    with storage.get_conn() as c:
        rows = c.execute("SELECT seat_id, provider_id, quota_group FROM usage_ledger").fetchall()
    assert {r["seat_id"] for r in rows} == {s["id"] for s in room["seats"]} and len(rows) == 6
    assert {(r["provider_id"], r["quota_group"]) for r in rows} == {("cli_claude", "cli:claude:default")}


def test_members_get_the_same_instruction(room, played):
    rid = room["id"]
    storage.update_room(rid, access_mode="full")
    storage.update_seat(rid, room["seats"][1]["id"], is_executor=True)
    storage.add_message(rid, "user", "Вы", "Вопрос", round_num=1)
    play(rid)
    assert [req.access_mode for _, req in played] == ["readonly", "full", "readonly"]

    def neutral(prompt):
        for name in names(rid):
            prompt = prompt.replace(name, "X")
        return prompt

    nox, lumen, quant = (neutral(req.prompt) for _, req in played)
    assert nox == quant and "только чтение" in nox and "Все участники равны" in nox
    assert "ПОЛНЫЙ доступ" in lumen and "веса в обсуждении оно не даёт" in lumen
    storage.update_seat(rid, room["seats"][1]["id"], is_executor=False)  # nobody is chosen: nobody writes
    play(rid)
    assert [req.access_mode for _, req in played[3:]] == ["readonly"] * 3


def test_duties_go_round(room, played):
    rid, ids = room["id"], [s["id"] for s in room["seats"]]
    storage.update_room(rid, discussion_mode="sequential", max_handoffs=0)
    play(rid, rounds=2)
    assert [m["sender"] for m in storage.get_messages(rid)] == ids + ids[1:] + ids[:1]

    orchestrator = agents.CouncilOrchestrator(silent)
    assert storage.get_room(rid)["summary_seat_id"] == ids[0]

    async def sum_up():
        assert orchestrator.start_consolidate(rid, ids[0])["started"]
        await orchestrator._active_tasks[rid]

    asyncio.run(sum_up())
    storage.pause_seat(rid, ids[1], "лимит")
    assert storage.get_room(rid)["summary_seat_id"] == ids[1]  # the choice for now; the next one skips the paused
    assert seats.next_after(storage.get_room(rid)["seats"], ids[0]) == ids[2]


# ---------- API ----------

@pytest.fixture
def table(user):
    room = user.post("/api/rooms", json={"title": "t"}).json()["room"]
    return user, f"/api/rooms/{room['id']}", room


def test_api_changes_members(table):
    user, url, room = table
    first = f"{url}/seats/{room['seats'][0]['id']}"
    added = user.post(f"{url}/seats", json={"provider_id": "cli_codex"}).json()
    assert added["seat"]["name"] == "Эхо" and len(added["room"]["seats"]) == 4
    assert user.patch(first, json={"name": "Аргус"}).json()["room"]["seats"][0]["mention_handle"] == "@Аргус"
    clash = user.patch(first, json={"name": "Эхо"})
    assert clash.status_code == 400 and "уже есть" in clash.json()["detail"]
    assert user.patch(first, json={"provider_id": "cli_unknown"}).status_code == 400
    assert user.patch(first, json={"is_executor": None}).status_code == 422
    assert len(user.delete(f"{url}/seats/{added['seat']['id']}").json()["room"]["seats"]) == 3
    assert user.delete(f"{url}/seats/{added['seat']['id']}").status_code == 404


def test_api_keeps_the_table_still_during_a_turn(table, monkeypatch):
    user, url, room = table
    first = f"{url}/seats/{room['seats'][0]['id']}"
    monkeypatch.setattr(server.orchestrator, "is_room_busy", lambda _: True)
    assert user.delete(first).status_code == 409
    assert user.patch(first, json={"provider_id": "cli_codex"}).status_code == 409
    assert user.patch(first, json={"name": "Аргус"}).status_code == 200


def test_nobody_to_ask(table):
    user, url, room = table
    for s in room["seats"]:
        user.patch(f"{url}/seats/{s['id']}", json={"enabled": False})
    assert user.post(f"{url}/next-round", json={"comment": "Вопрос"}).status_code == 409
    assert user.post(f"{url}/messages", json={"content": "@все, вопрос"}).status_code == 409
    after = user.get(url).json()
    assert after["messages"] == [] and after["room"]["current_round"] == 0


def test_mcp_answers_for_its_own_seat(table):
    user, url, room = table
    seat = room["seats"][0]
    codex = {"X-Council-Agent": "codex"}
    claude = {"X-Council-Agent": "claude"}
    assert user.patch(f"{url}/seats/{seat['id']}", json={"provider_id": "mcp_codex"}).status_code == 200
    second = user.patch(f"{url}/seats/{room['seats'][1]['id']}", json={"provider_id": "mcp_codex"})
    assert second.status_code == 400 and "другого участника" in second.json()["detail"]

    # Квант is on the Codex CLI, but the open Codex app speaks for Нокс
    posted = user.post("/api/mcp/post", json={"agent_id": "codex", "content": "готово"}, headers=codex).json()
    assert posted["message"]["sender"] == seat["id"] and posted["message"]["sender_label"] == "Нокс"
    context = user.get("/api/mcp/round-context", headers=codex).json()
    assert context["your_name"] == "Нокс" and not context["your_turn"] and context["responded_in_current_round"] == ["Нокс"]
    assert context["pending_in_current_round"] == ["Люмен", "Квант"]
    # The only member on the Claude CLI may also answer from the app, as in v1
    assert user.get("/api/mcp/round-context", headers=claude).json()["your_name"] == "Люмен"
    nobody = user.get("/api/mcp/round-context", headers={"X-Council-Agent": "antigravity"})
    assert nobody.status_code == 409 and "Antigravity" in nobody.json()["detail"]
