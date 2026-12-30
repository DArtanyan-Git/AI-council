"""One phrase of the user and the answer of the character.

The order is from the cheapest: phrases it carries out by itself, then the window of the attached app, then a model:
the attached agent, a connected member or the built-in model.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import connections, memory, seats, storage
from ..providers.http_common import ApiError, HttpProvider
from ..security import paths
from . import awareness, character, commands, companion, computer, control, hands, local_brain, speech_ru
from .toolbox import AssistantToolBox

SEAT = "assistant"
NAME = "Ювон"
NOBODY = "Думать пока некому: подключите модель в «Настройки → Подключения» или скачайте встроенную в «Настройки → Персонаж»."


class DialogError(Exception):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status


@dataclass
class Answer:
    text: str
    seat_id: str = SEAT
    seat_name: str = NAME
    provider_id: str = "local_pc"
    model: str = "0-token"
    images: list[dict[str, str]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    free: bool = False


_running: set[asyncio.Task[Any]] = set()
_model = asyncio.Lock()  # one screen, one pair of hands, one folder of a turn
_expected: asyncio.Future[str] | None = None  # the attached agent has asked and waits for the user


async def _broadcast(event: dict[str, Any]) -> None:
    await control._server().ws_manager.broadcast(event)


async def ask_user(title: str, details: list[str]) -> bool:
    """The card for what cannot be undone. It is shown by the character and in the window."""
    orchestrator = control._server().orchestrator
    room = storage.ensure_assistant_room()["id"]
    return await orchestrator.approvals.ask(room, SEAT, "", "\n".join([title, *details]), "Помощник просит разрешения") != "deny"


async def stop() -> None:
    for task in list(_running):
        task.cancel()
    if _expected and not _expected.done():
        _expected.set_result("")
    await _broadcast({"type": "assistant_stop_speaking"})


async def turn(room_id: str, seat_id: str, text: str, local: bool) -> dict[str, Any]:
    task = asyncio.create_task(_turn(room_id, seat_id, text, local))
    _running.add(task)
    task.add_done_callback(_running.discard)
    try:
        await asyncio.wait({task})
    except asyncio.CancelledError:
        task.cancel()
        raise
    if task.cancelled():
        await _broadcast({"type": "assistant_turn_failed"})
        return {"reply": "", "command": "stopped", "zero_tokens": True}
    return task.result()


async def _turn(room_id: str, seat_id: str, text: str, local: bool) -> dict[str, Any]:
    room = storage.ensure_assistant_room()
    rid = room["id"]
    asked = storage.add_message(rid, "user", "Вы", text, via="assistant", round_num=0)
    await _broadcast({"type": "assistant_message_created", "message": asked})
    if local and _expected and not _expected.done():
        _expected.set_result(text)  # the answer to the attached agent: it speaks next
        return {"reply": "", "command": "delivered", "message": asked, "zero_tokens": True}

    captured = memory.auto_capture_from_message(text, source="assistant")
    if captured["preferences"] or captured["reminders"]:
        await _broadcast({"type": "memory_captured", **captured})

    answer = await _by_itself(text) if local else None
    target, question = "", text
    if answer and answer.extra.get("agent"):
        target, question, answer = answer.extra["agent"], answer.extra["text"], None
    if answer and answer.extra.get("command") == "stop_all":
        for task in list(_running):
            if task is not asyncio.current_task():
                task.cancel()
        await _broadcast({"type": "assistant_stop_speaking"})
        return {"reply": "", "command": "stop_speaking", "captured": captured, "zero_tokens": True}
    if answer is None and local and not target:
        answer = await _into_window(text)
    if answer is None:
        async with _model:
            answer = await _by_model(room, room_id, seat_id, question, target, local, int(asked["id"]))

    meta = {"images": answer.images} if answer.images else {}
    saved = storage.add_message(rid, answer.seat_id, answer.seat_name, answer.text, via="assistant", round_num=0, meta=meta)
    await _broadcast({"type": "assistant_message_created", "message": saved})
    await _broadcast({"type": "rooms_updated"})
    return {
        "reply": answer.text, "speech": speech_ru.prepare_speech_ru(answer.text), "seat_id": answer.seat_id, "seat_name": answer.seat_name,
        "provider_id": answer.provider_id, "model": answer.model, "command": None, "captured": captured, "message": saved,
        "zero_tokens": answer.free, **answer.extra,
    }


# ---------- Without a model ----------

async def _by_itself(text: str) -> Answer | None:
    try:
        done = await commands.council(text)
    except control.ControlError as exc:
        done = {"ok": False, "message": str(exc)}
    if done is None:
        # The router of the original needs its helper process. Where there is none, the simple commands still work
        done = await commands.pc(text, ask_user) if hands.available() else await asyncio.to_thread(computer.try_direct_pc_action, text)
    if done is None:
        return None
    if done.get("agent") or done.get("command"):
        return Answer("", extra=done)
    images = [{"name": "screenshot.png", "path": done.get("path", ""), "url": done["url"]}] if str(done.get("url", "")).startswith("/api/") else []
    return Answer(done.get("message") or done.get("error") or "Готово.", images=images, extra={"pc_action": done}, free=True)


async def _into_window(text: str) -> Answer | None:
    """The user works in the attached app and wants the phrase there, not an answer from the side."""
    target = computer.get_permissions()["target_mode"]
    if target not in companion.TARGETS or character.get_settings()["delivery"] != "type" or not hands.available():
        return None
    try:
        return Answer(await commands.deliver(target, text, ask_user), free=True)
    except hands.HandsError as exc:
        return Answer(str(exc), free=True)


# ---------- With a model ----------

def _choose(source: dict[str, Any], own: dict[str, Any], seat_id: str, target: str) -> dict[str, Any] | None:
    pool = [s for s in (*source["seats"], *own["seats"]) if s["transport"] != "mcp" and seats.is_available(s)]
    if target:
        found = next((s for s in pool if s["provider_id"] == f"cli_{target}"), None)
        if not found:
            raise DialogError(409, f"«{companion.TARGETS[target].name}» сейчас не ответит: его CLI не установлен или не выполнен вход. Проверьте «Настройки → Подключения».")
        return found
    attached = computer.get_permissions()["target_mode"]
    return (next((s for s in pool if s["provider_id"] == f"cli_{attached}"), None)
            or next((s for s in source["seats"] if s["id"] == seat_id and s in pool), None)
            or next(iter(pool), None))


def local_brain_answers() -> bool:
    """Would the next phrase go to the built-in model?"""
    brain = character.get_settings()["brain"]
    if brain != "auto":
        return brain == "local"
    own = storage.ensure_assistant_room()
    seat = _choose(own, own, "", "")
    return not seat or seat["provider_id"] == f"http_{local_brain.APP}"


async def _by_model(own: dict[str, Any], room_id: str, seat_id: str, text: str, target: str, local: bool, asked_id: int) -> Answer:
    source = (storage.get_room(room_id) if room_id else None) or own
    brain = character.get_settings()["brain"]
    seat = _choose(source, own, seat_id, target) if target or brain != "local" else None
    if not seat or seat["provider_id"] == f"http_{local_brain.APP}":
        if brain == "connected" and not seat or not local_brain.ready():
            raise DialogError(409, NOBODY)
        return await _by_local(own["id"], text, local, asked_id)

    orchestrator = control._server().orchestrator
    from .. import agents

    folder = source.get("project_dir", "")
    provider = connections.resolve(seat["provider_id"])
    http = isinstance(provider, HttpProvider)
    box = AssistantToolBox(own["id"], ask_user, computer_too=local, seat_id=SEAT, project_dir=folder if http else "", enable_memory=http)
    can_act = provider.info(seat["model"] or provider.default_model).tools if http else True
    prompt, system = awareness.build_assistant_prompt(
        own["id"], seat["name"], text, exclude_msg_id=asked_id, active_room=source if source["id"] != own["id"] else None, tools=can_act,
    )
    pictures = paths.room_uploads(own["id"])
    pictures.mkdir(parents=True, exist_ok=True)
    with nullcontext() if http or not can_act else orchestrator.turns.open(box) as tools:
        request = agents.TurnRequest(
            prompt=prompt if http else "\n\n".join([*system, prompt]), project_dir=folder, model=seat["model"], effort=seat["effort"],
            web=source["web_search_enabled"], system=system, toolbox=box if http else None, council=tools, acts=tools is not None,
            extra_dirs=[str(pictures)] if tools else [],  # the screenshots lie there
        )
        res = await orchestrator._run_turn(own["id"], seat, request, title=f"Помощник {seat['name']}")
    orchestrator._record_usage(own["id"], seat, [res])
    if res.is_error:
        raise DialogError(400, res.content)
    reply, asked_for = awareness.extract_and_strip_actions(res.content)
    return Answer(reply, seat["id"], seat["name"], seat["provider_id"], seat["model"], box.pictures, {"actions": await _old_actions(asked_for, local)})


async def _by_local(rid: str, text: str, local: bool, asked_id: int) -> Answer:
    recent = [m for m in storage.get_messages(rid, limit=8) if int(m["id"]) != asked_id and m["sender"] != "system"]
    box = AssistantToolBox(rid, ask_user, short=True, computer_too=local, seat_id=SEAT)
    await _broadcast({"type": "agent_status", "room_id": rid, "seat_id": SEAT, "status": "thinking", "phase": "thinking", "detail": "", "label": "Ювон думает"})
    try:
        reply = await local_brain.answer(text, recent, box)
    except ApiError as exc:
        raise DialogError(503, f"{local_brain.NAME}: {exc}") from exc
    return Answer(re.sub(r"\*\*|^#+\s*", "", reply, flags=re.M), provider_id=f"http_{local_brain.APP}", model=local_brain.MODEL, images=box.pictures)


async def _old_actions(wanted: list[dict[str, Any]], local: bool) -> list[dict[str, Any]]:
    """Models without tools ask with a tag at the end of the answer."""
    done: list[dict[str, Any]] = []
    allowed = computer.get_permissions()["app_control"]
    for act in wanted:
        kind = act.get("action")
        try:
            if kind == "open_url" and act.get("url"):
                result = computer.open_url(str(act["url"])) if local else {"ok": False, "error": "Открытие сайтов на ПК доступно только с локального компьютера."}
            elif kind == "open_settings" and act.get("tab"):
                result = {"ok": True, "tab": str(act["tab"])}
            elif kind in ("create_council", "send_to_council") and allowed and act.get("question"):
                room = await control.discuss(str(act["question"]).strip(), str(act.get("room_id") or "") if kind == "send_to_council" else "", str(act.get("title") or ""))
                result = {"ok": True, "room_id": room["id"]}
            else:
                continue
        except control.ControlError as exc:
            result = {"ok": False, "error": str(exc)}
        done.append({"action": kind, **result})
    return done


# ---------- The attached agent speaks through the character ----------

async def say(agent: str, text: str) -> None:
    room = storage.ensure_assistant_room()
    name = companion.TARGETS[agent].name
    saved = storage.add_message(room["id"], agent, name, text, via="assistant", round_num=0)
    await _broadcast({"type": "assistant_message_created", "message": saved})


async def ask(agent: str, text: str, seconds: int) -> str:
    """Say it and wait for the answer of the user, by voice or typed. Empty: no answer."""
    global _expected
    if _expected and not _expected.done():
        raise hands.HandsError("Пользователя уже спрашивают. Дождись ответа.")
    _expected = asyncio.get_running_loop().create_future()
    try:
        await say(agent, text)
        await _broadcast({"type": "desktop_command", "command": "listen", "on": True})
        return await asyncio.wait_for(_expected, seconds)
    except asyncio.TimeoutError:
        return ""
    finally:
        _expected = None
        await _broadcast({"type": "desktop_command", "command": "listen", "on": False})
