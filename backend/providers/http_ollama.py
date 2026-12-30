"""Ollama through its own API.

Its OpenAI-compatible address cannot set the size of the context: on a common video card it stays at 4096 tokens, and
the beginning of a longer conversation is cut off without any error.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from typing import Any, AsyncIterator

import httpx2

from .base import Usage
from .http_common import (
    IMAGE, ApiError, Call, HttpProvider, ModelInfo, Reply, ToolCall, estimate_tokens, http_client, image_data, parse_args,
)
from .http_openai import get_json, request

SIZES = (8192, 16384, 32768, 65536, 131072)  # few fixed steps: every change of the size loads the model anew
ANSWER_TOKENS = 4096


class OllamaProvider(HttpProvider):
    needs_key = False

    async def fetch_catalog(self) -> list[ModelInfo]:
        names = [str(m["name"]) for m in (await get_json(f"{self.base_url}/api/tags", timeout=5)).get("models") or []]
        async with httpx2.AsyncClient(timeout=20) as client:
            return list(await asyncio.gather(*(self._describe(client, n) for n in names)))

    async def _describe(self, client: httpx2.AsyncClient, name: str) -> ModelInfo:
        async with request(client, "POST", f"{self.base_url}/api/show", None, {"model": name}) as response:
            raw = json.loads(await response.aread())
        can = raw.get("capabilities") or []
        context = next((v for k, v in (raw.get("model_info") or {}).items() if k.endswith(".context_length")), 0)
        return ModelInfo(
            id=name, name=name, context=int(context or 0), vision="vision" in can, tools="tools" in can, free=True,
            efforts=["none", "low", "medium", "high"] if "thinking" in can else [], price_in=0.0, price_out=0.0,
        )

    def user_message(self, text: str, images: list[str]) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "user", "content": text}
        if images:
            message["images"] = [{"type": IMAGE, "path": p} for p in images]
        return message

    def tool_messages(self, results: list[tuple[ToolCall, str, bool]]) -> list[dict[str, Any]]:
        return [{"role": "tool", "tool_name": c.name, "content": text} for c, text, _ in results]

    def _wire(self, message: dict[str, Any]) -> dict[str, Any]:
        if "images" not in message:
            return message
        return {**message, "images": [image_data(p["path"])[1] for p in message["images"]]}

    def context_size(self, call: Call) -> int:
        need = estimate_tokens(call.system, call.messages, [t.as_dict() for t in call.tools]) + ANSWER_TOKENS
        most = call.info.context or SIZES[-1]
        if need > most:
            raise ApiError(f"переписка не помещается в контекст модели ({most} токенов). Нужна модель с большим контекстом.",
                           "bad_request")
        return min(most, next((s for s in SIZES if s >= need), most))

    async def warm(self, call: Call) -> None:
        """Load the model and let it read the rules: the first question does not wait for that."""
        with suppress(httpx2.HTTPError, ApiError):
            body = self.body(call)
            body["options"]["num_predict"] = 1
            async with request(http_client(), "POST", f"{self.base_url}/api/chat", None, body) as response:
                await response.aread()

    def body(self, call: Call) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": call.model, "stream": True, "options": {"num_ctx": self.context_size(call)},
            "messages": [{"role": "system", "content": "\n\n".join(call.system)}, *map(self._wire, call.messages)],
        }
        if call.tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in call.tools
            ]
        if call.effort:
            body["think"] = False if call.effort == "none" else call.effort
        if call.cache_key:  # a conversation: by default the model would leave the memory after 5 quiet minutes
            body["keep_alive"] = "30m"
        return body

    async def ask(self, call: Call) -> AsyncIterator[str | Reply]:
        body = self.body(call)
        text: list[str] = []
        thoughts: list[str] = []
        calls: list[dict[str, Any]] = []
        last: dict[str, Any] = {}
        async with request(http_client(), "POST", f"{self.base_url}/api/chat", None, body) as response:
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise ApiError(str(chunk["error"]))
                message = chunk.get("message") or {}
                if message.get("content"):
                    text.append(message["content"])
                    yield message["content"]
                if message.get("thinking"):
                    thoughts.append(message["thinking"])
                calls += message.get("tool_calls") or []
                if chunk.get("done"):
                    last = chunk
        if not last:
            raise ApiError("связь прервалась посреди ответа.", "busy")
        answer = "".join(text)
        message = {"role": "assistant", "content": answer}
        if thoughts:
            message["thinking"] = "".join(thoughts)
        if calls:
            message["tool_calls"] = calls
        functions = [c.get("function") or {} for c in calls]
        yield Reply(
            [message], answer, [ToolCall("", str(f.get("name")), parse_args(f.get("arguments"))) for f in functions],
            Usage(int(last.get("prompt_eval_count") or 0), 0, 0, int(last.get("eval_count") or 0), 0.0, False, "local"),
            str(last.get("model") or call.model), last.get("done_reason") == "length",
        )
