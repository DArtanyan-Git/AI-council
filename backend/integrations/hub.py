"""Live sessions with MCP servers. The council itself is the client: every call of every member goes through here (SPEC §19)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from mcp import Client
from mcp.client.oauth import AuthorizationRequiredError, OAuthError
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.exceptions import ConnectionClosedError, MCPError, RequestTimeoutError, SessionNotFoundError
from mcp_types import Implementation

from .. import config
from ..security import vault
from . import oauth, store
from .store import IntegrationProblem, Server

START_SECONDS = 120  # `npx` and `uvx` may have to download the server first
CALL_SECONDS = 180
IDLE_SECONDS = 10 * 60  # then the program of a local server is stopped
CHECK_SECONDS = 30
MAX_TOOLS = 500


class SignInNeeded(IntegrationProblem):
    pass


def _causes(exc: BaseException) -> list[BaseException]:
    """An exception group holds the real reasons inside."""
    if isinstance(exc, BaseExceptionGroup):
        return [leaf for inner in exc.exceptions for leaf in _causes(inner)]
    return [exc, *(_causes(exc.__cause__) if exc.__cause__ else [])]


def _explain(name: str, exc: BaseException, log: str = "") -> IntegrationProblem:
    causes = _causes(exc)
    if any(isinstance(c, AuthorizationRequiredError) for c in causes):
        return SignInNeeded(f"{name}: нужен вход. Откройте «Подключения» и нажмите «Войти».")
    if any(isinstance(c, (TimeoutError, RequestTimeoutError)) for c in causes):
        text = "сервер не ответил вовремя."
    elif any(isinstance(c, FileNotFoundError) for c in causes):
        text = "программа не найдена. Проверьте команду."
    elif any(isinstance(c, ConnectionClosedError) for c in causes):
        text = "сервер закрыл соединение, не ответив."
    else:
        first = next((c for c in causes if str(c)), causes[0])
        text = (str(first) or type(first).__name__)[:600]
    return IntegrationProblem(vault.mask(f"{name}: {text}" + (f"\nЧто сообщил сервер: {log}" if log else "")))


@asynccontextmanager
async def _open_client(row: dict[str, Any], server: Server, log: Any) -> AsyncIterator[Client]:
    info = Implementation(name="ai-council", version=config.APP_VERSION)
    if server.transport == "stdio":
        # The server gets the standard variables and its own ones, not the whole environment of this program
        params = StdioServerParameters(command=server.target, args=server.args, env=server.env, cwd=server.cwd or Path.home())
        async with Client(stdio_client(params, errlog=log), client_info=info, read_timeout_seconds=CALL_SECONDS) as client:
            yield client
        return
    own_key = any(h.lower() == "authorization" for h in server.headers)
    auth = None if own_key else oauth.auth_for(row["id"], server.target)
    if server.transport == "sse":
        async with Client(sse_client(server.target, server.headers, auth=auth), client_info=info, read_timeout_seconds=CALL_SECONDS) as client:
            yield client
        return
    async with create_mcp_http_client(headers=server.headers, auth=auth) as http:
        transport = streamable_http_client(server.target, http_client=http, keep_open_on_network_error=True)
        async with Client(transport, client_info=info, read_timeout_seconds=CALL_SECONDS) as client:
            yield client


class Session:
    """One server. Its own task opens and closes it: the SDK demands that both happen in the same task."""

    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row
        self.ready: asyncio.Future[Client] = asyncio.get_running_loop().create_future()
        self.busy = 0
        self.used_at = time.monotonic()
        self._stop = asyncio.Event()
        self.task = asyncio.create_task(self._serve())

    async def _serve(self) -> None:
        name = self.row["name"]
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as log:
            try:
                server = store.reveal(self.row)
                async with _open_client(self.row, server, log) as client:
                    if not self.ready.done():  # done: nobody waits for the start any more
                        self.ready.set_result(client)
                        await self._until_idle()
            except asyncio.CancelledError:
                if not self.ready.done():
                    self.ready.cancel()
                raise
            except BaseException as exc:  # the SDK raises groups, with cancellations of its own inside
                if self.ready.done():
                    return  # calls that were waiting have got their own errors
                log.seek(0)
                said = " ".join(log.read()[-2000:].split())[-400:]
                self.ready.set_exception(exc if isinstance(exc, IntegrationProblem) else _explain(name, exc, said))

    async def _until_idle(self) -> None:
        while self.busy or time.monotonic() - self.used_at < IDLE_SECONDS:
            try:
                await asyncio.wait_for(self._stop.wait(), CHECK_SECONDS)
                return
            except asyncio.TimeoutError:
                continue

    async def close(self) -> None:
        self._stop.set()
        if not self.ready.done():
            self.task.cancel()
        await asyncio.wait({self.task}, timeout=15)
        if not self.task.done():
            self.task.cancel()
            await asyncio.wait({self.task}, timeout=5)


class Hub:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    async def _session(self, row: dict[str, Any]) -> tuple[Session, bool]:
        """A session and whether it was open already."""
        session = self._sessions.get(row["id"])
        fresh = session is None or session.task.done()
        if fresh:
            session = self._sessions[row["id"]] = Session(row)
        assert session is not None
        try:
            # shield: another member may be waiting for the same start
            await asyncio.wait_for(asyncio.shield(session.ready), START_SECONDS)
        except asyncio.CancelledError:
            if session.ready.cancelled():  # not this turn was stopped, but the connection was closed or changed meanwhile
                raise IntegrationProblem(f"{row['name']}: подключение закрыто.") from None
            raise
        except asyncio.TimeoutError as exc:
            await self.close(row["id"])
            raise IntegrationProblem(f"{row['name']}: сервер не запустился за {START_SECONDS} секунд.") from exc
        return session, not fresh

    async def _use(self, row: dict[str, Any], work: Any, repeat: bool) -> Any:
        """`repeat`: a session that was found dead is opened anew. Never for a call that sends something: it may have got through."""
        session, was_open = await self._session(row)
        session.busy += 1
        try:
            return await work(await session.ready)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await asyncio.sleep(0)  # lets the task of a dead session finish
            problem = _explain(row["name"], exc)
            # An MCPError is an answer of a living server, except for these two
            alive = isinstance(exc, MCPError) and not isinstance(exc, (ConnectionClosedError, SessionNotFoundError))
            if session.task.done() or not alive and not isinstance(problem, SignInNeeded):
                await self.close(row["id"], only=session)
                if repeat and was_open:
                    return await self._use(row, work, repeat=False)
            raise problem from exc
        finally:
            session.busy -= 1
            session.used_at = time.monotonic()

    async def list_tools(self, row: dict[str, Any]) -> list[dict[str, Any]]:
        async def work(client: Client) -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            cursor = None
            while True:
                page = await client.list_tools(cursor=cursor)
                for t in page.tools:
                    hints = t.annotations
                    found.append({
                        "name": t.name, "title": t.title or (hints.title if hints else None) or "", "description": t.description or "",
                        "schema": t.input_schema, "reads": bool(hints and hints.read_only_hint),
                    })
                cursor = page.next_cursor
                if not cursor or len(found) >= MAX_TOOLS:
                    return found[:MAX_TOOLS]

        return await self._use(row, work, repeat=True)

    async def refresh(self, integration_id: str) -> None:
        """Connect and remember the tools, or remember why it did not work."""
        await self.close(integration_id)
        row = store.get(integration_id)
        try:
            store.save_tools(integration_id, await self.list_tools(row))
        except SignInNeeded:
            store.set_error(integration_id, "Нужен вход.", "oauth")
            raise
        except IntegrationProblem as exc:
            store.set_error(integration_id, str(exc))
            raise

    async def sign_in(self, integration_id: str) -> None:
        row = store.get(integration_id)
        if row["transport"] == "stdio":
            raise IntegrationProblem("Этой программе вход в браузере не нужен.")
        try:
            await oauth.sign_in(integration_id, store.reveal(row).target)
        except OAuthError as exc:
            raise _explain(row["name"], exc) from exc
        store.set_error(integration_id, "", "oauth")
        await self.refresh(integration_id)

    async def call(self, row: dict[str, Any], tool: dict[str, Any], args: dict[str, Any]) -> tuple[str, bool]:
        """Text of the answer and whether the tool has succeeded."""
        result = await self._use(row, lambda client: client.call_tool(tool["name"], args), repeat=tool["reads"])
        parts = []
        for block in result.content:
            if block.type == "text":
                parts.append(block.text)
            elif block.type == "resource" and getattr(block.resource, "text", None):
                parts.append(block.resource.text)
            elif block.type == "resource_link":
                parts.append(f"{block.name}: {block.uri}")
            else:
                parts.append(f"[{block.type}: этот вид данных совет моделям пока не передаёт]")
        if not parts and result.structured_content is not None:
            parts.append(json.dumps(result.structured_content, ensure_ascii=False))
        return vault.mask("\n".join(parts)), not result.is_error

    async def close(self, integration_id: str, only: Session | None = None) -> None:
        session = self._sessions.get(integration_id)
        if session and only in (None, session):
            del self._sessions[integration_id]
            await session.close()

    async def remove(self, integration_id: str) -> None:
        row = store.get(integration_id)
        await self.close(integration_id)
        if row["auth_kind"] == "oauth":
            try:
                await asyncio.wait_for(oauth.sign_out(integration_id, store.reveal(row).target), 15)
            except (OAuthError, IntegrationProblem, asyncio.TimeoutError):
                pass  # the server could not be told, but the tokens are deleted here in any case
        store.remove(integration_id)

    async def close_all(self) -> None:
        await asyncio.gather(*(self.close(i) for i in list(self._sessions)))
