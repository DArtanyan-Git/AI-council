"""One phrase of the user and the answer of the character.

The order is from the cheapest: phrases it carries out by itself, then the window of the attached app, then a model:
the attached agent, a connected member or the built-in model.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .. import connections, memory, seats, storage
from ..providers.base import TurnRequest
from ..providers.cli_common import CliProvider
from ..providers.http_common import ApiError, Call, HttpProvider
from ..providers.live import LiveError
from ..security import paths
from . import awareness, character, commands, companion, computer, control, hands, local_brain, speech_ru, talk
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
    say_id: str = ""  # already spoken by sentences under this id
    live: bool = False  # said in the open conversation, so it remembers the answer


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


_talks: set[asyncio.Task[Any]] = set()  # the answers of the conversation, without the work in the background
_replaced: set[asyncio.Task[Any]] = set()


async def turn(room_id: str, seat_id: str, text: str, local: bool, more: bool = False) -> dict[str, Any]:
    """more: the user has spoken over the answer, to add something or to correct it. An answer that is still being written gives way."""
    before = _last_request() if more else ""
    cut = {t for t in _talks if not t.done()} if more else set()
    _replaced.update(cut)
    for old in cut:
        old.cancel()
    if cut:
        await asyncio.wait(cut, timeout=5)
    task = asyncio.create_task(_turn(room_id, seat_id, text, local, before, bool(cut)))
    for tasks in (_running, _talks):
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    try:
        await asyncio.wait({task})
    except asyncio.CancelledError:
        task.cancel()
        raise
    if task in _replaced:
        _replaced.discard(task)
        if task.cancelled():
            return {"reply": "", "command": "replaced", "zero_tokens": True}
    if task.cancelled():
        await _broadcast({"type": "assistant_turn_failed"})
        return {"reply": "", "command": "stopped", "zero_tokens": True}
    return task.result()


def _last_request() -> str:
    last = next((m for m in reversed(storage.get_messages(storage.ensure_assistant_room()["id"], limit=12)) if m["sender"] == "user"), None)
    return last["content"][:1500] if last else ""


async def _turn(room_id: str, seat_id: str, text: str, local: bool, before: str = "", unanswered: bool = False) -> dict[str, Any]:
    clock = talk.Clock()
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

    # A complete command is carried out as it is, unless the first request would be left without an answer
    answer = await _by_itself(commands.corrected(text) if before else text) if local and not (before and unanswered) else None
    target, question, is_question = "", text, False
    if before:
        question = f"{text}\n\n" + (
            f"(Сказано вдогонку, ответа на просьбу «{before}» ещё не было. Ответь сразу на всё вместе, с учётом дополнения или поправки.)" if unanswered else
            f"(Сказано поверх твоего ответа на просьбу «{before}». Если это дополнение или поправка, ответь на всё вместе заново с учётом сказанного. "
            "Если это новая просьба, ответь только на неё.)")
    if answer and answer.extra.get("agent"):
        target, question, is_question, answer = answer.extra["agent"], answer.extra["text"], not answer.extra.get("task"), None
    if answer and answer.extra.get("command") == "stop_all":
        for task in list(_running):
            if task is not asyncio.current_task():
                task.cancel()
        await _broadcast({"type": "assistant_stop_speaking"})
        return {"reply": "", "command": "stop_speaking", "captured": captured, "zero_tokens": True}
    failed = None
    if answer and not (done := answer.extra.get("pc_action") or {"ok": True}).get("ok") and not done.get("refused"):
        # Not found or not understood: perhaps it was said in other words. The agent thinks, then the built-in model
        failed, answer, question = answer, None, f"{question}\n\n{commands.unfinished(done)}"
    clock.mark("route")
    if target and local and not (is_question and target == computer.get_permissions()["target_mode"]):  # its question the attached agent answers itself, below
        try:
            answer = Answer(await give(question, target), free=True)
        except hands.HandsError as exc:
            raise DialogError(409, str(exc)) from exc
    if answer is None and local and not failed:
        answer = await _into_window(text)
    if answer is None:
        async with _model:
            try:
                answer = await _by_model(room, room_id, seat_id, question, local, int(asked["id"]), clock)
            except DialogError:
                if not failed:
                    raise
                answer = await _nobody_helped(failed)

    clock.who = clock.who or "Без модели"
    meta = {"timing": clock.done(), **({"images": answer.images} if answer.images else {})}
    saved = storage.add_message(rid, answer.seat_id, answer.seat_name, answer.text, via="assistant", round_num=0, meta=meta)
    if answer.live:
        talk.conversation.answered(int(saved["id"]))
    # What has been said sentence by sentence is not to be said again
    await _broadcast({"type": "assistant_message_created", "message": saved, "say_id": answer.say_id})
    await _broadcast({"type": "rooms_updated"})
    return {
        "reply": answer.text, "speech": speech_ru.prepare_speech_ru(answer.text), "seat_id": answer.seat_id, "seat_name": answer.seat_name,
        "provider_id": answer.provider_id, "model": answer.model, "command": None, "captured": captured, "message": saved,
        "zero_tokens": answer.free, **answer.extra,
    }


async def _nobody_helped(failed: Answer) -> Answer:
    """No agent and no built-in model could take it over: what is still possible without them, or an honest answer."""
    if missing := failed.extra["pc_action"].get("missing"):
        with suppress(hands.HandsError):
            return Answer(await commands.look_in_browser(missing, ask_user), free=True)
    own = storage.ensure_assistant_room()
    alone = not _order(own, own, "", "") and not local_brain.ready()
    return replace(failed, text=f"{failed.text} {NOBODY}" if alone else f"{failed.text} Скажите, пожалуйста, другими словами.")


# ---------- Without a model ----------

async def _by_itself(text: str) -> Answer | None:
    try:
        done = await commands.council(text)
    except control.ControlError as exc:
        done = {"ok": False, "message": str(exc), "refused": isinstance(exc, control.Refused)}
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
    order = _order(own, own, "", "")
    return not order or order[0]["provider_id"] == f"http_{local_brain.APP}"


REST = 10 * 60  # seconds a member is not asked first after it could not answer
_resting: dict[str, float] = {}


def _order(source: dict[str, Any], own: dict[str, Any], seat_id: str, target: str) -> list[dict[str, Any]]:
    """Who answers, and who takes over if that one cannot: a limit is over, the program is broken, nobody is signed in."""
    first = _choose(source, own, seat_id, target)
    if not first:
        return []
    chosen = target or seat_id and seat_id == first["id"] and seat_id != source["seats"][0]["id"]
    if chosen:
        return [first]
    others = {s["provider_id"]: s for s in (*source["seats"], *own["seats"])
              if s["provider_id"] != first["provider_id"] and s["transport"] != "mcp" and seats.is_available(s)}
    now, attached = time.monotonic(), f"cli_{computer.get_permissions()['target_mode']}"
    quick = character.get_settings()["pace"] == "fast"

    def place(seat: dict[str, Any]) -> tuple[bool, bool]:
        """Who has just failed goes last. In a quick conversation so does a program that starts anew for every phrase."""
        provider_id = seat["provider_id"]
        return now < _resting.get(provider_id, 0), quick and provider_id != attached and not _keeps_open(provider_id)

    return sorted([first, *others.values()], key=place)


def _keeps_open(provider_id: str) -> bool:
    provider = connections.resolve(provider_id)
    return not isinstance(provider, CliProvider) or type(provider).live is not CliProvider.live


async def _by_model(own: dict[str, Any], room_id: str, seat_id: str, text: str, local: bool, asked_id: int, clock: talk.Clock) -> Answer:
    source = (storage.get_room(room_id) if room_id else None) or own
    brain = character.get_settings()["brain"]
    order = _order(source, own, seat_id, "") if brain != "local" else []
    problem: DialogError | None = None
    for seat in order:
        if seat["provider_id"] == f"http_{local_brain.APP}":
            break
        aloud = talk.Aloud(_broadcast, clock)
        try:
            return await _ask_seat(own, source, seat, text, local, asked_id, clock, aloud, quick=character.get_settings()["pace"] == "fast")
        except DialogError as exc:
            if aloud.said or len(order) == 1 and not local_brain.ready():
                raise
            problem = problem or exc
            _resting[seat["provider_id"]] = time.monotonic() + REST
    if brain == "connected" and not order or not local_brain.ready():
        raise problem or DialogError(409, NOBODY)
    return await _by_local(own["id"], text, local, asked_id, clock)


def _plan(own: dict[str, Any], source: dict[str, Any], seat: dict[str, Any], quick: bool, local: bool, seat_key: str = SEAT) -> tuple[Any, AssistantToolBox, TurnRequest, bool]:
    """What stays the same from phrase to phrase: the provider, the tools, the model and the rules."""
    folder = source.get("project_dir", "")
    provider = connections.resolve(seat["provider_id"])
    http = isinstance(provider, HttpProvider)
    model, effort = provider.quick(seat["model"], seat["effort"]) if quick else (seat["model"], seat["effort"])
    box = AssistantToolBox(own["id"], ask_user, computer_too=local, seat_id=seat_key, project_dir=folder if http else "", enable_memory=http)
    can_act = provider.info(model or provider.default_model).tools if http else True
    pictures = paths.room_uploads(own["id"])
    pictures.mkdir(parents=True, exist_ok=True)
    request = TurnRequest(
        prompt="", project_dir=folder, model=model, effort=effort, web=source["web_search_enabled"], system=awareness.rules(seat["name"], can_act),
        toolbox=box if http else None, acts=can_act and not http, extra_dirs=[] if http else [str(pictures)],  # the screenshots lie there
        cache_key=SEAT,
    )
    return provider, box, request, can_act


async def _ask_seat(
    own: dict[str, Any], source: dict[str, Any], seat: dict[str, Any], text: str, local: bool, asked_id: int, clock: talk.Clock,
    aloud: talk.Aloud | None, quick: bool, seat_key: str = SEAT,
) -> Answer:
    orchestrator = control._server().orchestrator
    provider, box, request, can_act = _plan(own, source, seat, quick, local, seat_key)
    active = source if source["id"] != own["id"] else None
    clock.who = f"{provider.name} {request.model}".strip()
    title, on_text = f"Помощник {seat['name']}", aloud.feed if aloud else None
    res, live = None, False
    if quick and isinstance(provider, CliProvider):
        talking = talk.conversation
        try:
            if await talking.open(provider, request, box, orchestrator.turns):
                assert talking.live and talking.box
                clock.mark("ready")
                box = talking.box
                box.pictures, box.waited = [], 0.0
                ask = replace(request, prompt=talking.prompt(own["id"], seat["name"], text, asked_id, active))
                res = await orchestrator._run_turn(own["id"], seat, ask, title=title, events=talking.live.turn(ask), on_text=on_text)
                live = not res.is_error
        except LiveError:
            await talking.close()  # the ordinary way tells what is wrong, or simply works
        except asyncio.CancelledError:
            await asyncio.shield(talking.close())  # it would go on answering the old question
            _in_background(warm())
            raise
    if res is None:
        prompt, system = awareness.build_assistant_prompt(own["id"], seat["name"], text, exclude_msg_id=asked_id, active_room=active, tools=can_act)
        http = isinstance(provider, HttpProvider)
        with orchestrator.turns.open(box) if request.acts else nullcontext() as tools:
            ask = replace(request, prompt=prompt if http else "\n\n".join([*system, prompt]), council=tools)
            res = await orchestrator._run_turn(own["id"], seat, ask, title=title, on_text=on_text)
    orchestrator._record_usage(own["id"], seat, [res])
    clock.tools = len(res.tools)
    if res.is_error:
        raise DialogError(400, _short_problem(res.content))
    if aloud:
        await aloud.close()
    reply, asked_for = awareness.extract_and_strip_actions(res.content)
    return Answer(reply, seat["id"], seat["name"], seat["provider_id"], res.model_used or request.model, box.pictures,
                  {"actions": await _old_actions(asked_for, local)}, say_id=aloud.id if aloud and aloud.said else "", live=live)


def _short_problem(text: str) -> str:
    """A crashed program leaves pages of its memory. The user needs one line."""
    crash = re.search(r"^(?:fatal error|panic|unexpected fault|Traceback).*", text, re.M)
    return f"Программа модели упала: {crash[0][:160]}" if crash else text


# ---------- Long work ----------

EARLY = 2.5  # seconds: a program that cannot start says so at once


async def give(task: str, agent: str = "", confirm: hands.Confirm | None = None) -> str:
    """A task goes straight to the AI app, one to one: into its window if it is open, otherwise to the same agent in the background."""
    if commands.opens_in_app(agent):
        return await commands.hand_over(agent, task, confirm)
    return await delegate(task, agent)


async def delegate(task: str, agent: str = "") -> str:
    """The full model works in the background and speaks when it is ready. The conversation goes on meanwhile."""
    own = storage.ensure_assistant_room()
    agent = agent.strip().lower()
    if agent and agent not in companion.TARGETS:
        raise hands.HandsError("Такого исполнителя нет: claude, codex или antigravity.")
    try:
        order = _order(own, own, "", agent)
    except DialogError as exc:
        raise hands.HandsError(str(exc)) from exc
    order = [s for s in order if s["provider_id"] != f"http_{local_brain.APP}"]
    if not order:
        raise hands.HandsError("Для долгой работы нужна подключённая модель: «Настройки → Подключения».")
    names = [companion.TARGETS[agent].name if agent else connections.resolve(s["provider_id"]).name for s in order]
    name, early = names[0], True

    async def work() -> str:
        nonlocal name
        clock, answer, problems = talk.Clock(), None, []
        for name, seat in zip(names, order):
            try:
                answer = await _ask_seat(own, own, seat, task, True, 0, clock, None, quick=False, seat_key=f"{SEAT}-{uuid.uuid4().hex[:6]}")
                break
            except DialogError as exc:
                problems.append(f"{name} не справился: {exc}")
        if not answer and early:
            return "\n".join(problems)  # whoever asked is still here and tells it. Two answers would contradict each other
        saved = storage.add_message(own["id"], answer.seat_id if answer else SEAT, name if answer else NAME, answer.text if answer else "\n".join(problems),
                                    via="assistant", round_num=0, meta={"timing": clock.done()})
        await _broadcast({"type": "assistant_message_created", "message": saved})
        await _broadcast({"type": "rooms_updated"})
        return ""

    job = asyncio.get_running_loop().create_task(work())
    _running.add(job)
    job.add_done_callback(_running.discard)
    await asyncio.wait({job}, timeout=EARLY)
    early = False
    if job.done() and not job.cancelled() and (problem := job.result()):
        raise hands.HandsError(problem)
    return f"{name} работает над этим. Скажу, когда будет готово."


# ---------- Ready before the question ----------

_warming: asyncio.Task[None] | None = None
_warmed: dict[str, float] = {}


def _in_background(coro: Any) -> None:
    control._server().orchestrator._in_background(coro)


async def _hands_ready() -> None:
    """Both processes of the hands: the router of phrases and the one that touches the windows."""
    try:
        await hands.helper.call("route", text="да")
        await hands.helper.call("active")
    except hands.HandsError:
        pass  # a command will tell what is wrong; the model must get ready anyway


async def warm() -> None:
    """The character has appeared or has heard its name: whoever answers gets ready while the user is still speaking."""
    global _warming
    if _warming and not _warming.done():
        return
    _warming = asyncio.current_task()
    if hands.available():
        await _hands_ready()
    own = storage.ensure_assistant_room()
    settings = character.get_settings()
    order = _order(own, own, "", "") if settings["brain"] != "local" else []
    if not order or order[0]["provider_id"] == f"http_{local_brain.APP}":
        if local_brain.ready():
            await local_brain.warm(AssistantToolBox(own["id"], ask_user, short=True, seat_id=SEAT), _recent(own["id"], 0))
        return
    first = connections.resolve(order[0]["provider_id"])
    if isinstance(first, CliProvider):
        await first.refresh_models()  # which model is the fast one; without the page of the Council nobody else asks
    provider, box, request, _ = _plan(own, own, order[0], settings["pace"] == "fast", True)
    if isinstance(provider, HttpProvider):
        if request.model and time.monotonic() - _warmed.get(provider.id, -1e9) > 60:
            _warmed[provider.id] = time.monotonic()
            info = provider.info(request.model)
            await provider.warm(Call(request.model, info, request.effort if request.effort in info.efforts else "", request.system,
                                     [provider.user_message(".", [])], box.specs() if info.tools else [], request.cache_key))
    elif settings["pace"] == "fast" and not _model.locked():
        try:
            await talk.conversation.open(provider, request, box, control._server().orchestrator.turns)
        except (LiveError, OSError):
            _resting[provider.id] = time.monotonic() + REST  # the question goes to the next one at once


def _recent(rid: str, asked_id: int) -> list[dict[str, Any]]:
    return [m for m in storage.get_messages(rid, limit=40) if int(m["id"]) != asked_id and m["sender"] != "system"]


async def _by_local(rid: str, text: str, local: bool, asked_id: int, clock: talk.Clock) -> Answer:
    clock.who = local_brain.NAME
    aloud = talk.Aloud(_broadcast, clock)
    box = AssistantToolBox(rid, ask_user, short=True, computer_too=local, seat_id=SEAT)
    await _broadcast({"type": "agent_status", "room_id": rid, "seat_id": SEAT, "status": "thinking", "phase": "thinking", "detail": "", "label": "Ювон думает"})
    try:
        reply = await local_brain.answer(text, _recent(rid, asked_id), box, aloud.feed)
    except ApiError as exc:
        raise DialogError(503, f"{local_brain.NAME}: {exc}") from exc
    await aloud.close()
    return Answer(re.sub(r"\*\*|^#+\s*", "", reply, flags=re.M), provider_id=f"http_{local_brain.APP}", model=local_brain.MODEL, images=box.pictures,
                  say_id=aloud.id if aloud.said else "")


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
