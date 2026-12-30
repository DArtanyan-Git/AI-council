"""Tools of the character for a model: the computer and AI Council.

The same set for a member on an API, for a CLI (through the bridge of one turn), for the built-in model (a short list) and,
apart from what needs a card answer from a stranger, for the app the character is attached to.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from typing import Any

from ..providers.base import ToolUse
from ..providers.local_tools import ToolBox, ToolSpec, _spec
from . import commands, computer, control, hands

S, I, B, O = "string", "integer", "boolean", "object"  # noqa: E741
WINDOW = (S, "Номер окна из pc_windows(list).")

PC_TOOLS = [
    _spec("pc_windows", "Окна на компьютере. list покажет открытые окна с номерами, остальные действия делаются с окном по номеру.", ("action",),
          action=(S, "list, focus, minimize, maximize, restore, close (спросит пользователя)."), window=WINDOW),
    _spec("pc_launch", "Запустить установленную программу по названию.", ("app",), app=(S, "Название, как в меню «Пуск».")),
    _spec("pc_open", "Открыть сайт, файл или папку.", ("target",), target=(S, "Ссылка http(s) или полный путь.")),
    _spec("pc_volume", "Громкость.", ("action",), action=(S, "get, set, up, down, mute, unmute."), level=(I, "0–100 для set.")),
    _spec("pc_media", "Музыка и видео, которые уже открыты.", ("action",), action=(S, "play_pause, next, previous, stop.")),
    _spec("pc_music", "Найти музыку в Spotify или на YouTube.", ("query",), query=(S, "Что искать.")),
    _spec("pc_read_screen", "Прочитать, что в окне: тексты и кнопки с номерами. Начни с него, это быстрее снимка.", ("window",), window=WINDOW,
          mode=(S, "a11y (по умолчанию) или ocr, если текст нарисован.")),
    _spec("pc_screenshot", "Снимок экрана или окна в файл. Вернёт путь к картинке.", window=WINDOW),
    _spec("pc_click", "Нажать в окне: на элемент из pc_read_screen или в точку снимка этого окна.", ("window",), window=WINDOW,
          element=(I, "Номер элемента из pc_read_screen."), x=(I, "Точка на последнем снимке окна."), y=(I, "Точка на последнем снимке окна."),
          button=(S, "left или right."), double=(B, "Двойное нажатие.")),
    _spec("pc_type", "Напечатать текст в окне. Перевод строки нажмёт Enter и спросит пользователя.", ("window", "text"), window=WINDOW, text=(S, "До 2000 знаков.")),
    _spec("pc_hotkey", "Нажать сочетание клавиш в окне.", ("window", "keys"), window=WINDOW, keys=(S, "Например Ctrl+S, Enter, F5.")),
    _spec("pc_scroll", "Прокрутить окно.", ("window", "direction"), window=WINDOW, direction=(S, "up, down, left, right."), amount=(I, "1–20.")),
    _spec("pc_clipboard", "Буфер обмена.", ("action",), action=(S, "read или write."), text=(S, "Для write.")),
    _spec("pc_telegram", "Telegram на компьютере: открыть чат, сохранить в «Избранное», отправить сообщение (спросит пользователя).", ("action",),
          action=(S, "open, save, send."), chat=(S, "Имя чата."), text=(S, "Текст.")),
    _spec("pc_point", "Показать пользователю место на экране стрелкой и рамкой.", ("window",), window=WINDOW, element=(I, "Номер элемента из pc_read_screen."),
          x=(I, "Точка на последнем снимке окна."), y=(I, "Точка на последнем снимке окна."), label=(S, "Короткая подпись.")),
    _spec("pc_power", "Заблокировать, усыпить, перезагрузить или выключить компьютер.", ("action",), action=(S, "lock, sleep, restart, shutdown.")),
]
SHELL = _spec("pc_shell", "Выполнить команду PowerShell. Пользователь увидит её целиком и разрешит или откажет.", ("command",),
              command=(S, "Команда."), cwd=(S, "Полный путь рабочей папки."))
COUNCIL_TOOLS = [
    _spec("council_overview", "Что сейчас в AI Council: комнаты, участники, подключения, разделы."),
    _spec("council_discuss", "Начать обсуждение в совете: новое или следующим раундом в указанной комнате.", ("question",),
          question=(S, "Полный вопрос для участников."), room=(S, "Комната по id или названию. Пусто: новая."), title=(S, "Название новой комнаты.")),
    _spec("council_round", "Управлять обсуждением.", ("action",), action=(S, "next, stop, resume, summary, verdict."), room=(S, "Пусто: открытая комната.")),
    _spec("council_read", "Прочитать последние ответы или вердикт совета.", room=(S, "Пусто: открытая комната."), limit=(I, "Сколько сообщений, до 20.")),
    _spec("council_rooms", "Комнаты: создать, открыть, переименовать, очистить, удалить.", ("action",), action=(S, "create, open, rename, clear, delete."),
          room=(S, "id или название."), title=(S, "Новое название."), kind=(S, "council, work или chat."), project_dir=(S, "Папка проекта.")),
    _spec("council_members", "Участники совета.", ("action",), action=(S, "add, change, remove, resume."), member=(S, "Имя участника."), room=(S, "Пусто: открытая комната."),
          changes=(O, "name, provider_id, model, effort, enabled, color, avatar_id.")),
    _spec("council_settings", "Настройки AI Council и персонажа с текущими и допустимыми значениями.", query=(S, "Слова для поиска: тема, голос, бюджет…")),
    _spec("council_set", "Изменить настройку из council_settings.", ("name", "value"), name=(S, "Имя настройки."), value=(S, "Новое значение."), room=(S, "Для настроек комнаты.")),
    _spec("council_open", "Открыть пользователю раздел AI Council.", ("section",), section=(S, ", ".join(control.SECTIONS))),
    _spec("council_remember", "Запомнить о пользователе надолго.", ("text",), text=(S, "Факт или правило.")),
    _spec("council_remind", "Поставить напоминание.", ("title", "remind_at"), title=(S, "О чём."), remind_at=(S, "Время ISO: 2027-01-15T10:00.")),
    _spec("council_doctor", "Проверить, всё ли в AI Council работает."),
]
# The built-in model is small and slow: each tool costs it seconds of reading
SHORT = ("pc_windows", "pc_launch", "pc_open", "pc_volume", "council_discuss", "council_set", "council_open", "council_remind")
READS = {"pc_read_screen", "council_overview", "council_read", "council_settings", "council_doctor"}


async def show_marks(mark: dict[str, Any]) -> None:
    await control._server().ws_manager.broadcast({"type": "desktop_command", "command": "mark", "mark": mark})


class AssistantToolBox(ToolBox):
    """Tools of the character for one turn."""

    in_order = True  # the screen is one

    def __init__(self, room_id: str, confirm: hands.Confirm, *, short: bool = False, computer_too: bool = True, **options: Any) -> None:
        super().__init__(room_id, **options)
        self.confirm, self.short, self.computer_too = confirm, short, computer_too
        self.pictures: list[dict[str, str]] = []
        self.opened_room = ""

    def own_specs(self) -> list[ToolSpec]:
        perms = computer.get_permissions()
        pc = [t for t in PC_TOOLS if hands.available()] if self.computer_too else []
        if pc and perms["shell"]:
            pc.append(SHELL)
        council = COUNCIL_TOOLS if perms["app_control"] else []
        return [t for t in (*pc, *council) if not self.short or t.name in SHORT]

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
        if name == "pc_telegram":
            return await hands.telegram(args["action"], args.get("chat", ""), args.get("text", ""), self.confirm)
        if name == "pc_screenshot":
            shot = await commands.screenshot(args.get("window", ""), self.confirm)
            self.pictures.append({"name": "screen", "path": shot["path"], "url": shot["url"]})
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
            room = await control.discuss(args["question"], args.get("room", ""), args.get("title", ""))
            self.opened_room = room["id"]
            return f"Совет обсуждает вопрос в комнате «{room['title']}» (id={room['id']})."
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
    if action not in names or sys.platform != "win32":
        raise hands.HandsError("Действие: lock, sleep, restart или shutdown.")
    hands.check("system")
    if action != "lock" and not await confirm(names[action], ["Несохранённое в открытых программах может пропасть."]):
        raise hands.Denied("Пользователь не разрешил.")
    command = {"lock": ["rundll32.exe", "user32.dll,LockWorkStation"], "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
               "restart": ["shutdown", "/r", "/t", "10"], "shutdown": ["shutdown", "/s", "/t", "10"]}[action]
    await asyncio.to_thread(subprocess.run, command, check=False, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return names[action] + ": сделано."


async def shell(command: str, cwd: str, confirm: hands.Confirm) -> str:
    if not computer.get_permissions()["shell"]:
        raise hands.Denied("Команды Windows выключены в «Настройки → Безопасность → Разрешения помощника».")
    if not await confirm("Выполнить команду Windows", [command, *([f"Папка: {cwd}"] if cwd else [])]):
        raise hands.Denied("Пользователь не разрешил эту команду.")

    def run() -> str:
        try:
            done = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + command],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, cwd=cwd or None, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return "Команда не закончилась за 2 минуты и остановлена."
        return f"Код {done.returncode}\n{(done.stdout + done.stderr).strip()[:12_000]}"

    return await asyncio.to_thread(run)
