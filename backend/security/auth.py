"""Authentication for the local server.

Every start creates a master token, stored in <DATA_DIR>/runtime-<port>.json (readable by the current OS user).
Local helpers (launcher, desktop shell, MCP bridge) send it as `Authorization: Bearer`. A browser window never sees
it: the launcher trades it for a one-time code, and /auth/bootstrap turns that code into an HttpOnly session cookie.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
BOOTSTRAP_TTL = 60.0
PUBLIC_PATHS = {"/api/health", "/auth/bootstrap"}
TURN_PATHS = "/api/turn/"  # these check the token of a running turn by themselves, see integrations/turns.py

LOGIN_PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><title>AI Council</title>
<style>body{font:16px/1.6 system-ui;background:#0f1218;color:#e8eaf0;display:grid;place-items:center;height:100vh;margin:0}
main{max-width:30rem;padding:2rem}h1{font-size:1.3rem}code{background:#1c2230;padding:.1em .4em;border-radius:4px}</style>
<main><h1>Откройте AI Council через ярлык</h1><p>Сессия этого окна не подтверждена или сервер был перезапущен.
Закройте окно и запустите приложение снова: ярлыком или командой <code>python run_app.py</code>.</p></main></html>"""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class AuthManager:
    def __init__(self) -> None:
        self.master_token = secrets.token_urlsafe(32)
        self._codes: dict[str, float] = {}
        self._sessions: set[str] = set()

    def check_bearer(self, header: str | None) -> bool:
        scheme, _, token = (header or "").partition(" ")
        return scheme.lower() == "bearer" and hmac.compare_digest(token.strip().encode(), self.master_token.encode())

    def issue_code(self) -> str:
        now = time.monotonic()
        self._codes = {c: exp for c, exp in self._codes.items() if exp > now}
        code = secrets.token_urlsafe(24)
        self._codes[_digest(code)] = now + BOOTSTRAP_TTL
        return code

    def redeem_code(self, code: str) -> str | None:
        """Swap a one-time code for a new session id. A second attempt with the same code fails."""
        expires = self._codes.pop(_digest(code), 0.0)
        if expires <= time.monotonic():
            return None
        session = secrets.token_urlsafe(32)
        self._sessions.add(_digest(session))
        return session

    def check_session(self, session: str | None) -> bool:
        return bool(session) and _digest(session) in self._sessions


def cookie_name(host: str) -> str:
    """Cookies ignore ports, so two instances on one machine need different names."""
    port = urlsplit(f"//{host}").port or 80
    return f"aic_session_{port}"


def session_from_headers(headers: Headers) -> str | None:
    try:
        jar = SimpleCookie(headers.get("cookie", ""))
    except CookieError:
        return None
    morsel = jar.get(cookie_name(headers.get("host", "")))
    return morsel.value if morsel else None


class GuardMiddleware:
    """Origin and authentication check for HTTP and WebSocket, before any route runs.

    Runs behind TrustedHostMiddleware, so Host is already known to be a loopback name and
    "same origin" can be decided by comparing Origin with it.
    """

    def __init__(self, app: ASGIApp, auth: AuthManager) -> None:
        self.app = app
        self.auth = auth

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        is_ws = scope["type"] == "websocket"
        bearer = self.auth.check_bearer(headers.get("authorization"))

        origin = headers.get("origin")
        if origin is None:
            origin_ok = not is_ws or bearer  # browsers always send Origin on WebSocket
        else:
            parts = urlsplit(origin)
            origin_ok = parts.scheme in ("http", "https") and parts.netloc == headers.get("host")
        if not origin_ok:
            await self._reject(is_ws, 403, "Запрос с чужого сайта отклонён.", receive, send)
            return

        path = scope["path"]
        public = not is_ws and (path in PUBLIC_PATHS or path.startswith(("/static/", TURN_PATHS)))
        if public or bearer or self.auth.check_session(session_from_headers(headers)):
            await self.app(scope, receive, send)
            return
        await self._reject(is_ws, 401, "Требуется вход: откройте AI Council через ярлык.", receive, send, page=path == "/")

    @staticmethod
    async def _reject(is_ws: bool, status: int, detail: str, receive: Receive, send: Send, page: bool = False) -> None:
        if is_ws:
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": 1008})  # before accept(): the client gets HTTP 403
            return
        body = LOGIN_PAGE.encode() if page else json.dumps({"detail": detail}, ensure_ascii=False).encode()
        kind = b"text/html; charset=utf-8" if page else b"application/json"
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", kind), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store"),
        ]})
        await send({"type": "http.response.body", "body": body})
