"""OpenAI-compatible APIs: OpenRouter, OpenAI, DeepSeek, Groq, Mistral, Together, LM Studio and any other address."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager, suppress
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

import httpx2

from .base import Quota, Usage
from .http_common import (
    IMAGE, NOT_CHAT, SEES, ApiError, Call, HttpProvider, ModelInfo, Reply, ToolCall, estimate_tokens,
    http_client, image_data, parse_args, retry_after, status_error,
)

CACHE = {"cache_control": {"type": "ephemeral"}}


def error_text(raw: Any, fallback: str) -> str:
    """The sentence meant for people inside the many shapes of an error."""
    if isinstance(raw, dict):
        err = raw.get("error", raw)
        if isinstance(err, dict):
            meta = err.get("metadata") if isinstance(err.get("metadata"), dict) else {}
            parts = [err.get("message"), meta.get("raw")]
            return " ".join(str(p) for p in parts if p)[:2000] or fallback
        if err:
            return str(err)[:2000]
        return str(raw.get("detail") or raw.get("message") or fallback)[:2000]
    return fallback


def refusal(status: int, raw: Any, message: str, headers: Any = None) -> ApiError:
    """OpenRouter names the provider when it was the provider's shared queue that refused, not the user's own limit."""
    err = raw.get("error") if isinstance(raw, dict) else None
    meta = err.get("metadata") if isinstance(err, dict) else None
    provider = meta.get("provider_name") if isinstance(meta, dict) else None
    if status == 429 and provider and not meta.get("is_byok"):
        return ApiError(
            f"модель сейчас перегружена у провайдера {provider}, ваш лимит ни при чём. "
            f"Повторите позже или выберите другую модель. ({message})", "busy", retry_after(headers or {}))
    return status_error(status, message, headers)


@asynccontextmanager
async def request(
    client: httpx2.AsyncClient, method: str, url: str, key: str | None, body: dict[str, Any] | None = None
) -> AsyncIterator[httpx2.Response]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with client.stream(method, url, headers=headers, json=body) as response:
        if response.status_code != 200:
            text = (await response.aread()).decode("utf-8", "replace")
            try:
                raw = json.loads(text)
            except ValueError:
                raw = None
            message = error_text(raw, text.strip()[:300] or "сервер не объяснил причину")
            raise refusal(response.status_code, raw, f"HTTP {response.status_code}: {message}", response.headers)
        yield response


async def get_json(url: str, key: str | None = None, timeout: float = 20) -> Any:
    try:
        async with httpx2.AsyncClient(timeout=timeout) as client, request(client, "GET", url, key) as response:
            return json.loads(await response.aread())
    except httpx2.TransportError as exc:
        raise ApiError(f"нет связи с {url} ({type(exc).__name__}).") from exc
    except ValueError as exc:
        raise ApiError(f"{url} отвечает не в формате JSON.") from exc


def merge_reasoning(items: list[dict[str, Any]], chunk: list[dict[str, Any]]) -> None:
    """Pieces of one block share its index. The whole has to go back unchanged, or the model loses its reasoning."""
    for piece in chunk:
        last = items[-1] if items else None
        same = last and (last.get("index"), last.get("type")) == (piece.get("index"), piece.get("type"))
        if not same or last.get("data") or piece.get("data"):
            items.append(dict(piece))
            continue
        for k, v in piece.items():
            if k in ("text", "summary") and isinstance(v, str):
                last[k] = (last.get(k) or "") + v
            elif v is not None:
                last[k] = v


class OpenAiProvider(HttpProvider):
    knows_tools = False

    def __init__(self, *args: Any, needs_key: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.needs_key = needs_key
        self.host = urlsplit(self.base_url).hostname or ""

    # ---------- Catalogue ----------

    async def fetch_catalog(self) -> list[ModelInfo]:
        raw = await get_json(f"{self.base_url}/models", self.key())
        items = raw.get("data") if isinstance(raw, dict) else raw  # Together answers with a bare list
        return [
            ModelInfo(
                id=str(m["id"]), name=str(m.get("display_name") or m["id"]),
                context=int(m.get("context_length") or m.get("context_window") or m.get("max_context_length") or 0),
                vision=bool(SEES.search(str(m["id"]))),
            )
            for m in items or [] if isinstance(m, dict) and m.get("id") and not NOT_CHAT.search(str(m["id"]))
        ]

    # ---------- Conversation ----------

    def user_message(self, text: str, images: list[str]) -> dict[str, Any]:
        if not images:
            return {"role": "user", "content": text}
        return {"role": "user", "content": [{"type": "text", "text": text}, *({"type": IMAGE, "path": p} for p in images)]}

    def tool_messages(self, results: list[tuple[ToolCall, str, bool]]) -> list[dict[str, Any]]:
        return [{"role": "tool", "tool_call_id": c.id, "content": text} for c, text, _ in results]

    def _wire(self, message: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(message.get("content"), list):
            return message
        parts = []
        for part in message["content"]:
            if part.get("type") == IMAGE:
                media, data = image_data(part["path"])
                part = {"type": "image_url", "image_url": {"url": f"data:{media};base64,{data}"}}
            parts.append(part)
        return {**message, "content": parts}

    def body(self, call: Call) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": call.model, "stream": True, "stream_options": {"include_usage": True},
            "messages": [{"role": "system", "content": "\n\n".join(call.system)}, *map(self._wire, call.messages)],
        }
        if call.tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in call.tools
            ]
        if call.effort:
            body["reasoning_effort"] = call.effort
        if self.host == "api.openai.com" and call.cache_key:
            body["prompt_cache_key"] = call.cache_key
        return body

    # ---------- Answer ----------

    async def ask(self, call: Call) -> AsyncIterator[str | Reply]:
        text: list[str] = []
        reasoning: list[dict[str, Any]] = []
        thoughts: list[str] = []
        calls: dict[Any, dict[str, Any]] = {}
        usage, finish, model = None, "", ""
        async with request(http_client(), "POST", f"{self.base_url}/chat/completions", self.key(), self.body(call)) as response:
            lines = response.aiter_lines()
            async for line in lines:
                if not line.startswith("data:"):
                    continue  # empty lines and comments such as ": OPENROUTER PROCESSING"
                data = line[5:].strip()
                if data == "[DONE]":
                    finish = finish or "stop"
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                choice = (chunk.get("choices") or [{}])[0]
                problem = chunk.get("error") or choice.get("error")
                if problem:  # the answer had already begun, so the HTTP code is still 200
                    code = problem.get("code") if isinstance(problem, dict) else 0
                    raw = {"error": problem}
                    raise refusal(code if isinstance(code, int) else 502, raw, error_text(raw, "ошибка модели"))
                model = chunk.get("model") or model
                usage = chunk.get("usage") or usage
                finish = choice.get("finish_reason") or finish
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    text.append(delta["content"])
                    yield delta["content"]
                if isinstance(delta.get("reasoning_details"), list):
                    merge_reasoning(reasoning, delta["reasoning_details"])
                if delta.get("reasoning_content"):
                    thoughts.append(delta["reasoning_content"])
                for n, piece in enumerate(delta.get("tool_calls") or []):
                    slot = calls.setdefault(piece.get("index", n), {"id": "", "name": "", "arguments": ""})
                    fn = piece.get("function") or {}
                    slot["id"] = piece.get("id") or slot["id"]
                    slot["name"] = fn.get("name") or slot["name"]
                    args = fn.get("arguments")
                    slot["arguments"] += args if isinstance(args, str) else json.dumps(args) if args else ""
            with suppress(TimeoutError):  # only a response read to its end leaves the connection open for the next question
                async with asyncio.timeout(0.3):
                    async for _ in lines:
                        pass
        answer = "".join(text)
        if not finish:
            raise ApiError("связь прервалась посреди ответа.", "busy")
        if finish == "length" and calls:
            raise ApiError("ответ оборвался посреди вызова инструмента.")
        if finish == "content_filter" and not answer:
            raise ApiError("ответ остановлен фильтром содержимого.")
        for slot in calls.values():
            slot["id"] = slot["id"] or f"call_{uuid.uuid4().hex[:12]}"
        message: dict[str, Any] = {"role": "assistant", "content": answer}
        if calls:
            message["tool_calls"] = [
                {"id": c["id"], "type": "function", "function": {
                    # The server parses it again: broken JSON in the history would spoil every later request.
                    "name": c["name"], "arguments": c["arguments"] if parse_args(c["arguments"]) is not None else "{}"}}
                for c in calls.values()
            ]
        if reasoning:
            message["reasoning_details"] = reasoning
        elif thoughts and self.host == "api.deepseek.com":  # it refuses a conversation with tools without them
            message["reasoning_content"] = "".join(thoughts)
        yield Reply(
            [message], answer, [ToolCall(c["id"], c["name"], parse_args(c["arguments"])) for c in calls.values()],
            self._usage(usage, call, message), model, finish == "length",
        )

    def _usage(self, raw: dict[str, Any] | None, call: Call, message: dict[str, Any]) -> Usage:
        billing = self.billing(call.info)
        cost = 0.0 if billing in ("free", "local") else None
        if not raw:  # some servers count nothing
            return Usage(estimate_tokens(call.system, call.messages), 0, 0, estimate_tokens(message), cost, True, billing)
        details = raw.get("prompt_tokens_details") or {}
        cached = int(details.get("cached_tokens") or raw.get("prompt_cache_hit_tokens") or 0)
        written = int(details.get("cache_write_tokens") or 0)
        if raw.get("cost") is not None:
            cost = float(raw["cost"])
        return Usage(max(0, int(raw.get("prompt_tokens") or 0) - cached - written), cached, written,
                     int(raw.get("completion_tokens") or 0), cost, False, billing)


class OpenRouterProvider(OpenAiProvider):
    knows_tools = True

    async def fetch_catalog(self) -> list[ModelInfo]:
        raw = await get_json(f"{self.base_url}/models")  # public, so the key is not sent
        return [self._model(m) for m in raw.get("data") or [] if self._answers_in_chat(m)]

    @staticmethod
    def _answers_in_chat(m: dict[str, Any]) -> bool:
        ways = m.get("endpoints")
        return (m.get("architecture") or {}).get("output_modalities") == ["text"] and (
            not ways or any(w.endswith("/chat/completions") for w in ways)
        )

    @staticmethod
    def _model(m: dict[str, Any]) -> ModelInfo:
        price = m.get("pricing") or {}
        price_in, price_out = float(price.get("prompt") or 0), float(price.get("completion") or 0)
        known = price_in >= 0 and price_out >= 0  # -1: a router, the price depends on the model it picks
        thinks = m.get("reasoning")
        efforts = [] if not isinstance(thinks, dict) or "supported_efforts" not in thinks else (
            thinks["supported_efforts"] or ["minimal", "low", "medium", "high", "xhigh", "max"]
        )
        return ModelInfo(
            id=m["id"], name=m.get("name") or m["id"], context=int(m.get("context_length") or 0),
            max_output=int((m.get("top_provider") or {}).get("max_completion_tokens") or 0),
            vision="image" in (m["architecture"].get("input_modalities") or []),
            tools="tools" in (m.get("supported_parameters") or []),
            free=known and not any(float(v or 0) for v in price.values() if isinstance(v, (str, int, float))),
            efforts=efforts, price_in=price_in if known else None, price_out=price_out if known else None,
        )

    def body(self, call: Call) -> dict[str, Any]:
        body = super().body(call)
        body.pop("stream_options")  # usage always comes
        if effort := body.pop("reasoning_effort", ""):
            body["reasoning"] = {"effort": effort}
        if call.cache_key:
            body["session_id"] = call.cache_key  # keeps one conversation on one server, where its cache is
        vendor = call.model.lstrip("~").split("/")[0]
        if vendor in ("anthropic", "google"):  # the others cache by themselves
            body["messages"][0]["content"] = [{"type": "text", "text": t, **CACHE} for t in call.system]
        if vendor == "anthropic":
            body.update(CACHE)
        return body

    async def check(self) -> str:
        data = await self._key_info()
        left = data.get("limit_remaining")
        spent = f"потрачено ${float(data.get('usage') or 0):.2f}"
        return f"Ключ работает: {spent}" + (f", осталось ${float(left):.2f} из лимита ключа" if left is not None else ", лимит у ключа не задан")

    async def _key_info(self) -> dict[str, Any]:
        return (await get_json(f"{self.base_url}/key", self.key())).get("data") or {}

    async def read_quotas(self) -> list[Quota]:
        try:
            data = await self._key_info()
        except ApiError:
            return []
        quotas = []
        free = data.get("free_model_daily_requests") or {}
        if free.get("limit"):
            midnight = (int(time.time()) // 86400 + 1) * 86400
            quotas.append(Quota("free_day", "бесплатные за день", round(100 * free.get("used", 0) / free["limit"], 1), midnight))
        if data.get("limit"):
            left = max(0.0, float(data.get("limit_remaining") or 0))
            quotas.append(Quota("key_limit", f"ключ, осталось ${left:.2f}", round(100 * (1 - left / float(data["limit"])), 1)))
        return quotas
