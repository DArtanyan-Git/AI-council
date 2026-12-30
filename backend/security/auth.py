"""Authentication and request guard for local and remote access (SPEC §7.1, §9.1).

Every start creates a master token, stored in <DATA_DIR>/runtime-<port>.json (readable by the current OS user).
Local helpers (launcher, desktop shell, MCP bridge) send it as `Authorization: Bearer`. A browser window never sees
it: the launcher trades it for a one-time code, and /auth/bootstrap turns that code into an HttpOnly session cookie.

Remote clients (Mobile PWA via Cloudflare Tunnel / Tailscale, or Telegram Mini App) pair through a one-time QR
pairing token (/auth/pair) or verified Telegram initData HMAC, receive an HttpOnly cookie stored as a persistent
device hash in `paired_devices`, and can also mint short-lived WebSocket tokens (/api/auth/ws-token).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
BOOTSTRAP_TTL = 60.0
PAIR_TTL = 300.0
WS_TOKEN_TTL = 60.0
PUBLIC_PATHS = {
    "/api/health",
    "/auth/bootstrap",
    "/auth/pair",
    "/api/remote/telegram/webapp-auth",
    "/manifest.webmanifest",
    "/sw.js",
}
TURN_PATHS = "/api/turn/"  # these check the token of a running turn by themselves, see integrations/turns.py

LOGIN_PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><title>AI Council</title>
<style>body{font:16px/1.6 system-ui;background:#101215;color:#edeae3;display:grid;place-items:center;height:100vh;margin:0}
main{max-width:30rem;padding:2rem}h1{font-size:1.3rem}code{background:#1c2128;padding:.1em .4em;border-radius:4px}</style>
<main><h1>Откройте AI Council через ярлык или QR-код</h1><p>Сессия этого окна не подтверждена или сервер был перезапущен.
На ПК запустите приложение ярлыком или командой <code>ai-council</code>. На телефоне отсканируйте новый QR-код в разделе «Настройки → Телефон и Telegram».</p></main></html>"""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize_host(host_header: str) -> str:
    """Return lowercase hostname without port (brackets preserved for IPv6)."""
    raw = (host_header or "").strip()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        return raw[: end + 1].lower() if end != -1 else raw.lower()
    return raw.split(":", 1)[0].lower()


def _validate_extra_host(hostname: str) -> str:
    clean = _normalize_host(hostname)
    if not clean or any(c.isspace() or c in "/\\@*?" for c in clean):
        raise ValueError("Некорректное имя хоста")
    return clean


class AuthManager:
    def __init__(self) -> None:
        self.master_token = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._codes: dict[str, float] = {}
        self._pair_tokens: dict[str, tuple[float, str, bool]] = {}  # hash -> (exp, device_name, allow_write)
        self._ws_tokens: dict[str, float] = {}
        self._sessions: set[str] = set()
        self._device_sessions: dict[str, str] = {}  # token_hash -> device_id
        self._extra_hosts: set[str] = set()

    # ---------- Dynamic Trusted Hosts ----------

    def allowed_hosts(self) -> set[str]:
        with self._lock:
            return {h.lower() for h in ALLOWED_HOSTS} | set(self._extra_hosts)

    def add_trusted_host(self, hostname: str) -> str:
        clean = _validate_extra_host(hostname)
        with self._lock:
            if clean not in {h.lower() for h in ALLOWED_HOSTS}:
                self._extra_hosts.add(clean)
        return clean

    def remove_trusted_host(self, hostname: str) -> None:
        clean = _normalize_host(hostname)
        with self._lock:
            self._extra_hosts.discard(clean)

    def clear_trusted_hosts(self) -> None:
        with self._lock:
            self._extra_hosts.clear()

    def is_trusted_host(self, host_header: str | None) -> bool:
        if not host_header:
            return False
        host = _normalize_host(host_header)
        return host in self.allowed_hosts()

    def is_remote_host(self, host_header: str | None) -> bool:
        host = _normalize_host(host_header or "")
        return bool(host) and host not in {h.lower() for h in ALLOWED_HOSTS} and host in self.allowed_hosts()

    # ---------- Bearer & Local Bootstrap ----------

    def check_bearer(self, header: str | None) -> bool:
        scheme, _, token = (header or "").partition(" ")
        return scheme.lower() == "bearer" and hmac.compare_digest(token.strip().encode(), self.master_token.encode())

    def issue_code(self) -> str:
        now = time.monotonic()
        with self._lock:
            self._codes = {c: exp for c, exp in self._codes.items() if exp > now}
            code = secrets.token_urlsafe(24)
            self._codes[_digest(code)] = now + BOOTSTRAP_TTL
            return code

    def redeem_code(self, code: str) -> str | None:
        """Swap a one-time code for a new session id. A second attempt with the same code fails."""
        with self._lock:
            expires = self._codes.pop(_digest(code), 0.0)
            if expires <= time.monotonic():
                return None
            session = secrets.token_urlsafe(32)
            self._sessions.add(_digest(session))
            return session

    # ---------- Remote QR Pairing & Persistent Devices ----------

    def issue_pair_token(self, device_name: str = "Телефон (PWA)", allow_write: bool = False) -> tuple[str, str]:
        """Issue a one-time remote pairing token and a human-readable 6-digit PIN."""
        now = time.monotonic()
        with self._lock:
            self._pair_tokens = {k: v for k, v in self._pair_tokens.items() if v[0] > now}
            token = secrets.token_urlsafe(24)
            pin = f"{secrets.randbelow(1_000_000):06d}"
            self._pair_tokens[_digest(token)] = (now + PAIR_TTL, device_name.strip() or "Телефон (PWA)", bool(allow_write))
            return token, pin

    def redeem_pair_token(self, token: str) -> tuple[str, str, str, bool] | None:
        """Exchange one-time pairing token for (session_token, token_hash, device_name, allow_write)."""
        with self._lock:
            entry = self._pair_tokens.pop(_digest(token), None)
            if not entry or entry[0] <= time.monotonic():
                return None
            _, device_name, allow_write = entry
            session = secrets.token_urlsafe(32)
            token_hash = _digest(session)
            self._sessions.add(token_hash)
            return session, token_hash, device_name, allow_write

    def register_device_session(self, device_id: str, token_hash: str) -> None:
        with self._lock:
            self._sessions.add(token_hash)
            self._device_sessions[token_hash] = device_id

    def create_device_session(self, device_id: str) -> tuple[str, str]:
        session = secrets.token_urlsafe(32)
        token_hash = _digest(session)
        self.register_device_session(device_id, token_hash)
        return session, token_hash

    def revoke_device(self, device_id: str) -> None:
        with self._lock:
            to_drop = [h for h, did in self._device_sessions.items() if did == device_id]
            for h in to_drop:
                self._device_sessions.pop(h, None)
                self._sessions.discard(h)

    def revoke_all_devices(self) -> None:
        with self._lock:
            for h in list(self._device_sessions.keys()):
                self._sessions.discard(h)
            self._device_sessions.clear()

    def load_persisted_devices(self, pairs: list[tuple[str, str]]) -> None:
        """Load non-revoked (device_id, token_hash) rows from SQLite on server startup."""
        with self._lock:
            for device_id, token_hash in pairs:
                if token_hash:
                    self._sessions.add(token_hash)
                    self._device_sessions[token_hash] = device_id

    # ---------- Short-lived WebSocket Tokens (SPEC §7.1, §9.1) ----------

    def issue_ws_token(self) -> str:
        now = time.monotonic()
        with self._lock:
            self._ws_tokens = {k: exp for k, exp in self._ws_tokens.items() if exp > now}
            token = secrets.token_urlsafe(24)
            self._ws_tokens[_digest(token)] = now + WS_TOKEN_TTL
            return token

    def redeem_ws_token(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            exp = self._ws_tokens.pop(_digest(token), 0.0)
            return exp > time.monotonic()

    # ---------- Session Check ----------

    def check_session(self, session: str | None) -> bool:
        if not session:
            return False
        digest = _digest(session)
        with self._lock:
            return digest in self._sessions

    def device_id_for_session(self, session: str | None) -> str | None:
        if not session:
            return None
        digest = _digest(session)
        with self._lock:
            return self._device_sessions.get(digest)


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


def is_https_request(headers: Headers, scheme: str, auth: AuthManager) -> bool:
    """Detect HTTPS locally or behind an explicitly trusted reverse proxy / tunnel."""
    if scheme == "https":
        return True
    proto = (headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    return proto == "https" and auth.is_remote_host(headers.get("host"))


class DynamicTrustedHostMiddleware:
    """Rejects DNS-rebinding Host headers while allowing explicitly registered tunnel/Tailscale hosts."""

    def __init__(self, app: ASGIApp, auth: AuthManager) -> None:
        self.app = app
        self.auth = auth

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if not self.auth.is_trusted_host(host):
            if scope["type"] == "websocket":
                await receive()
                await send({"type": "websocket.close", "code": 1008})
                return
            body = b"Invalid host header"
            await send({
                "type": "http.response.start",
                "status": 400,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode())],
            })
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


class GuardMiddleware:
    """Origin and authentication check for HTTP and WebSocket, before any route runs.

    Runs behind DynamicTrustedHostMiddleware, so Host is already known to be a loopback or explicitly
    trusted tunnel hostname and "same origin" can be decided by comparing Origin with it.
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
        if is_ws:
            qs = parse_qs((scope.get("query_string") or b"").decode("utf-8", errors="ignore"))
            ws_token = (qs.get("ws_token") or [""])[0]
            if self.auth.redeem_ws_token(ws_token):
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
