"""CLI members: parsing of recorded output, usage of one turn, launching, stopping and a whole round."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from backend import agents, storage
from backend.providers import REGISTRY, StreamEvent, TurnRequest, Usage, cli_common
from backend.providers import cli_antigravity
from backend.providers.base import Quota, TurnResult
from backend.providers.cli_antigravity import AntigravityCli

# Shapes recorded from the real CLIs on 2026-12-29, shortened.
CLAUDE = [
    {"type": "system", "subtype": "init", "session_id": "s1", "model": "claude-haiku-5-5", "apiKeySource": "none"},
    {"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": [
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/work/note.txt"}}]}},
    {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": 0.08, "resetsAt": 1798562400}, "seven_day": {"utilization": 0.68, "resetsAt": 1798884000}}}},
    {"type": "user", "message": {"content": [{"tool_use_id": "t1", "type": "tool_result", "content": "not logged in"}]}},
    {"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text", "text": ""}}},
    {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "heron"}}},
    {"type": "stream_event", "parent_tool_use_id": "t9",
     "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "sub-agent"}}},
    {"type": "result", "subtype": "success", "is_error": False, "result": "heron", "session_id": "s1", "total_cost_usd": 0.18,
     "usage": {"input_tokens": 4, "cache_creation_input_tokens": 44374, "cache_read_input_tokens": 40196, "output_tokens": 124}},
]
CODEX = [
    {"type": "thread.started", "thread_id": "c1"},
    {"type": "item.completed", "item": {"type": "agent_message", "text": "Читаю файл.", "phase": "commentary"}},
    {"type": "error", "message": "Reconnecting... 1/5"},
    {"type": "item.started", "item": {"type": "command_execution", "status": "in_progress",
                                      "command": '"C:\\\\WINDOWS\\\\powershell.exe" -Command "Get-Content note.txt"'}},
    {"type": "item.completed", "item": {"type": "command_execution", "status": "completed", "exit_code": 0,
                                        "command": '"C:\\\\WINDOWS\\\\powershell.exe" -Command "Get-Content note.txt"'}},
    {"type": "item.completed", "item": {"type": "agent_message", "text": "heron", "phase": "final_answer"}},
    {"type": "turn.completed", "usage": {"input_tokens": 28696, "cached_input_tokens": 25697, "output_tokens": 55}},
]
AGY = [
    {"event": "init", "conversation_id": "a1", "init": {}},
    {"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response",
                                             "usage": {"input_tokens": 20359, "output_tokens": 357, "cache_read_tokens": 0}}},
    {"event": "step_update", "step_update": {"step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file",
                                             "tool_info": {"parameters": {"Path": "/work/note.txt"}}}},
    {"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "step_type": "tool", "tool_name": "read_file",
                                             "tool_info": {"parameters": {"Path": "/work/note.txt"}}}},
    {"event": "step_update", "step_update": {"step_index": 3, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "heron"}},
    {"event": "step_update", "step_update": {"step_index": 3, "state": "DONE", "step_type": "agent_response", "text_delta": "\n",
                                             "usage": {"input_tokens": 2707, "output_tokens": 39, "cache_read_tokens": 20750}}},
    # Counts the whole conversation, not this turn.
    {"event": "result", "result": {"conversation_id": "a1", "status": "SUCCESS", "response": "heron\n",
                                   "usage": {"input_tokens": 99999, "output_tokens": 9999, "cache_read_tokens": 99999}}},
]
RECORDED = {"claude": CLAUDE, "codex": CODEX, "antigravity": AGY}

FAKE_CLI = """
import json, subprocess, sys, time
plan = json.load(open(sys.argv[1], encoding="utf-8"))
if plan.get("flood"):  # answers before it has read its input
    print("x" * 300000, flush=True)
data = sys.stdin.buffer.read()
if plan.get("save"):
    open(plan["save"], "wb").write(data)
for line in plan["lines"]:
    print(line if isinstance(line, str) else json.dumps(line), flush=True)
if plan.get("child"):  # a command started by the agent: ticks until somebody kills it
    ticker = "import sys, time\\nwhile True: open(sys.argv[1], 'a').write('.'); time.sleep(0.05)"
    middle = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', *sys.argv[1:]])"
    subprocess.run([sys.executable, "-c", middle, ticker, plan["child"]])  # its parent is gone at once
time.sleep(plan.get("sleep", 0))
sys.stderr.write(plan.get("stderr", ""))
sys.exit(plan.get("code", 0))
"""


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    """Replaces a CLI with a script that follows a plan. Everything else, pipes included, is real."""
    script = tmp_path / "fake_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")

    def install(agent: str, **plan) -> None:
        path = tmp_path / f"{agent}.json"
        path.write_text(json.dumps({"lines": [], **plan}), encoding="utf-8")
        monkeypatch.setattr(REGISTRY[agent], "find", lambda: sys.executable)
        monkeypatch.setattr(REGISTRY[agent], "command", lambda exe, req: [exe, str(script), str(path)])

        async def no_quotas():
            return []

        monkeypatch.setattr(REGISTRY[agent], "read_quotas", no_quotas)

    return install


def collect(agent: str, **req) -> list[StreamEvent]:
    async def run():
        return [ev async for ev in REGISTRY[agent].stream(TurnRequest(**{"prompt": "p", **req}))]

    return asyncio.run(run())


# ---------- One turn ----------

@pytest.mark.parametrize("agent,usage", [
    ("claude", Usage(4, 40196, 44374, 124, cost_usd=0.18, is_estimated=True)),
    ("codex", Usage(28696 - 25697, 25697, 0, 55)),
    ("antigravity", Usage(20359 + 2707, 20750, 0, 357 + 39)),
])
def test_recorded_output(agent, usage, fake_cli):
    fake_cli(agent, lines=RECORDED[agent])
    events = collect(agent)
    res = events[-1].result
    assert events[-1].type == "done" and sum(e.type in ("done", "error") for e in events) == 1
    assert res.content == "heron" and res.usage == usage and res.session_id
    assert [(t.status, t.ok) for t in res.tools] == [("running_tool" if agent == "codex" else "reading_file", True)]
    assert "note.txt" in res.tools[0].detail and "powershell" not in res.tools[0].detail
    assert "sub-agent" not in "".join(e.text for e in events)


def test_claude_reports_the_real_model_and_limits(fake_cli):
    fake_cli("claude", lines=CLAUDE)
    events = collect("claude", model="haiku")
    assert events[-1].result.model_used == "claude-sonnet-5-5"
    quotas = next(e.quotas for e in events if e.type == "quota_update")
    assert quotas == [Quota("five_hour", "5 ч", 8.0, 1798562400), Quota("seven_day", "7 дн", 68.0, 1798884000)]


def test_claude_haiku_is_not_replaced_in_plan_mode():
    for access, model in (("readonly", "claude-haiku-5-5"), ("full", "haiku")):
        cmd = REGISTRY["claude"].command("claude", TurnRequest("q", model="haiku", access_mode=access))
        assert cmd[cmd.index("--model") + 1] == model


def test_claude_with_an_api_key_is_real_money(fake_cli):
    fake_cli("claude", lines=[{**CLAUDE[0], "apiKeySource": "ANTHROPIC_API_KEY"}, CLAUDE[-1]])
    usage = collect("claude")[-1].result.usage
    assert usage.billing == "api_payg" and not usage.is_estimated


def test_resumed_session_counts_only_its_own_turn(fake_cli):
    fake_cli("codex", lines=[CODEX[0], CODEX[5], {"type": "turn.completed", "usage": {
        "input_tokens": 43124, "cached_input_tokens": 39905, "output_tokens": 60}}])
    before = {"input": 28696, "read": 25697, "write": 0, "output": 55}
    res = collect("codex", session_id="c1", session_totals=before)[-1].result
    assert res.usage == Usage(14428 - 14208, 14208, 0, 5)
    assert res.session_totals == {"input": 43124, "read": 39905, "write": 0, "output": 60}

    fake_cli("claude", lines=[CLAUDE[0], {**CLAUDE[-1], "total_cost_usd": 0.2}])
    res = collect("claude", session_id="s1", session_totals={"cost_usd": 0.18})[-1].result
    assert res.usage.cost_usd == pytest.approx(0.02)


def test_a_remark_after_a_background_command_does_not_replace_the_answer(fake_cli):
    """A command left in the background has ended after the answer, and the CLI gave a second result in the same run."""
    late = {**CLAUDE[-1], "result": "Фоновый поиск завершился.", "total_cost_usd": 0.2}
    fake_cli("claude", lines=[*CLAUDE, late])
    res = collect("claude")[-1].result
    assert res.content == "heron\n\nФоновый поиск завершился." and res.usage.cost_usd == pytest.approx(0.2)
    fake_cli("claude", lines=[*CLAUDE, {**late, "is_error": True, "result": "limit"}])
    res = collect("claude")[-1].result
    assert res.content == "heron" and not res.is_error


def test_a_damaged_update_of_antigravity_is_replaced_by_the_version_before(tmp_path, monkeypatch):
    agy = AntigravityCli()
    exe, older, oldest = tmp_path / "agy.exe", tmp_path / "agy.exe.2.old", tmp_path / "agy.exe.1.old"
    for i, file in enumerate((oldest, older, exe)):
        file.write_text(file.name)
        os.utime(file, (1000 + i, 1000 + i))
    monkeypatch.setattr(agy, "installed", lambda: str(exe))
    tried, answers = [], {older.name: "1.6.5"}

    async def run(cmd, *_, **__):
        tried.append(cmd)
        return answers.get(Path(cmd[0]).read_text(), "")

    monkeypatch.setattr(cli_antigravity, "run_once", run)
    for _ in range(2):
        asyncio.run(agy.look_at())
    assert agy.find() == str(older) and len(tried) == 2  # one try for a file
    exe.write_text("the next update")  # it works again
    answers["the next update"] = "1.7.0"
    asyncio.run(agy.look_at())
    assert agy.find() == str(exe)


def test_a_copy_of_antigravity_that_is_damaged_too_is_passed_over(tmp_path, monkeypatch):
    """The spare one updates itself as well: on 2026-12-31 both the new file and the version before it were half written."""
    agy = AntigravityCli()
    exe, older, oldest = tmp_path / "agy.exe", tmp_path / "agy.exe.1.old", tmp_path / "agy.exe.1.old.2.old"
    for i, file in enumerate((oldest, older, exe)):
        file.write_text(file.name)
        os.utime(file, (1000 + i, 1000 + i))
    monkeypatch.setattr(agy, "installed", lambda: str(exe))

    async def run(cmd, *_, **__):
        return "1.6.5" if cmd[0] == str(oldest) else ""

    monkeypatch.setattr(cli_antigravity, "run_once", run)
    asyncio.run(agy.look_at())
    assert agy.find() == str(oldest)


@pytest.mark.parametrize("fall", [
    {"code": 2, "stderr": "unexpected fault address 0x7ff7\nfatal error: fault"},
    pytest.param({"code": 0xC0000005}, marks=pytest.mark.skipif(sys.platform != "win32", reason="a code of Windows")),
])
def test_a_program_that_falls_at_work_gives_way_to_its_other_copy(fall, fake_cli, tmp_path, monkeypatch):
    fake_cli("antigravity", **fall)  # it says its version, but not a word of an answer
    agy = REGISTRY["antigravity"]
    exe, older = tmp_path / "agy.exe", tmp_path / "agy.exe.1.old"
    exe.write_text("new")
    older.write_text("old")
    planned = agy.command  # the script instead of these two files
    monkeypatch.setattr(agy, "command", lambda _, req: planned(sys.executable, req))
    monkeypatch.setattr(agy, "installed", lambda: str(exe))
    monkeypatch.setattr(agy, "find", AntigravityCli.find.__get__(agy))
    monkeypatch.setattr(agy, "_fallen", set())
    monkeypatch.setattr(agy, "_looked_at", None)

    async def run(*_, **__):
        return "1.7.0"

    monkeypatch.setattr(cli_antigravity, "run_once", run)
    res = collect("antigravity")[-1].result
    assert res.crashed and "упала" in res.content and "без текста" not in res.content
    asyncio.run(agy.look_at())
    assert agy.find() == str(older)


def test_a_program_never_updates_itself_inside_a_turn():
    """The update would be killed together with the group of the turn and leave half of a file."""
    async def child():
        proc = await cli_common.spawn([sys.executable, "-c", "import os;print(os.environ['AGY_CLI_DISABLE_AUTO_UPDATE'])"])
        return (await proc.communicate(b""))[0].decode().strip()

    assert asyncio.run(child()) == "1"


def replies(monkeypatch, *results):
    """One member asked once. Its provider gives these results one after another. Returns the message in the chat and the requests."""
    room = storage.create_room(title="t")
    seat_id = next(s["id"] for s in room["seats"] if s["provider_id"] == "cli_antigravity")
    only(room["id"], seat_id)
    storage.add_message(room["id"], "user", "Вы", "Какая база?", round_num=1)
    left, asked = list(results), []

    async def stream(req):
        asked.append(req)
        res = left.pop(0)
        yield StreamEvent("error" if res.is_error else "done", result=res)

    async def nothing(*_):
        return None

    monkeypatch.setattr(REGISTRY["antigravity"], "stream", stream)
    monkeypatch.setattr(REGISTRY["antigravity"], "find", lambda: "agy")
    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", nothing)
    orchestrator = agents.CouncilOrchestrator(nothing)

    asyncio.run(play_round(orchestrator, room["id"]))
    assert not left, "not every attempt was made"
    return [m for m in storage.get_messages(room["id"]) if m["sender"] == seat_id][-1], asked


def test_a_member_that_failed_is_asked_again_until_it_answers(isolated_dirs, monkeypatch):
    storage.init_db()
    crash = TurnResult("antigravity", "упала", is_error=True, crashed=True)
    empty = TurnResult("antigravity", "", is_error=True, empty_response=True, denied_actions=["Bash"], session_id="a1")
    good = TurnResult("antigravity", "Я за SQLite", session_id="a2")
    message, asked = replies(monkeypatch, crash, replace(crash), replace(good))  # also a first question, without an old session
    assert message["content"] == "Я за SQLite" and not message["is_error"] and all("Какая база?" in r.prompt for r in asked)
    message, asked = replies(monkeypatch, empty, replace(empty), replace(good))  # asked for a text, and then anew without the old session
    assert message["content"] == "Я за SQLite" and [r.session_id for r in asked] == ["", "a1", ""]
    message, _ = replies(monkeypatch, *(replace(empty) for _ in range(3)))
    assert message["is_error"] and "три раза" in message["content"] and "Bash" in message["content"]
    message, asked = replies(monkeypatch, TurnResult("antigravity", "Quota", is_error=True, quota_exceeded=True))
    assert message["is_error"] and len(asked) == 1  # asking again would not help


def test_the_quick_model_of_antigravity_is_known_under_its_new_names():
    agy = AntigravityCli()
    agy.models = [{"value": v, "label": v} for v in ("", "gemini-4-neon", "gemini-helium", "gemini-4-hydrogen")]
    assert agy.quick("", "") == ("gemini-4-hydrogen", "low") and agy.quick("gemini-4-neon", "")[0] == "gemini-4-neon"


def test_unknown_start_of_a_session_is_not_guessed(fake_cli):
    """A session from before the ledger: its whole past must not be booked on the first turn."""
    fake_cli("codex", lines=CODEX)
    res = collect("codex", session_id="c1")[-1].result
    assert res.content == "heron" and res.usage is None and res.session_totals["input"] == 28696


# ---------- Launching ----------

@pytest.mark.parametrize("agent", list(REGISTRY))
def test_long_prompt_arrives_whole_and_not_on_the_command_line(agent, fake_cli, tmp_path):
    prompt = "Длинный контекст. " * 20000 + "КОНЕЦ"
    assert all(len(arg) < 1000 for arg in REGISTRY[agent].command("cli", TurnRequest(prompt=prompt)))
    fake_cli(agent, lines=RECORDED[agent], save=str(tmp_path / "in"), flood=True)
    assert collect(agent, prompt=prompt)[-1].result.content == "heron"
    got = (tmp_path / "in").read_bytes().decode("utf-8")
    assert (json.loads(got)["message"]["content"] if agent == "antigravity" else got) == prompt


@pytest.mark.parametrize("model,passed", [
    ("gemini-4-neon", True), ("", True), ("gemini-4-neon-low", False), ("gemini-pro-orchestrator", False),
])
def test_antigravity_level_is_not_sent_twice(model, passed):
    cmd = REGISTRY["antigravity"].command("agy", TurnRequest(prompt="p", model=model, effort="high"))
    assert ("--effort" in cmd) is passed


# ---------- Failures ----------

@pytest.mark.parametrize("agent,plan,flags", [
    ("claude", {"code": 1, "stderr": "Not logged in"}, (True, False, False)),
    ("codex", {"lines": [{"type": "turn.failed", "error": {"message": "You've hit your usage limit"}}], "code": 1}, (False, True, False)),
    ("antigravity", {"lines": [{"event": "result", "result": {"status": "ERROR", "error": "invalid model"}}], "code": 1}, (False, False, False)),
    ("claude", {"lines": [{"type": "result", "result": "", "permission_denials": [{"tool_name": "Write"}]}]}, (False, False, True)),
    ("codex", {"code": 3}, (False, False, False)),
])
def test_failures_are_told_apart(agent, plan, flags, fake_cli):
    fake_cli(agent, **plan)
    events = collect(agent)
    res = events[-1].result
    assert events[-1].type == "error" and res.is_error
    assert (res.needs_auth, res.quota_exceeded, res.empty_response) == flags
    assert res.empty_response or res.content


def test_words_from_a_file_are_not_an_error(fake_cli):
    """The agent has read a file that says "not logged in"; the run then failed for another reason."""
    fake_cli("claude", lines=CLAUDE[:-1], code=1, stderr="disk full")
    res = collect("claude")[-1].result
    assert res.is_error and not res.needs_auth and res.content == "disk full"


def test_silent_cli_is_stopped(fake_cli, monkeypatch):
    monkeypatch.setattr(cli_common, "SILENCE_TIMEOUT", 1)
    fake_cli("codex", sleep=30)
    started = time.monotonic()
    assert "молчит" in collect("codex")[-1].result.content
    assert time.monotonic() - started < 10


def test_missing_cli(monkeypatch):
    monkeypatch.setattr(REGISTRY["codex"], "find", lambda: "")
    assert "не найден" in collect("codex")[-1].result.content


# ---------- In the council ----------

@pytest.fixture
def council(isolated_dirs):
    storage.init_db()
    sent: list[dict] = []

    async def broadcast(payload):
        sent.append(payload)

    room = storage.create_room(title="t")
    with storage.get_conn() as c:  # readable ids: here every member sits on its own CLI
        c.execute("UPDATE room_seats SET id = substr(provider_id, 5) WHERE room_id = ?", (room["id"],))
    storage.add_message(room["id"], "user", "Вы", "Вопрос", round_num=1)
    return room["id"], broadcast, sent


def ledger() -> list[dict]:
    with storage.get_conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM usage_ledger ORDER BY id")]


def only(room_id: str, seat_id: str) -> None:
    for seat in storage.get_room(room_id)["seats"]:
        storage.update_seat(room_id, seat["id"], enabled=seat["id"] == seat_id)


async def play_round(orchestrator, room_id: str) -> None:
    assert orchestrator.start_next_round(room_id)["started"]
    await orchestrator._active_tasks[room_id]


def test_round_of_three(council, fake_cli):
    room_id, broadcast, sent = council
    for agent, lines in RECORDED.items():
        fake_cli(agent, lines=lines)

    asyncio.run(play_round(agents.CouncilOrchestrator(broadcast), room_id))

    answers = {m["sender"]: m for m in storage.get_messages(room_id) if m["sender"] in REGISTRY}
    assert set(answers) == set(REGISTRY) and all(m["content"] == "heron" for m in answers.values())
    assert answers["claude"]["meta"]["usage"]["cache_read_tokens"] == 40196
    assert answers["codex"]["meta"]["tools"][0]["detail"] == "Get-Content note.txt"
    rows = {r["seat_id"]: r for r in ledger()}
    assert set(rows) == set(REGISTRY) and rows["codex"]["message_id"] == answers["codex"]["id"]
    assert rows["claude"]["quota_group"] == "cli:claude:default"
    assert storage.get_quotas()["cli:claude:default"]["seven_day"]["used_pct"] == 68.0
    labels = [p["label"] for p in sent if p["type"] == "agent_status" and "label" in p]
    assert any("читает note.txt" in label for label in labels) and any("пишет ответ" in label for label in labels)
    assert storage.get_room(room_id)["round_status"] == "waiting_gate"
    with storage.get_conn() as c:  # a subscription costs the room nothing
        assert c.execute("SELECT budget_spent_usd FROM rooms WHERE id = ?", (room_id,)).fetchone()[0] == 0


def test_second_round_books_only_its_share(council, fake_cli):
    room_id, broadcast, _ = council
    only(room_id, "codex")
    orchestrator = agents.CouncilOrchestrator(broadcast)

    async def two_rounds():
        fake_cli("codex", lines=CODEX)
        await play_round(orchestrator, room_id)
        fake_cli("codex", lines=[*CODEX[:-1], {"type": "turn.completed", "usage": {
            "input_tokens": 43124, "cached_input_tokens": 39905, "output_tokens": 60}}])
        storage.add_message(room_id, "user", "Вы", "Ещё", round_num=2)
        await play_round(orchestrator, room_id)

    asyncio.run(two_rounds())
    assert [r["output_tokens"] for r in ledger()] == [55, 5]
    assert sum(r["input_tokens"] + r["cache_read_tokens"] for r in ledger()) == 43124


def test_stop_kills_the_cli_and_its_commands(council, fake_cli, monkeypatch, tmp_path):
    room_id, broadcast, _ = council
    only(room_id, "codex")
    ticks = tmp_path / "ticks"
    fake_cli("codex", lines=CODEX[:1], sleep=60, child=str(ticks))
    procs = []

    async def spy(*args):
        procs.append(await real_spawn(*args))
        return procs[-1]

    real_spawn = cli_common.spawn
    monkeypatch.setattr(cli_common, "spawn", spy)

    async def run():
        orchestrator = agents.CouncilOrchestrator(broadcast)
        orchestrator.start_next_round(room_id)
        while not ticks.exists():
            await asyncio.sleep(0.02)
        assert await orchestrator.cancel_room(room_id)
        await asyncio.wait({orchestrator._active_tasks[room_id]}, timeout=10)
        assert not orchestrator.is_room_busy(room_id)

    asyncio.run(run())
    assert procs[0].returncode is not None
    size = ticks.stat().st_size
    time.sleep(0.5)
    assert ticks.stat().st_size == size


def test_verdict_can_be_stopped_and_is_booked(council, fake_cli):
    room_id, broadcast, _ = council
    orchestrator = agents.CouncilOrchestrator(broadcast)

    async def run():
        fake_cli("claude", sleep=60)
        task = asyncio.create_task(orchestrator.synthesize_verdict(room_id, "claude"))
        while not orchestrator.is_room_busy(room_id):
            await asyncio.sleep(0.02)
        assert not (await orchestrator.synthesize_verdict(room_id, "codex"))["ok"]
        await orchestrator.cancel_room(room_id)
        assert await task == {"ok": False, "error": "Остановлено."}
        fake_cli("claude", lines=CLAUDE)
        return await orchestrator.synthesize_verdict(room_id, "claude")

    assert asyncio.run(run())["verdict"] == "heron"
    assert [(r["seat_id"], r["message_id"]) for r in ledger()] == [("claude", None)]


def test_paid_usage_adds_to_the_room_budget(council):
    room_id, *_ = council
    storage.add_usage(room_id, "s", "p", "g", "m", Usage(1, 0, 0, 1, cost_usd=0.5, billing="api_payg").as_dict())
    with storage.get_conn() as c:
        assert c.execute("SELECT budget_spent_usd FROM rooms WHERE id = ?", (room_id,)).fetchone()[0] == 0.5


# ---------- Internet of the room ----------

@pytest.mark.parametrize("app, on, off", [
    ("claude", ["--allowedTools", "WebSearch,WebFetch"], ["--disallowedTools", "WebSearch,WebFetch"]),
    ("codex", [], ["-c", 'web_search="disabled"']),
    ("antigravity", [], ["--settings", '{"permissions": {"deny": ["read_url(*)", "execute_url(*)"]}}']),
])
def test_internet_can_be_switched_off(app, on, off):
    def has(cmd, part):
        return any(cmd[i:i + len(part)] == part for i in range(len(cmd)))

    allowed, denied = (REGISTRY[app].command("x", TurnRequest("q", web=web)) for web in (True, False))
    assert has(allowed, on) and has(denied, off) and not has(allowed, off)


def test_opened_page_becomes_a_source():
    from backend.agents import web_sources
    from backend.providers import TurnResult, cli_claude, cli_codex

    opened = cli_claude.describe_tool("WebFetch", {"url": "https://a.org/x"})
    searched = cli_claude.describe_tool("WebSearch", {"query": "q"})
    codex = cli_codex.describe_item({"type": "web_search", "query": "", "action": {"type": "open_page", "url": "https://b.org/"}})
    run = TurnResult("claude", content="", tools=[opened, searched, codex, opened])
    answer = "См. [Новости](https://c.org/n), https://a.org/x и https://d.org/y. Сервер: http://localhost:4317/"
    assert web_sources([run], answer, None) == [
        {"url": "https://a.org/x", "title": "https://a.org/x"}, {"url": "https://b.org/", "title": "https://b.org/"},
        {"url": "https://c.org/n", "title": "Новости"}, {"url": "https://d.org/y", "title": "https://d.org/y"}]
    assert not web_sources([TurnResult("claude", content="")], answer, None)  # nobody has been on the web


def test_address_from_memory_is_not_a_source_of_an_api_member():
    from types import SimpleNamespace

    from backend.agents import web_sources
    from backend.providers import ToolUse, TurnResult

    run = TurnResult("http_ollama", content="", tools=[ToolUse("read_project_file", "reading_file", "note.txt")])
    answer = "Python 3.11 (https://www.python.org/downloads/), подробнее: https://b.org/"
    assert not web_sources([run], answer, SimpleNamespace(titles={}))
    assert web_sources([run], answer, SimpleNamespace(titles={"https://b.org/": "Б"})) == [{"url": "https://b.org/", "title": "Б"}]
