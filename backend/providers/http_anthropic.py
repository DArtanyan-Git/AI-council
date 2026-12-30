"""Claude through the Anthropic API and its official SDK."""

from __future__ import annotations

import asyncio
import importlib
from typing import TYPE_CHECKING, Any, AsyncIterator

from .base import Usage, is_quota_error
from .http_common import IMAGE, ApiError, Call, HttpProvider, ModelInfo, Reply, ToolCall, image_data, kept, retry_after

if TYPE_CHECKING:
    import anthropic

MAX_TOKENS = 64_000
CACHE = {"type": "ephemeral"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Dollars per million tokens: input, cache write (5 minutes), cache read, output. The API does not tell the price.
# https://platform.claude.com/docs/en/about-claude/pricing, checked on 2026-12-29
PRICES = {
    "claude-fable-5-2": (8, 10, 0.20, 40), "claude-mythos-5-2": (8, 10, 0.20, 40),
    "claude-fable-5-1": (10, 12.5, 0.25, 50), "claude-mythos-5-1": (10, 12.5, 0.25, 50),
    "claude-fable-5": (10, 12.5, 1, 50), "claude-mythos-5": (10, 12.5, 1, 50),
    "claude-opus-5-6": (4, 5, 0.20, 20), "claude-opus-5-5": (4, 5, 0.20, 20), "claude-opus-5": (5, 6.25, 0.50, 25),
    "claude-opus-4-8": (5, 6.25, 0.50, 25), "claude-opus-4-7": (5, 6.25, 0.50, 25),
    "claude-opus-4-6": (5, 6.25, 0.50, 25), "claude-opus-4-5": (5, 6.25, 0.50, 25),
    "claude-sonnet-5-6": (2, 2.5, 0.10, 10), "claude-sonnet-5-5": (2, 2.5, 0.10, 10),
    "claude-sonnet-5": (2, 2.5, 0.20, 10), "claude-sonnet-4-6": (3, 3.75, 0.30, 15),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50), "claude-haiku-4-5": (1, 1.25, 0.10, 5),
}
LONG_HAIKU = (0.50, 0.625, 0.05, 2.50)  # Haiku 5.5 with a prompt of more than 100 000 tokens


def prices(model: str) -> tuple[float, float, float, float] | None:
    """Ids may carry a date: claude-haiku-4-5-20251001."""
    match = max((k for k in PRICES if model == k or model.startswith(f"{k}-20")), key=len, default="")
    return PRICES.get(match)


def cost(model: str, fresh: int, written: int, read: int, out: int) -> float | None:
    rate = prices(model)
    if rate is None:
        return None
    if rate is PRICES["claude-haiku-5-5"] and fresh + written + read > 100_000:
        rate = LONG_HAIKU
    return sum(n * r for n, r in zip((fresh, written, read, out), rate)) / 1_000_000


async def load() -> Any:
    """The SDK takes seconds to load, more than all the rest of the app. So it waits for the first use, and not in the way of others."""
    return await asyncio.to_thread(importlib.import_module, "anthropic")


def translate(exc: anthropic.APIError) -> ApiError:
    import anthropic

    if isinstance(exc, anthropic.APIConnectionError):
        return ApiError("нет связи с Anthropic: проверьте интернет.", "busy")
    text = str(exc.message)
    if isinstance(exc, anthropic.AuthenticationError):
        return ApiError(f"ключ не принят. {text}", "auth")
    if isinstance(exc, anthropic.RateLimitError):
        return ApiError(text, "limit", retry_after(exc.response.headers))
    if isinstance(exc, anthropic.BadRequestError):
        return ApiError(text, "quota" if is_quota_error(text) else "bad_request")
    # An error in the middle of a stream comes with the code 200, so its type matters too.
    passing = getattr(exc, "status_code", 0) >= 500 or getattr(exc, "type", "") in ("overloaded_error", "api_error")
    return ApiError(text, "busy" if passing else "other")


class AnthropicProvider(HttpProvider):
    def client(self) -> anthropic.AsyncAnthropic:
        import anthropic

        # Repeating is left to HttpProvider: it shows the pause to the user.
        key = self.key() or ""
        return kept((self.base_url, key), lambda: anthropic.AsyncAnthropic(api_key=key, base_url=self.base_url, max_retries=0))

    async def warm(self, call: Call) -> None:
        await asyncio.gather(load(), super().warm(call))

    async def fetch_catalog(self) -> list[ModelInfo]:
        anthropic = await load()
        try:
            return [self._model(m) async for m in self.client().beta.models.list(limit=100)]
        except anthropic.APIError as exc:
            raise translate(exc) from exc

    @staticmethod
    def _model(m: Any) -> ModelInfo:
        can, rate = m.capabilities, prices(m.id)
        levels = ("low", "medium", "high", "xhigh", "max")
        return ModelInfo(
            id=m.id, name=m.display_name, context=m.max_input_tokens or 0, max_output=m.max_tokens or 0,
            vision=bool(can and can.image_input.supported),
            efforts=[x for x in levels if (way := getattr(can.effort, x, None)) and way.supported] if can and can.effort.supported else [],
            price_in=rate[0] / 1e6 if rate else None, price_out=rate[3] / 1e6 if rate else None,
            adaptive=bool(can and can.thinking.types.adaptive.supported), fallbacks=bool(m.allowed_fallback_models),
        )

    def user_message(self, text: str, images: list[str]) -> dict[str, Any]:
        return {"role": "user", "content": [*({"type": IMAGE, "path": p} for p in images), {"type": "text", "text": text}]}

    def tool_messages(self, results: list[tuple[ToolCall, str, bool]]) -> list[dict[str, Any]]:
        return [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": text, "is_error": not ok} for c, text, ok in results
        ]}]

    def _wire(self, message: dict[str, Any]) -> dict[str, Any]:
        def block(part: dict[str, Any]) -> dict[str, Any]:
            if part.get("type") != IMAGE:
                return part
            media, data = image_data(part["path"])
            return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}
        return {**message, "content": [block(p) for p in message["content"]]}

    async def ask(self, call: Call) -> AsyncIterator[str | Reply]:
        anthropic = await load()
        extra: dict[str, Any] = {}
        if call.info.adaptive:
            extra["thinking"] = {"type": "adaptive"}
        if call.effort:
            extra["output_config"] = {"effort": call.effort}
        if call.info.fallbacks:  # a wrong refusal of the safety filter must not leave the seat silent
            extra.update(betas=[FALLBACK_BETA], fallbacks="default")
        if call.tools:
            extra["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters, "eager_input_streaming": True}
                for t in call.tools
            ]
        try:
            async with self.client().beta.messages.stream(
                model=call.model,
                max_tokens=min(MAX_TOKENS, call.info.max_output or MAX_TOKENS),
                system=[{"type": "text", "text": t, "cache_control": CACHE} for t in call.system],
                messages=[self._wire(m) for m in call.messages],
                cache_control=CACHE,
                **extra,
            ) as stream:
                async for event in stream:
                    if event.type == "text":
                        yield event.text
                final = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise translate(exc) from exc
        except ValueError as exc:  # the SDK could not parse the input of a tool
            raise ApiError("модель прислала испорченный вызов инструмента.", "busy") from exc

        answer = "".join(b.text for b in final.content if b.type == "text")
        if final.stop_reason == "refusal":
            reason = getattr(final.stop_details, "category", None)
            raise ApiError("модель отказалась отвечать на этот запрос" + (f" ({reason})." if reason else "."))
        uses = [b for b in final.content if b.type == "tool_use"]
        if uses and final.stop_reason != "tool_use":  # a cut input looks complete but is not
            raise ApiError("ответ оборвался посреди вызова инструмента.")
        content = [b.to_dict(mode="json") for b in final.content]
        for part in content:
            part.pop("parsed_output", None)  # added by the SDK, the API does not know it
        u = final.usage
        read, written = u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
        yield Reply(
            [{"role": "assistant", "content": content}], answer,
            [ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else None) for b in uses],
            Usage(u.input_tokens, read, written, u.output_tokens, cost(final.model, u.input_tokens, written, read, u.output_tokens),
                  True, "api_payg"),
            final.model, final.stop_reason in ("max_tokens", "model_context_window_exceeded"),
        )
