"""What keeps the character quick, and what is the same for it on Windows and on a Mac."""

import asyncio
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from backend import config, desktop_processes, storage
from backend.assistant_core import character, companion, computer, control, dialog, hands, overlay, talk, toolbox
from backend.providers.base import TurnRequest
from backend.providers.cli_claude import ClaudeCli
from backend.providers.live import ClaudeLive, LiveError

ROOT = Path(__file__).resolve().parents[1]
MAC = sys.platform == "darwin"


async def yes(_title, _details):
    return True


# ---------- Speech by sentences ----------

def spoken(pieces):
    said = []

    async def send(event):
        said.append(event["text"])

    async def run():
        aloud = talk.Aloud(send, talk.Clock())
        for piece in pieces:
            await aloud.feed(piece)
        await aloud.close()

    asyncio.run(run())
    return said


def test_each_sentence_is_spoken_as_soon_as_it_is_written():
    text = "Это стоит 5 тыс. рублей в год. Дальше дороже! Готово"
    assert spoken(text) == ["Это стоит 5 тыс. рублей в год.", "Дальше дороже!", "Готово"]


def test_a_long_first_sentence_starts_with_its_beginning_and_code_is_not_read_aloud():
    first = spoken("Сначала нужно открыть настройки приложения, потом выбрать раздел с голосом и нажать кнопку.")
    assert first[0] == "Сначала нужно открыть настройки приложения," and len(first) == 2
    assert spoken("Вот так:\n```\nrm -rf x\n```\nВсё. <council_action>{}</council_action>") == ["Вот так:", "Всё."]


def test_times_are_grouped_by_who_answered():
    talk.history.clear()
    for who, total in (("A", 100), ("A", 300), ("A", 200), ("B", 5)):
        talk.history.append({"who": who, "total": total})
    talk.heard({"hearing": 40.4, "pause": -1, "secret": 1})
    groups = {g["who"]: g for g in talk.summary()["groups"]}
    assert groups["A"]["total"] == 200 and groups["A"]["count"] == 3
    assert groups["B"]["hearing"] == 40 and groups["B"]["pause"] is None and "secret" not in talk.history[-1]
    talk.history.clear()


# ---------- The program that stays open ----------

FAKE = """
import json, os, sys
for line in sys.stdin:
    m = json.loads(line)
    if m["type"] == "control_request":
        print(json.dumps({"type": "control_response", "response": {"response": {}}}), flush=True)
        continue
    asked = m["message"]["content"]
    if asked == "die":
        sys.exit(3)
    print("not json", flush=True)
    print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": f"{os.getpid()}:{asked}"}}}), flush=True)
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": f"{os.getpid()}:{asked}", "usage": {"input_tokens": 5, "output_tokens": 2}}), flush=True)
"""


class FakeLive(ClaudeLive):
    def command(self):
        return [sys.executable, "-c", FAKE]


def test_one_program_answers_several_questions_and_its_death_is_noticed():
    async def ask(live, text):
        events = [e async for e in live.turn(TurnRequest(prompt=text))]
        return events[-1].result.content

    async def run():
        live = FakeLive(ClaudeCli(), sys.executable, TurnRequest(prompt="", system=["rules"]))
        await live.start()
        try:
            one, two = await ask(live, "раз"), await ask(live, "два")
            assert one.endswith(":раз") and two.endswith(":два") and one.split(":")[0] == two.split(":")[0]
            assert live.alive and live.turns == 2 and live.context
            with pytest.raises(LiveError):
                await ask(live, "die")
            assert not live.alive
        finally:
            await live.stop()

    asyncio.run(run())


def test_who_has_just_failed_answers_last(monkeypatch):
    storage.init_db()
    seats = [{"id": str(i), "provider_id": p, "transport": "cli", "model": ""} for i, p in enumerate(("cli_antigravity", "cli_claude", "cli_codex"))]
    room = {"seats": seats}
    monkeypatch.setattr(dialog.seats, "is_available", lambda _seat: True)
    monkeypatch.setattr(dialog, "_choose", lambda *_: seats[0])
    monkeypatch.setattr(dialog, "_keeps_open", lambda p: p != "cli_antigravity")
    monkeypatch.setattr(dialog, "_resting", {})
    order = [s["provider_id"] for s in dialog._order(room, room, "", "")]
    assert order == ["cli_claude", "cli_codex", "cli_antigravity"]
    dialog._resting["cli_claude"] = dialog.time.monotonic() + 60
    assert dialog._order(room, room, "", "")[0]["provider_id"] == "cli_codex"
    assert [s["provider_id"] for s in dialog._order(room, room, "", "codex")] == ["cli_antigravity"], "a named one is not replaced"


def test_a_second_start_waits_for_a_busy_server(monkeypatch):
    """The server loads and keeps silent: the second start must not take that for its absence."""
    import io
    import os

    import run_app

    answers = [TimeoutError(), TimeoutError(), io.BytesIO(json.dumps({"app": config.APP_NAME, "version": "2"}).encode())]

    def urlopen(*_, **__):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(run_app.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(desktop_processes, "processes", lambda: {os.getpid(): (1, "python")})
    config.write_runtime(5999, "token")
    assert run_app._server_health(5999)["version"] == "2" and not answers
    answers.append(TimeoutError())
    monkeypatch.setattr(desktop_processes, "processes", dict)
    assert run_app._server_health(5999) is None, "its process is gone"
    config.clear_runtime(5999)


def test_the_app_starts_without_what_it_may_never_need():
    """The SDK of Anthropic alone took three seconds of every start."""
    code = "import sys; import backend.server; print([m for m in ('anthropic', 'openai') if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=120)
    assert out.stdout.strip() == "[]", out.stderr[-500:]


# ---------- Tools forgive a small model ----------

@pytest.mark.parametrize("said", ["settings:memory", "memory", "settings/memory".replace("/", ":"), "Настройки → Память", "память"])
def test_a_section_is_found_by_the_name_on_the_screen(said, monkeypatch):
    opened = []

    class Server:
        @staticmethod
        async def open_window(name, _room):
            opened.append(name)

    monkeypatch.setattr(control, "_server", lambda: Server)
    asyncio.run(control.open_section(said))
    assert opened == ["settings:memory"]


def test_an_unknown_section_is_refused():
    with pytest.raises(control.ControlError):
        asyncio.run(control.open_section("абракадабра"))


def test_a_room_that_does_not_exist_becomes_a_new_one_only_for_the_small_model(monkeypatch):
    storage.init_db()
    asked = []

    async def discuss(question, room, title):
        asked.append((question, room, title))
        return {"title": title, "id": "x"}

    monkeypatch.setattr(control, "discuss", discuss)
    call = {"question": "какой язык", "room": "нет такой комнаты"}
    asyncio.run(toolbox.AssistantToolBox("room", yes, short=True)._call("council_discuss", dict(call)))
    asyncio.run(toolbox.AssistantToolBox("room", yes)._call("council_discuss", dict(call)))
    assert asked == [("какой язык", "", "нет такой комнаты"), ("какой язык", "нет такой комнаты", "")]


# ---------- The end of a phrase ----------

@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_the_pause_depends_on_the_words():
    script = f"import {{quickPause as q}} from {json.dumps((ROOT / 'desktop-ywon' / 'turn-end.mjs').as_uri())};" \
             "console.log(JSON.stringify(['стоп','который час?','открой настройки и','поставь громкость на','слон'].map(t=>q(t))))"
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == [600, 850, None, None, None]


def test_the_fast_model_is_known_before_the_character_gets_ready(monkeypatch):
    """Without the page of the Council nobody asked for the models, and Codex answered with its slow one."""
    from backend.assistant_core import dialog
    from backend.providers.cli_codex import CodexCli

    codex, planned = CodexCli(), []

    async def models():
        await asyncio.sleep(0.05)
        codex.light_model = "small"
        return []

    async def opened(*_):
        return True

    async def ready():
        pass

    def plan(*_):
        planned.append(codex.quick("", ""))
        return codex, None, None, True

    monkeypatch.setattr(codex, "available", lambda: True)
    monkeypatch.setattr(codex, "list_models", models)
    monkeypatch.setattr(dialog, "_hands_ready", ready)
    monkeypatch.setattr(dialog.storage, "ensure_assistant_room", lambda: {"id": "r"})
    monkeypatch.setattr(dialog.character, "get_settings", lambda: {"brain": "auto", "pace": "fast"})
    monkeypatch.setattr(dialog, "_order", lambda *_: [{"provider_id": "codex"}])
    monkeypatch.setattr(dialog.connections, "resolve", lambda _: codex)
    monkeypatch.setattr(dialog, "_plan", plan)
    monkeypatch.setattr(dialog.talk.conversation, "open", opened)

    async def both():  # the page asks at the same moment
        await asyncio.gather(codex.refresh_models(), dialog.warm())

    asyncio.run(both())
    assert planned == [("small", "low")]


HANDS = ROOT / "desktop-ywon" / "hands" / ("ywon-hands" if MAC else "ywon-hands.exe")


@pytest.mark.skipif(not HANDS.is_file() or not shutil.which("node") or sys.platform not in ("win32", "darwin"), reason="needs the hands and Node.js")
def test_closing_in_the_middle_of_a_request_is_not_an_error():
    """The request is still being written when the hands are closed. In the shell that error stopped the exit of the app."""
    script = f"""
        const {{HandsClient}} = require({json.dumps(str(ROOT / "desktop-ywon" / "vendor" / "pc-core.cjs"))});
        (async () => {{
          for (let i = 0; i < 8; i++) {{
            const hands = new HandsClient({json.dumps(str(HANDS))});
            await hands.call('ping');
            const asked = hands.call('ping', {{filler: 'x'.repeat(3e6)}}).catch(() => {{}});
            await null;
            hands.dispose();
            await asked;
          }}
          setTimeout(() => {{ console.log('fine'); process.exit(0) }}, 300);
        }})();"""
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.stdout.strip() == "fine", done.stderr[-600:]


# ---------- macOS ----------

def test_programs_of_a_mac_are_known_by_their_bundle():
    name = desktop_processes.mac_name
    assert name("/Applications/Visual Studio Code.app/Contents/MacOS/Electron") == "visual studio code"
    assert name("/Applications/Claude.app/Contents/Frameworks/Claude Helper.app/Contents/MacOS/Claude Helper") == "claude"
    assert name("/bin/zsh") == "zsh" and name("-zsh") == "-zsh"
    for path in ("Claude", "Codex", "Antigravity", "Cursor", "Windsurf", "Visual Studio Code"):
        assert any(name(f"/Applications/{path}.app/Contents/MacOS/x") in t.exes for t in companion.TARGETS.values()), path


def test_the_shell_of_the_mac_app_is_unpacked_once(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_COUNCIL_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(config, "RESOURCE_ROOT", tmp_path)
    assert config.shell_root() == tmp_path
    (tmp_path / "desktop-ywon").mkdir()
    (tmp_path / "desktop-ywon" / "main.cjs").write_text("1", encoding="utf-8")
    with tarfile.open(tmp_path / "shell-abc.tar", "w") as tar:
        tar.add(tmp_path / "desktop-ywon", "desktop-ywon")
    old = tmp_path / "data" / "runtime" / "shell-old"
    old.mkdir(parents=True)
    root = config.shell_root()
    assert root == tmp_path / "data" / "runtime" / "shell-abc" and (root / "desktop-ywon" / "main.cjs").read_text() == "1"
    assert not old.exists() and [p.name for p in root.parent.iterdir()] == ["shell-abc"]
    (root / "mark").touch()
    assert config.shell_root() == root and (root / "mark").exists(), "the second start unpacks nothing"


def test_power_and_shell_speak_the_language_of_the_system(monkeypatch):
    storage.init_db()
    ran = []

    def run(command, **_):
        ran.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(toolbox.sys, "platform", "darwin")
    monkeypatch.setattr(toolbox.subprocess, "run", run)
    monkeypatch.setattr(hands, "check", lambda _category: None)
    monkeypatch.setattr(computer, "get_permissions", lambda: {"shell": True})
    asyncio.run(toolbox.power("restart", yes))
    asyncio.run(toolbox.power("sleep", yes))
    asyncio.run(toolbox.shell("ls", "", yes))
    assert ran[0][0] == "/usr/bin/osascript" and ran[0][-1].endswith("to restart")
    assert ran[1] == ["/usr/bin/pmset", "sleepnow"] and ran[2] == ["/bin/zsh", "-lc", "ls"]


def test_the_key_to_talk_works_on_this_system():
    assert character.DEFAULTS["pttKey"] == ("ralt" if MAC else "capslock")


@pytest.mark.skipif(not MAC, reason="macOS")
def test_hands_of_the_mac_answer(monkeypatch):
    monkeypatch.delenv("AI_COUNCIL_NO_HANDS")
    assert overlay.OverlayManager.is_supported() and hands.available()
    helper = overlay.ROOT / "hands" / "ywon-hands"
    asks = [("ping", {}), ("apps.find", {"name": "calculator"}), ("apps.find", {"name": "terminal"}), ("foreground", {}),
            ("open.path", {"path": "/System/Applications/Calculator.app"}), ("clipboard.write", {"text": "Ювон"}), ("clipboard.read", {}),
            ("input.type", {"hwnd": "1", "text": "x"}), ("nonsense", {})]
    lines = "".join(json.dumps({"id": i, "op": op, "args": args}) + "\n" for i, (op, args) in enumerate(asks))
    out = subprocess.run([str(helper)], input=lines, capture_output=True, text=True, encoding="utf-8", timeout=60).stdout
    ready, *answers = map(json.loads, out.splitlines())
    print(answers)
    assert ready["ready"] and [a["id"] for a in answers] == list(range(len(asks)))
    ping, calculator, terminal, front, package, _, clipboard, typed, unknown = answers
    assert ping["result"] == "pong" and calculator["result"][0]["score"] == 100 and calculator["result"][0]["path"].endswith("Calculator.app")
    assert terminal["result"] == [] and "fullscreen" in front["result"]
    assert not package["ok"], "a program is not a document"
    assert clipboard["result"]["text"] == "Ювон" and not typed["ok"] and not unknown["ok"]


@pytest.mark.skipif(not MAC, reason="macOS")
def test_a_program_started_through_the_hands_is_itself():
    done = subprocess.run(overlay.itself(["/bin/echo", "привет", "мир"]), capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert done.returncode == 0 and done.stdout == "привет мир\n"


@pytest.mark.skipif(not MAC, reason="macOS")
def test_windows_and_processes_of_the_mac_are_seen():
    import os

    processes = desktop_processes.processes()
    assert processes[os.getpid()][0] == os.getppid()
    assert isinstance(desktop_processes.window_pids(), set)


def test_the_package_takes_every_file_of_the_shell():
    spec = (ROOT / "desktop-tauri" / "sidecar" / "council-sidecar.spec").read_text(encoding="utf-8")
    here = {p.name for p in (ROOT / "desktop-ywon").iterdir() if p.suffix == ".cjs"}  # the .mjs are inside of the bundles in vendor
    for name in here - {"postinstall.cjs", "sync.cjs", "smoke.cjs", "smoke-shell.cjs", "smoke-voice.cjs", "smoke-talk.cjs"}:
        assert f'"{name}"' in spec, name
