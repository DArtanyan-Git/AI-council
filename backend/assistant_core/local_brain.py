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
import threading
from contextlib import aclosing
from datetime import datetime
from typing import Any, AsyncIterator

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
            with log.open("w", encoding="utf-8") as errors:
                self._proc = subprocess.Popen(
                    [runtime, str(SCRIPT), str(model), str(os.getpid()), str(config.data_dir() / "cache" / "brain")],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8",
                    env={**os.environ, "ELECTRON_RUN_AS_NODE": "1", "COUNCIL_BRAIN_KEY": self.key},
                    # The computer stays usable while the model thinks
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
                )
            assert self._proc.stdout
            line = self._proc.stdout.readline()
            if not line:
                raise ApiError(f"встроенная модель не запустилась, подробности в {log}.")
            self.url = f"http://127.0.0.1:{json.loads(line)['port']}/v1"
            return self.url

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
    return ["Ты Ювон, помощник на компьютере пользователя и хозяин приложения AI Council, где несколько моделей вместе обсуждают вопросы. "
            f"{character.manner()} Простым текстом, без разметки. Чтобы что-то сделать, вызови инструмент; не говори, что сделано, если не вызывал. "
            "Не знаешь или не можешь — так и скажи. Для сложных вопросов предложи начать обсуждение в совете."]


def _call(box: AssistantToolBox, messages: list[dict[str, Any]]) -> Call:
    return Call(MODEL, INFO, "", _system(), messages, box.specs(), APP)


async def warm(box: AssistantToolBox) -> None:
    """Load the model and read the rules in advance, so that the first question does not wait for it."""
    call = _call(box, [{"role": "user", "content": "."}])
    provider = _provider()
    url = await asyncio.to_thread(engine.start)
    async with httpx2.AsyncClient(timeout=600) as client:
        await client.post(f"{url}/warm", json=provider.body(call), headers={"Authorization": f"Bearer {engine.key}"})


async def answer(text: str, recent: list[dict[str, Any]], box: AssistantToolBox) -> str:
    provider = _provider()
    messages: list[dict[str, Any]] = []
    for m in recent[-6:]:
        role = "user" if m["sender"] == "user" else "assistant"
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + m["content"][:300]
        else:
            messages.append({"role": role, "content": m["content"][:300]})
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    if messages and messages[-1]["role"] == "user":
        messages.pop()
    # The time goes with the question: in the rules it would make the model read them anew every minute
    messages.append({"role": "user", "content": f"{text[:3000]}\n(сейчас {datetime.now():%Y-%m-%d %H:%M})"})
    said = ""
    for step in range(3):
        reply: Reply | None = None
        async with aclosing(provider.ask(_call(box, messages))) as pieces:
            async for piece in pieces:
                if isinstance(piece, Reply):
                    reply = piece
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
