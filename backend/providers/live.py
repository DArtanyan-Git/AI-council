"""A CLI that stays open between the questions of one conversation.

An ordinary turn starts the program anew: seconds of loading, and tens of thousands of tokens of its own rules, read each
time. The character talks, so its program is started in advance, with a short prompt and only the tools it needs, and waits
for a phrase. The council keeps the ordinary way: there each member has a session of its own on the disk.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from abc import ABC, abstractmethod
from collections import deque
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Iterator

from .. import config
from .base import StreamEvent, TurnRequest, Usage
from .cli_common import SILENCE_TIMEOUT, CliParser, CliRun, launch

if TYPE_CHECKING:
    from .cli_common import CliProvider

MAX_CONTEXT = 40_000  # tokens; a longer conversation starts anew with its last messages
MAX_TURNS = 40
START_TIMEOUT = 45


class LiveError(RuntimeError):
    """The open program does not answer. The question can be asked the ordinary way."""


class LiveCli(ABC):
    env: dict[str, str] = {}

    def __init__(self, provider: CliProvider, exe: str, req: TurnRequest) -> None:
        """`req` holds what is the same in every turn: the model, the rules in `system`, the folder, the tools."""
        self.provider, self.exe, self.req = provider, exe, req
        self.turns = self.context = 0
        self.totals: dict[str, Any] = {}
        self.noise: deque[str] = deque(maxlen=20)
        self._launched: Any = None
        self._proc: asyncio.subprocess.Process | None = None
        self._drain: asyncio.Task[None] | None = None

    @abstractmethod
    def command(self) -> list[str]: ...

    async def hello(self) -> None:
        """What the program needs before the first question."""

    @abstractmethod
    def ask(self, parser: CliParser, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        """Send the question and yield the events until the answer is complete."""

    # ---------- The process ----------

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def worn(self) -> bool:
        """The conversation has grown: a new one answers sooner."""
        return self.turns >= MAX_TURNS or self.context >= MAX_CONTEXT

    async def start(self) -> None:
        folder = self.req.project_dir
        cwd = folder if folder and Path(folder).is_dir() else str(config.APP_ROOT)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "COUNCIL_TURN": "1", **self.env}
        self._launched = launch(self.command(), cwd, env, keep_children=False)
        self._proc = await self._launched.__aenter__()
        self._drain = asyncio.create_task(self._read_errors())
        try:
            await asyncio.wait_for(self.hello(), START_TIMEOUT)
        except (LiveError, asyncio.TimeoutError, OSError) as exc:
            await self.stop()
            raise LiveError(str(exc) or "программа не ответила при запуске") from exc

    async def stop(self) -> None:
        launched, self._launched, self._proc = self._launched, None, None
        if self._drain:
            self._drain.cancel()
            self._drain = None
        if launched:
            with suppress(OSError):
                await launched.__aexit__(None, None, None)

    async def _read_errors(self) -> None:
        assert self._proc and self._proc.stderr
        while raw := await self._proc.stderr.readline():
            self.noise.append(raw.decode("utf-8", "replace").strip()[:500])

    async def send(self, message: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            raise LiveError("программа закрыта")
        try:
            self._proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            await self._proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise LiveError("программа закрылась") from exc

    async def receive(self) -> dict[str, Any]:
        """The next JSON line. The tools of the council may keep the program silent: the user reads a card."""
        busy = self.req.council.busy if self.req.council else lambda: False
        while True:
            if not self._proc or not self._proc.stdout:
                raise LiveError("программа закрыта")
            try:
                raw = await asyncio.wait_for(self._proc.stdout.readline(), SILENCE_TIMEOUT)
            except asyncio.TimeoutError as exc:
                if busy():
                    continue
                raise LiveError(f"программа молчит дольше {SILENCE_TIMEOUT} секунд") from exc
            if not raw:
                raise LiveError("\n".join(self.noise) or "программа закрылась")
            line = raw.decode("utf-8", "replace").strip()
            try:
                event = json.loads(line) if line.startswith("{") else None
            except ValueError:
                event = None
            if isinstance(event, dict):
                return event
            if line:
                self.noise.append(line[:500])

    # ---------- A turn ----------

    async def turn(self, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        """The same events as of an ordinary turn. LiveError only before anything has been said."""
        started, spoke = time.monotonic(), False
        parser = self.provider.parser(req)
        res = parser.result
        res.resumed, res.session_totals = self.turns > 0, dict(self.totals)
        try:
            async for event in self.ask(parser, req):
                spoke = spoke or event.type in ("text_delta", "tool_call")
                yield event
            run = CliRun()
            run.noise = "\n".join(self.noise) if parser.error else ""
            self.provider.finish(parser, run)
        except LiveError as exc:
            await self.stop()
            if not spoke:
                raise
            res.is_error, res.content = True, f"{self.provider.name}: связь прервалась посреди ответа. {exc}"[:12000]
        self.turns += 1
        self.totals = res.session_totals
        if res.usage:
            u = res.usage
            self.context = max(self.context, u.input_tokens + u.cache_read_tokens + u.cache_write_tokens + u.output_tokens)
            yield StreamEvent("usage", usage=u)
        res.duration_ms = int((time.monotonic() - started) * 1000)
        yield StreamEvent("error" if res.is_error else "done", result=res)


class ClaudeLive(LiveCli):
    """`claude -p` with a stream of questions: one line, one question."""

    # Its own search among the tools would cost an extra round to the model
    env = {"ENABLE_TOOL_SEARCH": "false", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}

    def command(self) -> list[str]:
        req = self.req
        tools = ["Read", "Glob", "Grep", *(["WebSearch", "WebFetch"] if req.web else [])]
        cmd = [
            self.exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--no-session-persistence", "--setting-sources", "", "--disable-slash-commands", "--strict-mcp-config",
            "--permission-mode", "default", "--tools", ",".join(tools), "--system-prompt", "\n\n".join(req.system),
        ]
        if req.model:
            cmd += ["--model", req.model]
        if req.effort:
            cmd += ["--effort", req.effort]
        allowed = [t for t in tools if t.startswith("Web")]
        if req.council:
            server = {"type": "stdio", "command": req.council.command, "args": req.council.args, "timeout": req.council.timeout * 1000}
            cmd += ["--mcp-config", json.dumps({"mcpServers": {req.council.server: server}}, ensure_ascii=False)]
            allowed.append(f"mcp__{req.council.server}")
        if allowed:
            cmd += ["--allowedTools", ",".join(allowed)]
        for folder in (req.project_dir, *req.extra_dirs):
            if folder and Path(folder).is_dir():
                cmd += ["--add-dir", folder]
        return cmd

    async def hello(self) -> None:
        """Without this the program loads itself and the tools only when the first question comes."""
        await self.request("initialize")
        while self.req.council:  # a question would wait for the tools too
            servers = (await self.request("mcp_status")).get("mcpServers") or []
            if not any(s.get("status") == "pending" for s in servers):
                return
            await asyncio.sleep(0.2)

    async def request(self, subtype: str) -> dict[str, Any]:
        await self.send({"type": "control_request", "request_id": subtype, "request": {"subtype": subtype}})
        while (event := await self.receive()).get("type") != "control_response":
            pass
        return (event.get("response") or {}).get("response") or {}

    async def ask(self, parser: CliParser, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        await self.send({"type": "user", "message": {"role": "user", "content": req.prompt}})
        while True:
            event = await self.receive()
            for out in parser.feed(event):
                yield out
            if event.get("type") == "result":
                return


class AntigravityLive(LiveCli):
    """`agy` with a stream of questions. It takes its rules only together with the first question."""

    def command(self) -> list[str]:
        return self.provider.command(self.exe, self.req)

    async def ask(self, parser: CliParser, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        text = req.prompt if self.turns else "\n\n".join([*self.req.system, req.prompt])
        await self.send({"event": "user", "message": {"role": "user", "content": text}})
        while True:
            event = await self.receive()
            for out in parser.feed(event):
                yield out
            if event.get("event") == "result":
                return


class CodexLive(LiveCli):
    """`codex app-server`: a thread that is not written to the disk."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.thread, self._id = "", 0

    def command(self) -> list[str]:
        cmd = [self.exe, "app-server"]
        for option in self.provider.live_options(self.req):
            cmd += ["-c", option]
        return cmd

    async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._id += 1
        mine = self._id
        await self.send({"id": mine, "method": method, "params": params})
        while True:
            message = await self.receive()
            if message.get("id") == mine and "method" not in message:
                if message.get("error"):
                    raise LiveError(str(message["error"].get("message") or method))
                return message.get("result") or {}

    async def hello(self) -> None:
        client = {"name": "ai-council", "title": config.APP_NAME, "version": config.APP_VERSION}
        await self.request("initialize", {"clientInfo": client})
        await self.send({"method": "initialized"})
        req = self.req
        params: dict[str, Any] = {"approvalPolicy": "never", "sandbox": "read-only", "ephemeral": True, "baseInstructions": "\n\n".join(req.system)}
        if req.model:
            params["model"] = req.model
        if req.project_dir and Path(req.project_dir).is_dir():
            params["cwd"] = req.project_dir
        self.thread = str((await self.request("thread/start", params))["thread"]["id"])

    async def ask(self, parser: CliParser, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        params: dict[str, Any] = {"threadId": self.thread, "input": [{"type": "text", "text": req.prompt, "text_elements": []}]}
        if self.req.effort:
            params["effort"] = self.req.effort
        self._id += 1
        await self.send({"id": self._id, "method": "turn/start", "params": params})
        yield StreamEvent("status", status="thinking")
        while True:
            message = await self.receive()
            method, data = message.get("method"), message.get("params") or {}
            if message.get("id") is not None:
                if method:  # it asks for something that nobody here can answer
                    await self.send({"id": message["id"], "error": {"code": -32601, "message": "not supported"}})
                elif message["id"] == self._id and message.get("error"):
                    parser.error = str(message["error"].get("message") or "error")
                    return
                continue
            for out in self._event(parser, str(method), data):
                yield out
            if method == "turn/completed":
                turn = data.get("turn") or {}
                parser.error = str((turn.get("error") or {}).get("message") or parser.error or "turn failed") if turn.get("status") != "completed" else ""
                return

    @staticmethod
    def _event(parser: Any, method: str, data: dict[str, Any]) -> Iterator[StreamEvent]:
        if method == "item/agentMessage/delta" and data.get("delta"):
            yield StreamEvent("text_delta", text=data["delta"])
        elif method in ("item/started", "item/completed"):
            item = data.get("item") or {}
            # The same items as in `codex exec`, only the names are written differently
            item = {**item, "type": re.sub(r"(?<!^)(?=[A-Z])", "_", str(item.get("type"))).lower()}
            for out in parser.feed({"type": method.replace("/", "."), "item": item}):
                if out.type != "text_delta":  # it has already come piece by piece
                    yield out
        elif method == "thread/tokenUsage/updated":
            last = (data.get("tokenUsage") or {}).get("last") or {}
            cached = int(last.get("cachedInputTokens") or 0)
            share = Usage(max(0, int(last.get("inputTokens") or 0) - cached), cached, 0, int(last.get("outputTokens") or 0))
            parser.result.usage = parser.result.usage + share if parser.result.usage else share
        elif method == "error":
            parser.error = str((data.get("error") or {}).get("message") or "error").strip()
