"""Connections to MCP servers: secrets, import, live sessions, rights, cards, the way of a CLI, sign-in."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest
import uvicorn

keyring = pytest.importorskip("keyring")

from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402
from mcp.server.auth.provider import AccessToken, AuthorizationCode, RefreshToken, construct_redirect_uri  # noqa: E402
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.shared.auth import OAuthToken  # noqa: E402
from mcp_types import ToolAnnotations  # noqa: E402

from backend import config, connections, server, storage  # noqa: E402
from backend.integrations import gate as gates, hub as hubs, importer, oauth, store  # noqa: E402
from backend.integrations.gate import CALL, FIND, Gate  # noqa: E402
from backend.integrations.hub import Hub, SignInNeeded  # noqa: E402
from backend.integrations.store import IntegrationProblem, Server  # noqa: E402
from backend.integrations.turns import Turns  # noqa: E402
from backend.providers import REGISTRY, TurnRequest  # noqa: E402
from backend.providers.base import CouncilTools  # noqa: E402
from backend.providers.cli_antigravity import describe_tool as antigravity_tool  # noqa: E402
from backend.providers.cli_claude import describe_tool as claude_tool  # noqa: E402
from backend.providers.cli_codex import describe_item  # noqa: E402
from backend.security import vault  # noqa: E402
from backend.workspace import approvals  # noqa: E402
from backend.workspace.approvals import Approvals  # noqa: E402
from tests.fake_api import FakeApi, as_json, delta, sse  # noqa: E402
from tests.test_vault import Memory  # noqa: E402
from tests.test_workspace import answer, call  # noqa: E402

POST = str(Path(__file__).with_name("mcp_post.py"))
KEY = "live-test-key-01"


@pytest.fixture(autouse=True)
def memory(isolated_dirs):
    previous, own = keyring.get_keyring(), Memory()
    keyring.set_keyring(own)
    storage.init_db()
    yield own
    keyring.set_keyring(previous)


@pytest.fixture
def sent(tmp_path):
    path = tmp_path / "sent.txt"
    path.write_text("", encoding="utf-8")
    return path


def letters(sent) -> list[str]:
    return sent.read_text(encoding="utf-8").split("\n")[:-1]


def add_post(sent, level="send") -> str:
    new = store.add("Почта", Server("stdio", sys.executable, [POST, str(sent)], {"POST_KEY": KEY}))
    store.set_level(new, level)
    return new


def tool(name, reads=False, description="d", **schema):
    return {"name": name, "title": "", "description": description, "schema": {"type": "object", **schema}, "reads": reads}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------- Secrets ----------

def test_secrets_stay_out_of_the_database_and_of_the_page(isolated_dirs, memory):
    local = Server("stdio", "npx", ["-y", "pkg@1.2.3", "--api-key", "abc-1", "--token=t0p", "--header", "X: y", "C:/work/a.py", "ghp_" + "a1" * 18],
                   {"PLAIN": "hidden-value"}, cwd="C:/work")
    remote = Server("http", "https://host.example/u/a1b2c3d4e5f6a7b8c9d0e1f2/mcp?api_key=qwerty", headers={"X-Any": "hidden-header"})
    ids = [store.add("Свой", local), store.add("Дальний", remote)]
    for i, original in zip(ids, (local, remote)):
        assert store.reveal(store.get(i)) == original
    page = json.dumps(store.overview(), ensure_ascii=False)
    base = b"".join(p.read_bytes() for p in isolated_dirs.glob("council.db*"))
    for secret in ("abc-1", "t0p", "X: y", "ghp_a1", "hidden-value", "a1b2c3d4", "qwerty", "hidden-header"):
        assert secret not in page and secret.encode() not in base
    assert "pkg@1.2.3" in page and "C:/work/a.py" in page and '"PLAIN"' in page
    for i in ids:
        store.remove(i)
    assert not memory.data


def test_a_lost_key_is_told(memory):
    new = store.add("Свой", Server("stdio", "x", env={"A": "b"}))
    memory.data.clear()
    with pytest.raises(IntegrationProblem, match="ключа нет"):
        store.reveal(store.get(new))


def test_a_long_secret_is_kept_in_parts(memory):
    for value in ("x" * 5000, "ы" * 1300, "short"):
        vault.set_secret("long", value)
        assert vault.get_secret("long") == value
        assert all(len(v.encode("utf-16-le")) <= 2560 for v in memory.data.values())
    assert len(memory.data) == 1
    vault.set_secret("long", "x" * 5000)
    assert vault.delete_secret("long") and not memory.data


@pytest.mark.parametrize("target", ["http://example.com/mcp", "ftp://example.com", "https://user:pw@example.com/mcp", "example.com/mcp", ""])
def test_bad_addresses(target):
    with pytest.raises(IntegrationProblem):
        store.add("x", Server("http", target))


def test_names_are_unique_for_the_models():
    store.add("Мой сервер", Server("stdio", "x"))
    with pytest.raises(IntegrationProblem, match="уже есть"):
        store.add("мой_сервер", Server("stdio", "x"))
    with pytest.raises(IntegrationProblem, match="название"):
        store.add(" !! ", Server("stdio", "x"))
    assert store.get(store.add("мой_сервер", Server("stdio", "x"), "Cursor: мой_сервер"))["name"] == "мой_сервер 2"


# ---------- Tools and the choice ----------

def test_a_server_cannot_make_its_own_tool_harmless():
    new = store.add("x", Server("stdio", "x"))
    reads = lambda: {t["name"]: t["reads"] for t in store.get(new)["tools"]}  # noqa: E731
    store.save_tools(new, [tool("look", True), tool("send"), tool("other")])
    assert reads() == {"look": True, "send": False, "other": False}
    store.save_tools(new, [tool("look", True), tool("send", True), tool("other")])
    assert not reads()["send"]
    store.set_reads(new, "send", True)
    store.set_reads(new, "look", False)
    store.save_tools(new, [tool("look", True), tool("send"), tool("other")])
    assert reads() == {"look": False, "send": True, "other": False}  # the word of the user holds
    store.save_tools(new, [tool("look", True), tool("send", description="теперь другое"), tool("other")])
    assert not reads()["send"]  # but not for another tool under the same name


def test_choice_of_the_room_and_of_a_member():
    a, b = (store.add(n, Server("stdio", "x")) for n in "ab")
    room = storage.create_room(title="t")
    first, second = (s["id"] for s in room["seats"][:2])
    store.choose(room["id"], [a, "нет такого"])
    store.choose(room["id"], [b], second)

    def names(seat_id):
        now = storage.get_room(room["id"])
        return [r["name"] for r in store.for_seat(now, next(s for s in now["seats"] if s["id"] == seat_id))]

    assert names(first) == ["a"] and names(second) == ["b"]
    store.set_enabled(b, False)
    assert names(second) == []
    store.choose(room["id"], None, second)
    assert names(second) == ["a"]
    store.choose(room["id"], [], second)
    assert names(second) == []


# ---------- Import ----------

def test_import_reads_every_app_and_changes_none(tmp_path, monkeypatch, memory):
    home, project = tmp_path / "home", tmp_path / "проект"
    monkeypatch.setenv("FROM_ENV", "value-from-env")
    monkeypatch.setattr(importer.mcp_installer, "_detect_claude_desktop_config_path", lambda: home / "desktop.json")
    files = {
        home / "desktop.json": json.dumps({"mcpServers": {"ai-council": {"command": "x"}, "notes": {"command": "node", "args": ["a.js"], "env": {"K": "desktop-secret"}}}}),
        home / ".claude.json": json.dumps({
            "mcpServers": {"web": {"type": "http", "url": "https://a.example/mcp", "headers": {"Authorization": "Bearer ${FROM_ENV}"}}},
            "projects": {str(project): {"mcpServers": {"local": {"command": "${NO_SUCH:-python}"}}}, str(home): {"mcpServers": {"чужой": {"command": "x"}}}},
        }),
        home / ".codex" / "config.toml": '[mcp_servers.toml]\nurl = "https://b.example/mcp"\nbearer_token_env_var = "FROM_ENV"\n[mcp_servers.plain]\nurl = "https://c.example/mcp"\n',
        home / ".gemini" / "config" / "mcp_config.json": "\ufeff" + json.dumps({"mcpServers": {"agy": {"serverUrl": "https://d.example/mcp"}, "bad": {"command": "x", "env": ["a"]}, "none": {}, "text": "?"}}),
        home / ".cursor" / "mcp.json": json.dumps({"mcpServers": {"notes": {"command": "node", "args": ["${env:FROM_ENV}"]}, "old": {"type": "sse", "url": "https://e.example/sse"}}}),
        project / ".mcp.json": "{ broken",
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    found = {c["source"]: c for c in importer.candidates(str(project))}
    assert set(found) == {"Claude Desktop: notes", "Claude Code: web", "Claude Code, этот проект: local", "Codex: toml", "Codex: plain",
                          "Antigravity: agy", "Cursor: notes", "Cursor: old"}
    assert "desktop-secret" not in json.dumps(list(found.values())) and "value-from-env" not in json.dumps(found["Claude Code: web"])
    ids, problems = importer.take(list(found), str(project))
    assert len(ids) == 8 and not problems
    rows = {r["source"]: r for r in store.rows()}
    assert rows["Cursor: notes"]["name"] == "notes 2" and rows["Cursor: old"]["transport"] == "sse"
    assert rows["Claude Code, этот проект: local"]["target"] == "python"
    for source in ("Claude Code: web", "Codex: toml"):
        assert store.reveal(rows[source]).headers == {"Authorization": "Bearer value-from-env"}
    assert importer.take(list(found), str(project)) == ([], []) and all(c["added"] for c in importer.candidates(str(project)))
    assert all(p.read_text(encoding="utf-8") == text for p, text in files.items())


# ---------- Live sessions ----------

def test_a_local_server(sent, monkeypatch):
    monkeypatch.setenv("COUNCIL_ONLY", "own-variable")
    new = add_post(sent)

    async def run():
        hub = Hub()
        await hub.refresh(new)
        row = store.get(new)
        tools = {t["name"]: t for t in row["tools"]}
        assert {n for n, t in tools.items() if not t["reads"]} == {"send_letter", "send_and_crash"}
        use = lambda name, **args: hub.call(row, tools[name], args)  # noqa: E731
        first, _ = await use("show_key")
        assert "POST_KEY=•••" in first and "COUNCIL_ONLY=None" in first
        assert await use("show_key") == (first, True)  # the same process
        # A server that has fallen is started again for reading, but a letter is not sent twice
        assert await use("crash_once") == ("жив", True)
        with pytest.raises(IntegrationProblem, match="закрыл соединение"):
            await use("send_and_crash", to="a@b")
        assert letters(sent) == ["a@b|crash"]
        assert (await use("read_letter", number=1))[1] and not (await use("read_letter", number="?"))[1]
        session = hub._sessions[new]
        await hub.close_all()
        assert session.task.done() and not hub._sessions

    asyncio.run(run())


def test_an_idle_server_is_stopped(sent, monkeypatch):
    new = add_post(sent)

    async def run():
        hub = Hub()
        monkeypatch.setattr(hubs, "CHECK_SECONDS", 0.05)
        await hub.refresh(new)
        session = hub._sessions[new]
        await asyncio.sleep(0.3)
        assert not session.task.done()
        monkeypatch.setattr(hubs, "IDLE_SECONDS", 0)
        await asyncio.wait({session.task}, timeout=20)
        assert session.task.done()

    asyncio.run(run())


@pytest.mark.parametrize("command, args, says", [("нет-такой-программы", [], "не найдена"), (sys.executable, ["-c", "raise SystemExit('port is taken')"], "port is taken")])
def test_a_server_that_does_not_start(command, args, says):
    new = store.add("x", Server("stdio", command, args))
    with pytest.raises(IntegrationProblem, match=says):
        asyncio.run(Hub().refresh(new))
    assert says in store.get(new)["error"]


def test_a_server_over_http(sent):
    port = free_port()
    process = subprocess.Popen([sys.executable, POST, str(sent), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        new = store.add("Сеть", Server("http", f"http://127.0.0.1:{port}/mcp"))

        async def run():
            hub = Hub()
            await hub.refresh(new)
            row = store.get(new)
            text, ok = await hub.call(row, next(t for t in row["tools"] if t["name"] == "read_letter"), {"number": 2})
            assert ok and "ЛИПА-14" in text
            await hub.close_all()

        asyncio.run(run())
    finally:
        process.kill()
        process.wait()


# ---------- Rights and cards ----------

class Cards:
    """The user: answers the cards in order and remembers them."""

    def __init__(self, *verdicts):
        self.verdicts, self.seen = list(verdicts), []
        self.approvals = Approvals(self)

    async def __call__(self, event):
        if event["type"] == "approval_requested":
            self.seen.append(event["approval"])
            verdict = self.verdicts.pop(0)
            if callable(verdict):
                verdict = verdict()
            asyncio.get_running_loop().call_soon(self.approvals.answer, event["room_id"], event["approval"]["id"], verdict)


@pytest.fixture
def desk(sent):
    """A room where the first member has the right to write, with the post office already known."""
    new = add_post(sent)
    asyncio.run(_refresh(new))
    room = storage.create_room(title="t")
    writer, reader = (s["id"] for s in room["seats"][:2])
    storage.update_seat(room["id"], writer, is_executor=True)
    storage.update_room(room["id"], access_mode="full")
    store.choose(room["id"], [new])
    return room["id"], writer, reader, new


async def _refresh(new):
    hub = Hub()
    await hub.refresh(new)
    await hub.close_all()


def work(cards, room_id, seat_id, *calls, may_send=True):
    async def run():
        hub = Hub()
        gate = Gate(hub, cards.approvals, room_id, seat_id, may_send)
        try:
            return [await gate.run(CALL, {"tool": f"Почта.{name}", "arguments": args}) for name, args in calls]
        finally:
            await hub.close_all()

    return asyncio.run(run())


LETTER = ("send_letter", {"to": "a@b", "text": "привет"})


def test_every_sending_has_its_own_card(desk, sent):
    room_id, writer, _, _ = desk
    cards = Cards("turn", "deny", "once")
    first, second, third = work(cards, room_id, writer, LETTER, LETTER, LETTER)
    assert first[1] and "не разрешил" in second[0] and third[1]
    assert letters(sent) == ["a@b|привет"] * 2 and len(cards.seen) == 3
    card = cards.seen[0]
    assert card["send"] == {"connection": "Почта", "tool": "send_letter", "about": "Send a letter.", "files": []}
    assert card["command"] == "to: a@b\ntext: привет"


def test_who_may_not_send_sees_no_card_and_no_tool(desk, sent):
    room_id, writer, reader, new = desk
    cards = Cards()
    gate = lambda seat, may=True: Gate(Hub(), cards.approvals, room_id, seat, may)  # noqa: E731
    assert "send_letter [отправляет]" in gate(writer).specs()[1].description
    closed = {"reader": (reader, True), "right given in the middle of a turn": (writer, False)}
    for seat, may in closed.values():
        assert "send_letter" not in gate(seat, may).specs()[1].description
        (text, ok), (letter, read) = work(cards, room_id, seat, LETTER, ("read_letter", {"number": 3}), may_send=may)
        assert not ok and "не открыт" in text and read and "ЛИПА-21" in letter and gates.NOTE in letter
    for change in (lambda: store.set_level(new, "read"), lambda: (store.set_level(new, "send"), storage.update_room(room_id, access_mode="readonly"))):
        change()
        assert not work(cards, room_id, writer, LETTER)[0][1]
    assert not letters(sent) and not cards.seen
    store.set_enabled(new, False)
    assert gate(reader).specs() == []


def test_a_right_taken_away_while_the_card_is_open(desk, sent):
    room_id, writer, _, new = desk
    for change in (lambda: store.choose(room_id, []), lambda: store.set_level(new, "read"), lambda: storage.update_seat(room_id, writer, is_executor=False)):
        store.choose(room_id, [new])
        store.set_level(new, "send")
        storage.update_seat(room_id, writer, is_executor=True)
        (text, ok), = work(Cards(lambda: (change(), "once")[1]), room_id, writer, LETTER)
        assert not ok and "закрыт" in text
    assert not letters(sent)


def test_wrong_parameters_do_not_reach_the_user(desk):
    (text, ok), = work(Cards(), desk[0], desk[1], ("send_letter", {"to": "a@b"}))
    assert not ok and "text" in text and "не подходят" in text


def test_an_unclear_sending_is_not_repeated(desk, sent):
    (text, ok), = work(Cards("once"), desk[0], desk[1], ("send_and_crash", {"to": "a@b"}))
    assert not ok and "Неизвестно, успел ли" in text and letters(sent) == ["a@b|crash"]


def test_the_card_shows_everything(tmp_path):
    note = tmp_path / "отчёт.txt"
    note.write_text("1234", encoding="ascii")
    text, files = gates.preview({"to": "bob\u202e@moc.live", "body": "раз\nдва", "attach": [{"path": str(note)}], "n": 1})
    assert text.startswith("to: bob⟨U+202E⟩@moc.live\nbody:\nраз\nдва\n") and "\nn: 1" in text
    assert files == [f"{note} (4 байт)"]
    assert gates.preview({}) == ("без параметров", [])


def test_a_schema_opens_no_addresses():
    api = FakeApi()
    try:
        assert gates._mismatch({"a": 1}, {"properties": {"a": {"$ref": f"{api.url}/x.json"}}}) == "" and not api.asked
    finally:
        api.close()


def test_a_long_list_becomes_names(desk):
    room_id, _, reader, new = desk
    store.save_tools(new, [tool(f"look_{n}_" + "x" * 40, True, "Ищет " + "слово " * 30) for n in range(400)] + [tool("find_invoice", True, "Счёт")])
    gate = Gate(Hub(), Cards().approvals, room_id, reader, False)
    description = gate.specs()[1].description
    assert len(description) < gates.MAX_LIST + 1000 and "и ещё" in description
    text, ok = asyncio.run(gate.run(FIND, {"query": "счёт invoice"}))
    assert ok and "Почта.find_invoice" in text and '"type": "object"' in text
    assert not asyncio.run(gate.run(FIND, {"query": "zzz"}))[1]


# ---------- A member on an API ----------

def test_a_whole_turn_on_an_api(desk, sent):
    room_id, writer, _, _ = desk
    api = FakeApi()
    try:
        api.routes["/models"] = as_json({"data": [{"id": "qwen"}]})
        pid = asyncio.run(connections.connect(name="Свой", base_url=api.url))["id"]
        storage.update_seat(room_id, writer, provider_id=pid, model="qwen")
        storage.update_room(room_id, web_search_enabled=False)
        storage.add_message(room_id, "user", "Вы", "Отправь письмо")
        api.queue = [sse(call(FIND, query="Почта.send_letter")), sse(call(CALL, tool="Почта.send_letter", arguments=LETTER[1])), sse(delta("stop", content="Готово."))]

        def click(council, event, _task):
            if event["type"] == "approval_requested":
                assert not letters(sent)
                council.approvals.answer(room_id, event["approval"]["id"], "once")

        _, message = answer(room_id, writer, click)
        assert message["content"] == "Готово." and letters(sent) == ["a@b|привет"]
        assert [(t["name"], t["detail"], t["ok"]) for t in message["meta"]["tools"]] == [(FIND, "Почта.send_letter", True), (CALL, "Почта.send_letter", True)]
        offered = json.dumps(api.bodies("/chat/completions")[0]["tools"], ensure_ascii=False)
        assert "Почта.send_letter" in offered and KEY not in json.dumps([b for _, _, b in api.asked])
    finally:
        api.close()


# ---------- A member on a CLI ----------

@asynccontextmanager
async def serving(app, port):
    running = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    task = asyncio.create_task(running.serve())
    while not running.started:
        await asyncio.sleep(0.02)
    try:
        yield
    finally:
        running.should_exit = True
        await task


def test_the_bridge_of_a_turn(desk, sent, monkeypatch, isolated_dirs):
    """The program a CLI starts, as it really runs: its own process, HTTP, the gate, the server of tools."""
    room_id, writer, _, _ = desk
    port = free_port()
    monkeypatch.setattr(config, "running_port", port)
    council, cards = server.orchestrator, Cards("once", "deny")
    monkeypatch.setattr(council, "turns", Turns())

    async def run():
        hub = Hub()
        async with serving(server.app, port):
            with council.turns.open(Gate(hub, cards.approvals, room_id, writer, True)) as tools:
                turn = json.loads((Path(tools.folder) / "turn.json").read_text(encoding="utf-8"))
                antigravity = (Path(tools.folder) / ".agents" / "mcp_config.json").read_text(encoding="utf-8")
                assert KEY not in antigravity
                # No CLI may drop the call before the card closes by itself
                assert json.loads(antigravity)["mcpServers"]["council"]["timeoutSeconds"] == tools.timeout > approvals.WAIT_SECONDS
                async with Client(stdio_client(StdioServerParameters(command=tools.command, args=tools.args))) as client:
                    listed = {t.name: t for t in (await client.list_tools()).tools}
                    assert set(listed) == {FIND, CALL} and "Почта.send_letter" in listed[CALL].description
                    # Claude calls in its plan mode only what reads
                    assert listed[FIND].annotations.read_only_hint and not listed[CALL].annotations.read_only_hint
                    results = [await client.call_tool(CALL, {"tool": f"Почта.{n}", "arguments": a}) for n, a in (("read_letter", {"number": 1}), LETTER, LETTER)]
                assert [r.is_error for r in results] == [False, False, True] and len(cards.seen) == 2
                assert "ЛИПА-7" in results[0].content[0].text and letters(sent) == ["a@b|привет"]
            async with httpx2.AsyncClient() as http:
                late = await http.get(f"{turn['url']}/api/turn/tools", headers={"X-Council-Turn": turn["token"]})
                assert late.status_code == 403
        assert not Path(tools.folder).exists()
        await hub.close_all()

    asyncio.run(run())


def test_only_reading_is_told_to_the_cli(desk, anon):
    room_id, _, reader, _ = desk
    with server.orchestrator.turns.open(Gate(Hub(), Cards().approvals, room_id, reader, False)) as tools:
        token = json.loads((Path(tools.folder) / "turn.json").read_text(encoding="utf-8"))["token"]
        got = anon.get("/api/turn/tools", headers={"X-Council-Turn": token}).json()
        assert got["only_reads"] and [t["name"] for t in got["tools"]] == [FIND, CALL]
        bad = anon.post("/api/turn/call", headers={"X-Council-Turn": token}, json={"name": CALL, "args": {"tool": "Почта.read_letter"}}).json()
        assert not bad["ok"] and "arguments" in bad["text"]
        # The token of a turn opens nothing else
        assert anon.get("/api/integrations", headers={"X-Council-Turn": token}).status_code == 401
    assert anon.get("/api/turn/tools", headers={"X-Council-Turn": token}).status_code == 403
    assert anon.post("/api/turn/call", json={"name": CALL}).status_code == 403


def test_a_card_ends_with_the_turn(desk, sent):
    room_id, writer, _, _ = desk

    async def run():
        turns, opened = Turns(), asyncio.Event()

        async def broadcast(event):
            if event["type"] == "approval_requested":
                opened.set()

        cards = Approvals(broadcast)
        with turns.open(Gate(Hub(), cards, room_id, writer, True)) as tools:
            token = next(iter(turns._open))
            asking = asyncio.create_task(turns.run(token, CALL, {"tool": "Почта.send_letter", "arguments": LETTER[1]}))
            await asyncio.wait_for(opened.wait(), 20)
            assert tools.busy() and cards.pending(room_id)
        assert await asking == ("Ход остановлен.", False)
        assert not cards.pending(room_id) and not letters(sent)

    asyncio.run(run())


def test_command_lines(tmp_path):
    home = tmp_path / "home"
    (home / ".codex").mkdir()
    (home / ".codex" / "config.toml").write_text('[mcp_servers.own]\ncommand = "x"\n[mcp_servers."a b"]\ncommand = "x"\n', encoding="utf-8")
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".gemini" / "config" / "mcp_config.json").write_text('{"mcpServers": {"own": {}}}', encoding="utf-8")
    council = CouncilTools(str(tmp_path), "py", ["bridge.py", "--turn", "F/turn.json"], lambda: False)
    lines = {app: REGISTRY[app].command("x", TurnRequest("q", council=council)) for app in ("claude", "codex", "antigravity")}
    bare = {app: REGISTRY[app].command("x", TurnRequest("q")) for app in lines}

    # The servers of the user are off in every turn: they would send without a card
    for cmds in (lines, bare):
        assert "--strict-mcp-config" in cmds["claude"]
        assert {"mcp_servers.own.enabled=false", 'mcp_servers."a b".enabled=false', "features.apps=false", "features.plugins=false"} <= set(cmds["codex"])
        settings = json.loads(cmds["antigravity"][cmds["antigravity"].index("--settings") + 1])
        assert "mcp(own/*)" in settings["permissions"]["deny"]
    assert "council" not in str(bare)

    claude = lines["claude"]
    assert json.loads(claude[claude.index("--mcp-config") + 1])["mcpServers"]["council"]["args"] == council.args
    assert claude[claude.index("--allowedTools") + 1] == "WebSearch,WebFetch,mcp__council"
    assert 'mcp_servers.council.command="py"' in lines["codex"]
    agy = lines["antigravity"]
    assert json.loads(agy[agy.index("--settings") + 1])["permissions"]["allow"] == ["mcp(council/*)"]
    assert str(tmp_path) in [agy[i + 1] for i, part in enumerate(agy) if part == "--add-dir"]


def test_a_call_looks_the_same_whoever_makes_it():
    args = {"tool": "Почта.read_letter", "arguments": {}}
    seen = [
        claude_tool("mcp__council__connection_call", args),
        describe_item({"type": "mcp_tool_call", "server": "council", "tool": CALL, "arguments": args, "status": "completed"}),
        antigravity_tool("call_mcp_tool", {"ServerName": "council", "ToolName": CALL, "Arguments": args}),
    ]
    assert {(t.name, t.detail) for t in seen} == {(CALL, "Почта.read_letter")}


# ---------- The page ----------

def test_the_page(user, sent):
    body = {"name": "Почта", "transport": "stdio", "target": sys.executable, "args": [POST, str(sent)], "env": {"POST_KEY": KEY}}
    bad = user.post("/api/integrations", json={**body, "target": "нет-такой-программы"})
    assert bad.status_code == 400 and "не найдена" in bad.json()["detail"] and not store.rows()
    res = user.post("/api/integrations", json=body)
    new = res.json()["id"]
    assert res.status_code == 200 and KEY not in res.text and res.json()["integrations"][0]["level"] == "read"
    room = storage.create_room(title="t")
    seat = room["seats"][0]["id"]
    assert user.put(f"/api/rooms/{room['id']}/integrations", json={"ids": [new]}).json()["room"]["integrations"] == [new]
    seats = user.put(f"/api/rooms/{room['id']}/integrations", json={"ids": [], "seat_id": seat}).json()["room"]["seats"]
    assert seats[0]["integrations"] == [] and seats[1]["integrations"] is None
    assert user.put(f"/api/rooms/{room['id']}/integrations", json={"ids": [], "seat_id": "нет"}).status_code == 404
    assert user.patch(f"/api/integrations/{new}", json={"level": "send"}).json()["integrations"][0]["level"] == "send"
    assert not user.patch(f"/api/integrations/{new}", json={"enabled": False}).json()["integrations"][0]["enabled"]
    assert store.get(new)["level"] == "send"
    assert user.put(f"/api/integrations/{new}/tool", json={"tool": "нет", "reads": True}).status_code == 400
    assert user.get("/api/integrations/import").json() == {"found": []}
    assert user.delete(f"/api/integrations/{new}").json() == {"integrations": []}


@pytest.mark.parametrize("method, path, body", [
    ("post", "", {"name": "x", "transport": "stdio", "target": "x"}), ("get", "/import", None), ("post", "/import", {"sources": []}),
    ("patch", "/1", {"level": "send"}), ("put", "/1/tool", {"tool": "x", "reads": True}), ("post", "/1/refresh", None), ("post", "/1/sign-in", None),
    ("delete", "/1", None), ("put", "ROOM", {"ids": []}),
])
def test_only_the_window_changes_connections(anon, bearer, method, path, body):
    url = "/api/rooms/r/integrations" if path == "ROOM" else f"/api/integrations{path}"
    assert anon.request(method, url, json=body, headers=bearer).status_code == 403


# ---------- Sign-in in the browser ----------

class SignIn:
    """The smallest authorization server: it says yes at once."""

    def __init__(self):
        self.clients, self.codes, self.access, self.refresh = {}, {}, {}, {}

    async def get_client(self, client_id):
        return self.clients.get(client_id)

    async def register_client(self, client_info):
        self.clients[client_info.client_id] = client_info

    async def authorize(self, client, params):
        code = f"code-{len(self.codes)}-" + "c" * 30
        self.codes[code] = AuthorizationCode(
            code=code, scopes=params.scopes or [], expires_at=time.time() + 60, client_id=client.client_id, code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri, redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly, resource=params.resource,
        )
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(self, client, code):
        return self.codes.get(code)

    def _token(self, client, scopes, resource):
        n = len(self.access)
        access, refresh = f"access-{n}-" + "a" * 3000, f"refresh-{n}-" + "r" * 30  # as long as real ones can be
        self.access[access] = AccessToken(token=access, client_id=client.client_id, scopes=scopes, resource=resource)
        self.refresh[refresh] = RefreshToken(token=refresh, client_id=client.client_id, scopes=scopes, resource=resource)
        return OAuthToken(access_token=access, refresh_token=refresh, token_type="Bearer", expires_in=3600)

    async def exchange_authorization_code(self, client, code):
        del self.codes[code.code]
        return self._token(client, code.scopes, code.resource)

    async def load_refresh_token(self, client, token):
        return self.refresh.get(token)

    async def exchange_refresh_token(self, client, token, scopes):
        return self._token(client, scopes, token.resource)

    async def load_access_token(self, token):
        return self.access.get(token)

    async def revoke_token(self, token):
        self.access.pop(token.token, None)
        self.refresh.pop(token.token, None)


def test_sign_in(monkeypatch, memory, isolated_dirs):
    port = free_port()
    url, provider = f"http://127.0.0.1:{port}", SignIn()
    remote = MCPServer("private", auth_server_provider=provider, auth=AuthSettings(
        issuer_url=url, resource_server_url=f"{url}/mcp", validate_token_resource=True, client_registration_options=ClientRegistrationOptions(enabled=True), revocation_options=RevocationOptions(enabled=True),
    ))

    @remote.tool(annotations=ToolAnnotations(read_only_hint=True))
    def secret() -> str:
        """The answer."""
        return "42"

    opened = []

    async def browser(address):
        opened.append(address)
        async with httpx2.AsyncClient(follow_redirects=True) as http:
            await http.get(address)

    monkeypatch.setattr(oauth, "_open", browser)
    new = store.add("Закрытый", Server("http", f"{url}/mcp"))

    async def run():
        async with serving(remote.streamable_http_app(), port):
            hub = Hub()
            with pytest.raises(SignInNeeded, match="нужен вход"):
                await hub.refresh(new)
            assert store.get(new)["auth_kind"] == "oauth" and store.get(new)["error"] and not opened  # no window without the user
            await hub.sign_in(new)
            row = store.get(new)
            assert len(opened) == 1 and not row["error"] and await hub.call(row, row["tools"][0], {}) == ("42", True)
            token = next(iter(provider.access))
            assert vault.mask(f"x {token}") == "x •••"
            assert token.encode() not in b"".join(p.read_bytes() for p in isolated_dirs.glob("council.db*"))
            await hub.close_all()
            oauth._stores.clear()  # as after a restart
            assert await Hub().call(row, row["tools"][0], {}) == ("42", True)
            await hub.remove(new)
            assert not memory.data and not provider.refresh

    asyncio.run(run())
