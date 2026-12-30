"""Members that answer over HTTP: connections and keys, three dialects, tools, retries, and a mixed council."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

keyring = pytest.importorskip("keyring")

from backend import agents, config, connections, seats, storage  # noqa: E402
from backend.providers import REGISTRY, StreamEvent, TurnRequest, TurnResult, Usage, http_common  # noqa: E402
from backend.providers.http_anthropic import AnthropicProvider, cost  # noqa: E402
from backend.providers.http_common import ModelInfo  # noqa: E402
from backend.providers.http_ollama import OllamaProvider  # noqa: E402
from backend.providers.http_openai import OpenAiProvider, OpenRouterProvider, merge_reasoning  # noqa: E402
from backend.providers.local_tools import ToolBox  # noqa: E402
from tests.fake_api import FakeApi, as_json, delta, ndjson, sse, usage  # noqa: E402
from tests.test_vault import Memory  # noqa: E402

KEY = "sk-or-v1-0123456789abcdef0123"
FREE = "vendor/some-model:free"
CATALOG = {"data": [
    {"id": FREE, "name": "Some (free)", "context_length": 64000, "supported_parameters": ["tools"],
     "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
     "pricing": {"prompt": "0", "completion": "0"}, "reasoning": {"supported_efforts": ["low", "high"]}},
    {"id": "vendor/paid", "name": "Paid", "context_length": 200000, "supported_parameters": [],
     "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
     "pricing": {"prompt": "0.000002", "completion": "0.00001"}, "reasoning": None},
    {"id": "vendor/painter", "architecture": {"output_modalities": ["image"]}, "pricing": {}},
    {"id": "vendor/some:batch", "architecture": {"output_modalities": ["text"]}, "pricing": {}, "endpoints": ["/api/v1/batches"]},
]}


@pytest.fixture
def api():
    fake = FakeApi()
    yield fake
    fake.close()


@pytest.fixture(autouse=True)
def base(isolated_dirs):
    previous = keyring.get_keyring()
    keyring.set_keyring(Memory())
    storage.init_db()
    yield
    keyring.set_keyring(previous)


@pytest.fixture
def quick(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(http_common.asyncio, "sleep", sleep)
    return waits


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    (root / "note.txt").write_text("первая\nheron\n", encoding="utf-8")
    return root


def turn(provider, **fields) -> tuple[list[StreamEvent], TurnResult]:
    async def run():
        return [e async for e in provider.stream(TurnRequest(**{"prompt": "Что в файле?", "system": ["правила", "карта"], **fields}))]

    events = asyncio.run(run())
    assert [e.type for e in events if e.type in ("done", "error")] == [events[-1].type]
    return events, events[-1].result


def openai(api, cls=OpenAiProvider, **info) -> OpenAiProvider:
    return cls("custom", "Свой", api.url, catalog=[ModelInfo("m", "m", **info)], key=lambda: KEY)


# ---------- Connections ----------

def point_openrouter_at(api, monkeypatch) -> None:
    monkeypatch.setitem(connections.PRESETS, "openrouter", replace(connections.PRESETS["openrouter"], base_url=api.url))
    monkeypatch.setattr(http_common, "is_local_url", lambda _url: False)
    api.routes["/models"] = as_json(CATALOG)
    api.routes["/key"] = as_json({"data": {"usage": 1.5, "limit": 10, "limit_remaining": 2.5,
                                          "free_model_daily_requests": {"used": 10, "limit": 50}}})


def test_openrouter_is_connected_once_and_its_key_stays_in_the_system_store(api, monkeypatch):
    point_openrouter_at(api, monkeypatch)
    done = asyncio.run(connections.connect("openrouter", key=KEY))
    assert done["id"] == "http_openrouter" and "осталось $2.50" in done["message"]
    models = {m["id"]: m for m in connections.catalog()}
    assert list(models) == [FREE, "vendor/paid"]  # no pictures, no batches
    assert models[FREE]["free"] and models[FREE]["vision"] and models[FREE]["tools"] and models[FREE]["efforts"] == ["low", "high"]
    assert not models["vendor/paid"]["free"] and not models["vendor/paid"]["tools"]
    assert connections._stored_key("openrouter") == KEY
    assert KEY not in json.dumps(connections.overview())
    with closing(sqlite3.connect(config.db_path())) as c:
        assert KEY not in "\n".join(c.iterdump())
    quotas = asyncio.run(connections.resolve("http_openrouter").read_quotas())
    assert [(q.window, q.used_pct) for q in quotas] == [("free_day", 20.0), ("key_limit", 75.0)]

    connections.set_favorite("http_openrouter", FREE, True)
    assert next(m for m in connections.catalog() if m["id"] == FREE)["favorite"]
    connections.disconnect("openrouter")
    assert connections._stored_key("openrouter") is None and not connections.overview()["connected"]


def test_a_refused_key_is_not_saved(api, monkeypatch):
    point_openrouter_at(api, monkeypatch)
    api.routes["/key"] = as_json({"error": {"message": f"No such key {KEY}", "code": 401}}, 401)
    with pytest.raises(connections.ConnectionProblem) as told:
        asyncio.run(connections.connect("openrouter", key=KEY))
    assert KEY not in str(told.value) and connections._stored_key("openrouter") is None
    assert not connections.overview()["connected"]


@pytest.mark.parametrize("url", ["ftp://host/v1", "http://api.somewhere.com/v1", "https://user:pw@host/v1", "host/v1", "https://h/v1?key=1"])
def test_bad_addresses(url):
    with pytest.raises(connections.ConnectionProblem):
        asyncio.run(connections.connect(name="Свой", base_url=url))


def test_a_connection_in_use_cannot_be_removed(api):
    api.routes["/models"] = as_json({"data": [{"id": "qwen"}, {"id": "text-embedding-3"}]})
    pid = asyncio.run(connections.connect(name="Свой", base_url=api.url))["id"]
    assert [m["id"] for m in connections.catalog()] == ["qwen"]
    room = storage.create_room(title="t")
    seat = room["seats"][0]["id"]
    storage.update_seat(room["id"], seat, provider_id=pid, model="qwen")
    with pytest.raises(connections.ConnectionProblem, match="Нокс в «t»"):
        connections.disconnect(pid.removeprefix("http_"))
    storage.update_seat(room["id"], seat, is_executor=True)
    storage.update_seat(room["id"], seat, provider_id="mcp_codex")  # an open app has rights of its own
    assert not any(s["is_executor"] for s in storage.get_room(room["id"])["seats"])


def test_connections_over_the_api(api, user, monkeypatch):
    point_openrouter_at(api, monkeypatch)
    assert user.post("/api/connections", json={"app": "openrouter"}).status_code == 400
    res = user.post("/api/connections", json={"app": "openrouter", "key": KEY})
    assert res.status_code == 200 and KEY not in res.text
    status = user.get("/api/agents/status").json()
    assert status["quota_groups"]["openrouter"] == "api:openrouter:default"
    assert [c["app"] for c in status["connections"]["connected"]] == ["openrouter"] and KEY not in json.dumps(status)
    assert len(user.get("/api/models").json()["models"]) == 2
    assert user.delete("/api/connections/openrouter").status_code == 200
    assert user.delete("/api/connections/openrouter").status_code == 400


# ---------- OpenAI-compatible ----------

READ = {"index": 0, "id": "c1", "function": {"name": "read_project_file", "arguments": '{"path": "no'}}


def test_model_reads_a_file_with_a_tool(api, project):
    api.queue = [
        sse(delta(reasoning_details=[{"index": 0, "type": "reasoning.text", "text": "на"}]),
            delta(reasoning_details=[{"index": 0, "type": "reasoning.text", "text": "до", "signature": "s"}]),
            delta(tool_calls=[READ]), delta("tool_calls", tool_calls=[{"index": 0, "function": {"arguments": 'te.txt"}'}}]),
            usage(100, 10, cost=0.001)),
        sse(delta(content="В файле "), delta("stop", content="heron"), usage(150, 5, cached=100, cost=0.002)),
    ]
    provider = openai(api, OpenRouterProvider)
    provider.local = False
    events, res = turn(provider, model="m", toolbox=ToolBox("r", str(project)), cache_key="council:r:s")
    assert res.content == "В файле heron" and not res.is_error
    assert [(t.name, t.detail, t.ok) for t in res.tools] == [("read_project_file", "note.txt", True)]
    assert "".join(e.text for e in events if e.type == "text_delta") == "В файле heron"
    assert (res.usage.input_tokens, res.usage.cache_read_tokens, res.usage.output_tokens) == (150, 100, 15)
    assert res.usage.cost_usd == pytest.approx(0.003) and res.usage.billing == "api_payg"
    first, second = api.bodies("/chat/completions")
    assert second["messages"][: len(first["messages"])] == first["messages"]  # the cached prefix never changes
    call, answer = second["messages"][-2:]
    assert call["reasoning_details"] == [{"index": 0, "type": "reasoning.text", "text": "надо", "signature": "s"}]
    assert answer["role"] == "tool" and answer["tool_call_id"] == "c1" and "2: heron" in answer["content"]
    assert first["session_id"] == "council:r:s" and api.asked[0][1]["authorization"] == f"Bearer {KEY}"


def test_opaque_reasoning_stays_in_separate_blocks():
    items = []
    merge_reasoning(items, [{"index": 0, "type": "reasoning.encrypted", "data": "a"}, {"index": 0, "type": "reasoning.encrypted", "data": "b"}])
    assert [i["data"] for i in items] == ["a", "b"]


def test_limits(api, quick):
    provider = openai(api)
    api.queue = [as_json({"error": {"message": "slow down"}}, 429, Retry_After="7"), sse(delta("stop", content="ок"))]
    events, res = turn(provider, model="m")
    assert res.content == "ок" and quick == [7.0]
    assert any(e.status == "paused_quota" for e in events)
    assert res.usage.is_estimated  # this server has counted nothing

    api.queue = [as_json({"error": {"message": "daily limit"}}, 429, Retry_After="9000")]
    _, res = turn(provider, model="m")
    assert res.quota_exceeded and not res.session_broken and quick == [7.0]  # nobody waits for two hours


def test_busy_provider_of_a_free_model_is_not_the_users_limit(api, quick):
    busy = as_json({"error": {"message": "Provider returned error", "code": 429, "metadata": {
        "raw": "m:free is temporarily rate-limited upstream.", "provider_name": "Decart", "is_byok": False,
        "limit_source": "upstream_provider_shared_pool"}}}, 429, Retry_After="5")
    api.queue = [busy, busy, busy]
    _, res = turn(openai(api), model="m:free")
    assert res.is_error and not res.quota_exceeded and not res.session_broken  # so the member is asked again next round
    assert "перегружена у провайдера Decart" in res.content and quick == [5.0, 5.0]


def test_errors_in_the_middle_of_an_answer(api, quick):
    api.queue = [sse(delta(content="нача"), {"error": {"code": 502, "message": "upstream"}}),
                 sse(delta(content="обрыв"), done=False), sse(delta("stop", content="целый"))]
    _, res = turn(openai(api), model="m")
    assert res.content == "целый" and [m["content"] for m in res.history["messages"]] == ["Что в файле?", "целый"]


@pytest.mark.parametrize("status, flag", [(401, "needs_auth"), (402, "quota_exceeded"), (400, "session_broken")])
def test_final_errors(api, status, flag):
    api.queue = [as_json({"error": {"message": f"bad {KEY}"}}, status)]
    _, res = turn(openai(api), model="m")
    assert res.is_error and getattr(res, flag) and KEY not in res.content and len(api.asked) == 1


def test_a_model_without_tools_is_asked_again_without_them(api, project):
    api.queue = [as_json({"error": {"message": "this model does not support tools"}}, 400), sse(delta("stop", content="ок"))]
    _, res = turn(openai(api), model="m", toolbox=ToolBox("r", str(project)))
    first, second = api.bodies("/chat/completions")
    assert res.content == "ок" and first["tools"] and "tools" not in second and "недоступны" in second["messages"][0]["content"]


def test_a_model_that_never_stops_calling_tools(api, project):
    api.routes["/chat/completions"] = sse(delta("tool_calls", tool_calls=[{**READ, "function": {"name": "нет_такого", "arguments": "{"}}]))
    _, res = turn(openai(api), model="m", toolbox=ToolBox("r", str(project)))
    assert res.is_error and "не остановилась" in res.content and len(api.asked) == ToolBox.max_steps + 3


def test_server_is_off():
    _, res = turn(OllamaProvider("ollama", "Ollama", "http://127.0.0.1:9", catalog=[ModelInfo("m", "m")]), model="m")
    assert res.is_error and "программа не запущена" in res.content


def test_when_a_conversation_goes_on(api, project):
    box = ToolBox("r", str(project))
    api.queue = [sse(delta("stop", content="раз")), sse(delta("stop", content="два"))]
    provider = openai(api, context=64000)
    _, res = turn(provider, model="m", toolbox=box)
    assert provider.can_resume(res.history, "m", box.specs())
    assert not provider.can_resume(res.history, "other", box.specs()) and not provider.can_resume(res.history, "m", [])
    assert not openai(api, context=400).can_resume(res.history, "m", box.specs())  # too long for it already
    _, again = turn(provider, model="m", toolbox=box, session_id=res.session_id, history=res.history, prompt="ещё", system=["другое"])
    first, second = api.bodies("/chat/completions")
    assert again.resumed and second["messages"][:2] == first["messages"] and len(second["messages"]) == 4


# ---------- Ollama ----------

def test_ollama(api, project):
    api.routes["/api/tags"] = as_json({"models": [{"name": "qwen3:8b"}]})
    api.routes["/api/show"] = as_json({"capabilities": ["completion", "tools", "thinking"], "model_info": {"qwen3.context_length": 40960}})
    provider = OllamaProvider("ollama", "Ollama", api.url)
    info = asyncio.run(provider.fetch_catalog())[0]
    assert (info.id, info.context, info.tools, info.vision, info.free) == ("qwen3:8b", 40960, True, False, True)
    provider.catalog = {info.id: info}
    api.queue = [
        ndjson({"message": {"thinking": "хм", "tool_calls": [{"function": {"name": "read_project_file", "arguments": {"path": "note.txt"}}}]}},
               {"done": True, "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 5}),
        ndjson({"message": {"content": "her"}}, {"message": {"content": "on"}},
               {"done": True, "done_reason": "stop", "prompt_eval_count": 90, "eval_count": 2}),
    ]
    _, res = turn(provider, model="qwen3:8b", effort="low", toolbox=ToolBox("r", str(project)))
    assert res.content == "heron" and res.usage.as_dict()["billing"] == "local" and res.usage.cost_usd == 0
    first, second = api.bodies("/api/chat")
    assert first["options"]["num_ctx"] == 8192 and first["think"] == "low"
    assert second["messages"][-1]["tool_name"] == "read_project_file" and second["messages"][-2]["thinking"] == "хм"

    _, res = turn(provider, model="qwen3:8b", prompt="слово " * 30000)
    assert res.is_error and res.session_broken and "не помещается" in res.content and len(api.bodies("/api/chat")) == 2


# ---------- Anthropic ----------

def claude_stream(stop, *blocks, out=20):
    yield {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [],
           "stop_reason": None, "stop_sequence": None,
           "usage": {"input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 2000, "output_tokens": 1}}}
    for i, (start, *deltas) in enumerate(blocks):
        yield {"type": "content_block_start", "index": i, "content_block": start}
        for d in deltas:
            yield {"type": "content_block_delta", "index": i, "delta": d}
        yield {"type": "content_block_stop", "index": i}
    yield {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": out}}
    yield {"type": "message_stop"}


THINK = ({"type": "thinking", "thinking": "", "signature": ""}, {"type": "signature_delta", "signature": "sig"})
CALL = ({"type": "tool_use", "id": "t1", "name": "read_project_file", "input": {}},
        {"type": "input_json_delta", "partial_json": '{"path": "no'}, {"type": "input_json_delta", "partial_json": 'te.txt"}'})
TEXT = ({"type": "text", "text": ""}, {"type": "text_delta", "text": "heron"})


@pytest.fixture
def claude(api):
    info = ModelInfo("claude-opus-5-6", "Opus", 1_000_000, 128_000, True, efforts=["low", "high"], adaptive=True, fallbacks=True)
    provider = AnthropicProvider("anthropic", "Anthropic API", api.url, catalog=[info], key=lambda: KEY)
    provider.local = False
    return provider


def test_claude_api(api, claude, project):
    api.queue = [sse(*claude_stream("tool_use", THINK, CALL), named=True), sse(*claude_stream("end_turn", TEXT), named=True)]
    _, res = turn(claude, model="claude-opus-5-6", effort="high", toolbox=ToolBox("r", str(project)))
    assert res.content == "heron" and [t.ok for t in res.tools] == [True], res.content
    first, second = api.bodies("/v1/messages")
    assert first["thinking"] == {"type": "adaptive"} and first["output_config"] == {"effort": "high"} and first["fallbacks"] == "default"
    assert [b["cache_control"]["type"] for b in first["system"]] == ["ephemeral"] * 2 and first["max_tokens"] == 64000
    assert all(t["eager_input_streaming"] for t in first["tools"]) and "server-side-fallback" in api.asked[0][1]["anthropic-beta"]
    assert second["messages"][0] == first["messages"][0]
    thinking, call = second["messages"][1]["content"]
    assert thinking["signature"] == "sig" and call["input"] == {"path": "note.txt"}
    assert "heron" in second["messages"][2]["content"][0]["content"] and not second["messages"][2]["content"][0]["is_error"]
    one = (10 * 4 + 1000 * 5 + 2000 * 0.20 + 20 * 20) / 1e6
    assert res.usage.cost_usd == pytest.approx(2 * one) and res.usage.is_estimated and res.usage.billing == "api_payg"


@pytest.mark.parametrize("stop, block, words", [("refusal", TEXT, "отказалась"), ("max_tokens", CALL, "оборвался")])
def test_claude_stops_early(api, claude, project, stop, block, words):
    api.queue = [sse(*claude_stream(stop, block), named=True)]
    _, res = turn(claude, model="claude-opus-5-6", toolbox=ToolBox("r", str(project)))
    assert res.is_error and words in res.content and not res.tools


def test_claude_errors(api, claude, quick):
    def failed(kind, status, **headers):
        return as_json({"type": "error", "error": {"type": kind, "message": "why"}}, status, **headers)

    api.queue = [failed("overloaded_error", 529), failed("rate_limit_error", 429, retry_after="3"), sse(*claude_stream("end_turn", TEXT), named=True)]
    assert turn(claude, model="claude-opus-5-6")[1].content == "heron" and quick == [2.0, 3.0]
    api.queue = [failed("authentication_error", 401)]
    assert turn(claude, model="claude-opus-5-6")[1].needs_auth
    api.queue = [failed("invalid_request_error", 400)]
    assert turn(claude, model="claude-opus-5-6")[1].session_broken


def test_claude_prices():
    assert cost("claude-haiku-4-5-20251001", 1_000_000, 0, 0, 0) == 1
    assert cost("claude-haiku-5-5", 100_000, 0, 0, 0) == pytest.approx(0.01)
    assert cost("claude-haiku-5-5", 50_000, 0, 50_001, 0) == pytest.approx((50_000 * 0.50 + 50_001 * 0.05) / 1e6)
    assert cost("claude-unknown-9", 1, 1, 1, 1) is None


# ---------- The council ----------

async def silent(_payload):
    pass


@pytest.fixture
def council(api, monkeypatch, project):
    """Нокс answers through a CLI, Люмен through a free OpenRouter model, Квант through Ollama."""
    point_openrouter_at(api, monkeypatch)
    monkeypatch.setitem(connections.PRESETS, "ollama", replace(connections.PRESETS["ollama"], base_url=api.url))
    api.routes["/api/tags"] = as_json({"models": [{"name": "qwen3:8b"}]})
    api.routes["/api/show"] = as_json({"capabilities": ["completion"], "model_info": {"q.context_length": 32768}})
    api.routes["/chat/completions"] = sse(delta("stop", content="Я за Redis"), usage(10, 5, cost=0))
    api.routes["/api/chat"] = ndjson({"message": {"content": "Я за SQLite"}}, {"done": True, "prompt_eval_count": 9, "eval_count": 3})
    asyncio.run(connections.connect("openrouter", key=KEY))
    asyncio.run(connections.connect("ollama"))
    room = storage.create_room(title="t", project_dir=str(project))
    _, second, third = room["seats"]
    storage.update_seat(room["id"], second["id"], provider_id="http_openrouter", model=FREE)
    storage.update_seat(room["id"], third["id"], provider_id="http_ollama", model="qwen3:8b")

    async def cli(req):
        yield StreamEvent("done", result=TurnResult("antigravity", content="Я за Postgres", session_id="a1", usage=Usage(1, 0, 0, 1)))

    async def nothing(*_):
        return None

    monkeypatch.setattr(REGISTRY["antigravity"], "stream", cli)
    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", nothing)
    return room["id"]


def play(room_id, rounds=1):
    orchestrator = agents.CouncilOrchestrator(silent)

    async def run():
        for _ in range(rounds):
            assert orchestrator.start_next_round(room_id)["started"]
            await orchestrator._active_tasks[room_id]

    asyncio.run(run())


def test_mixed_council_keeps_its_cached_prefix(api, council):
    storage.add_message(council, "user", "Вы", "Какая база?", round_num=1)
    play(council, 2)
    room = storage.get_room(council)
    replies = [m for m in storage.get_messages(council) if m["sender_type"] == "seat"]
    assert not any(m["is_error"] for m in replies), [m["content"] for m in replies]
    assert sorted(m["content"] for m in replies) == sorted(["Я за Postgres", "Я за Redis", "Я за SQLite"] * 2)
    assert {m["via"] for m in replies} == {"cli", "api"} and room["budget_spent_usd"] == 0

    first, second = api.bodies("/chat/completions")
    assert first["session_id"] == second["session_id"]
    assert second["messages"][: len(first["messages"])] == first["messages"]
    fresh = second["messages"][-1]["content"]
    assert "Я за SQLite" in fresh and "Я за Postgres" in fresh and "Я за Redis" not in fresh
    assert {t["function"]["name"] for t in first["tools"]} == {
        "list_project_tree", "read_project_file", "search_project_code", "web_search", "web_fetch",
        "council_search_history", "council_read_message"}
    assert "MCP" not in json.dumps(first, ensure_ascii=False) and "note.txt" in first["messages"][0]["content"]
    assert "tools" not in api.bodies("/api/chat")[0]  # this local model has none

    storage.update_room(council, web_search_enabled=False)
    play(council)
    third = api.bodies("/chat/completions")[2]
    assert {t["function"]["name"] for t in third["tools"]} == {
        "list_project_tree", "read_project_file", "search_project_code",
        "council_search_history", "council_read_message"}
    assert len(third["messages"]) == 2  # other tools, so a new conversation with everything said before


def test_a_broken_conversation_starts_again(api, council):
    storage.add_message(council, "user", "Вы", "Какая база?", round_num=1)
    play(council)
    api.routes.pop("/chat/completions")
    api.queue = [as_json({"error": {"message": "bad history"}}, 400), sse(delta("stop", content="снова тут"))]
    play(council)
    bodies = api.bodies("/chat/completions")
    assert len(bodies) == 3 and len(bodies[2]["messages"]) == 2
    assert "снова тут" in [m["content"] for m in storage.get_messages(council)]


def test_an_open_app_writes_the_verdict(user, bearer):
    room = storage.create_room(title="t")
    seat = room["seats"][1]["id"]
    storage.update_seat(room["id"], seat, provider_id="mcp_claude")
    from concurrent.futures import ThreadPoolExecutor

    headers = {**bearer, "X-Council-Agent": "claude"}
    with ThreadPoolExecutor(1) as pool:
        verdict = pool.submit(user.post, f"/api/rooms/{room['id']}/verdict", json={"seat_id": seat})
        ctx = {}
        for _ in range(20):
            ctx = user.get(f"/api/mcp/round-context?room_id={room['id']}&wait_seconds=1", headers=headers).json()
            if ctx["your_turn"]:
                break
        assert "Итоговый вердикт" in ctx["council_request"]
        posted = user.post("/api/mcp/post", headers=headers, json={"agent_id": "claude", "room_id": room["id"], "content": "Берём SQLite"})
        assert posted.json()["delivered"]
        assert verdict.result(timeout=10).json()["verdict"] == "Берём SQLite"
    assert storage.get_room(room["id"])["summary_digest"] == "Берём SQLite"
    assert not user.get(f"/api/mcp/round-context?room_id={room['id']}", headers=headers).json()["council_request"]
