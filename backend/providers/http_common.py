"""Shared machinery of the members that answer over HTTP: the tool loop, retries, the stored conversation, one result."""

from __future__ import annotations

import asyncio
import base64
import copy
import ipaddress
import json
import mimetypes
import re
import time
import uuid
from abc import abstractmethod
from contextlib import aclosing, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Literal
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

import httpx2

from ..security.vault import mask
from .base import (
    BaseProvider, Billing, Capabilities, StreamEvent, ToolUse, TurnRequest, TurnResult, Usage, is_quota_error,
)
from .cli_common import short
from .local_tools import ToolBox, ToolSpec

TIMEOUT = httpx2.Timeout(240, connect=15)  # a reasoning model may stay silent for minutes
MAX_ATTEMPTS = 3
LONGEST_WAIT = 30  # seconds; a longer pause is the user's decision
MAX_HISTORY_TOKENS = 80_000
MAX_TURN_TOKENS = 200_000  # the conversation may grow to this within one turn of the member that writes
MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_TOKENS = 1600
IMAGE = "council_image"  # pictures stay files on the disk and are encoded only for the request itself
EFFORT_LABELS = {
    "none": "None", "minimal": "Minimal", "low": "Low", "medium": "Medium", "high": "High",
    "xhigh": "Extra High (xhigh)", "max": "Max",
}
NO_TOOLS_NOTE = "Инструменты в этой модели недоступны: отвечай по тексту переписки и прямо говори, чего не удалось проверить."


@dataclass(frozen=True)
class ModelInfo:
    """One line of a model catalogue. Prices are dollars per token, None when the source does not tell them."""

    id: str
    name: str
    context: int = 0
    max_output: int = 0
    vision: bool = False
    tools: bool = True
    free: bool = False
    efforts: list[str] = field(default_factory=list)
    price_in: float | None = None
    price_out: float | None = None
    adaptive: bool = False  # Anthropic: thinking has to be switched on by the request
    fallbacks: bool = False  # Anthropic: another model may take over after a refusal


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any] | None  # None: the model sent something that is not a JSON object


@dataclass
class Call:
    """One request to the model."""

    model: str
    info: ModelInfo
    effort: str
    system: list[str]
    messages: list[dict[str, Any]]
    tools: list[ToolSpec]
    cache_key: str


@dataclass
class Reply:
    messages: list[dict[str, Any]]  # to be appended to the conversation exactly as they are
    text: str
    calls: list[ToolCall] = field(default_factory=list)
    usage: Usage | None = None
    model: str = ""
    truncated: bool = False


# `limit` and `busy` may pass by themselves, the rest will not.
Problem = Literal["auth", "quota", "limit", "busy", "bad_request", "other"]


class ApiError(Exception):
    def __init__(self, message: str, kind: Problem = "other", retry_after: float | None = None):
        super().__init__(mask(message))  # some servers repeat the key in their answer
        self.kind = kind
        self.retry_after = retry_after


def is_local_url(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return False


def image_data(path: str) -> tuple[str, str]:
    """Media type and base64 of a picture."""
    return mimetypes.guess_type(path)[0] or "image/png", base64.b64encode(Path(path).read_bytes()).decode("ascii")


def _image_paths(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [node["path"]] if node.get("type") == IMAGE else [p for v in node.values() for p in _image_paths(v)]
    return [p for v in node for p in _image_paths(v)] if isinstance(node, list) else []


_kept: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[Any, Any]] = WeakKeyDictionary()


def kept(key: Any, make: Callable[[], Any]) -> Any:
    """One client for all requests with this key: an open connection saves a few hundred milliseconds of each question."""
    clients = _kept.setdefault(asyncio.get_running_loop(), {})
    if key not in clients:
        clients[key] = make()
    return clients[key]


def http_client() -> httpx2.AsyncClient:
    return kept("", lambda: httpx2.AsyncClient(timeout=TIMEOUT, limits=httpx2.Limits(max_connections=None, keepalive_expiry=120)))


def estimate_tokens(*parts: Any) -> int:
    """Rough upper estimate: Russian text and code take about three characters per token."""
    return sum(len(json.dumps(p, ensure_ascii=False)) // 3 + IMAGE_TOKENS * len(_image_paths(p)) for p in parts)


def status_error(status: int, message: str, headers: Any = None) -> ApiError:
    """The same reading of HTTP codes for every OpenAI-compatible server."""
    if status == 401:
        return ApiError(message, "auth")
    if status == 402 or is_quota_error(message) and status != 429:
        return ApiError(message, "quota")
    if status == 429:
        return ApiError(message, "limit", retry_after(headers or {}))
    if status in (408, 500, 502, 503, 504, 529):
        return ApiError(message, "busy")
    return ApiError(message, "bad_request" if status in (400, 413, 422) else "other")


def retry_after(headers: Any) -> float | None:
    try:
        if headers.get("retry-after"):
            return max(0.0, float(headers["retry-after"]))
        if headers.get("x-ratelimit-reset"):  # OpenRouter: milliseconds since 1970
            return max(0.0, float(headers["x-ratelimit-reset"]) / 1000 - time.time())
    except ValueError:
        pass
    return None


class HttpProvider(BaseProvider):
    """One connection: an address, a key and a catalogue. The dialect of the API lives in the subclasses."""

    subtitle = "API"
    color = "#94a3b8"
    static_models: list[dict[str, str]] = []
    efforts: list[dict[str, str]] = []
    needs_key = True
    knows_tools = True  # the catalogue tells for certain which models can use tools

    def __init__(
        self, app: str, name: str, base_url: str, quota_group: str = "", default_model: str = "",
        catalog: list[ModelInfo] | None = None, key: Callable[[], str | None] = lambda: None,
    ) -> None:
        self.id, self.name, self.base_url, self.default_model = app, name, base_url.rstrip("/"), default_model
        self.quota_group = quota_group or f"api:{app}:default"
        self.catalog = {m.id: m for m in catalog or []}
        self.key = key
        self.local = is_local_url(self.base_url)

    # ---------- What a dialect has to provide ----------

    @abstractmethod
    async def fetch_catalog(self) -> list[ModelInfo]: ...

    @abstractmethod
    def ask(self, call: Call) -> AsyncIterator[str | Reply]:
        """Pieces of the answer as they arrive, then exactly one Reply."""

    @abstractmethod
    def user_message(self, text: str, images: list[str]) -> dict[str, Any]: ...

    @abstractmethod
    def tool_messages(self, results: list[tuple[ToolCall, str, bool]]) -> list[dict[str, Any]]: ...

    async def check(self) -> str:
        """Prove that the connection works, in words for the user. Raises ApiError."""
        return f"Подключено, моделей: {len(self.catalog)}"

    async def warm(self, call: Call) -> None:
        """Prepare for this conversation in advance. Here: the question will not wait for DNS and TLS."""
        with suppress(httpx2.HTTPError):
            await http_client().head(self.base_url, timeout=5)

    # ---------- Models ----------

    def quick(self, model: str, effort: str) -> tuple[str, str]:
        model = model or self.default_model
        offered = self.info(model).efforts
        return model, next((e for e in EFFORT_LABELS if e in offered), effort)

    def info(self, model: str) -> ModelInfo:
        return self.catalog.get(model) or ModelInfo(model, model)

    def billing(self, info: ModelInfo) -> Billing:
        return "local" if self.local else "free" if info.free else "api_payg"

    def capabilities(self, model: str = "") -> Capabilities:
        info = self.info(model)
        return Capabilities(
            supports_streaming=True, supports_vision=info.vision, supports_tools=info.tools, supports_native_files=False,
            supports_prompt_cache=not self.local, supports_reasoning_effort=bool(info.efforts),
            billing_type=self.billing(info), shared_quota_group=self.quota_group,
        )

    def available(self) -> bool:
        return not self.needs_key or bool(self.key())

    async def list_models(self) -> list[dict[str, str]]:
        return [{"value": m.id, "label": m.name} for m in self.catalog.values()]

    def history_limit(self, model: str) -> int:
        context = self.info(model).context
        return min(MAX_HISTORY_TOKENS, context // 2) if context else MAX_HISTORY_TOKENS

    def can_resume(self, history: dict[str, Any], model: str, tools: list[ToolSpec]) -> bool:
        """A conversation goes on only in the same model with the same tools: anything else breaks the cache, and
        Claude refuses its own earlier reasoning when what stood before it has changed."""
        return bool(
            history.get("messages")
            and history.get("model") == model
            and history.get("tools") == ([t.as_dict() for t in tools] if self.info(model).tools else [])
            and estimate_tokens(history["system"], history["tools"], history["messages"]) < self.history_limit(model)
            and all(Path(p).is_file() for p in _image_paths(history["messages"]))
        )

    # ---------- A turn ----------

    async def stream(self, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        started = time.monotonic()
        res = TurnResult(
            agent_id=self.id, content="", resumed=bool(req.session_id), effort_used=req.effort, model_used=req.model,
            session_id=req.session_id or str(uuid.uuid4()), session_broken=False,
        )
        try:
            async with aclosing(self._turn(req, res)) as events:
                async for event in events:
                    yield event
        except ApiError as exc:
            res.is_error, res.content = True, f"{self.name}: {exc}"[:12000]
            res.needs_auth, res.quota_exceeded = exc.kind == "auth", exc.kind == "quota"
            res.session_broken = exc.kind == "bad_request"
        except Exception as exc:  # one member must never bring down the round of the others
            res.is_error, res.content = True, f"Ошибка обращения к {self.name}: {exc or type(exc).__name__}"[:12000]
        res.duration_ms = int((time.monotonic() - started) * 1000)
        if res.usage:
            yield StreamEvent("usage", usage=res.usage)
        yield StreamEvent("error" if res.is_error else "done", result=res)

    async def _turn(self, req: TurnRequest, res: TurnResult) -> AsyncIterator[StreamEvent]:
        if not req.model:
            raise ApiError("не выбрана модель. Откройте список моделей в карточке участника.")
        if self.needs_key and not self.key():
            raise ApiError("нет ключа. Добавьте его в разделе «Подключения».", "auth")
        info = self.info(req.model)
        tools = req.toolbox.specs() if req.toolbox and info.tools else []
        history = copy.deepcopy(req.history) if req.session_id else {
            "model": req.model, "system": list(req.system), "tools": [t.as_dict() for t in tools], "messages": [],
        }
        messages = history["messages"]
        images = [p for p in req.image_paths if Path(p).is_file() and Path(p).stat().st_size <= MAX_IMAGE_BYTES]
        messages.append(self.user_message(req.prompt, images if info.vision else []))

        step = refused = 0
        started = time.monotonic()
        while True:
            yield StreamEvent("status", status="thinking")
            call = Call(req.model, info, req.effort if req.effort in info.efforts else "", history["system"], messages,
                        tools, req.cache_key)
            reply = None
            try:
                async with aclosing(self._attempt(call)) as pieces:
                    async for piece in pieces:
                        if isinstance(piece, Reply):
                            reply = piece
                        else:
                            yield piece
            except ApiError as exc:
                # Many servers do not tell who can use tools: then the refusal itself tells it.
                if step or not tools or self.knows_tools or "tool" not in str(exc).lower():
                    raise
                tools, history["tools"] = [], []
                history["system"].append(NO_TOOLS_NOTE)
                continue
            assert reply is not None
            messages += reply.messages
            res.model_used = reply.model or req.model
            if reply.usage:
                res.usage = res.usage + reply.usage if res.usage else reply.usage
                yield StreamEvent("usage", usage=res.usage)
            if not reply.calls:
                break
            step += 1
            assert req.toolbox is not None
            if refused == 2:
                raise ApiError(f"модель не остановилась, когда предел хода был исчерпан. Обращений к инструментам: {step}.")
            over_limit = refused > 0 or self._over_limit(req.toolbox, info, history, res.usage, step, time.monotonic() - started)
            refused += over_limit
            async for event in self._use_tools(req.toolbox, res, reply.calls, messages, over_limit):
                yield event
            if info.vision and (shots := req.toolbox.take_images()):
                messages.append(self.user_message("Снимок из инструмента.", shots))

        res.content = reply.text.strip()
        if not res.content:
            raise ApiError("модель вернула пустой ответ.")
        if reply.truncated:
            res.content += "\n\n*(Ответ обрезан: модель дошла до своего предела длины.)*"
        res.history = history

    @staticmethod
    def _over_limit(
        toolbox: ToolBox, info: ModelInfo, history: dict[str, Any], usage: Usage | None, step: int, seconds: float
    ) -> bool:
        if step > toolbox.max_steps or toolbox.max_seconds and seconds - toolbox.waited > toolbox.max_seconds:
            return True
        if toolbox.max_usd is not None and usage and usage.billing == "api_payg" and (usage.cost_usd or 0) >= toolbox.max_usd:
            return True
        most = min(MAX_TURN_TOKENS, info.context * 3 // 4) if info.context else MAX_TURN_TOKENS
        return estimate_tokens(history["system"], history["tools"], history["messages"]) > most

    async def _use_tools(
        self, toolbox: ToolBox, res: TurnResult, calls: list[ToolCall], messages: list[dict[str, Any]], over_limit: bool
    ) -> AsyncIterator[StreamEvent]:
        done: list[tuple[str, ToolUse]] = []
        for group in [[c] for c in calls] if toolbox.in_order else [calls]:
            for call in group:
                tool = toolbox.describe(call.name, call.args)
                yield StreamEvent("tool_call", tool=tool)
                yield StreamEvent("status", status=tool.status, detail=tool.detail)
            # A long command shows its last line while it runs
            lines: asyncio.Queue[str] = asyncio.Queue()
            toolbox.progress = lines.put_nowait
            work = asyncio.gather(*(toolbox.run(c.name, c.args, over_limit) for c in group))
            try:
                while not work.done():
                    await asyncio.wait({work}, timeout=0.5)
                    line = ""
                    while not lines.empty():
                        line = lines.get_nowait()
                    if line and not work.done():
                        yield StreamEvent("status", status="running_tool", detail=f"{tool.detail} › {short(line)}")
                done += await work
            finally:
                work.cancel()  # does nothing when the work is done
                await asyncio.gather(work, return_exceptions=True)
        for _, tool in done:
            res.tools.append(tool)
            yield StreamEvent("tool_result", tool=tool)
        messages += self.tool_messages([(c, text, tool.ok) for c, (text, tool) in zip(calls, done)])

    async def _attempt(self, call: Call) -> AsyncIterator[StreamEvent | Reply]:
        """One request, repeated after a passing trouble. Nothing of a failed attempt gets into the conversation."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            drafting = False
            try:
                async with aclosing(self.ask(call)) as pieces:
                    async for piece in pieces:
                        if isinstance(piece, Reply):
                            yield piece
                            continue
                        if not drafting:
                            drafting = True
                            yield StreamEvent("status", status="drafting")
                        yield StreamEvent("text_delta", text=piece)
                return
            except httpx2.ConnectError as exc:
                hint = "программа не запущена" if self.local else "проверьте интернет"
                raise ApiError(f"нет связи с {self.base_url}: {hint}.") from exc
            except (httpx2.TransportError, ApiError) as exc:
                error = exc if isinstance(exc, ApiError) else ApiError(f"связь прервалась ({type(exc).__name__}).", "busy")
                if error.kind not in ("limit", "busy"):
                    raise error from exc
                # A kept connection may turn out to be closed by the server: the next one is new
                stale = attempt == 1 and isinstance(exc, (httpx2.RemoteProtocolError, httpx2.WriteError, httpx2.ReadError)) and not drafting
                wait = 0.0 if stale else error.retry_after if error.retry_after is not None else 2.0 * attempt
                if attempt == MAX_ATTEMPTS or wait > LONGEST_WAIT:
                    raise ApiError(str(error), "quota" if error.kind == "limit" else "other") from exc
                if wait:
                    yield StreamEvent("status", status="paused_quota", detail=f"{round(wait)} с")
                    await asyncio.sleep(wait)


def parse_args(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


# Servers without a description of their models: judge by the name.
SEES = re.compile(r"gpt-[4-9](?!.*(instruct|3\.5))|^o[34]|vision|[-_]vl|llava|pixtral|gemma-?[34]|claude|gemini|omni", re.I)
NOT_CHAT = re.compile(r"embed|whisper|tts|dall-e|image|audio|moderation|realtime|transcri|rerank|guard", re.I)
