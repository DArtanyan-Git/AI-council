"""Tools of the character for a model: the computer and AI Council.

The same set for a member on an API, for a CLI (through the bridge of one turn), for the built-in model (a short list) and,
apart from what needs a card answer from a stranger, for the app the character is attached to.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import subprocess
import sys
from typing import Any

from .. import character_tools
from ..providers.base import ToolUse
from ..providers.local_tools import ToolBox, ToolSpec
from . import apps, commands, computer, control, hands

PC_TOOLS, COUNCIL_TOOLS, AGENT_TOOLS = ([ToolSpec(**t) for t in tools] for tools in (character_tools.PC_TOOLS, character_tools.COUNCIL_TOOLS, character_tools.AGENT_TOOLS))
SHELL = ToolSpec(**character_tools.SHELL)
# The built-in model is small and slow: each tool costs it seconds of reading
SHORT = ("pc_windows", "pc_launch", "pc_open", "pc_volume", "council_discuss", "council_set", "council_open", "council_remind")
LOCAL_ONLY = {"council_delegate", "council_rooms", "council_members", "council_set", "council_open"}


async def show_marks(mark: dict[str, Any]) -> None:
    await control._server().ws_manager.broadcast({"type": "desktop_command", "command": "mark", "mark": mark})


class AssistantToolBox(ToolBox):
    """Tools of the character for one turn."""

    in_order = True  # the screen is one

    def __init__(self, room_id: str, confirm: hands.Confirm, *, short: bool = False, computer_too: bool = True, **options: Any) -> None:
        super().__init__(room_id, **options)
        self.confirm, self.short, self.computer_too = confirm, short, computer_too
        self.pictures: list[dict[str, str]] = []
        self._unseen: list[str] = []

    def own_specs(self) -> list[ToolSpec]:
        perms = computer.get_permissions()
        pc = [t for t in PC_TOOLS if hands.available()] if self.computer_too else []
        if pc and perms["shell"]:
            pc.append(SHELL)
        council = COUNCIL_TOOLS if perms["app_control"] else []
        if not self.computer_too:  # from a phone: talk to the council, but not change the app on the computer
            council = [t for t in council if t.name not in LOCAL_ONLY]
        return [t for t in (*pc, *council) if not self.short or t.name in SHORT]

    def take_images(self) -> list[str]:
        shots, self._unseen = self._unseen, []
        return shots

    def specs(self) -> list[ToolSpec]:
        return [*([] if self.short else super().specs()), *self.own_specs()]

    def describe(self, name: str, args: dict[str, Any] | None, ok: bool = True, url: str = "") -> ToolUse:
        if name.startswith(("pc_", "council_")) and args:
            word = next((str(args[k]) for k in ("app", "target", "question", "name", "section", "action", "query", "title") if args.get(k)), "")
            return ToolUse(name, "running_tool", word[:80], ok, url)
        return super().describe(name, args, ok, url)

    async def _call(self, name: str, args: dict[str, Any]) -> str | None:
        if not name.startswith(("pc_", "council_")) or not any(t.name == name for t in self.own_specs()):
            return None
        try:
            return await (self._pc(name, args) if name.startswith("pc_") else self._council(name, args))
        except (hands.HandsError, control.ControlError) as exc:
            raise RuntimeError(str(exc)) from exc

    async def _pc(self, name: str, args: dict[str, Any]) -> str:
        if name == "pc_music":
            return await commands.music(args["query"], self.confirm)
        if name == "pc_launch":
            return await apps.launch(args["app"], self.confirm)
        if name == "pc_telegram":
            return await hands.telegram(args["action"], args.get("chat", ""), args.get("text", ""), self.confirm)
        if name == "pc_screenshot":
            shot = await commands.screenshot(args.get("window", ""), self.confirm)
            self.pictures.append({"name": "screenshot", "path": shot["path"], "url": shot["url"]})
            self._unseen.append(shot["path"])
            return f"Снимок {shot['width']}×{shot['height']}: {shot['path']}\n{hands.NOTE}"
        if name == "pc_power":
            return await power(args["action"], self.confirm)
        if name == "pc_shell":
            return await shell(args["command"], args.get("cwd", ""), self.confirm)
        if name == "pc_point":
            ready = await hands.tool("ywon_point", args, self.confirm)
            await show_marks(ready["mark"])
            return "Показываю на экране."
        done = await hands.tool("ywon_" + name[3:], args, self.confirm)
        if name in ("pc_windows", "pc_read_screen", "pc_clipboard", "pc_volume") and done is not None:
            return json.dumps(done, ensure_ascii=False)[:14_000] + (f"\n{hands.NOTE}" if name != "pc_volume" else "")
        return "Сделано."

    async def _council(self, name: str, args: dict[str, Any]) -> str:
        if name == "council_overview":
            return await control.overview()
        if name == "council_discuss":
            room, title = args.get("room", ""), args.get("title", "")
            if self.short and room:  # the small model gives the new room a name in the wrong field
                try:
                    control.council_room(room)
                except control.ControlError:
                    room, title = "", title or room
            room = await control.discuss(args["question"], room, title)
            return f"Совет обсуждает вопрос в комнате «{room['title']}» (id={room['id']})."
        if name == "council_delegate":
            from . import dialog

            return await dialog.give(args["task"], args.get("agent", "").strip().lower(), self.confirm)
        if name == "council_round":
            return await control.round_action(args["action"], args.get("room", ""))
        if name == "council_read":
            return await asyncio.to_thread(control.read_room, args.get("room", ""), args.get("limit", 6))
        if name == "council_rooms":
            return await control.rooms_action(**args, confirm=self.confirm)
        if name == "council_members":
            return await control.members_action(args["action"], args.get("room", ""), args.get("member", ""), args.get("changes"))
        if name == "council_settings":
            return await asyncio.to_thread(control.list_settings, args.get("query", ""))
        if name == "council_set":
            return await control.change(args["name"], args["value"], args.get("room", ""), confirm=self.confirm)
        if name == "council_open":
            return await control.open_section(args["section"])
        if name == "council_remember":
            return await control.remember(args["text"])
        if name == "council_remind":
            return await control.remind(args["title"], args["remind_at"])
        return await control.doctor()


async def power(action: str, confirm: hands.Confirm) -> str:
    names = {"lock": "Заблокировать компьютер", "sleep": "Усыпить компьютер", "restart": "Перезагрузить компьютер", "shutdown": "Выключить компьютер"}
    if action not in names or sys.platform not in ("win32", "darwin"):
        raise hands.HandsError("Действие: lock, sleep, restart или shutdown.")
    hands.check("system")
    if action != "lock" and not await confirm(names[action], ["Несохранённое в открытых программах может пропасть."]):
        raise hands.Denied("Пользователь не разрешил.")
    if sys.platform == "darwin":
        await asyncio.to_thread(_mac_power, action)
        return names[action] + ": сделано."
    command = {"lock": ["rundll32.exe", "user32.dll,LockWorkStation"], "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
               "restart": ["shutdown", "/r", "/t", "10"], "shutdown": ["shutdown", "/s", "/t", "10"]}[action]
    await asyncio.to_thread(subprocess.run, command, check=False, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return names[action] + ": сделано."


def _mac_power(action: str) -> None:
    if action == "lock":
        try:
            ctypes.CDLL("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login").SACLockScreenImmediate()
            return
        except (OSError, AttributeError):
            pass  # another macOS: a sleeping display asks for the password too
    script = {"restart": "restart", "shutdown": "shut down"}.get(action)
    command = ["/usr/bin/osascript", "-e", f'tell application "System Events" to {script}'] if script else \
        ["/usr/bin/pmset", "sleepnow" if action == "sleep" else "displaysleepnow"]
    done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=60, check=False)
    if done.returncode:
        raise hands.HandsError(f"macOS не выполнила: {done.stderr.strip()[:200]}")


SYSTEM = "macOS" if sys.platform == "darwin" else "Windows"


async def shell(command: str, cwd: str, confirm: hands.Confirm) -> str:
    if not computer.get_permissions()["shell"]:
        raise hands.Denied(f"Команды {SYSTEM} выключены в «Настройки → Безопасность → Разрешения помощника».")
    if not await confirm(f"Выполнить команду {SYSTEM}", [command, *([f"Папка: {cwd}"] if cwd else [])]):
        raise hands.Denied("Пользователь не разрешил эту команду.")

    line = ["/bin/zsh", "-lc", command] if sys.platform == "darwin" else \
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + command]

    def run() -> str:
        try:
            done = subprocess.run(
                line,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=cwd or None, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return "Команда не закончилась за 2 минуты и остановлена."
        return f"Код {done.returncode}\n{(done.stdout + done.stderr).strip()[:12_000]}"

    return await asyncio.to_thread(run)


class AgentToolBox(AssistantToolBox):
    def __init__(self, room_id: str, agent: str, confirm: hands.Confirm) -> None:
        super().__init__(room_id, confirm, seat_id=agent)
        self.agent = agent

    def specs(self) -> list[ToolSpec]:
        return [*AGENT_TOOLS, *self.own_specs()]

    async def _call(self, name: str, args: dict[str, Any]) -> str | None:
        from . import dialog

        if name == "character_say":
            await dialog.say(self.agent, args["text"][:2000])
            return "Сказано."
        if name == "character_ask":
            try:
                return await dialog.ask(self.agent, args["text"][:2000], max(10, min(300, args.get("wait_seconds", 60)))) or "Пользователь не ответил."
            except hands.HandsError as exc:
                raise RuntimeError(str(exc)) from exc
        return await super()._call(name, args)


async def agent_call(room_id: str, agent: str, name: str, args: dict[str, Any]) -> tuple[str, bool]:
    from . import dialog

    text, use = await AgentToolBox(room_id, agent, dialog.ask_user).run(name, args)
    return text, use.ok
