"""Phrases the character carries out by itself, without any model: Council first, then the computer.

The computer part is the router of the original Ywon (hands.helper, op `route`). Here its answer is carried out: the
permissions and the cards are in hands.py. None means that the phrase is a conversation and a model has to answer.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .. import memory, storage
from . import apps, character, companion, control, hands

_NAME = re.compile(r"^\s*(?:эй|слушай|привет|hey)?[\s,]*(?:ювон|юван|ю\s?вон|ywon|you\s?won)[\s,.!:—-]+", re.I)
_LEAD = re.compile(r"^(?:пожалуйста|плиз|давай(?:те)?|ну|можешь|а)[\s,]+", re.I)
_COUNCIL = r"(?:совет[а-я]*|консилиум[а-я]*|(?:ai\s+)?council)"
_DISCUSS = re.compile(
    rf"^(?:(?:начни|начать|запусти|открой|проведи|устрой|собери|созови|start)\s+(?:нов\w+\s+|a\s+)?(?:обсуждение|дискусси\w+|{_COUNCIL}|discussion)"
    rf"(?:\s+(?:на\s+тему|по\s+теме|по\s+поводу|о|об|обо|про|about|on|:))?"
    rf"|(?:обсудите|обсуди)(?:\s+(?:на|в|с)\s+{_COUNCIL})?"
    rf"|(?:спроси|вынеси\s+на|отправь\s+(?:в|на))\s+(?:у\s+)?{_COUNCIL}|ask\s+(?:the\s+)?council)[\s,:—-]+(.{{4,}})$", re.I | re.S)
_OPEN = r"(?:открой|покажи|перейди\s+(?:в|на)|зайди\s+в|open|show)"
_FEMININE = re.compile(
    r"\b(Закры|Сверну|Разверну|Откры|Останови|Запомни|Подсвети|Отправи|Записа|Нача|Созда|Убра|Удали|Очисти|Измени|Добави|Отвяза|Спроси|Напечата|Включи|Забы|Поня)ла\b", re.I)

# Words of a phrase -> the page
_PAGES = (
    (r"персонаж|ювон|внешн\w+ вид|трей|привязк|character|ywon", "settings:character"),
    (r"подключени|ключ|api|модел|connection|keys|models", "settings:connections"),
    (r"памят|напоминани|правил|memory|reminder", "settings:memory"),
    (r"голос|диктовк|микрофон|озвучк|voice|dictation|microphone", "settings:voice"),
    (r"телефон|телеграм|telegram|удал[её]нн|phone|remote", "settings:remote"),
    (r"безопасност|разрешени|доступ|security|permission", "settings:security"),
    (r"доктор|диагностик|проверк|doctor|diagnostic", "settings:doctor"),
    (r"помощь|инструкци|справк|help|guide", "settings:help"),
    (r"участник|состав|настро\w+ совет|members", "members"),
    (r"работ|проект|терминал|файл|\bwork|project|terminal|files", "work"),
    (r"помощник|чат|assistant|chat", "assistant"),
    (r"консилиум|совет|зал|council", "council"),
)


def voiced(text: str) -> str:
    """The texts are written in the feminine. The man says "открыл"."""
    if not character.male():
        return text
    return re.sub(r"\bНашла\b", "Нашёл", _FEMININE.sub(r"\1л", text)).replace("не нашла", "не нашёл").replace("Не дождалась", "Не дождался")


def clean(text: str) -> str:
    line = " ".join((text or "").split())
    line = _NAME.sub("", line)
    return _LEAD.sub("", line).strip()


_CORRECTION = re.compile(r"^(?:(?:ой|нет|не\s+то|неправильно|стоп|стой|погоди|подожди|постой|точнее|вернее|лучше|а|и|ещ[её]|also|no|wait|and)[\s,.!…]+)+", re.I)


def corrected(text: str) -> str:
    """«Ой, нет, лучше открой блокнот» -> the command itself."""
    return _CORRECTION.sub("", clean(text)) or text


async def council(text: str) -> dict[str, Any] | None:
    """Commands about AI Council itself."""
    from . import computer

    line = clean(text)
    low = line.casefold().replace("ё", "е").strip(" .!?")
    if not low or len(line) > 4000 or not computer.get_permissions()["app_control"]:
        return None
    if for_app := task_for_app(text):
        return {"ok": True, "message": "", "agent": for_app[0], "text": for_app[1], "task": True}
    done: str | None = None
    room: dict[str, Any] | None = None
    if m := _DISCUSS.match(line):
        room = await control.discuss(m[1].strip())
        done = f"Совет обсуждает: «{room['title']}»."
    elif re.fullmatch(rf"(?:что\s+)?(?:решил|ответил|говорит|надумал|придумал)[аи]?\s+{_COUNCIL}|(?:что|как)\s+(?:там\s+)?{_COUNCIL}(?:\s+(?:решил|ответил|думает))?", low):
        done = await asyncio.to_thread(control.read_room)
    elif re.fullmatch(r"(?:начни\s+|запусти\s+|давай\s+)?(?:следующ\w+|еще\s+один|нов\w+)\s+раунд|next\s+round", low):
        done = await control.round_action("next")
    elif re.fullmatch(rf"(?:останови|прерви|прекрати|стоп)\s+(?:{_COUNCIL}|обсуждение|раунд|дискусси\w+)|stop\s+(?:the\s+)?(?:council|round)", low):
        done = await control.round_action("stop")
    elif re.fullmatch(rf"продолжи\s+(?:{_COUNCIL}|обсуждение|раунд|дискусси\w+)", low):
        done = await control.round_action("resume")
    elif re.fullmatch(rf"(?:подведи|сведи|собери)\s+итоги?(?:\s+(?:{_COUNCIL}|обсуждения|дискуссии))?|summari[sz]e\s+(?:the\s+)?council", low):
        done = await control.round_action("summary")
    elif re.fullmatch(rf"(?:вынеси|сделай|дай|собери)\s+(?:итоговый\s+)?вердикт(?:\s+{_COUNCIL})?", low):
        done = await control.round_action("verdict")
    elif re.fullmatch(rf"(?:сверни|спрячь|скрой|убери)\s+(?:окно\s+)?(?:приложение|{_COUNCIL}|главное\s+окно)(?:\s+в\s+трей)?", low):
        await control._server().ws_manager.broadcast({"type": "desktop_command", "command": "hide_main"})
        done = "Свернула в трей."
    elif re.fullmatch(rf"{_OPEN}\s+(?:главное\s+окно|приложение|окно\s+(?:приложения|консилиума|совета))", low):
        done = await control.open_section("council")
    elif m := re.fullmatch(rf"{_OPEN}\s+(?:мне\s+)?(?:the\s+)?(раздел|вкладку|страницу|настройки|settings|section|page)?\s*(.*)", low):
        page = next((p for rx, p in _PAGES if re.search(rx, m[2])), "") if m[1] or re.fullmatch(rf"{_COUNCIL}|помощник\w*|доктор\w*|работ\w*", m[2]) else ""
        if m[1] in ("настройки", "settings") and not m[2]:
            page = "settings:connections"
        if page:
            done = await control.open_section(page)
    elif re.fullmatch(r"(?:(?:сверни(?:сь)?|спрячься|превратись|стань|collapse|turn)\s+)?(?:в\s+|to\s+|into\s+)?(?:the\s+|a\s+)?(?:реактор(?:ом)?|reactor)", low):
        await control.set_character({"mode": "reactor"})
        done = "Свернула в реактор."
    elif m := _WHO.fullmatch(low):
        await control.set_character({"characterId": "ignis" if m["man"] else "ywon"})
        done = "Готово, теперь так."
    elif quick := _setting(low):
        done = await control.change(*quick, confirm=_never)
    elif re.fullmatch(r"(?:отвяжись|отцепись|открепись)(?:\s+от\s+.+)?", low):
        done = await control.attach(companion.NONE)
    elif m := re.fullmatch(r"(?:привяжись|прикрепись|закрепись|переключись\s+на\s+работу)\s+(?:к|на|за|с)\s+(.+)", low):
        target = _target(m[1])
        if target:
            done = await control.attach(target)
    if done is None:
        return None
    return {"ok": True, "message": done, **({"room_id": room["id"]} if room else {})}


_SET = r"(?:включи|поставь|сделай|переключи(?:сь)?(?:\s+на)?|смени(?:\s+на)?|switch\s+to|turn\s+on|set)"


# "смени персонажа на мужского", "говори мужским голосом", "стань девушкой": the character and the voice go together
_SEX = r"(?:(?P<man>мужск\w+|мужчин\w+|парн\w+|male|man)|женск\w+|женщин\w+|девушк\w+|female|woman)"
_WHO = re.compile(rf"(?:(?:смени|поменяй|переключи(?:сь)?|включи|поставь|сделай|верни|говори|switch|change|turn\s+on|use)\s+(?=.*(?:голос|персонаж|voice|character))"
                  rf"|(?:стань|превратись|become)\s+)(?:(?:the|a|to|your|на|в|голос(?:ом)?|персонажа?|voice|character)\s+)*{_SEX}(?:\s+(?:голос(?:ом)?|персонаж(?:а|ем)?|voice|character))?")


def _setting(low: str) -> tuple[str, Any] | None:
    """The settings people ask for most: they must not wait for a model."""
    if m := re.fullmatch(rf"{_SET}\s+(?:(темн|dark|ночн)|(светл|light|дневн))\w*\s+(?:тему|режим|theme|mode)", low):
        return "theme", "dark" if m[1] else "light"
    if m := re.fullmatch(rf"{_SET}\s+(?:(русск|russian)|(английск|english))\w*(?:\s+(?:язык(?:\s+интерфейса)?|интерфейс|language))?", low):
        return "lang", "ru" if m[1] else "en"
    if m := re.fullmatch(r"(не\s+)?(?:сворачивай|прячь|убирай)(?:ся)?\s+(?:окно\s+|приложение\s+)?в\s+трей(?:\s+(?:при\s+закрытии|по\s+крестику))?", low):
        return "close_to_tray", not m[1]
    return None


async def _never(_title: str, _details: list[str]) -> bool:
    return False  # none of these settings asks


def _target(words: str) -> str:
    table = ((r"клод|claude", "claude"), (r"кодекс|codex", "codex"), (r"антигравит|antigravity", "antigravity"), (r"курсор|cursor", "cursor"),
             (r"vs\s*code|вс\s*код|код|студи", "vscode"), (r"виндсерф|windsurf", "windsurf"), (r"консилиум|совет|council", companion.NONE))
    return next((t for rx, t in table if re.search(rx, words)), "")


# ---------- The computer ----------

_WHAT_IS_OPEN = re.compile(
    r"(?:скажи\s+|покажи\s+)?(?:какие|что\s+за)\s+(?:у\s+меня\s+)?(?:сейчас\s+)?(?:окна|программы|приложения)\s+(?:у\s+меня\s+)?(?:сейчас\s+)?(?:открыты|запущены|работают)(?:\s+сейчас)?"
    r"|что\s+(?:у\s+меня\s+)?(?:сейчас\s+)?(?:открыто|запущено)(?:\s+(?:сейчас|на\s+экране|на\s+компьютере))*"
    r"|(?:what|which)\s+(?:windows|programs|apps)\s+are\s+(?:open|running)(?:\s+now)?")


async def _open_windows() -> str:
    hands.check("windows")
    titles = [" ".join(w["title"].split())[:70] for w in await hands.helper.call("match", match=None, **{"except": None}, active=False) if w["title"].strip()]
    if not titles:
        return "Открытых окон не вижу."
    more = f" И ещё {len(titles) - 8}." if len(titles) > 8 else ""
    return f"Открыто: {'; '.join(titles[:8])}.{more}"

async def pc(text: str, confirm: hands.Confirm) -> dict[str, Any] | None:
    """`agent` in the answer: the user has asked for a certain agent, and `text` is what to ask."""
    if not hands.available():
        return None
    try:
        if _WHAT_IS_OPEN.fullmatch(clean(text).casefold().replace("ё", "е").strip(" .!?")):
            return {"ok": True, "message": await _open_windows()}
        route = await hands.helper.call("route", timeout=20, text=text)
        return await _carry_out(route, text, confirm)
    except hands.HandsError as exc:
        return {"ok": False, "message": str(exc), "refused": isinstance(exc, hands.Denied)}


async def _carry_out(route: dict[str, Any], text: str, confirm: hands.Confirm) -> dict[str, Any] | None:
    kind, say = route["kind"], voiced(route.get("say") or "Готово.")
    ok = lambda message=say, **extra: {"ok": True, "message": voiced(message), **extra}  # noqa: E731
    if kind in ("chat", "agent", "chapter", "remember", "recall", "forget"):
        if kind == "remember":
            return ok(await control.remember(route["text"]))
        if kind == "recall":
            found = [p for p in memory.list_preferences() if not route["query"] or route["query"].casefold()[:5] in f"{p['key']} {p['value']}".casefold()]
            return ok("Помню: " + "; ".join(p["value"] for p in found[:6]) + ".") if found else None
        return None  # a conversation
    if kind == "stop":
        return ok("", command="stop_all")
    if kind == "reply":
        return ok(route["text"])
    if kind == "mode":
        await control.set_character({"mode": route["mode"]})
        return ok()
    if kind == "wakeReply":
        await control.set_character({"wakeReply": route["on"]})
        return ok()
    if kind == "stress":
        await control.set_character({"sayStress": {**character.get_settings()["sayStress"], route["word"]: route["marked"]}})
        return ok(f"Запомнила: {route['word']}.")
    if kind == "panel":
        page = {"api": "connections", "net": "connections", "agents": "connections", "brain": "character", "voice": "character", "look": "character",
                "characters": "character", "security": "security", "tasks": "memory", "commitments": "memory", "about": "help"}.get(route["section"])
        return ok(await control.open_section(f"settings:{page}")) if page else None
    if kind == "runner":
        name = "antigravity" if route["runner"] == "gemini" else route["runner"]
        if route.get("text"):
            return {"ok": True, "message": "", "agent": name, "text": route["text"], "task": not is_question(clean(text)) and not is_question(route["text"])}
        return ok(await control.attach(name))
    if kind == "send":
        return ok(await press_enter())
    if kind == "windows":
        return await _windows(route, confirm, ok)
    if kind == "page":
        window = await hands.helper.call("active")
        if not window:
            return {"ok": False, "message": "Не вижу открытого окна."}
        act = route["act"]
        if act["do"] == "scroll":
            await hands.tool("ywon_scroll", {"window": window["hwnd"], "direction": act["direction"], "amount": act["amount"]}, confirm)
        else:
            await hands.tool("ywon_hotkey", {"window": window["hwnd"], "keys": act["keys"]}, confirm)
        return ok()
    if kind == "play":
        return ok(await music(route["query"], confirm))
    if kind == "note":
        if route["compose"]:
            return None  # a model has to write the text first
        if not route["text"]:
            return ok(await hands.telegram("open", "", "", confirm))
        return ok(await hands.telegram("save", "", route["text"], confirm))
    if kind == "many":
        said: list[str] = []
        for i, part in enumerate(route["parts"]):
            before = await hands.helper.call("active") if part["route"]["kind"] == "tool" and i + 1 < len(route["parts"]) else None
            try:
                res = await _carry_out(part["route"], part["text"], confirm)
            except hands.HandsError as exc:
                res = {"ok": False, "message": str(exc), "refused": isinstance(exc, hands.Denied)}
            if res is None or not res["ok"]:
                return {**(res or {}), "ok": False, "message": " ".join([*said, res["message"] if res else "Не получилось.", "Дальше не продолжаю."]),
                        "missing": "", "done": " ".join(said)}
            said.append(res["message"])
            for _ in range(20):  # the next step belongs to the window that is opening now
                now = await hands.helper.call("active") if before else None
                if not before or (now or {}).get("hwnd") != before["hwnd"]:
                    break
                await asyncio.sleep(0.2)
        return ok(" ".join(dict.fromkeys(said)))
    if kind == "tool":
        return await _tool(route, text, confirm, ok)
    return None


async def _tool(route: dict[str, Any], text: str, confirm: hands.Confirm, ok: Any) -> dict[str, Any] | None:
    name, args = route["tool"], route["args"]
    if name == "ywon_telegram":
        return ok(await hands.telegram(args["action"], args.get("chat") or "", args.get("text") or "", confirm))
    if name == "ywon_open" and str(args["target"]).startswith("@"):
        args = {"target": await hands.helper.call("folder", id=args["target"][1:]) or "missing"}
    if name == "ywon_screenshot":
        shot = await screenshot("", confirm)
        return ok("Вот снимок экрана.", **shot)
    if name != "ywon_launch":
        await hands.tool(name, args, confirm)
        return ok()
    try:
        return ok(await apps.launch(args["app"], confirm, sites=not route.get("play")))
    except apps.NotFound as exc:
        if route.get("play"):  # the wish to hear something
            return ok(await music(route["play"], confirm))
        return _missing(args["app"], exc)


def _missing(name: str, problem: Exception) -> dict[str, Any]:
    return {"ok": False, "message": voiced(str(problem)), "missing": name}


def unfinished(done: dict[str, Any]) -> str:
    """A simple command did not work. What a model has to know, so that it finds out what was meant and does it."""
    already = f" Уже сделано, не повторяй: {done['done']}" if done.get("done") else ""
    return (f"(Простая команда не справилась: {done.get('message') or done.get('error')}{already} Фраза могла быть распознана или сказана неточно. "
            "Пойми, что имелось в виду, и сделай это своими инструментами: другое название, другая программа, сайт, поиск в браузере, взгляд на экран. "
            "Не отвечай «не могу» или «не нашла», пока не попробовал другой способ. Если смысл неясен, задай один короткий вопрос.)")


async def look_in_browser(what: str, confirm: hands.Confirm) -> str:
    await hands.tool("ywon_open", {"target": f"https://www.google.com/search?q={quote(what)}"}, confirm)
    return voiced(f"Программы «{what}» на компьютере нет. Открыла поиск в браузере.")


async def _windows(route: dict[str, Any], confirm: hands.Confirm, ok: Any) -> dict[str, Any]:
    hands.check("windows")
    found = await hands.helper.call("match", match=route["match"], **{"except": route["except"], "active": bool(route.get("active"))})
    action = route["action"]
    if not found:
        if action == "focus":
            try:
                return ok(await apps.launch(route["match"], confirm))
            except apps.NotFound as exc:
                return _missing(route["match"], exc)
        return {"ok": False, "message": f"Не вижу открытого окна «{route['match']}»." if route["match"] else "Открытых окон не вижу."}
    if action == "close":
        await hands.tool("ywon_windows", {"action": "close", "windows": [w["hwnd"] for w in found[:20]]}, confirm)
    else:
        for w in found[:1] if action in ("focus", "maximize") else found[:20]:
            await hands.tool("ywon_windows", {"action": action, "window": w["hwnd"]}, confirm)
    return ok()


async def music(query: str, confirm: hands.Confirm) -> str:
    done = await hands.perform(await hands.helper.call("music", query=query), confirm)
    where = "в Spotify" if (done or {}).get("where") == "spotify" else "на YouTube"
    return f"Открыла поиск «{query}» {where}. Нажмите на нужное, и заиграет." if query else f"Открыла музыку {where}. Выберите, что включить."


async def screenshot(window: str, confirm: hands.Confirm) -> dict[str, Any]:
    """Saved among the pictures of the assistant's chat, so the chat shows it and a model can open the file."""
    import base64
    import uuid

    from ..security import paths

    shot = await hands.tool("ywon_screenshot", {"window": window} if window else {}, confirm)
    data = shot.get("png") or shot.get("data") or shot.get("image") or ""
    if not data:
        raise hands.HandsError("Не удалось снять экран.")
    room = storage.ensure_assistant_room()["id"]
    folder = paths.room_uploads(room)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"screen_{uuid.uuid4().hex[:8]}.{'jpg' if str(shot.get('mime', '')).endswith('jpeg') else 'png'}"
    (folder / name).write_bytes(base64.b64decode(data))
    return {"path": str(folder / name), "url": f"/api/uploads/{room}/{name}", "width": shot.get("width"), "height": shot.get("height")}


# ---------- A task for an AI app ----------

_WHOM = r"(?P<who>клод\w*|claude|кодекс\w*|codex|антигравити|antigravity|агент\w*|программ\w*)"
_WORK = r"(?:задач\w*|задани\w*)"
_TASK = re.compile(
    rf"^(?:(?:дай|поставь|отправь|передай|поручи|скинь|закинь|кинь|создай|напиши)\s+(?:(?:эту|новую|такую|ему|ещ[её]\s+одну)\s+)?"
    rf"(?:{_WORK}\s+(?:(?:в|для|на)\s+)?{_WHOM}|(?:в|для)?\s*{_WHOM.replace('who', 'whom')}\s+{_WORK})"
    rf"|(?:поручи|передай|скажи|попроси|пусть)\s+{_WHOM.replace('who', 'whose')})"
    rf"[\s,:—-]+(?:(?:что(?:бы)?|пусть)\s+)?(?:он[аи]?\s+)?(?P<task>.{{4,}})$", re.I | re.S)


_TASK_EN = re.compile(r"^(?:give\s+(?P<who>claude|codex|antigravity|the\s+agent)\s+(?:a|the|this)\s+task|(?:ask|tell)\s+(?P<whose>claude|codex|antigravity|the\s+agent))"
                      r"[\s,:—-]+(?:to\s+)?(?P<task>.{4,})$", re.I | re.S)


def task_for_app(text: str) -> tuple[str, str] | None:
    """"Дай задачу антигравити, чтобы он написал песенку" -> who and what. "Агенту" is the app the character is attached to."""
    from . import computer

    m = _TASK.match(clean(text)) or _TASK_EN.match(clean(text))
    if not m:
        return None
    who = next(v for k, v in m.groupdict().items() if v and k != "task").casefold()
    target = _target(who) if not re.match(r"агент|программ|the\s", who) else computer.get_permissions()["target_mode"]
    return (target, m["task"].strip()) if target in companion.TARGETS and companion.TARGETS[target].cli else None


_QUESTION = re.compile(r"\?\s*$|^(?:что|чем|как|почему|зачем|где|когда|кто|сколько|как(?:ой|ая|ое|ие)|есть\s+ли|спроси|узнай|расскажи|объясни)\b", re.I)


def is_question(text: str) -> bool:
    return bool(_QUESTION.search(text.strip()))


def opens_in_app(target: str) -> bool:
    """The task can appear in the window of the app: it is open, takes links with a text, and the hands may work."""
    from . import computer

    perms = computer.get_permissions()
    return bool(target in companion.TARGETS and companion.TARGETS[target].new_chat and hands.available()
                and perms[hands.PERMISSION["launch"]] and perms[hands.PERMISSION["input"]] and companion.presence.has_window(target))


async def hand_over(target: str, task: str, confirm: hands.Confirm | None = None) -> str:
    """The task appears in the app itself as a new chat, and the app works on it before the eyes of the user.
    Without `confirm` the user has just asked for it in these very words."""
    app = companion.TARGETS[target]
    if confirm and not await confirm(f"Передать задачу в {app.name}?", [task]):
        raise hands.Denied("Пользователь не разрешил передать задачу. Не повторяй и не ищи обход.")
    before = await asyncio.to_thread(_newest_chat, target)
    await asyncio.to_thread(_open_link, app.new_chat.format(quote(task[:6000], safe="")))
    exes = {e.removesuffix(".exe") for e in app.exes}
    for _ in range(40):  # the app comes to the front and draws the new chat
        await asyncio.sleep(0.25)
        window = await hands.helper.call("active")
        if window and str(window.get("process", "")).casefold().removesuffix(".exe") in exes:
            break
    else:
        raise hands.HandsError(f"{app.name} не вышел на передний план. Текст задачи ждёт в его новом чате: нажмите там ввод.")
    await asyncio.sleep(1.2)

    async def asked(_title: str, _details: list[str]) -> bool:
        return True

    await hands.tool("ywon_hotkey", {"window": window["hwnd"], "keys": "Enter"}, asked)
    if before is None:
        return f"Открыла в {app.name} новый чат с этой задачей и нажала ввод."
    for _ in range(24):
        await asyncio.sleep(0.25)
        if (await asyncio.to_thread(_newest_chat, target) or 0) > before:
            return f"Передала задачу в {app.name}: он начал новый чат."
    return f"Открыла {app.name} с текстом задачи, но не вижу, что он начал. Проверьте новый чат и нажмите в нём ввод."


def _newest_chat(target: str) -> float | None:
    """When the app has last written to its chats. None: this app does not tell."""
    folder = Path.home() / ".gemini" / "antigravity" / "conversations"
    if target != "antigravity" or not folder.is_dir():
        return None
    return max((f.stat().st_mtime for f in folder.iterdir()), default=0.0)


def _open_link(link: str) -> None:
    if sys.platform != "win32":
        subprocess.run(["/usr/bin/open", link], check=True, timeout=20, capture_output=True)
    elif len(link) < 2000:
        os.startfile(link)  # type: ignore[attr-defined]
    else:  # Windows itself cuts long links. The program that is registered for them takes any length
        import winreg

        try:
            line = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"{link.split(':')[0]}\shell\open\command")
        except OSError as exc:
            raise hands.HandsError("Программа не принимает ссылки.") from exc
        parts = [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', line)]
        subprocess.Popen([p.replace("%1", link) for p in parts], close_fds=True)


_typed: dict[str, Any] = {}


async def deliver(target: str, text: str, confirm: hands.Confirm) -> str:
    """Type the phrase into the window of the app. Enter only at the word "отправь"."""
    exes = {e.removesuffix(".exe") for e in companion.TARGETS[target].exes}
    windows = [w for w in await hands.helper.call("processWindows") if w["process"].casefold() in exes]
    if not windows:
        raise hands.HandsError(f"Не вижу окна {companion.TARGETS[target].name}.")
    window = windows[0]
    await hands.tool("ywon_windows", {"action": "focus", "window": window["hwnd"]}, confirm)
    await hands.tool("ywon_type", {"window": window["hwnd"], "text": " ".join(text.split())[:2000]}, confirm)
    _typed.clear()
    _typed.update(window=window["hwnd"], pid=window["pid"], at=asyncio.get_running_loop().time())
    return voiced(f"Напечатала в {companion.TARGETS[target].name}. Скажите «отправь», и я нажму ввод.")


async def press_enter() -> str:
    if not _typed or asyncio.get_running_loop().time() - _typed["at"] > 180:
        return "Отправлять нечего."
    window = _typed["window"]
    _typed.clear()

    async def said(_title: str, _details: list[str]) -> bool:
        return True  # the user has just said "отправь" about the text on the screen

    await hands.tool("ywon_hotkey", {"window": window, "keys": "Enter"}, said)
    return "Отправила."
