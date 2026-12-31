"""The character: its settings, what it does by itself, tools for models, the attached app, packs and the built-in model."""

import asyncio
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend import character_tools, desktop_processes, mcp_installer, server, storage
from backend.assistant_core import (
    apps,
    awareness, character, commands, companion, computer, control, dialog, hands, local_brain, overlay, packs, toolbox,
)
from backend.providers.http_common import Reply, ToolCall


async def yes(_title, _details):
    return True


async def quiet(_piece):
    pass


async def no(_title, _details):
    return False


@pytest.fixture
def events(monkeypatch):
    seen = []

    async def listen(event):
        seen.append(event)

    monkeypatch.setattr(server.ws_manager, "listeners", [*server.ws_manager.listeners, listen])
    return seen


@pytest.fixture
def rounds(monkeypatch):
    asked = []

    def start(room_id, user_text="", **_):
        asked.append((room_id, user_text))
        return {"started": True, "round": 1}

    monkeypatch.setattr(server.orchestrator, "start_next_round", start)
    return asked


# ---------- Settings ----------

def test_character_settings_are_checked_saved_and_announced(user, events):
    first = user.get("/api/assistant/character").json()
    assert first["settings"]["wakeName"] is True and {t["id"] for t in first["targets"]} == set(companion.TARGETS)
    saved = user.put("/api/assistant/character", json={"voiceId": "vosk-male_0", "size": "large", "opacity": 5}).json()["settings"]
    assert (saved["voiceId"], saved["size"], saved["opacity"]) == ("vosk-male_0", "large", 30)
    assert events[-1]["type"] == "character_settings" and events[-1]["settings"]["size"] == "large"
    assert "мужском роде" in character.manner()
    for wrong in ({"size": "huge"}, {"nothing": 1}, {"talkHotkey": "Y"}):
        assert user.put("/api/assistant/character", json=wrong).status_code == 400


def test_the_character_and_the_voice_change_together(user, monkeypatch):
    monkeypatch.setattr(character.packs, "find", lambda _pack: "here")
    put = lambda **changes: user.put("/api/assistant/character", json=changes).json()["settings"]  # noqa: E731
    now = lambda s: (s["characterId"], s["voiceId"], s["voiceIdEn"])  # noqa: E731
    assert now(put(characterId="ignis")) == ("ignis", "vosk-male_1", "en_US-john")
    assert "мужском роде" in character.manner() and commands.voiced("Открыла.") == "Открыл."
    assert now(put(voiceId="vosk-male_0")) == ("ignis", "vosk-male_0", "en_US-john")
    assert now(put(voiceId="vosk-female_2")) == ("ywon", "vosk-female_2", "en_US-ljspeech")
    assert now(put(characterId="ignis")) == ("ignis", "vosk-male_0", "en_US-john")  # chosen by hand before
    assert now(put(characterId="ywon")) == ("ywon", "vosk-female_2", "en_US-ljspeech")
    assert now(put(voiceIdEn="en_US-joe")) == ("ignis", "vosk-male_0", "en_US-joe")
    # a voice that is not downloaded gives way to one that can speak
    monkeypatch.setattr(character.packs, "find", lambda pack: "supertonic" in pack)
    assert now(put(characterId="ywon")) == ("ywon", "supertonic-ru-f1", "supertonic-en-f1")


def test_a_mans_voice_of_the_last_version_brings_the_man(user):
    storage.set_setting(character.KEY, json.dumps({"voiceId": "vosk-male_0"}))
    s = character.get_settings()
    assert (s["characterId"], s["voiceId"], s["voiceIdEn"]) == ("ignis", "vosk-male_0", "en_US-john")


def test_the_character_is_changed_by_a_phrase(user):
    for phrase, who in {"смени персонажа на мужского": "ignis", "говори женским голосом": "ywon", "переключи голос на мужской": "ignis",
                        "Ювон, стань девушкой": "ywon", "switch to the male voice": "ignis", "switch to the female voice": "ywon"}.items():
        assert asyncio.run(commands.council(phrase)), phrase
        assert character.get_settings()["characterId"] == who, phrase
    assert not commands._WHO.fullmatch("смени голос") and not commands._WHO.fullmatch("сделай мужской портрет")


def test_first_settings_come_from_the_overlay_of_the_last_version(isolated_dirs):
    storage.init_db()
    (isolated_dirs / "youWon").mkdir()
    (isolated_dirs / "youWon" / "view.json").write_text(json.dumps({"mode": "reactor", "size": "small", "characterId": "x"}))
    assert (character.get_settings()["mode"], character.get_settings()["size"]) == ("reactor", "small")


def test_desktop_settings_and_state(user):
    assert user.get("/api/desktop/settings").json() == {"close_to_tray": True}
    user.put("/api/desktop/settings", json={"close_to_tray": False})
    state = user.get("/api/desktop/state").json()
    assert state["close_to_tray"] is False and state["attached"] is False and state["remote_active"] is False


# ---------- Attached to an app ----------

def test_attaching_connects_the_app_and_leaves_a_note_for_its_bridge(user, isolated_dirs, tmp_path):
    (tmp_path / "home" / ".cursor").mkdir()
    done = user.post("/api/assistant/attach", json={"target": "cursor"}).json()
    assert done["permissions"]["target_mode"] == "cursor" and "Cursor" in done["message"]
    entry = json.loads((tmp_path / "home" / ".cursor" / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["ai-council"]
    assert entry["args"][1:3] == ["--agent", "cursor"]
    link = json.loads((isolated_dirs / "companion.json").read_text(encoding="utf-8"))
    assert link["agent"] == "cursor" and "--companion" in link["command"] and str(isolated_dirs) in link["command"]
    user.post("/api/assistant/attach", json={"target": "ai_council"})
    assert not (isolated_dirs / "companion.json").exists()
    assert user.post("/api/assistant/attach", json={"target": "word"}).status_code == 400


def test_installer_keeps_the_other_servers_and_refuses_a_file_it_does_not_understand(tmp_path):
    path = mcp_installer._all_paths()["vscode"]
    assert path.is_relative_to(tmp_path), "never the real settings"
    path.parent.mkdir(parents=True)
    path.write_text('{"servers": {"mine": {"command": "x"}}, "inputs": []}')
    assert mcp_installer.install_mcp_for_app("vscode")["ok"]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data["servers"]) == {"mine", "ai-council"} and data["inputs"] == []
    assert mcp_installer.get_mcp_setup_status()["apps"]["vscode"]["installed"]
    mcp_installer.uninstall_mcp_for_app("vscode")
    assert set(json.loads(path.read_text(encoding="utf-8"))["servers"]) == {"mine"}
    path.write_text("{ // a comment\n}")
    assert not mcp_installer.install_mcp_for_app("vscode")["ok"] and path.read_text().startswith("{ // a comment")


def test_presence_needs_a_visible_window_or_a_terminal(monkeypatch):
    """Pids: 10 the Claude app, 11 its bridge, 20 a terminal, 21 the Claude CLI in it, 22 its bridge."""
    table = {10: (1, "claude.exe"), 11: (10, "pythonw.exe"), 20: (1, "wezterm.exe"), 21: (20, "claude-cli.exe"), 22: (21, "pythonw.exe"), 30: (1, "code.exe")}
    windows: set[int] = set()
    monkeypatch.setattr(desktop_processes, "WIN", True)
    monkeypatch.setattr(desktop_processes, "processes", lambda: dict(table))
    monkeypatch.setattr(desktop_processes, "window_pids", lambda: set(windows))
    p = companion.Presence()

    def alive(agent):
        p._seen = (-1e9, {}, set())
        return p.alive(agent)

    assert not alive("claude")
    p.ping("claude", 11)
    assert p.bridged("claude") and not alive("claude")  # Claude hides in the tray: the character goes with it
    windows.add(10)
    assert alive("claude") and not alive("codex")
    windows.clear()
    p.ping("claude", 22)
    assert not alive("claude")
    windows.add(20)
    assert alive("claude")  # the CLI is as visible as its terminal
    del table[22], table[21]
    assert not alive("claude")  # killed without a word: its last report does not keep the character
    windows.add(30)
    assert alive("vscode")


def test_presence_and_agent_calls_are_only_for_helpers_of_the_attached_app(user, bearer, monkeypatch):
    ping = {"agent": "claude", "pid": 1}
    assert user.post("/api/desktop/presence", json=ping).status_code == 403
    assert user.post("/api/desktop/presence", json=ping, headers=bearer).status_code == 200
    call = {"agent": "claude", "name": "council_overview"}
    assert user.post("/api/desktop/agent-call", json=call, headers=bearer).status_code == 403
    computer.set_permissions({"target_mode": "claude"})
    assert user.post("/api/desktop/agent-call", json=call).status_code == 403
    answer = user.post("/api/desktop/agent-call", json=call, headers=bearer).json()
    assert answer["ok"] and "Комнаты:" in answer["text"]
    # The switches of the user hold for the agent too
    computer.set_permissions({"app_control": False})
    assert not user.post("/api/desktop/agent-call", json=call, headers=bearer).json()["ok"]


def test_agent_asks_and_the_next_phrase_of_the_user_is_the_answer(user, events):
    computer.set_permissions({"target_mode": "claude"})

    async def talk():
        asking = asyncio.create_task(dialog.ask("claude", "Какой цвет?", 5))
        while not dialog._expected:
            await asyncio.sleep(0.01)
        delivered = await dialog.turn("", "", "Синий", True)
        return await asking, delivered

    answer, delivered = asyncio.run(talk())
    assert answer == "Синий" and delivered["command"] == "delivered"
    assert [(e["command"], e["on"]) for e in events if e["type"] == "desktop_command"] == [("listen", True), ("listen", False)]


def test_bridge_starts_the_character_once_per_opening_of_the_app(monkeypatch, isolated_dirs):
    import mcp_bridge

    (isolated_dirs / "companion.json").write_text(json.dumps({"agent": "claude", "command": ["run"]}))
    monkeypatch.setattr(mcp_bridge, "AGENT_ID", "claude")
    monkeypatch.setattr(mcp_bridge, "_server_runs", lambda: False)
    seen = iter([True, True, False, True])
    launched = []
    monkeypatch.setattr(desktop_processes, "host_visible", lambda: next(seen))
    monkeypatch.setattr(mcp_bridge, "_launch", launched.append)

    class Stop(BaseException):
        pass

    ticks = iter(range(4))

    def sleep(_):
        if next(ticks) == 3:
            raise Stop

    monkeypatch.setattr(mcp_bridge.time, "sleep", sleep)
    with pytest.raises(Stop):
        mcp_bridge.keep_character()
    assert launched == [["run"], ["run"]]
    monkeypatch.setattr(mcp_bridge, "AGENT_ID", "codex")
    assert mcp_bridge._link() is None


# ---------- By itself ----------

@pytest.mark.parametrize("phrase", [
    "Ювон, начни обсуждение на тему: какую базу выбрать", "обсуди с советом какую базу выбрать", "Спроси у совета: какую базу выбрать",
])
def test_starts_a_discussion_without_a_model(user, rounds, phrase):
    done = user.post("/api/assistant/chat", json={"message": phrase}).json()
    assert done["zero_tokens"] and "обсуждает" in done["reply"]
    room_id, _ = rounds[0]
    assert "какую базу выбрать" in storage.get_messages(room_id)[-1]["content"]


def test_opens_sections_and_hides_the_window(user, events, monkeypatch):
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    for phrase, section in {"открой настройки голоса": "settings:voice", "Ювон, покажи раздел память": "settings:memory", "открой доктора": "settings:doctor",
                            "открой консилиум": "council", "Открой AI Council": "council", "open settings voice": "settings:voice", "открой главное окно": "council"}.items():
        assert user.post("/api/assistant/chat", json={"message": phrase}).json()["zero_tokens"], phrase
        assert events and [e for e in events if e.get("command") == "open"][-1]["section"] == section, phrase
    assert len(opened) == 7 and "next=/?open=settings%3Avoice" in opened[0]
    user.post("/api/assistant/chat", json={"message": "сверни приложение в трей"})
    assert [e for e in events if e.get("command") == "hide_main"]


def test_common_settings_do_not_wait_for_a_model(user):
    for phrase, key, value in (("Ювон, поставь светлую тему", "theme", "light"), ("включи тёмную тему", "theme", "dark"),
                               ("переключи на английский язык", "lang", "en"), ("включи русский язык", "lang", "ru")):
        assert user.post("/api/assistant/chat", json={"message": phrase}).json()["zero_tokens"], phrase
        assert user.get("/api/ui/prefs").json()[key] == value, phrase
    for phrase in ("Ювон, сверни в реактор", "сверни в реактор", "стань реактором"):
        character.set_settings({"mode": "character"})
        user.post("/api/assistant/chat", json={"message": phrase})
        assert character.get_settings()["mode"] == "reactor", phrase
    user.post("/api/assistant/chat", json={"message": "не сворачивай в трей"})
    assert control.desktop_settings()["close_to_tray"] is False
    user.post("/api/assistant/chat", json={"message": "сворачивай приложение в трей"})
    assert control.desktop_settings()["close_to_tray"] is True


def test_open_windows_are_told_without_a_model(monkeypatch):
    storage.init_db()
    monkeypatch.setattr(hands, "available", lambda: True)
    monkeypatch.setattr(hands, "check", lambda *_: None)

    async def call(op, **_):
        assert op == "match"
        return [{"title": "Документ — Word"}, {"title": " "}, {"title": "Почта"}]

    monkeypatch.setattr(hands.helper, "call", call)
    for phrase in ("Какие окна сейчас открыты?", "Ювон, что у меня открыто", "какие программы запущены"):
        assert asyncio.run(commands.pc(phrase, yes))["message"] == "Открыто: Документ — Word; Почта.", phrase


def test_a_conversation_is_not_taken_for_a_command():
    storage.init_db()
    for phrase in ("Расскажи про настройки камеры", "что такое консилиум врачей", "открой ютуб", "как начать обсуждение", "покажи работу Малевича", "поставь светлую музыку", "сделай английский перевод"):
        assert asyncio.run(commands.council(phrase)) is None, phrase


def test_a_task_for_an_ai_app_is_understood(user):
    computer.set_permissions({"target_mode": "codex"})
    for phrase, expected in {
        "Ювон, дай задачу антигравити, чтобы он написал песенку про кота": ("antigravity", "написал песенку про кота"),
        "поставь задачу для Клода: проверь тесты": ("claude", "проверь тесты"),
        "попроси кодекс исправить вёрстку": ("codex", "исправить вёрстку"),
        "дай агенту задание убрать дубли": ("codex", "убрать дубли"),
        "give antigravity a task to write tests": ("antigravity", "write tests"),
        "ask the agent to check the code": ("codex", "check the code"),
        "дай задачу курсору написать тест": None,  # it takes neither links nor questions
        "дай мне задачу по математике": None,
        "напиши задачу про поезда": None,
    }.items():
        assert commands.task_for_app(phrase) == expected, phrase
    assert commands.is_question("что он сейчас делает") and not commands.is_question("напиши песенку")


@pytest.fixture
def antigravity_window(user, monkeypatch, tmp_path):
    """The Antigravity app is open, and it starts a chat when Enter is pressed."""
    computer.set_permissions({"target_mode": "antigravity", "open_links_apps": True, "input_control": True})
    chats = tmp_path / ".gemini" / "antigravity" / "conversations"
    chats.mkdir(parents=True)
    did = []

    async def call(op, **_):
        return {"hwnd": 7, "process": "Antigravity"}

    async def tool(name, args, confirm):
        assert await confirm("", [])
        did.append((name, args))
        (chats / "new.pb").write_text("x")

    monkeypatch.setattr(commands.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(hands, "available", lambda: True)
    monkeypatch.setattr(companion.presence, "has_window", lambda _a: True)
    monkeypatch.setattr(hands.helper, "call", call)
    monkeypatch.setattr(hands, "tool", tool)
    monkeypatch.setattr(commands, "_open_link", did.append)
    return did


def test_a_task_goes_into_the_window_of_the_open_app(antigravity_window, user, monkeypatch):
    monkeypatch.setattr(dialog, "_ask_seat", lambda *_a, **_k: pytest.fail("the app itself does it"))
    reply = user.post("/api/assistant/chat", json={"message": "дай задачу антигравити написать песенку"}).json()
    link, enter = antigravity_window
    assert link.startswith("antigravity://open?prompt=%D0%BD") and enter == ("ywon_hotkey", {"window": 7, "keys": "Enter"})
    assert "он начал новый чат" in reply["reply"]


def test_a_task_that_a_model_wants_to_give_is_shown_to_the_user_first(antigravity_window):
    with pytest.raises(hands.Denied):
        asyncio.run(dialog.give("удали всё", "antigravity", no))
    assert not antigravity_window


def test_a_program_that_cannot_start_is_told_at_once_and_only_once(user, monkeypatch):
    own = storage.ensure_assistant_room()["id"]
    seat = {"id": "s", "name": "A", "provider_id": "cli_antigravity"}
    monkeypatch.setattr(dialog, "_order", lambda *_: [seat])
    monkeypatch.setattr(dialog, "EARLY", 0.3)
    pause = 0.0

    async def broken(*_a, **_k):
        await asyncio.sleep(pause)
        raise dialog.DialogError(400, "упала")

    monkeypatch.setattr(dialog, "_ask_seat", broken)
    before = len(storage.get_messages(own))
    with pytest.raises(hands.HandsError, match="Antigravity не справился: упала"):
        asyncio.run(dialog.delegate("песенка", "antigravity"))
    assert len(storage.get_messages(own)) == before  # whoever asked tells it
    pause = 0.5

    async def late():
        said = await dialog.delegate("песенка", "antigravity")
        await asyncio.sleep(0.5)
        return said

    assert "работает над этим" in asyncio.run(late())
    assert [m["content"] for m in storage.get_messages(own)[before:]] == ["Antigravity не справился: упала"]


def test_the_council_is_only_for_those_who_ask_for_it(user):
    computer.set_permissions({"target_mode": "antigravity"})
    assert "без совета" in awareness.facts() and "agent=antigravity" in awareness.facts()
    computer.set_permissions({"target_mode": companion.NONE})
    assert "без совета" not in awareness.facts()


def test_a_phone_neither_commands_the_computer_nor_the_app(user, monkeypatch):
    monkeypatch.setattr(server.auth, "is_remote_host", lambda _h: True)
    monkeypatch.setattr(dialog, "_by_itself", lambda _t: pytest.fail("a phone must not run commands"))
    monkeypatch.setattr(dialog, "_order", lambda *_: [])  # the real programs of this computer are not to be asked
    assert user.post("/api/assistant/chat", json={"message": "открой настройки голоса"}).status_code in (400, 409)
    box = toolbox.AssistantToolBox("room", yes, computer_too=False)
    names = {t.name for t in box.specs()}
    assert "council_discuss" in names and not names & {"council_set", "council_members", "pc_click"}


# ---------- What a simple command cannot do ----------

@pytest.fixture
def opened(user, monkeypatch):
    """The Start menu knows only the notepad. What has been opened, instead of really opening it."""
    done: list[str] = []

    async def call(op, timeout=0, **args):
        if op == "route":
            return {"kind": "tool", "tool": "ywon_launch", "args": {"app": args["text"].removeprefix("открой ")}, "say": ""}
        if op == "prepare" and args["tool"] == "ywon_launch":
            return {"ticket": "app", "category": "launch", "risk": "R1"} if args["args"]["app"] == "блокнот" else {"error": "not found"}
        if op == "prepare":
            return {"ticket": args["args"]["target"], "category": "launch", "risk": "R1"}
        return done.append(args["ticket"])

    monkeypatch.setattr(hands, "available", lambda: True)
    monkeypatch.setattr(hands.helper, "call", call)
    monkeypatch.setattr(apps, "_listed", lambda: [("Word 2013", "word.lnk"), ("wordpad", "wordpad.exe"), ("YouTube Music", "music.lnk"), ("Telegram", "tg.lnk"), ("Google Cloud", "cloud.lnk")])
    monkeypatch.setattr(apps.disks, "programs", lambda: [("Blender", "D:/portable/blender.exe")])
    monkeypatch.setattr(apps, "_start", done.append)
    return done


def test_opens_a_program_from_anywhere_or_a_site(opened):
    for name, expected in {"блокнот": "app", "программу ворд": "word.lnk", "телеграм": "tg.lnk", "программу YouTube": "https://www.youtube.com/",
                           "ютьюб": "https://www.youtube.com/", "клод": "https://claude.ai/", "блендер": "D:/portable/blender.exe"}.items():
        asyncio.run(apps.launch(name, yes))
        assert opened.pop() == expected, name
    with pytest.raises(hands.Denied):  # it lies outside of the folders of programs: shown first
        asyncio.run(apps.launch("блендер", no))
    with pytest.raises(apps.NotFound):
        asyncio.run(apps.launch("зелебоба", yes))
    assert not opened


def test_a_failed_command_goes_to_a_model_and_only_then_to_an_honest_answer(opened, user, monkeypatch):
    asked: list[str] = []

    async def model(_own, _room, _seat, text, *_a):
        asked.append(text)
        return dialog.Answer("Открыла Zoom.")

    monkeypatch.setattr(dialog, "_by_model", model)
    say = lambda text: user.post("/api/assistant/chat", json={"message": text}).json()["reply"]  # noqa: E731
    assert say("открой зелебоба") == "Открыла Zoom." and "не справилась: Не нашла «зелебоба»" in asked[0]
    assert say("открой блокнот") == "Готово." or opened.pop() == "app"
    assert len(asked) == 1  # it works without a model

    async def nobody(*_a):
        raise dialog.DialogError(409, dialog.NOBODY)

    monkeypatch.setattr(dialog, "_by_model", nobody)
    opened.clear()
    assert "Открыла поиск в браузере" in say("открой зелебоба") and "google.com/search" in opened.pop()

    async def stuck(*_a):
        return {"ok": False, "message": "Не вижу открытого окна."}

    monkeypatch.setattr(commands, "_carry_out", stuck)
    monkeypatch.setattr(dialog, "_order", lambda *_: [])
    monkeypatch.setattr(dialog.local_brain, "ready", lambda: False)
    assert say("закрой это") == f"Не вижу открытого окна. {dialog.NOBODY}"
    # What the user has forbidden nobody tries in another way
    monkeypatch.setattr(dialog, "_by_model", model)
    computer.set_permissions({"open_links_apps": False})

    async def refused(*_a):
        hands.check("launch")

    monkeypatch.setattr(commands, "_carry_out", refused)
    assert "Выключено разрешение" in say("открой зелебоба") and len(asked) == 1


def test_words_said_over_the_answer_belong_to_the_last_request(opened, user, monkeypatch):
    asked: list[str] = []

    async def scene():
        slow = asyncio.Event()

        async def model(_own, _room, _seat, text, *_a):
            asked.append(text)
            if len(asked) == 1:
                await slow.wait()
            return dialog.Answer("Вот всё вместе.")

        monkeypatch.setattr(dialog, "_by_model", model)
        monkeypatch.setattr(dialog, "_by_itself", quiet_command)
        first = asyncio.create_task(dialog.turn("", "", "какая погода в Москве", True))
        while not asked:
            await asyncio.sleep(0.01)
        second = await dialog.turn("", "", "и ещё в Питере", True, more=True)
        assert (await first)["command"] == "replaced" and second["reply"] == "Вот всё вместе."
        await dialog.turn("", "", "нет, лучше в Казани", True, more=True)
        await dialog.turn("", "", "сколько времени", True)

    async def quiet_command(_text):
        return None

    asyncio.run(scene())
    assert asked[1].startswith("и ещё в Питере") and "какая погода в Москве" in asked[1] and "ещё не было" in asked[1]
    assert "поверх твоего ответа на просьбу «и ещё в Питере»" in asked[2] and asked[3] == "сколько времени"
    assert not dialog._talks and not dialog._replaced
    assert commands.corrected("Ой, нет, лучше открой блокнот") == "открой блокнот"


# ---------- Tools ----------

def test_changes_any_setting_and_asks_before_the_dangerous_ones(user, events):
    async def run(name, value, confirm=yes):
        return await toolbox.AssistantToolBox("room", confirm).run("council_set", {"name": name, "value": value})

    for name, value in {"theme": "light", "lang": "en", "close_to_tray": "false", "character.wakeName": "false", "dictation.language": "ru",
                        "room.title": "База", "room.max_handoffs": "3", "permission.open_links_apps": "false"}.items():
        text, use = asyncio.run(run(name, value))
        assert use.ok, (name, text)
    assert user.get("/api/ui/prefs").json()["theme"] == "light" and [e for e in events if e["type"] == "ui_prefs"]
    assert control.desktop_settings() == {"close_to_tray": False} and character.get_settings()["wakeName"] is False
    assert storage.get_room(storage.get_active_room_id())["title"] == "База"
    text, use = asyncio.run(run("permission.shell", "true", no))
    assert not use.ok and computer.get_permissions()["shell"] is False
    text, use = asyncio.run(run("room.yolo_mode", "true", no))
    assert not use.ok and not storage.get_room(storage.get_active_room_id())["yolo_mode"]
    for name, value in {"theme": "pink", "nothing": "1", "character.size": "huge"}.items():
        text, use = asyncio.run(run(name, value))
        assert not use.ok, (name, text)


def test_every_setting_can_be_read(user):
    text = control.list_settings()
    for name in control._settings():
        assert name in text
    assert "character.voiceId" in control.list_settings("голос")


def test_shell_is_off_until_allowed_and_asks_every_time(user, monkeypatch):
    monkeypatch.setattr(hands, "available", lambda: True)
    assert "pc_shell" not in {t.name for t in toolbox.AssistantToolBox("room", yes).own_specs()}
    computer.set_permissions({"shell": True})
    text, use = asyncio.run(toolbox.AssistantToolBox("room", no).run("pc_shell", {"command": "echo 1"}))
    assert not use.ok and "не разрешил" in text


def test_risky_action_needs_a_card_and_switches_are_checked(monkeypatch):
    storage.init_db()
    ran = []

    async def call(op, **args):
        if op == "prepare":
            return {"ticket": "t", "action": "windows.close", "category": "windows", "risk": "R2", "title": "Закрыть окно", "details": ["Блокнот"]}
        ran.append(op)

    monkeypatch.setattr(hands.helper, "call", call)
    with pytest.raises(hands.Denied):
        asyncio.run(hands.tool("ywon_windows", {}, no))
    assert not ran
    asyncio.run(hands.tool("ywon_windows", {}, yes))
    assert ran == ["run"]
    computer.set_permissions({"input_control": False})
    with pytest.raises(hands.Denied, match="Безопасность"):
        asyncio.run(hands.tool("ywon_windows", {}, yes))


def test_descriptions_match_the_toolbox():
    names = [t["name"] for t in (*character_tools.PC_TOOLS, character_tools.SHELL, *character_tools.COUNCIL_TOOLS, *character_tools.AGENT_TOOLS)]
    assert len(names) == len(set(names)) and set(toolbox.SHORT) <= set(names) and toolbox.LOCAL_ONLY <= set(names)
    prompt = awareness.TOOLS_PROMPT
    assert "pc_read_screen" in prompt and "council_set" in prompt


def test_bridge_shows_the_tools_of_a_turn_with_their_parameters():
    import mcp_bridge

    called = []
    fn = mcp_bridge._as_function(next(t for t in character_tools.PC_TOOLS if t["name"] == "pc_volume"), lambda n, a: called.append((n, a)) or "ok")
    assert fn(action="set", level=30) == "ok" and called == [("pc_volume", {"action": "set", "level": 30})]


# ---------- Built-in model ----------

class FakeBrain:
    """Asks for the list of windows, then answers; or does one thing at once."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    async def ask(self, call):
        self.seen.append(call)
        yield self.replies.pop(0)

    @staticmethod
    def tool_messages(results):
        return [{"role": "tool", "content": text} for _, text, _ in results]


def test_answers_without_any_connected_model(user, monkeypatch):
    brain = FakeBrain(Reply([{}], "**Привет!**"))
    monkeypatch.setattr(local_brain, "ready", lambda: True)
    monkeypatch.setattr(local_brain, "_provider", lambda: brain)
    character.set_settings({"brain": "local"})
    done = user.post("/api/assistant/chat", json={"message": "привет, как дела"}).json()
    assert done["reply"] == "Привет!" and done["provider_id"] == "http_ywon"
    assert {t.name for t in brain.seen[0].tools} <= set(toolbox.SHORT)


def test_built_in_model_acts_in_one_step(user, monkeypatch):
    brain = FakeBrain(Reply([{}], "", [ToolCall("1", "council_set", {"name": "theme", "value": "light"})]))
    monkeypatch.setattr(local_brain, "_provider", lambda: brain)
    said = asyncio.run(local_brain.answer("светлую тему", [], toolbox.AssistantToolBox("room", yes, short=True), quiet))
    assert said.startswith("Готово") and user.get("/api/ui/prefs").json()["theme"] == "light" and len(brain.seen) == 1


def test_says_plainly_when_nobody_can_think(user, monkeypatch):
    monkeypatch.setattr(dialog, "_choose", lambda *_: None)
    monkeypatch.setattr(local_brain, "ready", lambda: False)
    res = user.post("/api/assistant/chat", json={"message": "почему небо голубое"})
    assert res.status_code == 409 and "встроенную" in res.json()["detail"]


def test_stop_ends_a_running_answer(monkeypatch):
    storage.init_db()

    async def slow(*_):
        await asyncio.sleep(30)

    monkeypatch.setattr(dialog, "_by_model", slow)

    async def talk():
        dialog._model = asyncio.Lock()
        thinking = asyncio.create_task(dialog.turn("", "", "думай долго", True))
        await asyncio.sleep(0.2)
        await dialog.stop()
        return await asyncio.wait_for(thinking, 3)

    assert asyncio.run(talk())["command"] == "stopped"


# ---------- Packs ----------

@pytest.fixture
def shop(monkeypatch, tmp_path):
    """A shop with one file; it breaks the connection once in the middle."""
    data = bytes(range(256)) * 4000
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            start = int(self.headers.get("Range", "bytes=0-")[6:-1])
            asked.append(start)
            self.send_response(206)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:start + 300_000] if len(asked) == 1 else data[start:])

        def log_message(self, *_):
            pass

    web = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    part = {"id": "p", "title": "P", "about": "", "bytes": len(data), "group": "stt", "file": "p.onnx",
            "url": f"http://127.0.0.1:{web.server_port}/p", "sha256": hashlib.sha256(data).hexdigest()}
    monkeypatch.setattr(packs, "catalog", lambda: [part])
    monkeypatch.setattr(packs, "original_dir", lambda: None)
    yield part, asked
    web.shutdown()


def wait_for(shop_part, manager, state):
    for _ in range(200):
        item = manager.status()["items"][0]
        if item["state"] == state:
            return item
        time.sleep(0.05)
    pytest.fail(f"{item}")


def test_download_goes_on_after_a_break_and_is_checked(shop):
    part, asked = shop
    ready = []
    manager = packs.Downloads()
    manager.on_ready = ready.append
    manager.start(["p"])
    wait_for(part, manager, "ready")
    assert len(asked) == 2 and 0 < asked[1] <= 300_000 and packs.find("p").read_bytes()[:3] == b"\0\1\2"
    time.sleep(0.1)
    assert ready == ["p"]
    manager.remove("p")
    assert packs.find("p") is None
    with pytest.raises(ValueError):
        manager.start(["unknown"])


def test_the_faster_place_is_asked_first_and_the_author_stays_in_reserve(shop, monkeypatch):
    part, asked = shop
    part.update(folder="p-folder", unpack="zip")
    file = {"name": "bert/m.onnx", "url": part["url"], "bytes": part["bytes"], "sha256": part["sha256"]}
    monkeypatch.setitem(packs.MIRRORS, "p", [file, {**file, "name": "m.onnx"}])
    manager = packs.Downloads()
    manager.start(["p"])
    wait_for(part, manager, "ready")
    assert (packs.find("p") / "bert" / "m.onnx").stat().st_size == part["bytes"] and len(asked) == 3
    manager.remove("p")

    monkeypatch.setitem(packs.MIRRORS, "p", [{**file, "sha256": "0" * 64}])  # another file lies there now
    del part["folder"], part["unpack"]
    manager.start(["p"])
    wait_for(part, manager, "ready")
    assert packs.find("p").is_file()


def test_a_wrong_file_is_thrown_away(shop):
    part, _ = shop
    part["sha256"] = "0" * 64
    manager = packs.Downloads()
    manager.start(["p"])
    assert "сумма" in wait_for(part, manager, "error")["error"] and packs.find("p") is None


# ---------- Shell ----------

def test_the_running_shell_is_asked_to_show_the_window(user, bearer, events, monkeypatch):
    shell = overlay.overlay_manager
    assert user.post("/api/desktop/open", headers=bearer).json() == {"shell": False}
    monkeypatch.setattr(shell, "is_running", lambda: True)
    monkeypatch.setattr(shell, "mode", "app")
    monkeypatch.setattr(server.webbrowser, "open", lambda _u: pytest.fail("the shell shows it"))
    assert user.post("/api/desktop/open", headers=bearer).json()["shell"] is True
    user.post("/api/assistant/overlay/stop")  # the character leaves, the window and the tray stay
    assert [e["on"] for e in events if e.get("command") == "character"] == [False] and shell.visible is False
    shell.visible = True
    assert user.post("/api/desktop/open").status_code == 403
