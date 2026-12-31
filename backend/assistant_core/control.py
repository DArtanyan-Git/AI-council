"""AI Council in the hands of the character: every section and setting, by name.

Each setting goes through the same function of the server as a click in the window, so the checks, the messages to the open
windows and the storage are one. What opens the computer or spends money asks the user with a card. Keys and passwords are
never set from a conversation: the character opens the right page instead.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from fastapi import HTTPException

from .. import config, connections, mcp_installer, memory, storage, web_tools
from ..character_tools import SECTIONS
from ..voice.engine import voice_settings
from . import character, companion, computer, hands

Confirm = hands.Confirm


class ControlError(RuntimeError):
    """Shown to the user or to the model."""


class Refused(ControlError):
    """The user said no: nobody else may try it."""


def _server() -> Any:
    from .. import server  # the server imports this package

    return server


async def _call(coro: Awaitable[Any]) -> Any:
    """A refusal of a page of the server becomes an answer for the character."""
    try:
        return await coro
    except HTTPException as exc:
        raise ControlError(str(exc.detail)) from exc
    except ValueError as exc:
        raise ControlError(str(exc)) from exc


# ---------- Rooms ----------

def council_room(room: str = "") -> dict[str, Any]:
    """By id or a part of the title. Empty: the discussion the user has open, or the last one."""
    rooms = storage.list_rooms()
    if room:
        low = room.casefold().strip("«»\" ")
        found = next((r for r in rooms if r["id"] == room), None) or next((r for r in rooms if low in r["title"].casefold()), None)
        if not found:
            raise ControlError(f"Комната «{room}» не найдена.")
        return storage.get_room(found["id"]) or found
    active = storage.get_room(storage.get_active_room_id())
    if active and active.get("room_kind", "council") in ("council", "work"):
        return active
    last = next((r for r in rooms if r.get("room_kind", "council") == "council"), None)
    if not last:
        raise ControlError("Обсуждений ещё нет.")
    return storage.get_room(last["id"]) or last


def member(room: dict[str, Any], who: str) -> dict[str, Any]:
    low = who.casefold().strip("«»\" @")
    found = next((s for s in room["seats"] if s["id"] == who or s["name"].casefold() == low), None) or next(
        (s for s in room["seats"] if low in s["name"].casefold() or low in s["provider_id"]), None)
    if not found:
        raise ControlError(f"Участника «{who}» нет. Есть: {', '.join(s['name'] for s in room['seats'])}.")
    return found


async def discuss(question: str, room: str = "", title: str = "") -> dict[str, Any]:
    """A question for the council: in a new room, or as the next round of the named one."""
    server = _server()
    if room:
        target = council_room(room)
    else:
        same = storage.get_room(storage.get_active_room_id())  # the new council gets the members of the last one
        target = storage.create_room(title=title or question[:60], room_kind="council")
        if same and same.get("room_kind", "council") == "council" and same["seats"]:
            await _copy_members(same, target)
    sent = await _call(server.api_send_message(target["id"], server.SendMessageReq(content=question, mode="round")))
    await server.ws_manager.broadcast({"type": "rooms_updated"})
    if not sent["round"].get("started"):
        raise ControlError(sent["round"].get("error") or "Совет сейчас занят: дождитесь ответов или остановите раунд.")
    await server.ws_manager.broadcast({"type": "desktop_command", "command": "discussion", "room_id": target["id"]})
    return storage.get_room(target["id"]) or target


async def _copy_members(source: dict[str, Any], target: dict[str, Any]) -> None:
    fresh = storage.get_room(target["id"]) or target
    keep = ("name", "avatar_id", "color", "provider_id", "model", "debate_model", "effort", "enabled")
    for old, new in zip(source["seats"], fresh["seats"], strict=False):
        storage.update_seat(target["id"], new["id"], **{k: old[k] for k in keep if k in old and old[k] is not None})
    for old in source["seats"][len(fresh["seats"]):]:
        seat = storage.add_seat(target["id"], old["provider_id"], old["name"])
        storage.update_seat(target["id"], seat["id"], **{k: old[k] for k in keep if k in old and old[k] is not None})


async def round_action(action: str, room: str = "") -> str:
    server = _server()
    target = council_room(room)
    rid, title = target["id"], target["title"]
    if action == "stop":
        return f"Остановила обсуждение «{title}»." if await server.orchestrator.cancel_room(rid) else "Сейчас никто не отвечает."
    if action == "next":
        res = await _call(server.api_next_round(rid, server.NextRoundReq()))
        if not res.get("ok"):
            raise ControlError(res.get("error") or "Совет ещё отвечает.")
        return f"Начался раунд {res['round']} в «{title}»."
    if action == "resume":
        res = server.orchestrator.resume_interrupted_round(rid)
        if not res.get("started"):
            raise ControlError(res.get("error") or "Продолжать нечего.")
        return f"Продолжаю прерванный раунд в «{title}»."
    seat = next((s for s in target["seats"] if s["id"] == target.get("summary_seat_id")), None) or next(
        (s for s in target["seats"] if s["enabled"] and not s["paused_reason"]), None)
    if not seat:
        raise ControlError("В совете нет доступных участников.")
    if action == "summary":
        res = await _call(server.api_consolidate_spec(rid, server.ConsolidateReq(seat_id=seat["id"])))
        if not res.get("ok"):
            raise ControlError(res.get("error") or "Совет ещё отвечает.")
        return f"{seat['name']} сводит итоги «{title}»."
    if action == "verdict":
        server.orchestrator._in_background(server.orchestrator.synthesize_verdict(rid, seat["id"]))
        return f"{seat['name']} готовит вердикт по «{title}»."
    raise ControlError("Действие: next, stop, resume, summary или verdict.")


def read_room(room: str = "", limit: int = 6) -> str:
    target = council_room(room)
    head = f"«{target['title']}», раунд {target.get('current_round', 0)}, состояние: {target.get('round_status')}"
    if _server().orchestrator.is_room_busy(target["id"]):
        head += ", участники сейчас отвечают"
    if target.get("summary_digest"):
        return f"{head}\nВердикт:\n{target['summary_digest'][:4000]}"
    lines = [f"[{m['sender_label']}, раунд {m['round_num']}] {m['content'][:900]}" for m in storage.get_messages(target["id"], limit=max(1, min(20, limit)))]
    return head + "\n" + ("\n\n".join(lines) or "Сообщений ещё нет.")


async def rooms_action(action: str, room: str = "", title: str = "", kind: str = "council", project_dir: str = "", *, confirm: Confirm) -> str:
    server = _server()
    if action == "create":
        if kind not in ("council", "work", "chat"):
            raise ControlError("Вид комнаты: council, work или chat.")
        made = await _call(server.api_create_room(server.CreateRoomReq(title=title or "Новая дискуссия", project_dir=project_dir, room_kind=kind)))
        storage.set_active_room_id(made["room"]["id"])
        await open_section(kind if kind != "chat" else "assistant", made["room"]["id"])
        return f"Создала комнату «{made['room']['title']}» (id={made['room']['id']})."
    target = council_room(room)
    if action == "open":
        storage.set_active_room_id(target["id"])
        await open_section("work" if target.get("room_kind") == "work" else "council", target["id"])
        return f"Открыла «{target['title']}»."
    if action == "rename":
        if not title.strip():
            raise ControlError("Нужно новое название.")
        await _call(server.api_update_room(target["id"], server.UpdateRoomReq(title=title.strip())))
        await server.ws_manager.broadcast({"type": "rooms_updated"})
        return f"Комната теперь называется «{title.strip()}»."
    if action in ("clear", "delete"):
        what = "Удалить комнату" if action == "delete" else "Очистить переписку в комнате"
        if not await confirm(f"{what} «{target['title']}»", ["Вернуть это будет нельзя."]):
            raise Refused("Пользователь не разрешил.")
        await _call(server.api_delete_room(target["id"]) if action == "delete" else server.api_clear_room(target["id"]))
        return f"{'Удалила' if action == 'delete' else 'Очистила'} «{target['title']}»."
    raise ControlError("Действие: create, open, rename, clear или delete.")


async def members_action(action: str, room: str = "", who: str = "", changes: dict[str, Any] | None = None) -> str:
    server = _server()
    target, changes = council_room(room), dict(changes or {})
    if action == "add":
        made = await _call(server.api_add_seat(target["id"], server.AddSeatReq(provider_id=str(changes.pop("provider_id", "")), name=str(changes.pop("name", "")))))
        if changes:
            await _call(server.api_update_seat(target["id"], made["seat"]["id"], server.UpdateSeatReq(**_seat_changes(changes))))
        return f"Добавила участника {made['seat']['name']} в «{target['title']}»."
    seat = member(target, who)
    if action == "remove":
        await _call(server.api_remove_seat(target["id"], seat["id"]))
        return f"Убрала участника {seat['name']}."
    if action == "resume":
        await _call(server.api_resume_seat(target["id"], seat["id"]))
        return f"{seat['name']} снова в совете."
    if action == "change":
        await _call(server.api_update_seat(target["id"], seat["id"], server.UpdateSeatReq(**_seat_changes(changes))))
        return f"Изменила участника {seat['name']}: {', '.join(f'{k}={v}' for k, v in changes.items())}."
    raise ControlError("Действие: add, change, remove или resume.")


def _seat_changes(changes: dict[str, Any]) -> dict[str, Any]:
    allowed = ("name", "avatar_id", "color", "provider_id", "model", "debate_model", "effort", "enabled")
    wrong = [k for k in changes if k not in allowed]
    if wrong or not changes:
        raise ControlError(f"Можно менять: {', '.join(allowed)}.")
    return changes


# ---------- Settings ----------

@dataclass(frozen=True)
class Setting:
    about: str
    allowed: str
    read: Callable[[dict[str, Any] | None], Any]
    write: Callable[[Any, dict[str, Any] | None], Awaitable[Any]]
    guard: Callable[[Any], str] = lambda _value: ""  # what to ask before the change; empty: nothing
    of_room: bool = False


def desktop_settings() -> dict[str, Any]:
    try:
        saved = json.loads(storage.get_setting("desktop_settings", "{}") or "{}")
    except ValueError:
        saved = {}
    return {"close_to_tray": saved.get("close_to_tray", True) is not False}


async def set_desktop(**changes: Any) -> dict[str, Any]:
    now = {**desktop_settings(), **{k: bool(v) for k, v in changes.items() if v is not None}}
    storage.set_setting("desktop_settings", json.dumps(now))
    await _server().ws_manager.broadcast({"type": "desktop_settings", "settings": now})
    return now


async def set_character(changes: dict[str, Any]) -> dict[str, Any]:
    saved = character.set_settings(changes)
    await _server().ws_manager.broadcast({"type": "character_settings", "settings": saved})
    return saved


def _prefs(key: str) -> dict[str, Any]:
    try:
        return json.loads(storage.get_setting("ui_prefs", "{}") or "{}").get(key)
    except ValueError:
        return {}


def _ui(key: str, about: str, allowed: str, default: Any) -> Setting:
    async def write(value: Any, _room: Any) -> None:
        server = _server()
        await _call(server.api_set_ui_prefs(server.UiPrefsReq(**{key: value})))

    return Setting(about, allowed, lambda _r: _prefs(key) if _prefs(key) is not None else default, write)


def _room(key: str, about: str, allowed: str, guard: Callable[[Any], str] = lambda _v: "") -> Setting:
    async def write(value: Any, room: dict[str, Any] | None) -> None:
        server = _server()
        assert room
        fields = {key: value}
        if key == "budget_limit_usd" and value in (None, "", 0):
            fields = {"clear_budget_limit": True}
        if key == "yolo_mode" and value:
            fields["yolo_confirmed"] = True  # the card has been answered
        if key == "summary_seat_id":
            fields = {key: member(room, str(value))["id"]}
        await _call(server.api_update_room(room["id"], server.UpdateRoomReq(**fields)))

    return Setting(about, allowed, lambda r: (r or {}).get(key), write, guard, True)


def _voice(key: str, about: str, allowed: str) -> Setting:
    async def write(value: Any, _room: Any) -> None:
        server = _server()
        await _call(server.api_voice_settings(server.VoiceSettingsReq(**{key: value})))

    return Setting(about, allowed, lambda _r: voice_settings().get(key), write)


def _permission(key: str, about: str) -> Setting:
    async def write(value: Any, _room: Any) -> None:
        server = _server()
        await _call(server.api_set_assistant_perms(server.AssistantPermsReq(**{key: bool(value)})))

    return Setting(about, "true|false", lambda _r: computer.get_permissions().get(key), write,
                   lambda value: f"Дать помощнику разрешение: {about}" if value else "")


def _character(key: str) -> Setting:
    async def write(value: Any, _room: Any) -> None:
        await _call(set_character({key: value}))

    rule = character.FIELDS[key][1]
    allowed = "true|false" if rule is bool else "|".join(map(str, rule)) if isinstance(rule, tuple) else (
        f"{rule[0]}–{rule[1]}" if isinstance(rule, list) else {"point": '{"x":…,"y":…}', "hotkey": "Ctrl+Alt+Y", "name": "текст", "words": "слово → сло+во"}[rule])
    return Setting("персонаж: " + CHARACTER_ABOUT.get(key, key), allowed, lambda _r: character.get_settings()[key], write)


CHARACTER_ABOUT = {
    "characterId": "кто на экране: ywon женский, ignis мужской (голос меняется вместе с ним)",
    "mode": "вид: персонаж, реактор (знак Y) или тихий режим", "size": "размер", "placement": "место: угол или свободно", "corner": "угол экрана",
    "opacity": "непрозрачность, %", "glow": "цвет свечения", "energy": "живость движений", "lookAtCursor": "следить за курсором",
    "quickBar": "кнопка меню рядом", "bubbleShow": "облачко с репликами", "fullscreen": "прятаться при полноэкранной программе",
    "sleepAfterSec": "засыпать через, сек", "lowPower": "экономия энергии", "voiceEnabled": "голос и слух", "voiceId": "русский голос",
    "voiceIdEn": "английский голос", "wakeName": "откликаться на имя", "wakeSensitivity": "чуткость к имени", "wakeReply": "отвечать голосом на имя",
    "bargeIn": "можно перебить ответ голосом без имени", "keepListening": "слушать дальше после ответа", "listenPauseMs": "пауза до конца фразы, мс", "punctuation": "знаки препинания в распознанном",
    "pttKey": "клавиша рации", "talkHotkey": "сочетание «говорить»", "stopHotkey": "сочетание «стоп»", "relationship": "манера общения",
    "address": "обращение на ты или вы", "userName": "имя пользователя", "chattiness": "разговорчивость", "humor": "юмор", "greet": "здороваться",
    "celebrate": "радоваться завершённой работе", "brain": "кто думает: авто, встроенная модель, подключённая модель",
    "delivery": "фразы для программы, к которой привязан: ответить через её CLI или напечатать в её окно", "sayStress": "ударения",
}


async def _set_target(value: Any, _room: Any) -> None:
    await attach(str(value))


async def attach(target: str) -> str:
    """Whose overlay the character is. The MCP bridge is what brings it back together with that app."""
    server = _server()
    if target not in (companion.NONE, *companion.TARGETS):
        raise ControlError(f"Можно привязать к: {', '.join(companion.TARGETS)} или ai_council.")
    await _call(server.api_set_assistant_perms(server.AssistantPermsReq(target_mode=target)))
    if target == companion.NONE:
        return "Отвязала персонажа: теперь он живёт вместе с AI Council."
    name = companion.TARGETS[target].name
    try:
        done = await asyncio.to_thread(mcp_installer.install_for_agent, target, config.running_port)
    except OSError as exc:
        return f"Персонаж привязан к {name}, но связь через MCP не настроилась: {exc}"
    if not done:
        return f"Персонаж привязан к {name}. Саму программу на компьютере не нашла: когда установите её, привяжите ещё раз."
    return f"Персонаж привязан к {name} и будет появляться вместе с ним. Перезапустите {name}, чтобы связь заработала."


async def _set_search(value: Any, _room: Any) -> None:
    server = _server()
    if value in web_tools.WITH_KEY and value not in web_tools.settings()["with_key"]:
        await open_section("settings:connections")
        raise ControlError(f"Для {value} нужен ключ. Открыла «Подключения», впишите его там.")
    await _call(server.api_web_search(server.WebSearchReq(engine=str(value))))


def _settings() -> dict[str, Setting]:
    async def tray(value: Any, _room: Any) -> None:
        await set_desktop(close_to_tray=bool(value))

    async def remote_idle(value: Any, _room: Any) -> None:
        server = _server()
        await _call(server.api_remote_settings(server.RemoteSettingsReq(idle_minutes=int(value))))

    full = lambda v: "Разрешить исполнителю менять файлы проекта" if v == "full" else ""  # noqa: E731
    yolo = lambda v: "Включить режим «Без ограничений»: команды и правки без вопросов" if v else ""  # noqa: E731
    money = lambda v: "Снять предел расходов" if v in (None, "", 0) else ""  # noqa: E731
    return {
        "lang": _ui("lang", "язык интерфейса", "ru|en", "ru"),
        "theme": _ui("theme", "тема", "dark|light", "dark"),
        "hall_compact": _ui("hall_compact", "компактный 3D-зал", "true|false", False),
        "feed_view": _ui("feed_view", "ответы рядом или лентой", "columns|feed", "columns"),
        "close_to_tray": Setting("крестик прячет окно в трей", "true|false", lambda _r: desktop_settings()["close_to_tray"], tray),
        "attached_to": Setting("к кому привязан персонаж", "ai_council|" + "|".join(companion.TARGETS), lambda _r: computer.get_permissions()["target_mode"], _set_target),
        "dictation.engine": _voice("engine", "чем распознавать диктовку в окне", "auto|local|groq|openai|browser"),
        "dictation.language": _voice("language", "язык диктовки", "auto|ru|en"),
        "dictation.polish_enabled": _voice("polish_enabled", "исправлять пунктуацию диктовки", "true|false"),
        "dictation.tts_enabled": _voice("tts_enabled", "озвучивать ответы помощника в окне", "true|false"),
        "web_search.engine": Setting("поисковик участников", "|".join(web_tools.ENGINES), lambda _r: web_tools.settings().get("engine"), _set_search),
        "remote.idle_minutes": Setting("через сколько минут закрывать удалённый доступ", "число", lambda _r: _server().remote.load_remote_settings().get("idle_minutes"), remote_idle),
        "permission.open_links_apps": _permission("open_links_apps", "открывать сайты и программы"),
        "permission.read_screen": _permission("read_screen", "видеть экран, окна и буфер обмена"),
        "permission.input_control": _permission("input_control", "управлять окнами, вводом и звуком"),
        "permission.app_control": _permission("app_control", "управлять AI Council"),
        "permission.shell": _permission("shell", "выполнять команды системы, каждую с карточкой"),
        "room.title": _room("title", "название комнаты", "текст"),
        "room.project_dir": _room("project_dir", "папка проекта", "полный путь"),
        "room.discussion_mode": _room("discussion_mode", "ход обсуждения", "sync_round|sequential"),
        "room.discussion_profile": _room("discussion_profile", "глубина", "economy|balance|deep"),
        "room.input_mode": _room("input_mode", "сообщения копятся до раунда или отвечают сразу", "council|live"),
        "room.access_mode": _room("access_mode", "доступ к файлам", "readonly|full", full),
        "room.yolo_mode": _room("yolo_mode", "без ограничений", "true|false", yolo),
        "room.summary_seat_id": _room("summary_seat_id", "кто подводит итоги", "имя участника"),
        "room.max_handoffs": _room("max_handoffs", "сколько раз участники передают слово сами", "число"),
        "room.web_search_enabled": _room("web_search_enabled", "интернет участникам", "true|false"),
        "room.budget_limit_usd": _room("budget_limit_usd", "предел расходов, $", "число или 0", money),
        **{f"character.{key}": _character(key) for key in character.FIELDS},
    }


def list_settings(query: str = "", room: str = "") -> str:
    words = [w for w in query.casefold().split() if len(w) > 2]
    target: dict[str, Any] | None = None
    try:
        target = council_room(room)
    except ControlError:
        pass
    lines = []
    for name, s in _settings().items():
        if words and not any(w[:5] in f"{name} {s.about}".casefold() for w in words):
            continue
        if s.of_room and not target:
            continue
        lines.append(f"{name} = {json.dumps(s.read(target), ensure_ascii=False)} — {s.about} ({s.allowed})")
    return "\n".join(lines) or list_settings()


def _value(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw.strip()
    return raw


async def change(name: str, value: Any, room: str = "", *, confirm: Confirm) -> str:
    settings = _settings()
    s = settings.get(name) or settings.get(f"character.{name}") or settings.get(f"room.{name}")
    if not s:
        raise ControlError(f"Настройки {name} нет. Посмотри список через council_settings.")
    value = _value(value)
    target = council_room(room) if s.of_room else None
    question = s.guard(value)
    if question and not await confirm(question, [f"{name}: {json.dumps(s.read(target), ensure_ascii=False)} → {json.dumps(value, ensure_ascii=False)}"]):
        raise Refused("Пользователь не разрешил это изменение.")
    try:
        await s.write(value, target)
    except (TypeError, ValueError) as exc:  # a wrong type for the model of the request
        raise ControlError(f"Значение не подходит. {s.about}: {s.allowed}.") from exc
    return f"Готово: {s.about} — {json.dumps(value, ensure_ascii=False)}."


# ---------- Window, overview, memory ----------

async def open_section(section: str = "council", room_id: str = "") -> str:
    # A small model writes the name it sees on the screen or only a part of the id
    want = section.casefold().replace("→", " ").split()[-1:] or ["council"]
    name = section if section in SECTIONS else next((k for k, title in SECTIONS.items() if want[0].rpartition(":")[2] == k.rpartition(":")[2] or want[0] in title.casefold()), "")
    if not name:
        raise ControlError(f"Разделы: {', '.join(SECTIONS)}.")
    await _server().open_window(name, room_id)
    return f"Открываю: {SECTIONS[name]}."


async def overview() -> str:
    server = _server()
    rooms = storage.list_rooms()
    active = storage.get_active_room_id()
    lines = ["Комнаты:"]
    for r in rooms[:12]:
        busy = ", отвечают" if server.orchestrator.is_room_busy(r["id"]) else ""
        lines.append(f"- «{r['title']}» (id={r['id']}, {r.get('room_kind', 'council')}, раунд {r.get('current_round', 0)}{busy}){' ← открыта' if r['id'] == active else ''}")
    try:
        room = council_room()
        lines.append(f"Участники «{room['title']}»:")
        for s in room["seats"]:
            state = "на паузе: " + s["paused_reason"] if s["paused_reason"] else "в деле" if s["enabled"] else "выключен"
            lines.append(f"- {s['name']}: {s['provider_id']} {s['model'] or 'модель по умолчанию'}, {state}")
    except ControlError:
        pass
    known = [f"cli_{k}" for k, v in _server().agents.discover_binaries().items() if v["cli_available"]] + [c["app"] for c in connections.overview()["connected"]]
    lines.append(f"Подключено: {', '.join(known) or 'ничего'}")
    state = companion.state()
    lines.append(f"Персонаж привязан к: {state['target_name']}")
    lines.append("Разделы: " + ", ".join(SECTIONS))
    return "\n".join(lines)


async def remember(text: str) -> str:
    captured = memory.auto_capture_from_message(text if text.casefold().startswith("запомни") else f"Запомни: {text}", source="assistant")
    if not captured["preferences"]:
        memory.set_preference(text[:40], text)
    await _server().ws_manager.broadcast({"type": "memory_captured", **captured})
    return "Запомнила."


async def remind(title: str, remind_at: str) -> str:
    server = _server()
    await _call(server.api_create_reminder(server.CreateReminderReq(title=title, remind_at=remind_at)))
    return f"Напомню: {title} ({remind_at[:16].replace('T', ' ')})."


async def doctor() -> str:
    from .. import doctor as checks

    report = await checks.run_diagnostics("ru")
    items = report.get("checks") or report.get("items") or []
    return "\n".join(f"- {c.get('title')}: {c.get('status')} {c.get('detail') or c.get('message') or ''}" for c in items) or json.dumps(report, ensure_ascii=False)[:3000]


__all__ = ["ControlError", "SECTIONS", "attach", "change", "council_room", "discuss", "list_settings", "open_section", "overview"]
