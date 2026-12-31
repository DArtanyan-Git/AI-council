"""Shared machinery of the CLI members: run the program, read its JSON lines as they appear, end with one result."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import time
from abc import abstractmethod
from contextlib import aclosing, asynccontextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Iterator

from .. import config
from .base import BaseProvider, Capabilities, StreamEvent, ToolUse, TurnRequest, TurnResult, is_auth_error, is_quota_error

if TYPE_CHECKING:
    from .live import LiveCli

if sys.platform == "win32":
    from .win_job import Job

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SILENCE_TIMEOUT = 240  # seconds without a single line of output
MODELS_TTL = 12 * 3600.0
MAX_LINE = 64 * 1024 * 1024  # one JSON line may carry a whole file that the agent has read
ANSI = re.compile(r"\x1b\[[0-9;]*m")
CRASH = re.compile(r"^(?:fatal error: |panic: |unexpected fault address )", re.M)
CHILD_ENV = {
    "PYTHONIOENCODING": "utf-8",
    "COUNCIL_TURN": "1",
    # Its background update lives in the group of the turn and is killed with it, half written: agy.exe never starts again.
    # In a terminal of the user it updates itself as always.
    "AGY_CLI_DISABLE_AUTO_UPDATE": "1",
}


def existing_file(candidates: list[str]) -> str:
    return next((c for c in candidates if c and Path(c).is_file()), "")


def council_tool(name: str, args: dict[str, Any], ok: bool = True) -> ToolUse:
    """A call through the connections of the user looks the same in the chat whoever makes it."""
    return ToolUse(name, "running_tool", short(args.get("tool") or args.get("query")), ok)


def short(text: Any, limit: int = 400) -> str:
    """One line of what a tool does. The feed shows it only when the user opens the steps, so there is room for the whole command."""
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


async def spawn(
    cmd: list[str], cwd: str | None = None, env: dict[str, str] | None = None, merge_errors: bool = False
) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT if merge_errors else asyncio.subprocess.PIPE,
        env=env if env is not None else {**os.environ, **CHILD_ENV},
        creationflags=CREATE_NO_WINDOW,
        start_new_session=True,  # own process group on macOS and Linux, see launch()
        limit=MAX_LINE,
    )


@asynccontextmanager
async def launch(
    cmd: list[str], cwd: str | None = None, env: dict[str, str] | None = None, merge_errors: bool = False, keep_children: bool = True
) -> AsyncIterator[asyncio.subprocess.Process]:
    """A running program. Leaving the block early kills it together with every command it has started.
    After a normal end its children live on, unless keep_children is off."""
    proc = await spawn(cmd, cwd, env, merge_errors)
    job = Job(proc.pid) if sys.platform == "win32" else None
    try:
        yield proc
    finally:
        if proc.returncode is None or not keep_children:
            with suppress(ProcessLookupError, PermissionError):  # macOS: no permission for a group that has already ended
                if job:
                    job.kill()
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            with suppress(ProcessLookupError):
                proc.kill()  # in case the group could not be created
            await proc.wait()
        if job:
            job.release()


async def run_once(cmd: list[str], timeout: float = 30) -> str:
    """Output of a short service command, empty on any failure."""
    try:
        async with launch(cmd) as proc:
            out, _ = await asyncio.wait_for(proc.communicate(b""), timeout)
            return out.decode("utf-8", "replace") if proc.returncode == 0 else ""
    except (OSError, asyncio.TimeoutError):
        return ""


class CliRun:
    """One launched CLI. After events() ends, `returncode` and `noise` tell how it went."""

    def __init__(self) -> None:
        self.returncode = 0
        self.noise = ""  # stderr and every stdout line that is not a JSON object

    async def events(
        self, cmd: list[str], cwd: str, stdin: bytes, busy: Callable[[], bool] = lambda: False
    ) -> AsyncIterator[dict[str, Any]]:
        """`busy`: the CLI is silent because the council has not answered it yet, for example the user is reading a card."""
        noise: list[str] = []

        async def next_line(stream: asyncio.StreamReader) -> bytes:
            while True:
                try:
                    return await asyncio.wait_for(stream.readline(), SILENCE_TIMEOUT)
                except asyncio.TimeoutError:
                    if not busy():
                        raise

        try:
            async with launch(cmd, cwd) as proc:
                # The prompt can be larger than the pipe buffer: writing must not block reading.
                feeder = asyncio.create_task(self._feed(proc, stdin))
                errors = asyncio.create_task(proc.stderr.read())
                try:
                    while raw := await next_line(proc.stdout):
                        line = raw.decode("utf-8", "replace").strip()
                        try:
                            event = json.loads(line) if line.startswith("{") else None
                        except ValueError:
                            event = None
                        if isinstance(event, dict):
                            yield event
                        elif line:
                            noise.append(line)
                    self.returncode = await asyncio.wait_for(proc.wait(), SILENCE_TIMEOUT)
                    # A command left in the background may hold stderr open after the CLI itself has gone.
                    done, _ = await asyncio.wait({errors}, timeout=2)
                    if done:
                        noise.append(errors.result().decode("utf-8", "replace").strip())
                finally:
                    for task in (feeder, errors):
                        task.cancel()
                    await asyncio.gather(feeder, errors, return_exceptions=True)
        finally:
            self.noise = ANSI.sub("", "\n".join(n for n in noise if n)).strip()

    @staticmethod
    async def _feed(proc: asyncio.subprocess.Process, data: bytes) -> None:
        try:
            proc.stdin.write(data)
            await proc.stdin.drain()
            proc.stdin.close()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the CLI has already quit; its exit code and stderr explain why


class CliParser:
    """Turns the CLI's own events into StreamEvents and collects the outcome in `result`. One per turn."""

    def __init__(self, agent_id: str, req: TurnRequest) -> None:
        self.req = req
        self.result = TurnResult(
            agent_id=agent_id, content="", resumed=bool(req.session_id), effort_used=req.effort, model_used=req.model,
            session_id=req.session_id, session_totals=dict(req.session_totals),
        )
        self.error = ""  # what the CLI itself called an error

    def feed(self, event: dict[str, Any]) -> Iterator[StreamEvent]:
        raise NotImplementedError

    def tool_started(self, tool: ToolUse) -> Iterator[StreamEvent]:
        yield StreamEvent("tool_call", tool=tool)
        yield StreamEvent("status", status=tool.status, detail=tool.detail)

    def tool_finished(self, tool: ToolUse) -> Iterator[StreamEvent]:
        self.result.tools.append(tool)
        yield StreamEvent("tool_result", tool=tool)
        yield StreamEvent("status", status="thinking")


class CliProvider(BaseProvider):
    login_args: list[str]
    default_model = ""  # used when no model is chosen; empty while unknown

    def __init__(self) -> None:
        self.models = self.static_models
        self._models_read_at = -MODELS_TTL
        self._models_lock = asyncio.Lock()

    async def refresh_models(self) -> None:
        async with self._models_lock:  # the page and the character ask at the same moment: the second one waits for the list
            if time.monotonic() - self._models_read_at >= MODELS_TTL and self.available():
                self._models_read_at = time.monotonic()
                self.models = await self.list_models()

    @abstractmethod
    def find(self) -> str:
        """Path of the installed program, or an empty string."""

    @abstractmethod
    def command(self, exe: str, req: TurnRequest) -> list[str]: ...

    @abstractmethod
    def parser(self, req: TurnRequest) -> CliParser: ...

    def live(self, req: TurnRequest) -> LiveCli | None:
        """The program that stays open for a conversation, None when this CLI has no such way."""
        return None

    def stdin(self, req: TurnRequest) -> bytes:
        return req.prompt.encode("utf-8")

    def available(self) -> bool:
        return bool(self.find())

    def capabilities(self, model: str = "") -> Capabilities:
        return Capabilities(True, True, True, True, True, True, "subscription", self.quota_group)

    async def stream(self, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        started = time.monotonic()
        parser = self.parser(req)
        res = parser.result
        exe = self.find()
        if not exe:
            res.is_error, res.session_broken = True, False
            res.content = (
                f"CLI для **{self.name}** не найден на компьютере. "
                "Переключите агента в режим **MCP** в левой панели для подключения десктопного приложения."
            )
            yield StreamEvent("error", result=res)
            return

        in_project = bool(req.project_dir and Path(req.project_dir).is_dir())
        run = CliRun()
        try:
            cmd = self.command(exe, req)
            cwd = req.project_dir if in_project else str(config.APP_ROOT)
            busy = req.council.busy if req.council else lambda: False
            async with aclosing(run.events(cmd, cwd, self.stdin(req), busy)) as events:
                async for event in events:
                    for out in parser.feed(event):
                        yield out
            self.finish(parser, run)
        except asyncio.TimeoutError:
            res.is_error, res.content = True, f"{self.name} молчит дольше {SILENCE_TIMEOUT} секунд, запуск остановлен."
        except Exception as exc:  # one member must never bring down the round of the others
            res.is_error, res.content = True, f"Ошибка запуска {self.name}: {exc}"
        res.duration_ms = int((time.monotonic() - started) * 1000)
        if res.usage:
            yield StreamEvent("usage", usage=res.usage)
        yield StreamEvent("error" if res.is_error else "done", result=res)

    def finish(self, parser: CliParser, run: CliRun) -> None:
        """Decide between an answer, an error and an empty turn. Raw JSON never reaches the chat."""
        res = parser.result
        res.content = res.content.strip()
        failed = bool(parser.error) or run.returncode != 0
        if not failed and res.content:
            return
        res.is_error = True
        if not failed:
            res.empty_response = True
            return
        problem = parser.error or run.noise or res.content
        if is_auth_error(problem) or is_auth_error(run.noise):
            res.needs_auth = True
            res.content = (
                f"**Требуется вход в {self.name} CLI.**\n\n"
                "Нажмите **«🔑 Войти в CLI»** ниже или переключите этого агента в режим **MCP Desktop**."
            )
            return
        res.quota_exceeded = res.quota_exceeded or is_quota_error(problem)
        res.crashed = not parser.error and not res.quota_exceeded and fell(run)
        if res.crashed:  # pages of its memory or nothing at all: neither tells the user anything
            res.content = f"Программа {self.name} CLI упала и не ответила. Обычно помогает установить её заново. Код сбоя: {run.returncode}."
        else:
            res.content = (problem or f"{self.name} CLI закрылась и ничего не ответила. Код завершения: {run.returncode}.")[:12000]


def fell(run: CliRun) -> bool:
    """Windows ends a fallen program with a code from 0xC0000000 up, macOS and Linux with a signal, Go and Rust print why."""
    return run.returncode < 0 or run.returncode >= 0xC0000000 or bool(run.returncode and CRASH.search(run.noise))


def turn_share(now: dict[str, float], before: dict[str, float], resumed: bool) -> dict[str, float] | None:
    """Some CLIs report totals of the whole session. Returns this turn's part, None when it cannot be known."""
    if resumed and not before:
        return None
    if any(now[k] < before.get(k, 0) for k in now):
        return now  # the counter was started anew
    return {k: now[k] - before.get(k, 0) for k in now}

