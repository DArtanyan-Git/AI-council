"""The member with the right to write: snapshots, edits, commands with approval, a whole turn in a room."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from dataclasses import replace

import pytest

keyring = pytest.importorskip("keyring")

from backend import agents, config, connections, server, storage  # noqa: E402
from backend.providers.base import Usage  # noqa: E402
from backend.providers.http_common import HttpProvider, ModelInfo  # noqa: E402
from backend.providers.local_tools import OVER_LIMIT, ToolBox  # noqa: E402
from backend.workspace import approvals, commands, snapshots  # noqa: E402
from backend.workspace.commands import reason_to_ask  # noqa: E402
from backend.workspace.snapshots import SnapshotError, Snapshots  # noqa: E402
from backend.workspace.tools import WorkspaceTools  # noqa: E402
from tests.fake_api import FakeApi, as_json, delta, sse  # noqa: E402
from tests.test_vault import Memory  # noqa: E402

PY = f'"{sys.executable}"'.replace("\\", "/")


@pytest.fixture(autouse=True)
def base(isolated_dirs):
    previous = keyring.get_keyring()
    keyring.set_keyring(Memory())
    storage.init_db()
    yield
    keyring.set_keyring(previous)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "мой проект"
    root.mkdir()
    (root / "calc.py").write_bytes(b"def add(a, b):\n    return a - b\n")
    (root / "win.txt").write_bytes("раз\r\nдва\r\n".encode())
    (root / ".env").write_text("TOKEN=heron", encoding="utf-8")
    (root / ".gitignore").write_text("private/\n", encoding="utf-8")
    (root / "private").mkdir()
    (root / "private" / "a.txt").write_text("x", encoding="utf-8")
    return root


class User:
    """Answers the cards in order and remembers them."""

    def __init__(self, *verdicts):
        self.verdicts, self.asked = list(verdicts), []

    async def __call__(self, command, reason):
        self.asked.append((command, reason))
        return self.verdicts.pop(0)


def tools(project, *verdicts) -> WorkspaceTools:
    return WorkspaceTools("r", str(project), [], None, Snapshots(str(project)).take(), User(*verdicts))


def use(box, name, **args) -> tuple[str, bool]:
    text, tool = asyncio.run(box.run(name, args))
    return text, tool.ok


# ---------- Snapshots ----------

def test_a_snapshot_sees_every_change_and_leaves_the_project_alone(project):
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    own = sorted(p.name for p in (project / ".git").rglob("*"))
    shots = Snapshots(str(project))
    before = shots.take()
    assert shots.take() == before and shots.changes(before, before) == []
    (project / "calc.py").write_bytes(b"def add(a, b):\n    return a + b\n")
    (project / "win.txt").unlink()
    (project / "новый.txt").write_text("текст\n", encoding="utf-8")
    (project / ".env").write_text("TOKEN=other", encoding="utf-8")
    (project / "private" / "a.txt").write_text("y", encoding="utf-8")
    after = shots.take()
    files = {f["path"]: (f["status"], f["added"], f["removed"]) for f in shots.changes(before, after)}
    assert files == {"calc.py": ("M", 1, 1), "win.txt": ("D", 0, 2), "новый.txt": ("A", 1, 0)}
    patch = shots.patch(before, after)
    assert "+    return a + b" in patch and "+текст" in patch and "TOKEN" not in patch
    assert sorted(p.name for p in (project / ".git").rglob("*")) == own
    assert shots.git_dir.is_relative_to(config.data_dir())


def test_a_snapshot_says_why_it_is_impossible(project, monkeypatch):
    with monkeypatch.context() as small, pytest.raises(SnapshotError, match="слишком большая"):
        small.setattr(snapshots, "MAX_FILES", 1)
        Snapshots(str(project)).take()
    (project.parent / "data_dir" / "snapshots").rename(project.parent / "old")
    monkeypatch.setattr(snapshots, "find_git", lambda: "")
    with pytest.raises(SnapshotError, match="Нужен Git"):
        Snapshots(str(project)).take()


# ---------- Edits ----------

def test_edits(project):
    box = tools(project)
    assert use(box, "edit_file", path="calc.py", old_text="a - b", new_text="a + b") == ("Готово: calc.py, замен: 1, первая в строке 2.", True)
    text, ok = use(box, "edit_file", path="calc.py", old_text="    return a  + b", new_text="")
    assert not ok and "Похожее место, со строки 2" in text and "return a + b" in text
    text, ok = use(box, "edit_file", path="calc.py", old_text="a", new_text="z")
    assert not ok and "replace_all" in text
    assert use(box, "edit_file", path="win.txt", old_text="раз\nдва", new_text="раз\nтри", replace_all="true")[1]
    assert (project / "win.txt").read_bytes() == "раз\r\nтри\r\n".encode()  # line ends stay as they were
    assert use(box, "write_file", path="src/new/a.py", content="x = 1\n")[1]
    assert (project / "src/new/a.py").read_bytes() == b"x = 1\n"
    assert use(box, "find_files", pattern="src/**/*.py") == ("src/new/a.py", True)
    shown, _ = use(box, "show_changes")
    assert "+    return a + b" in shown and "src/new/a.py" in shown


def test_an_unread_file_is_not_overwritten(project):
    box = tools(project)
    text, ok = use(box, "write_file", path="calc.py", content="")
    assert not ok and "Сначала прочитай" in text
    use(box, "read_project_file", path="calc.py")
    assert use(box, "write_file", path="calc.py", content="")[1] and (project / "calc.py").read_text() == ""


@pytest.mark.parametrize("path", ["../x.txt", ".env", ".git/hooks/pre-commit", "private/a.txt", ".gitignore", ".", "calc.py::$DATA"])
def test_places_closed_for_writing(project, path):
    (project / ".git").mkdir()
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    box = tools(project)
    patch = f"--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n+x\n"
    results = [use(box, "write_file", path=path, content="x"), use(box, "apply_patch", patch=patch)]
    if sys.platform == "win32" or "$" not in path:  # elsewhere it is an ordinary name
        assert not any(ok for _, ok in results), results
        assert {p: p.read_bytes() for p in project.rglob("*") if p.is_file()} == before
    assert not (project.parent / "x.txt").exists()


def test_git_settings_are_not_readable(project):
    (project / ".git").mkdir()
    (project / ".git" / "config").write_text("url = https://user:pass@host", encoding="utf-8")
    text, ok = use(ToolBox("r", str(project)), "read_project_file", path=".git/config")
    assert not ok and "pass" not in text


def test_patch(project):
    box = tools(project)
    good = "--- a/calc.py\n+++ b/calc.py\n@@ -1,9 +1,9 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n--- /dev/null\n+++ b/t.py\n@@ -0,0 +1 @@\n+x = 1\n"
    text, ok = use(box, "apply_patch", patch=good)  # models count lines badly, so the wrong numbers in @@ are forgiven
    assert ok and text == "Применено: calc.py, t.py"
    assert (project / "calc.py").read_text() == "def add(a, b):\n    return a + b\n" and (project / "t.py").read_text() == "x = 1\n"
    assert not use(box, "apply_patch", patch=good)[1]
    assert not use(box, "apply_patch", patch="diff --git a/l b/l\nnew file mode 120000\n--- /dev/null\n+++ b/l\n@@ -0,0 +1 @@\n+/etc\n")[1]
    assert not use(box, "apply_patch", patch="просто текст")[1]
    assert use(box, "apply_patch", patch="--- a/win.txt\n+++ b/win.txt\n@@ -1,2 +1,2 @@\n раз\n-два\n+три\n")[1]
    assert (project / "win.txt").read_bytes() == "раз\r\nтри\r\n".encode()
    no_prefix = "--- calc.py\n+++ calc.py\n@@ -2 +2,2 @@\n     return a + b\n+-- x\n"
    assert use(box, "apply_patch", patch=no_prefix) == ("Применено: calc.py", True)
    assert use(box, "apply_patch", patch="diff --git a/t.py b/u.py\nsimilarity index 100%\nrename from t.py\nrename to u.py\n")[1]
    assert (project / "u.py").exists() and not (project / "t.py").exists()


@pytest.mark.parametrize("header", ['"a/\\056env"', "x/.env", "a/./.env", "a/x/../.env"])
def test_a_patch_cannot_hide_its_target(project, header):
    box = tools(project)
    for patch in (f"--- {header}\n+++ {header}\n@@ -1 +1 @@\n-TOKEN=heron\n\\ No newline at end of file\n+x\n",
                  "diff --git a/.env b/open.txt\ncopy from .env\ncopy to open.txt\n",
                  "diff --git a/.env b/open.txt\nrename from .env\nrename to open.txt\n"):
        assert not use(box, "apply_patch", patch=patch)[1]
    assert (project / ".env").read_text() == "TOKEN=heron" and not (project / "open.txt").exists()


# ---------- Commands ----------

def test_a_command_waits_for_the_user(project, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "heron")
    box = tools(project, "deny", "once", "turn", "deny")
    text, ok = use(box, "run_command", command="echo раз")
    assert not ok and "не разрешил" in text
    text, ok = use(box, "run_command", command="echo два; echo беда >&2; echo \"[$SOME_API_KEY]\"; exit 3")
    assert ok and text.startswith("Код выхода: 3") and "два" in text and "беда" in text and "heron" not in text
    assert use(box, "run_command", command="echo три")[1] and use(box, "run_command", command="echo четыре")[1]
    assert not use(box, "run_command", command="git push origin main")[1]  # asks although the rest is allowed
    assert [c for c, _ in box.approve.asked] == ["echo раз", box.approve.asked[1][0], "echo три", "git push origin main"]
    assert "наружу" in box.approve.asked[-1][1]


def test_a_command_is_stopped_with_everything_it_started(project):
    box = tools(project, "turn")
    mark = project / "alive.txt"
    child = f"import time; time.sleep(4); open('alive.txt', 'w').close()"
    started = time.monotonic()
    text, _ = use(box, "run_command", command=f'{PY} -c "{child}"', timeout_seconds=1)
    assert "не уложилась в 1 с" in text
    text, _ = use(box, "run_command", command=f'{PY} -c "{child}" & echo ушёл')  # left in the background
    assert "ушёл" in text and time.monotonic() - started < 6
    time.sleep(4)
    assert not mark.exists()


def test_a_long_output_keeps_its_end(project):
    box = tools(project, "once")
    text, _ = use(box, "run_command", command=f'{PY} -c "print(\'x\' * 50000); print(\'итог\')"')
    assert len(text) < commands.MAX_OUTPUT + 200 and text.endswith("итог") and "пропущено" in text


@pytest.mark.parametrize("command, asks", [
    ("git push", True), ("git -C . push --force", True), ("npm publish", True), ("rm -rf build", True), ("cat .env", True), ("git reset --hard", True),
    ("curl https://a.org", True), ("Remove-Item x -Recurse", True), ("sudo make", True), ("cd a && gh pr create", True), ("find . -delete", True),
    ("pytest -q", False), ("npm run build", False), ("npm run format", False), ("git status && git diff", False), ("git add -A && git commit -m x", False),
    ("cat .env.example", False), ("python app.py", False), ("cargo test", False), ("node --test", False),
])
def test_commands_that_ask_every_time(command, asks):
    assert bool(reason_to_ask(command)) is asks


# ---------- A turn in a room ----------

def call(name, **args):
    return delta("tool_calls", tool_calls=[{"index": 0, "id": name, "function": {"name": name, "arguments": json.dumps(args)}}])


@pytest.fixture
def room(project):
    api = FakeApi()
    api.routes["/models"] = as_json({"data": [{"id": "qwen"}]})
    pid = asyncio.run(connections.connect(name="Свой", base_url=api.url))["id"]
    r = storage.create_room(title="t", project_dir=str(project))
    seat = r["seats"][0]["id"]
    storage.update_seat(r["id"], seat, provider_id=pid, model="qwen", is_executor=True)
    storage.update_room(r["id"], access_mode="full", web_search_enabled=False)
    storage.add_message(r["id"], "user", "Вы", "Почини add")
    yield api, r["id"], seat
    api.close()


def answer(room_id, seat, on_event=None):
    seen = []

    async def run():
        async def broadcast(event):
            seen.append(event)
            if on_event:
                on_event(council, event, task)

        council = agents.CouncilOrchestrator(broadcast)
        task = asyncio.create_task(council._invoke_and_save(room_id, storage.get_room(room_id), seat, storage.get_messages(room_id), 1))
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.gather(*council._background, return_exceptions=True)

    asyncio.run(run())
    return seen, (storage.get_messages(room_id) or [None])[-1]


def test_an_api_member_edits_tests_and_shows_the_diff(room, project, user):
    api, rid, seat = room
    api.queue = [
        sse(call("set_plan", steps="[>] исправить\n[ ] проверить")), sse(call("edit_file", path="calc.py", old_text="a - b", new_text="a + b")),
        sse(call("run_command", command=f'{PY} -c "from calc import add; print(add(2, 2))"')), sse(delta("stop", content="Исправлено, 2 + 2 = 4.")),
    ]

    def click(council, event, _task):
        if event["type"] == "approval_requested":
            card = event["approval"]
            assert council.approvals.pending(rid) == [card] and card["folder"] == str(project) and "calc" in card["command"]
            assert not council.approvals.answer("другая", card["id"], "once") and council.approvals.answer(rid, card["id"], "once")

    seen, message = answer(rid, seat, click)
    assert message["content"] == "Исправлено, 2 + 2 = 4." and not message["is_error"]
    asked = api.bodies("/chat/completions")
    assert "Право записи в папку проекта сейчас у тебя" in asked[0]["messages"][0]["content"] and "только для чтения" not in asked[0]["messages"][0]["content"]
    assert "Код выхода: 0\n4" in asked[-1]["messages"][-1]["content"]
    assert message["meta"]["plan"] == ["[>] исправить", "[ ] проверить"]
    files = [f for f in message["meta"]["changes"]["files"] if "__pycache__" not in f["path"]]
    assert files == [{"path": "calc.py", "status": "M", "added": 1, "removed": 1}]
    assert [e["type"] for e in seen if e["type"].startswith("approval")] == ["approval_requested", "approval_closed"]
    res = user.get(f"/api/rooms/{rid}/messages/{message['id']}/diff")
    assert res.status_code == 200 and "+    return a + b" in res.json()["patch"]
    assert user.get(f"/api/rooms/{rid}/messages/{message['id'] - 1}/diff").status_code == 404
    assert "[Изменённые файлы: calc.py (+1 −1)" in agents._format_messages_block([message])


def test_a_stopped_turn_reports_what_it_has_changed(room, project):
    api, rid, seat = room
    api.queue = [sse(call("edit_file", path="calc.py", old_text="a - b", new_text="a + b")), sse(call("run_command", command="echo x"))]
    seen, message = answer(rid, seat, lambda council, event, task: event["type"] == "approval_requested" and task.cancel())
    assert message["is_error"] and "остановлен" in message["content"] and message["meta"]["changes"]["files"][0]["path"] == "calc.py"
    assert seen[-1]["type"] == "project_files_maybe_changed" and "approval_closed" in [e["type"] for e in seen]


def test_stop_ends_a_running_command(room, project):
    api, rid, seat = room
    code = "import time; print('пошло', flush=True); time.sleep(3); open('alive.txt', 'w').close()"
    api.queue = [sse(call("run_command", command=f'{PY} -c "{code}"'))]

    def watch(council, event, task):
        if event["type"] == "approval_requested":
            asyncio.get_running_loop().call_later(0.8, council.approvals.answer, rid, event["approval"]["id"], "once")
        elif event.get("detail", "").endswith("› пошло"):  # the output is shown while the command runs
            task.cancel()

    started = time.monotonic()
    seen, last = answer(rid, seat, watch)
    assert time.monotonic() - started < 3.5 and last["sender"] == "user"  # nothing was changed, so nothing to report
    time.sleep(3)
    assert not (project / "alive.txt").exists() and any("ждёт вашего разрешения" in e.get("detail", "") for e in seen)


def test_a_deleted_room_gets_no_report(room):
    api, rid, seat = room
    api.queue = [sse(call("edit_file", path="calc.py", old_text="a - b", new_text="a + b")), sse(call("run_command", command="echo x"))]

    def delete(_council, event, task):
        if event["type"] == "approval_requested":
            task.cancel()
            storage.delete_room(rid)

    seen, last = answer(rid, seat, delete)
    assert last is None and "message_created" not in [e["type"] for e in seen]


def test_nothing_is_written_without_a_snapshot(room, project, monkeypatch):
    api, rid, seat = room
    monkeypatch.setattr(snapshots, "find_git", lambda: "")
    _, message = answer(rid, seat)
    assert message["is_error"] and "Нужен Git" in message["content"] and not api.bodies("/chat/completions")


def test_only_reading_without_the_right(room):
    api, rid, seat = room
    storage.update_room(rid, access_mode="readonly")
    api.queue = [sse(delta("stop", content="ок"))]
    _, message = answer(rid, seat)
    names = [t["function"]["name"] for t in api.bodies("/chat/completions")[0]["tools"]]
    assert "edit_file" not in names and "run_command" not in names and message["meta"]["changes"] is None


def test_the_limit_of_a_turn(room, monkeypatch):
    api, rid, seat = room
    monkeypatch.setattr(WorkspaceTools, "max_steps", 1)
    api.queue = [sse(call("show_changes")), sse(call("show_changes")), sse(delta("stop", content="Не доделал."))]
    _, message = answer(rid, seat)
    last = api.bodies("/chat/completions")[-1]["messages"]
    assert last[-1]["content"] == OVER_LIMIT and last[-3]["content"] == "Изменений нет." and message["content"] == "Не доделал."


# ---------- Cards ----------

def test_silence_means_no(monkeypatch):
    monkeypatch.setattr(approvals, "WAIT_SECONDS", 0.01)

    async def quiet(_event):
        pass

    assert asyncio.run(approvals.Approvals(quiet).ask("r", "s", "d", "echo", "")) == "deny"


def test_only_a_window_may_answer(user, bearer, monkeypatch):
    async def run(headers):
        cards = server.orchestrator.approvals
        asking = asyncio.create_task(cards.ask("r", "s", "d", "git push", "Отправит данные наружу"))
        await asyncio.sleep(0)
        url = f"/api/rooms/r/approvals/{cards.pending('r')[0]['id']}"
        status = (await asyncio.to_thread(user.post, url, json={"verdict": "turn"}, headers=headers)).status_code
        if status != 200:
            asking.cancel()
        return status, (await asyncio.gather(asking, return_exceptions=True))[0]

    assert asyncio.run(run(bearer))[0] == 403
    assert user.post("/api/rooms/r/approvals/нет", json={"verdict": "once"}).status_code == 404


def test_a_model_without_tools_says_that_it_cannot_write(room, monkeypatch):
    api, rid, seat = room
    can = HttpProvider.capabilities
    monkeypatch.setattr(HttpProvider, "capabilities", lambda self, model: replace(can(self, model), supports_tools=False))
    _, message = answer(rid, seat)
    assert message["is_error"] and "не умеет пользоваться инструментами" in message["content"] and not api.bodies("/chat/completions")


def test_the_budget_of_the_room_ends_the_turn(room):
    api, rid, seat = room
    r = storage.get_room(rid)
    council = agents.CouncilOrchestrator(None)
    make = lambda limit: council._toolbox({**r, "budget_limit_usd": limit, "budget_spent_usd": 0.4}, connections.resolve(r["seats"][0]["provider_id"]), "qwen", r["seats"][0], "tree")
    assert make(None).max_usd is None and make(1).max_usd == pytest.approx(0.6) and make(0.1).max_usd == 0
    over = lambda box, cost: HttpProvider._over_limit(box, ModelInfo("m", "m"), {"system": [], "tools": [], "messages": []}, Usage(billing="api_payg", cost_usd=cost), 1, 0)
    assert over(make(1), 0.7) and not over(make(1), 0.5) and not over(make(None), 5)
