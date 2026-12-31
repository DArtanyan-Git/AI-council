"""The built-in model: answers without keys and subscriptions (desktop-ywon/brain.cjs, the model of the original Ywon).

It is an ordinary connection, so any member may use it. For the character itself there is `answer`: a short prompt, a short
list of tools, and no second reading of the result, because each step costs a slow processor seconds.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
from contextlib import aclosing
from datetime import datetime
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx2

from .. import config, storage
from ..providers.http_common import ApiError, Call, ModelInfo, Reply
from ..providers.http_openai import OpenAiProvider
from . import character, packs
from .overlay import ELECTRON, ROOT
from .toolbox import AssistantToolBox

APP, MODEL, PACK = "ywon", "qwen3-4b", "qwen3-4b-q4km"
NAME = "Встроенная модель"
SCRIPT = ROOT / "brain.cjs"
INFO = ModelInfo(MODEL, "Qwen3 4B (на этом компьютере)", context=4096, max_output=1024, tools=True)
KEEP, LONGEST = 4, 12  # messages of the conversation: how many stay when it has grown too long
LOOK_FIRST = {"pc_windows"}  # what these return is for the model, not for the user


def ready() -> bool:
    return bool(packs.find(PACK)) and SCRIPT.is_file() and (ROOT / "node_modules" / "node-llama-cpp").is_dir() and bool(_runtime())


def _runtime() -> str | None:
    return str(ELECTRON) if ELECTRON.is_file() else shutil.which("node")


class Engine:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self.url, self.key = "", ""

    def start(self) -> str:
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return self.url
            model, runtime = packs.find(PACK), _runtime()
            if not model or not runtime or not SCRIPT.is_file():
                raise ApiError("встроенная модель ещё не скачана. Она в «Настройки → Персонаж → Загрузки».")
            self.key = secrets.token_urlsafe(24)
            log = config.logs_dir() / "brain.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            cache = str(config.data_dir() / "cache" / "brain")
            card = self._card(runtime, cache)
            with log.open("w", encoding="utf-8") as errors:
                self._proc = subprocess.Popen(
                    [runtime, str(SCRIPT), str(model), str(os.getpid()), cache],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8",
                    env={**os.environ, "ELECTRON_RUN_AS_NODE": "1", "COUNCIL_BRAIN_KEY": self.key, **card},
                    # The computer stays usable while the model thinks
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
                )
            assert self._proc.stdout
            line = self._proc.stdout.readline()
            if not line:
                raise ApiError(f"встроенная модель не запустилась, подробности в {log}.")
            self.url = f"http://127.0.0.1:{json.loads(line)['port']}/v1"
            return self.url

    @staticmethod
    def _card(runtime: str, cache: str) -> dict[str, str]:
        """The graphics card for the model. The first time takes seconds, then the answer lies in cache/brain/gpu.json."""
        if sys.platform != "win32":
            return {}
        try:
            out = subprocess.run([runtime, str(SCRIPT), "--choose", cache], capture_output=True, text=True, encoding="utf-8", timeout=90,
                                 env={**os.environ, "ELECTRON_RUN_AS_NODE": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            choice = json.loads(out)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return {}
        return {"GGML_VK_VISIBLE_DEVICES": str(choice["index"])} if choice.get("gpu") == "vulkan" else {}

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


engine = Engine()


class LocalBrain(OpenAiProvider):
    """The address and the key live as long as the process of the model."""

    knows_tools = True

    async def fetch_catalog(self) -> list[ModelInfo]:
        return [INFO]

    async def ask(self, call: Call) -> AsyncIterator[str | Reply]:
        self.base_url = await asyncio.to_thread(engine.start)
        self.key = lambda: engine.key
        async with aclosing(super().ask(call)) as pieces:
            async for piece in pieces:
                yield piece

    def body(self, call: Call) -> dict[str, Any]:
        body = super().body(call)
        if call.cache_key == APP:
            body["keep_prefix"] = True
        return body


def connect() -> None:
    """Show the model among the connections as soon as it is on the disk."""
    from .. import connections

    if not ready() or any(r["app"] == APP for r in connections._rows()):
        return
    with storage.get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO providers (id, name, kind, base_url, default_model, capabilities_json, quota_group, config_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (f"http_{APP}", NAME, "openai_compat", "http://127.0.0.1/v1", MODEL, "{}", f"api:{APP}:default",
             json.dumps({"needs_key": False, "has_key": False}), storage.utc_now()),
        )
    connections._save_catalog(APP, [INFO])


def _provider() -> LocalBrain:
    return LocalBrain(APP, NAME, "http://127.0.0.1/v1", default_model=MODEL, catalog=[INFO], needs_key=False)


def _system() -> list[str]:
    # A small model takes any mention of the council for an order to call it, so the first rule is to answer by itself
    return [f"Ты Ювон, помощник на компьютере пользователя. {character.manner()} "
            "На вопросы отвечай сам и сразу по существу: одно-два коротких предложения простым текстом, без разметки. "
            "Инструмент вызывай, только когда просят что-то сделать на компьютере или в приложении AI Council; не говори, что сделано, если не вызывал. "
            "Обсуждение в совете начинай, только если прямо просят обсудить или спросить совет. Фраза могла быть распознана неточно: пойми, что имелось в виду. "
            "Программы нет — открой сайт или поиск в браузере через pc_open. Не знаешь — так и скажи."]


def _call(box: AssistantToolBox, messages: list[dict[str, Any]]) -> Call:
    return Call(MODEL, INFO, "", _system(), messages, box.specs(), APP)


_from = 0  # the message the conversation starts with


def _history(recent: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The conversation as the model has already read it. The same words in the same places cost nothing, anything moved is
    read anew at ten tokens a second. So the time stays where it was said, and old messages leave several at once."""
    global _from
    if sum(int(m["id"]) >= _from for m in recent) > LONGEST or _from == 0:
        _from = int(recent[-KEEP:][0]["id"]) if recent else 0
    messages: list[dict[str, Any]] = []
    for m in recent:
        if int(m["id"]) < _from:
            continue
        role = "user" if m["sender"] == "user" else "assistant"
        text = _asked(m["content"], _when(m)) if role == "user" else m["content"][:300]
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + text
        else:
            messages.append({"role": role, "content": text})
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    if messages and messages[-1]["role"] == "user":
        messages.pop()
    return messages


def _when(message: dict[str, Any]) -> datetime:
    try:
        return datetime.fromisoformat(str(message["created_at"]).replace("Z", "+00:00")).astimezone()
    except (KeyError, ValueError):
        return datetime.now()


def _asked(text: str, at: datetime) -> str:
    return f"{text[:600]}\n(сейчас {at:%Y-%m-%d %H:%M})"


async def warm(box: AssistantToolBox, recent: list[dict[str, Any]] | None = None) -> None:
    """Load the model and read the rules and the conversation in advance, so that the question does not wait for it."""
    call = _call(box, [*_history(recent or []), {"role": "user", "content": "."}])
    provider = _provider()
    url = await asyncio.to_thread(engine.start)
    async with httpx2.AsyncClient(timeout=600) as client:
        await client.post(f"{url}/warm", json=provider.body(call), headers={"Authorization": f"Bearer {engine.key}"})


async def answer(text: str, recent: list[dict[str, Any]], box: AssistantToolBox, on_text: Callable[[str | None], Awaitable[None]]) -> str:
    provider = _provider()
    # The time goes with the question: in the rules it would make the model read them anew every minute
    messages = [*_history(recent), {"role": "user", "content": _asked(text, datetime.now()) if len(text) <= 600 else text[:3000]}]
    said = ""
    for step in range(3):
        reply: Reply | None = None
        async with aclosing(provider.ask(_call(box, messages))) as pieces:
            async for piece in pieces:
                if isinstance(piece, Reply):
                    reply = piece
                else:
                    await on_text(piece)
        assert reply is not None
        messages += reply.messages
        if not reply.calls:
            return reply.text.strip() or said or "Не получилось ответить. Попробуйте сказать иначе."
        results = [(c, *(await box.run(c.name, c.args))) for c in reply.calls]
        said = " ".join(r[1] for r in results)
        # A done deed or a refusal is an answer already. Only a list to choose from goes back to the model
        if step == 2 or not all(c.name in LOOK_FIRST and (c.args or {}).get("action") == "list" for c, *_ in results):
            return said
        messages += provider.tool_messages([(c, t[:900], use.ok) for c, t, use in results])
    return said
