"""What the character can do, as a model sees it. Only the descriptions: the MCP bridge reads them on every start.

The work itself is in assistant_core/toolbox.py.
"""

from __future__ import annotations

import sys
from typing import Any

SECTIONS = {
    "council": "Консилиум", "work": "Работа", "assistant": "Помощник", "members": "Настроить совет",
    "settings:character": "Настройки → Персонаж", "settings:connections": "Настройки → Подключения",
    "settings:memory": "Настройки → Память и напоминания", "settings:voice": "Настройки → Голос и диктовка",
    "settings:remote": "Настройки → Телефон и Telegram", "settings:security": "Настройки → Безопасность",
    "settings:doctor": "Настройки → Доктор", "settings:help": "Настройки → Помощь",
}


def _tool(name: str, description: str, required: tuple[str, ...] = (), /, **props: tuple[str, str]) -> dict[str, Any]:
    return {"name": name, "description": description, "parameters": {
        "type": "object", "properties": {k: {"type": t, "description": d} for k, (t, d) in props.items()},
        "required": list(required), "additionalProperties": False}}


S, I, B, O = "string", "integer", "boolean", "object"  # noqa: E741
WINDOW = (S, "Номер окна из pc_windows(list).")

PC_TOOLS = [
    _tool("pc_windows", "Окна на компьютере. list покажет открытые окна с номерами, остальные действия делаются с окном по номеру.", ("action",),
          action=(S, "list, focus, minimize, maximize, restore, close (спросит пользователя)."), window=WINDOW),
    _tool("pc_launch", "Открыть программу по названию: ищет на всём компьютере. Если программы нет, а есть известный сайт с таким именем, открывает сайт.", ("app",), app=(S, "Название программы или сервиса.")),
    _tool("pc_open", "Открыть сайт, файл или папку.", ("target",), target=(S, "Ссылка http(s) или полный путь.")),
    _tool("pc_volume", "Громкость.", ("action",), action=(S, "get, set, up, down, mute, unmute."), level=(I, "0–100 для set.")),
    _tool("pc_media", "Музыка и видео, которые уже открыты.", ("action",), action=(S, "play_pause, next, previous, stop.")),
    _tool("pc_music", "Найти музыку в Spotify или на YouTube.", ("query",), query=(S, "Что искать.")),
    _tool("pc_read_screen", "Прочитать, что в окне: тексты и кнопки с номерами. Начни с него, это быстрее снимка.", ("window",), window=WINDOW,
          mode=(S, "a11y (по умолчанию) или ocr, если текст нарисован.")),
    _tool("pc_screenshot", "Снимок экрана или окна в файл. Вернёт путь к картинке.", window=WINDOW),
    _tool("pc_click", "Нажать в окне: на элемент из pc_read_screen или в точку снимка этого окна.", ("window",), window=WINDOW,
          element=(I, "Номер элемента из pc_read_screen."), x=(I, "Точка на последнем снимке окна."), y=(I, "Точка на последнем снимке окна."),
          button=(S, "left или right."), double=(B, "Двойное нажатие.")),
    _tool("pc_type", "Напечатать текст в окне. Перевод строки нажмёт Enter и спросит пользователя.", ("window", "text"), window=WINDOW, text=(S, "До 2000 знаков.")),
    _tool("pc_hotkey", "Нажать сочетание клавиш в окне.", ("window", "keys"), window=WINDOW, keys=(S, "Например Ctrl+S, Enter, F5.")),
    _tool("pc_scroll", "Прокрутить окно.", ("window", "direction"), window=WINDOW, direction=(S, "up, down, left, right."), amount=(I, "1–20.")),
    _tool("pc_clipboard", "Буфер обмена.", ("action",), action=(S, "read или write."), text=(S, "Для write.")),
    _tool("pc_telegram", "Telegram на компьютере: открыть чат, сохранить в «Избранное», отправить сообщение (спросит пользователя).", ("action",),
          action=(S, "open, save, send."), chat=(S, "Имя чата."), text=(S, "Текст.")),
    _tool("pc_point", "Показать пользователю место на экране стрелкой и рамкой.", ("window",), window=WINDOW, element=(I, "Номер элемента из pc_read_screen."),
          x=(I, "Точка на последнем снимке окна."), y=(I, "Точка на последнем снимке окна."), label=(S, "Короткая подпись.")),
    _tool("pc_power", "Заблокировать, усыпить, перезагрузить или выключить компьютер.", ("action",), action=(S, "lock, sleep, restart, shutdown.")),
]
SHELL = _tool("pc_shell", f"Выполнить команду {'zsh (macOS)' if sys.platform == 'darwin' else 'PowerShell'}. Пользователь увидит её целиком и разрешит или откажет.", ("command",),
              command=(S, "Команда."), cwd=(S, "Полный путь рабочей папки."))
COUNCIL_TOOLS = [
    _tool("council_overview", "Что сейчас в AI Council: комнаты, участники, подключения, разделы."),
    _tool("council_discuss", "Начать обсуждение в совете: новое или следующим раундом в указанной комнате.", ("question",),
          question=(S, "Полный вопрос для участников."), room=(S, "Комната по id или названию. Пусто: новая."), title=(S, "Название новой комнаты.")),
    _tool("council_delegate", "Поручить работу одному агенту напрямую, без совета. Открытая программа получит задание в своём окне, иначе агент работает в фоне и результат придёт в чат.", ("task",),
          task=(S, "Задание целиком, со всем нужным контекстом."), agent=(S, "claude, codex или antigravity. Пусто: кто свободен.")),
    _tool("council_round", "Управлять обсуждением.", ("action",), action=(S, "next, stop, resume, summary, verdict."), room=(S, "Пусто: открытая комната.")),
    _tool("council_read", "Прочитать последние ответы или вердикт совета.", room=(S, "Пусто: открытая комната."), limit=(I, "Сколько сообщений, до 20.")),
    _tool("council_rooms", "Комнаты: создать, открыть, переименовать, очистить, удалить.", ("action",), action=(S, "create, open, rename, clear, delete."),
          room=(S, "id или название."), title=(S, "Новое название."), kind=(S, "council, work или chat."), project_dir=(S, "Папка проекта.")),
    _tool("council_members", "Участники совета.", ("action",), action=(S, "add, change, remove, resume."), member=(S, "Имя участника."), room=(S, "Пусто: открытая комната."),
          changes=(O, "name, provider_id, model, effort, enabled, color, avatar_id.")),
    _tool("council_settings", "Настройки AI Council и персонажа с текущими и допустимыми значениями.", query=(S, "Слова для поиска: тема, голос, бюджет…")),
    _tool("council_set", "Изменить настройку из council_settings.", ("name", "value"), name=(S, "Имя настройки."), value=(S, "Новое значение."), room=(S, "Для настроек комнаты.")),
    _tool("council_open", "Открыть пользователю раздел AI Council.", ("section",), section=(S, ", ".join(SECTIONS))),
    _tool("council_remember", "Запомнить о пользователе надолго.", ("text",), text=(S, "Факт или правило.")),
    _tool("council_remind", "Поставить напоминание.", ("title", "remind_at"), title=(S, "О чём."), remind_at=(S, "Время ISO: 2027-01-15T10:00.")),
    _tool("council_doctor", "Проверить, всё ли в AI Council работает."),
]
# For the app the character is attached to: its voice and ears besides the eyes and hands
AGENT_TOOLS = [
    _tool("character_say", "Сказать пользователю вслух через персонажа на экране. Коротко, без разметки.", ("text",), text=(S, "1–3 фразы.")),
    _tool("character_ask", "Спросить через персонажа и дождаться ответа голосом или с клавиатуры. Ответ — разговор, а не разрешение на необратимое.", ("text",),
          text=(S, "Вопрос."), wait_seconds=(I, "Сколько ждать, 10–300. По умолчанию 60.")),
]
