"""Phrases the character carries out by itself, without any model: Council first, then the computer.

The computer part is the router of the original Ywon (hands.helper, op `route`). Here its answer is carried out: the
permissions and the cards are in hands.py. None means that the phrase is a conversation and a model has to answer.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from .. import memory, storage
from . import character, companion, control, hands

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
    """The texts are written in the feminine. A man's voice says "открыл"."""
    voice = character.get_settings()["voiceId"]
    if not ("vosk-male" in voice or re.search(r"-m\d$", voice)):
        return text
    return re.sub(r"\bНашла\b", "Нашёл", _FEMININE.sub(r"\1л", text)).replace("не нашла", "не нашёл").replace("Не дождалась", "Не дождался")


def clean(text: str) -> str:
    line = " ".join((text or "").split())
    line = _NAME.sub("", line)
    return _LEAD.sub("", line).strip()


async def council(text: str) -> dict[str, Any] | None:
    """Commands about AI Council itself."""
    from . import computer

    line = clean(text)
    low = line.casefold().replace("ё", "е").strip(" .!?")
    if not low or len(line) > 4000 or not computer.get_permissions()["app_control"]:
        return None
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
        return {"ok": False, "message": str(exc)}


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
            return {"ok": True, "message": "", "agent": name, "text": route["text"]}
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
                return {"ok": False, "message": " ".join([*said, str(exc), "Дальше не продолжаю."])}
            if res is None or not res["ok"]:
                return {"ok": False, "message": " ".join([*said, res["message"] if res else "Не получилось.", "Дальше не продолжаю."])}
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
    try:
        await hands.tool(name, args, confirm)
    except hands.Denied:
        raise
    except hands.HandsError:
        if name != "ywon_launch":
            raise
        # The original says so too: a program that is not there, or the wish to hear something
        if route.get("play"):
            return ok(await music(route["play"], confirm))
        return {"ok": False, "message": voiced(f"Не нашла программу «{args['app']}». Назовите её так, как она записана в меню «Пуск».")}
    return ok()


async def _windows(route: dict[str, Any], confirm: hands.Confirm, ok: Any) -> dict[str, Any]:
    hands.check("windows")
    found = await hands.helper.call("match", match=route["match"], **{"except": route["except"], "active": bool(route.get("active"))})
    action = route["action"]
    if not found:
        if action == "focus":
            await hands.tool("ywon_launch", {"app": route["match"]}, confirm)
            return ok(f"Открываю {route['match']}.")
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


# ---------- Typing into the window of the attached app ----------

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
