"""FastAPI + WebSocket backend server for AI Council Windows Desktop App."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import subprocess
import sys
import uuid
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agents, assistant_core, config, connections, doctor, mcp_installer, memory, project_context, remote, seats, storage, tasks, voice, web_tools
from .config import DEFAULT_PORT
from .integrations import importer, store as integrations
from .integrations.hub import SignInNeeded
from .remote.telegram_webapp import WebAppAuthError
from .security import paths as safe_paths, permissions, vault
from .security.auth import (
    ALLOWED_HOSTS,
    LOGIN_PAGE,
    AuthManager,
    DynamicTrustedHostMiddleware,
    GuardMiddleware,
    cookie_name,
    is_https_request,
    session_from_headers,
)
from .voice.engine import VoiceError
from .workspace.snapshots import SnapshotError, Snapshots

_DIST_DIR = config.RESOURCE_ROOT / "frontend" / "dist"
FRONTEND_DIR = _DIST_DIR if (_DIST_DIR / "index.html").is_file() else (config.RESOURCE_ROOT / "frontend")
CHARACTERS_DIR = config.RESOURCE_ROOT / "characters"
DOCS_DIR = config.RESOURCE_ROOT / "docs"


async def _reminder_loop() -> None:
    while True:
        try:
            await asyncio.sleep(30)
            for rem in memory.due_reminders():
                delivered = False
                if ws_manager.active:
                    await ws_manager.broadcast({"type": "reminder_due", "reminder": rem})
                    delivered = True
                if telegram_bot._running:
                    token = telegram_bot._get_token()
                    for owner in remote.pairing.active_telegram_owners():
                        if token:
                            try:
                                await telegram_bot._send_text(token, owner["telegram_user_id"], f"⏰ Напоминание: {rem['title']}")
                                delivered = True
                            except Exception:
                                pass
                if delivered:
                    memory.update_reminder_status(rem["id"], "fired")
        except asyncio.CancelledError:
            break
        except Exception:
            pass


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    storage.init_db()
    storage.mark_interrupted_rounds()
    auth.load_persisted_devices(remote.pairing.active_session_hashes())
    reminder_task = asyncio.create_task(_reminder_loop())
    yield
    reminder_task.cancel()
    try:
        await reminder_task
    except asyncio.CancelledError:
        pass
    await telegram_bot.stop()
    await tunnel_manager.stop()
    assistant_core.overlay.overlay_manager.stop()
    remote.wake_lock.release()
    await orchestrator.hub.close_all()


app = FastAPI(title="AI Council", version=config.APP_VERSION, lifespan=_lifespan)
auth = AuthManager()
# The last one added runs first: Host is checked before Origin and authentication.
app.add_middleware(GuardMiddleware, auth=auth)
app.add_middleware(DynamicTrustedHostMiddleware, auth=auth)


class ConnectionManager:
    def __init__(self) -> None:
        self.active: set[WebSocket] = set()
        self.listeners: list[Any] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.active.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        for listener in list(self.listeners):
            try:
                await listener(payload)
            except Exception:
                pass
        if not self.active:
            return
        data = json.dumps(payload, ensure_ascii=False)
        dead: list[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.active.discard(ws)


ws_manager = ConnectionManager()
orchestrator = agents.CouncilOrchestrator(ws_manager.broadcast)
tunnel_manager = remote.TunnelManager(auth)


async def _tg_send_message(room_id: str, text: str, client_request_id: str) -> dict[str, Any]:
    existing = storage.get_message_by_client_request_id(client_request_id)
    if existing:
        return {"idempotent": True, "message": existing}
    room = storage.get_room(room_id)
    if not room:
        return {"error": "Комната не найдена"}
    msg = storage.add_message(
        room_id=room_id,
        sender="user",
        sender_label="Вы (Telegram)",
        content=text,
        via="telegram",
        round_num=int(room.get("current_round") or 0) + 1,
        client_request_id=client_request_id,
    )
    await ws_manager.broadcast({"type": "message_created", "room_id": room_id, "message": msg})
    orchestrator.start_next_round(room_id, user_text=text, advance_round_counter=True)
    return {"idempotent": False, "message": msg}


async def _tg_next_round(room_id: str, client_request_id: str) -> dict[str, Any]:
    res = orchestrator.start_next_round(room_id, user_text="", advance_round_counter=True)
    return {"ok": bool(res.get("started")), "client_request_id": client_request_id, **res}


async def _tg_verdict(room_id: str) -> dict[str, Any]:
    room = storage.get_room(room_id)
    if not room:
        return {"ok": False}
    enabled = [s for s in room["seats"] if s["enabled"]]
    if not enabled:
        return {"ok": False}
    seat_id = room.get("summary_seat_id") or enabled[0]["id"]
    await orchestrator.synthesize_verdict(room_id, seat_id)
    return {"ok": True, "seat_id": seat_id}


async def _tg_stop(room_id: str) -> dict[str, Any]:
    await orchestrator.cancel_room(room_id)
    return {"ok": True}


telegram_bot = remote.TelegramBotBridge(
    on_send_message=_tg_send_message,
    on_next_round=_tg_next_round,
    on_verdict=_tg_verdict,
    on_stop=_tg_stop,
    on_ws_broadcast=ws_manager.broadcast,
)
ws_manager.listeners.append(telegram_bot.notify_event)


@app.exception_handler(seats.SeatError)
@app.exception_handler(connections.ConnectionProblem)
@app.exception_handler(integrations.IntegrationProblem)
@app.exception_handler(tasks.TaskError)
@app.exception_handler(VoiceError)
@app.exception_handler(web_tools.WebError)
@app.exception_handler(vault.VaultUnavailable)
async def _told_to_user(_: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ---------- Pydantic Models ----------

class CreateRoomReq(BaseModel):
    title: str = "Новая дискуссия"
    project_dir: str = ""
    discussion_mode: str = "sync_round"
    room_kind: Literal["council", "work", "chat", "assistant"] = "council"


class UpdateRoomReq(BaseModel):
    title: str | None = None
    project_dir: str | None = None
    pinned_files: list[str] | None = None
    extra_dirs: list[str] | None = None
    discussion_mode: str | None = None
    discussion_profile: Literal["economy", "balance", "deep"] | None = None
    input_mode: str | None = None
    access_mode: Literal["readonly", "full"] | None = None
    yolo_mode: bool | None = None
    yolo_confirmed: bool = False
    summary_seat_id: str | None = None
    max_handoffs: int | None = None
    web_search_enabled: bool | None = None
    budget_limit_usd: float | None = None
    clear_budget_limit: bool = False


class ConnectReq(BaseModel):
    app: str = ""  # a preset or an existing connection; empty: any other OpenAI-compatible server
    name: str = ""
    base_url: str = ""
    key: str = ""


class FavoriteReq(BaseModel):
    provider_id: str
    model: str
    on: bool


class WebSearchReq(BaseModel):
    engine: str
    searxng_url: str = ""
    key: str = ""


class OpenLinkReq(BaseModel):
    url: str


class AddSeatReq(BaseModel):
    provider_id: str = ""
    name: str = ""


class UpdateSeatReq(BaseModel):
    """Only the sent fields change."""
    name: str = ""
    avatar_id: str = ""
    color: str = ""
    provider_id: str = ""
    model: str = ""
    debate_model: str = ""
    effort: str = ""
    is_executor: bool = False
    enabled: bool = True


class SendMessageReq(BaseModel):
    content: str = ""
    mode: str = "smart"  # "smart" | "note" | "round"
    target_seats: list[str] | None = None
    attachments: list[dict[str, str]] = []
    client_request_id: str | None = None


class NextRoundReq(BaseModel):
    comment: str = ""
    target_seats: list[str] | None = None
    attachments: list[dict[str, str]] = []
    client_request_id: str | None = None


class ConsolidateReq(BaseModel):
    seat_id: str
    preface: str = ""
    attachments: list[dict[str, str]] = []


class UploadImageReq(BaseModel):
    filename: str = "screenshot.png"
    data_url: str


class SynthesizeVerdictReq(BaseModel):
    seat_id: str


class PickFolderReq(BaseModel):
    initial_dir: str = ""


class McpPostReq(BaseModel):
    agent_id: str = "antigravity"
    room_id: str = ""
    content: str


class SaveHandoffReq(BaseModel):
    filename: str = "COUNCIL_DECISION.md"
    content: str = ""


# ---------- Static Frontend ----------

if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
if CHARACTERS_DIR.is_dir():
    app.mount("/characters", StaticFiles(directory=str(CHARACTERS_DIR)), name="characters")


@app.get("/", response_class=HTMLResponse)
async def serve_index() -> Any:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.is_file():
        return HTMLResponse("<h1>AI Council UI missing</h1>", status_code=500)
    return FileResponse(str(index_path))


@app.get("/manifest.webmanifest")
async def serve_manifest() -> Any:
    for candidate in (FRONTEND_DIR / "manifest.webmanifest", config.RESOURCE_ROOT / "frontend" / "public" / "manifest.webmanifest"):
        if candidate.is_file():
            return FileResponse(str(candidate), media_type="application/manifest+json")
    raise HTTPException(status_code=404, detail="Manifest not found")


@app.get("/sw.js")
async def serve_service_worker() -> Any:
    for candidate in (FRONTEND_DIR / "sw.js", config.RESOURCE_ROOT / "frontend" / "public" / "sw.js"):
        if candidate.is_file():
            return FileResponse(
                str(candidate),
                media_type="application/javascript",
                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
            )
    raise HTTPException(status_code=404, detail="Service Worker not found")


@app.get("/api/characters/manifest")
async def api_characters_manifest() -> dict[str, Any]:
    """Tell the 3D hall whether the optional Ywon characters pack is present (SPEC §17.2)."""
    needed = ("ywon.glb", "ignis.glb", "face.webp", "skins.json", "stills.json")
    has_cast = CHARACTERS_DIR.is_dir() and all((CHARACTERS_DIR / f).is_file() for f in needed)
    if not has_cast:
        return {"has_cast": False}
    skins = json.loads((CHARACTERS_DIR / "skins.json").read_text(encoding="utf-8"))
    stills = json.loads((CHARACTERS_DIR / "stills.json").read_text(encoding="utf-8"))
    return {
        "has_cast": True,
        "ywon": "/characters/ywon.glb",
        "ignis": "/characters/ignis.glb",
        "face": "/characters/face.webp",
        "skins": skins,
        "stills": stills,
    }


@app.get("/api/health")
async def health() -> dict[str, Any]:
    """Public, so it says nothing about rooms or the user."""
    return {"ok": True, "app": config.APP_NAME, "version": config.APP_VERSION}


# ---------- Local Sign-in ----------

@app.post("/api/auth/bootstrap-code")
async def api_bootstrap_code(authorization: str | None = Header(default=None)) -> dict[str, str]:
    """One-time code for opening a window. Only holders of the master token may ask, not a browser session."""
    if not auth.check_bearer(authorization):
        raise HTTPException(status_code=403, detail="Нужен токен запуска")
    return {"code": auth.issue_code()}


@app.get("/auth/bootstrap")
async def auth_bootstrap(request: Request, code: str = Query(""), next: str = Query("/")) -> Any:
    session = auth.redeem_code(code)
    if session is None:
        return HTMLResponse(LOGIN_PAGE, status_code=403)
    target = next if next in ("/?widget=1", "/?open=council", "/?open=assistant", "/?open=settings") else "/"
    response = RedirectResponse(target, status_code=303, headers={"Referrer-Policy": "no-referrer"})
    response.set_cookie(
        cookie_name(request.headers["host"]),
        session,
        httponly=True,
        samesite="strict",
        secure=is_https_request(request.headers, request.url.scheme, auth),
    )
    return response


@app.post("/api/auth/ws-token")
async def api_issue_ws_token() -> dict[str, str]:
    """Short-lived one-time WebSocket token for authenticated HTTP clients (SPEC §7.1, §9.1)."""
    return {"ws_token": auth.issue_ws_token()}


@app.get("/auth/pair")
async def auth_pair(request: Request, token: str = Query("")) -> Any:
    """Exchange a one-time QR pairing token for a persistent HttpOnly session cookie (SPEC §9.1)."""
    redeemed = auth.redeem_pair_token(token)
    if redeemed is None:
        return HTMLResponse(LOGIN_PAGE, status_code=403)
    session, token_hash, device_name, allow_write = redeemed
    dev = remote.pairing.add_device(
        device_name=device_name,
        channel="pwa",
        token_hash=token_hash,
        allow_write=allow_write,
    )
    auth.register_device_session(dev["id"], token_hash)
    await ws_manager.broadcast({"type": "remote_updated"})
    response = RedirectResponse("/", status_code=303, headers={"Referrer-Policy": "no-referrer"})
    response.set_cookie(
        cookie_name(request.headers["host"]),
        session,
        httponly=True,
        samesite="strict",
        secure=is_https_request(request.headers, request.url.scheme, auth),
    )
    return response


def _only_local_pc(request: Request, authorization: str | None = Header(default=None)) -> None:
    """Sensitive remote pairing actions require the owner sitting at the local PC window (SPEC §9.2)."""
    if authorization:
        raise HTTPException(status_code=403, detail="Действие доступно только пользователю в окне приложения")
    if auth.is_remote_host(request.headers.get("host")):
        raise HTTPException(status_code=403, detail="Подтверждение новых устройств доступно только на экране ПК")


class PairStartReq(BaseModel):
    device_name: str = "Телефон (PWA)"
    allow_write: bool = False
    base_url: str = ""


class TunnelStartReq(BaseModel):
    mode: Literal["quick", "named", "tailscale"] = "quick"
    custom_domain: str = ""
    cloudflare_token: str = ""
    tailscale_host: str = ""


class RemoteSettingsReq(BaseModel):
    idle_minutes: int | None = None
    custom_domain: str | None = None
    tailscale_host: str | None = None


class DevicePatchReq(BaseModel):
    allow_write: bool


class TelegramConfigReq(BaseModel):
    token: str | None = None
    privacy_mode: Literal["notifications_only", "full"] | None = None
    full_confirmed: bool = False


class TelegramApproveReq(BaseModel):
    code: str
    allow_write: bool = False


class TelegramWebAppAuthReq(BaseModel):
    init_data: str


@app.get("/api/remote/status")
async def api_remote_status() -> dict[str, Any]:
    return {
        "tunnel": tunnel_manager.status(),
        "telegram": telegram_bot.status(),
        "devices": remote.pairing.list_devices(),
        "settings": remote.load_remote_settings(),
        "wake_lock": remote.wake_lock.status(),
    }


@app.put("/api/remote/settings", dependencies=[Depends(_only_local_pc)])
async def api_remote_settings(req: RemoteSettingsReq) -> dict[str, Any]:
    saved = remote.save_remote_settings(req.model_dump(exclude_none=True))
    return {"settings": saved, "wake_lock": remote.wake_lock.status()}


@app.post("/api/remote/tunnel/start", dependencies=[Depends(_only_local_pc)])
async def api_tunnel_start(req: TunnelStartReq) -> dict[str, Any]:
    try:
        st = await tunnel_manager.start(
            mode=req.mode,
            custom_domain=req.custom_domain,
            cloudflare_token=req.cloudflare_token,
            tailscale_host=req.tailscale_host,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await ws_manager.broadcast({"type": "remote_updated"})
    return {"tunnel": st}


@app.post("/api/remote/tunnel/stop", dependencies=[Depends(_only_local_pc)])
async def api_tunnel_stop() -> dict[str, Any]:
    st = await tunnel_manager.stop()
    await ws_manager.broadcast({"type": "remote_updated"})
    return {"tunnel": st}


@app.post("/api/remote/pair/start", dependencies=[Depends(_only_local_pc)])
async def api_pair_start(request: Request, req: PairStartReq) -> dict[str, Any]:
    token, pin = auth.issue_pair_token(device_name=req.device_name, allow_write=req.allow_write)
    base = (req.base_url or tunnel_manager.status().get("public_url") or f"http://{request.headers.get('host', f'127.0.0.1:{DEFAULT_PORT}')}").rstrip("/")
    pair_url = f"{base}/auth/pair?token={token}"
    svg = remote.pairing.qr_svg(pair_url)
    return {
        "pair_url": pair_url,
        "pin": pin,
        "qr_svg": svg,
        "expires_in": 300,
    }


@app.get("/api/remote/devices")
async def api_remote_devices() -> dict[str, Any]:
    return {"devices": remote.pairing.list_devices()}


@app.patch("/api/remote/devices/{device_id}", dependencies=[Depends(_only_local_pc)])
async def api_patch_device(device_id: str, req: DevicePatchReq) -> dict[str, Any]:
    dev = remote.pairing.set_device_write(device_id, req.allow_write)
    if not dev:
        raise HTTPException(status_code=404, detail="Устройство не найдено")
    return {"device": dev, "devices": remote.pairing.list_devices()}


@app.post("/api/remote/devices/{device_id}/revoke", dependencies=[Depends(_only_local_pc)])
async def api_revoke_device(device_id: str) -> dict[str, Any]:
    remote.pairing.revoke_device(device_id)
    auth.revoke_device(device_id)
    await ws_manager.broadcast({"type": "remote_updated"})
    return {"devices": remote.pairing.list_devices()}


@app.post("/api/remote/devices/revoke-all", dependencies=[Depends(_only_local_pc)])
async def api_revoke_all_devices() -> dict[str, Any]:
    count = remote.pairing.revoke_all_devices()
    auth.revoke_all_devices()
    await ws_manager.broadcast({"type": "remote_updated"})
    return {"revoked": count, "devices": remote.pairing.list_devices()}


@app.post("/api/remote/telegram/config", dependencies=[Depends(_only_local_pc)])
async def api_telegram_config(req: TelegramConfigReq) -> dict[str, Any]:
    if req.token is not None:
        telegram_bot.set_token(req.token)
    if req.privacy_mode is not None:
        try:
            telegram_bot.set_privacy_mode(req.privacy_mode, confirmed=req.full_confirmed)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return {"telegram": telegram_bot.status()}


@app.post("/api/remote/telegram/start", dependencies=[Depends(_only_local_pc)])
async def api_telegram_start() -> dict[str, Any]:
    try:
        st = await telegram_bot.start()
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await ws_manager.broadcast({"type": "remote_updated"})
    return {"telegram": st}


@app.post("/api/remote/telegram/stop", dependencies=[Depends(_only_local_pc)])
async def api_telegram_stop() -> dict[str, Any]:
    st = await telegram_bot.stop()
    await ws_manager.broadcast({"type": "remote_updated"})
    return {"telegram": st}


@app.post("/api/remote/telegram/approve", dependencies=[Depends(_only_local_pc)])
async def api_telegram_approve(req: TelegramApproveReq) -> dict[str, Any]:
    try:
        dev = await telegram_bot.approve_pairing(req.code, allow_write=req.allow_write)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"device": dev, "telegram": telegram_bot.status(), "devices": remote.pairing.list_devices()}


@app.post("/api/remote/telegram/reject", dependencies=[Depends(_only_local_pc)])
async def api_telegram_reject(req: TelegramApproveReq) -> dict[str, Any]:
    telegram_bot.reject_pairing(req.code)
    return {"telegram": telegram_bot.status()}


@app.post("/api/remote/telegram/webapp-auth")
async def api_telegram_webapp_auth(request: Request, req: TelegramWebAppAuthReq) -> Any:
    """Verify Telegram Mini App initData (HMAC-SHA256 + owner check) and issue HttpOnly session cookie (SPEC §9.1)."""
    try:
        bot_token = vault.get_secret("telegram_bot_token")
    except vault.VaultUnavailable:
        bot_token = None
    if not bot_token:
        raise HTTPException(status_code=403, detail="Telegram-бот не настроен на сервере")
    try:
        verified = remote.telegram_webapp.verify_init_data(req.init_data, bot_token)
    except WebAppAuthError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    device_id = verified["device"]["id"]
    session, _ = auth.create_device_session(device_id)
    remote.pairing.touch_device(device_id)
    resp = JSONResponse({"ok": True, "device": verified["device"], "telegram_user_id": verified["telegram_user_id"]})
    resp.set_cookie(
        cookie_name(request.headers["host"]),
        session,
        httponly=True,
        samesite="strict",
        secure=is_https_request(request.headers, request.url.scheme, auth),
    )
    return resp


# ---------- Rooms & Messages ----------

def _room_attachments(room_id: str, items: list[dict[str, str]]) -> list[dict[str, str]]:
    """Keep only files uploaded to this room: these paths go straight to the CLIs."""
    folder = safe_paths.room_uploads(room_id)
    return [a for a in items if a.get("path") and safe_paths.is_within(Path(a["path"]), folder)]


@app.get("/api/rooms")
async def api_list_rooms() -> dict[str, Any]:
    asst = storage.ensure_assistant_room()
    all_rooms = storage.list_rooms()
    for r in all_rooms:
        r["busy"] = orchestrator.is_room_busy(r["id"])
    return {
        "rooms": all_rooms,
        "active_room_id": storage.get_active_room_id(),
        "assistant_room_id": asst["id"],
        "recent_projects": storage.get_recent_projects(),
    }


@app.post("/api/rooms")
async def api_create_room(req: CreateRoomReq) -> dict[str, Any]:
    room = storage.create_room(
        title=req.title,
        project_dir=req.project_dir,
        discussion_mode=req.discussion_mode,
        room_kind=req.room_kind,
    )
    if req.room_kind in ("chat", "assistant", "work"):
        storage.update_room(room["id"], input_mode="live")
        room = storage.get_room(room["id"]) or room
    await ws_manager.broadcast({"type": "rooms_updated"})
    return {"room": room}


@app.get("/api/rooms/{room_id}")
async def api_get_room(room_id: str) -> dict[str, Any]:
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    storage.set_active_room_id(room_id)
    return {
        "room": room,
        "messages": storage.get_messages(room_id, limit=250),
        "round_summary": storage.get_round_summary(room_id),
        "sessions": storage.get_room_sessions(room_id),
        "busy": orchestrator.is_room_busy(room_id),
        "approvals": orchestrator.approvals.pending(room_id),
    }


@app.patch("/api/rooms/{room_id}")
async def api_update_room(room_id: str, req: UpdateRoomReq) -> dict[str, Any]:
    if req.yolo_mode is True and not req.yolo_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Режим «Без ограничений (YOLO)» требует явного подтверждения (yolo_confirmed=true).",
        )
    yolo_val = False if req.access_mode == "readonly" else req.yolo_mode
    room = storage.update_room(
        room_id,
        title=req.title,
        project_dir=req.project_dir,
        pinned_files=req.pinned_files,
        extra_dirs=req.extra_dirs,
        discussion_mode=req.discussion_mode,
        discussion_profile=req.discussion_profile,
        input_mode=req.input_mode,
        access_mode=req.access_mode,
        yolo_mode=yolo_val,
        summary_seat_id=req.summary_seat_id,
        max_handoffs=req.max_handoffs,
        web_search_enabled=req.web_search_enabled,
        budget_limit_usd=req.budget_limit_usd,
        clear_budget_limit=req.clear_budget_limit,
    )
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    if req.access_mode == "full" and room.get("project_dir"):
        permissions.grant(room["project_dir"], trust_level=2)
    await ws_manager.broadcast(
        {
            "type": "room_updated",
            "room": room,
            "round_summary": storage.get_round_summary(room_id),
        }
    )
    return {
        "room": room,
        "recent_projects": storage.get_recent_projects(),
        "folder_warnings": permissions.folder_warnings(room.get("project_dir", "")),
    }


@app.delete("/api/rooms/{room_id}")
async def api_delete_room(room_id: str) -> dict[str, Any]:
    await orchestrator.cancel_room(room_id)
    ok = storage.delete_room(room_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    await ws_manager.broadcast({"type": "rooms_updated"})
    return {"ok": True, "active_room_id": storage.get_active_room_id()}


@app.post("/api/rooms/{room_id}/clear")
async def api_clear_room(room_id: str) -> dict[str, Any]:
    await orchestrator.cancel_room(room_id)
    storage.clear_room_messages(room_id)
    storage.update_room(room_id, summary_digest="")
    await ws_manager.broadcast(
        {
            "type": "room_cleared",
            "room_id": room_id,
            "room": storage.get_room(room_id),
            "round_summary": storage.get_round_summary(room_id),
            "sessions": storage.get_room_sessions(room_id),
        }
    )
    return {"ok": True}


# ---------- Members ----------

def _require_seat(room_id: str, seat_id: str) -> dict[str, Any]:
    seat = storage.get_seat(room_id, seat_id)
    if not seat:
        raise HTTPException(status_code=404, detail="Такого участника в комнате нет.")
    return seat


async def _seats_changed(room_id: str) -> dict[str, Any]:
    room = storage.get_room(room_id)
    await ws_manager.broadcast(
        {
            "type": "room_updated",
            "room": room,
            "round_summary": storage.get_round_summary(room_id),
            "sessions": storage.get_room_sessions(room_id),
        }
    )
    return {"ok": True, "room": room}


def _not_during_a_turn(room_id: str) -> None:
    if orchestrator.is_room_busy(room_id):
        raise HTTPException(status_code=409, detail="Совет ещё отвечает. Дождитесь конца раунда или остановите его.")


@app.post("/api/rooms/{room_id}/seats")
async def api_add_seat(room_id: str, req: AddSeatReq) -> dict[str, Any]:
    if not storage.get_room(room_id):
        raise HTTPException(status_code=404, detail="Комната не найдена")
    seat = storage.add_seat(room_id, req.provider_id, req.name)
    return {**await _seats_changed(room_id), "seat": seat}


@app.patch("/api/rooms/{room_id}/seats/{seat_id}")
async def api_update_seat(room_id: str, seat_id: str, req: UpdateSeatReq) -> dict[str, Any]:
    seat = _require_seat(room_id, seat_id)
    changes = req.model_dump(exclude_unset=True)
    if changes.get("provider_id", seat["provider_id"]) != seat["provider_id"]:
        _not_during_a_turn(room_id)  # the running turn would save its session into another product
    storage.update_seat(room_id, seat_id, **changes)
    return await _seats_changed(room_id)


@app.delete("/api/rooms/{room_id}/seats/{seat_id}")
async def api_remove_seat(room_id: str, seat_id: str) -> dict[str, Any]:
    _require_seat(room_id, seat_id)
    _not_during_a_turn(room_id)
    storage.remove_seat(room_id, seat_id)
    return await _seats_changed(room_id)


@app.post("/api/rooms/{room_id}/seats/{seat_id}/reset-session")
async def api_reset_session(room_id: str, seat_id: str) -> dict[str, Any]:
    _require_seat(room_id, seat_id)
    storage.reset_seat_session(room_id, seat_id)
    return await _seats_changed(room_id)


@app.post("/api/rooms/{room_id}/seats/{seat_id}/resume")
async def api_resume_seat(room_id: str, seat_id: str) -> dict[str, Any]:
    _require_seat(room_id, seat_id)
    storage.resume_seat(room_id, seat_id)
    return await _seats_changed(room_id)


@app.post("/api/rooms/{room_id}/messages")
async def api_send_message(room_id: str, req: SendMessageReq) -> dict[str, Any]:
    """Smart message handler unifying Council buffer mode, Live Chat mode, @mentions, and @all."""
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    text = req.content.strip()
    attachments = _room_attachments(room_id, req.attachments)
    if not text and not attachments:
        raise HTTPException(status_code=400, detail="Пустое сообщение")
    if not text and attachments:
        text = "(Прикреплено изображение)"

    storage.set_active_room_id(room_id)
    addr_kind, targets = agents.parse_user_addressing(text, room)

    # Determine whether this message triggers agents right away or goes silently to the buffer
    input_mode = room.get("input_mode", "council")
    should_trigger = False
    force_seq = False
    advance_counter = True

    if req.mode == "note":
        should_trigger = False
    elif req.mode == "round":
        should_trigger = True
        if addr_kind == "mentions":
            force_seq = len(targets) > 1
    else:  # "smart"
        if addr_kind == "all":
            should_trigger = True
        elif addr_kind == "mentions":
            should_trigger = True
            force_seq = len(targets) > 1
            # Direct @mention inside an active discussion doesn't have to bump round number unless round == 0
            advance_counter = (int(room.get("current_round", 0)) == 0)
        elif input_mode == "live":
            should_trigger = True
        else:
            # Council buffer mode: plain text buffers quietly until user hits Round / @all / @agent
            should_trigger = False

    targets = req.target_seats or targets
    if should_trigger and not targets:
        raise HTTPException(status_code=409, detail=agents.NOBODY_TO_ASK)

    # Idempotency check (SPEC §9.3): a retried mobile/PWA request returns the saved message without duplicating a round
    if req.client_request_id:
        existing = storage.get_message_by_client_request_id(req.client_request_id)
        if existing and existing["room_id"] == room_id:
            return {"message": existing, "round": {"started": False, "deduplicated": True}, "addressing": addr_kind, "deduplicated": True}

    cur_round = int(room.get("current_round", 0))
    msg_round = (cur_round + 1) if (should_trigger and (advance_counter or cur_round == 0)) else cur_round

    saved_msg = storage.add_message(
        room_id=room_id,
        sender="user",
        sender_label="Вы",
        content=text,
        via="ui",
        round_num=msg_round,
        meta={"images": attachments} if attachments else {},
        client_request_id=req.client_request_id,
    )
    await ws_manager.broadcast({"type": "message_created", "room_id": room_id, "message": saved_msg})
    captured = memory.auto_capture_from_message(text, source=f"room:{room_id}")
    if captured["preferences"] or captured["reminders"]:
        await ws_manager.broadcast({"type": "memory_captured", "room_id": room_id, **captured})

    round_res: dict[str, Any] = {"started": False, "buffered": not should_trigger}
    if should_trigger:
        round_res = orchestrator.start_next_round(
            room_id,
            user_text=text,
            target_seats=targets,
            force_sequential=force_seq,
            advance_round_counter=advance_counter,
        )

    return {"message": saved_msg, "round": round_res, "addressing": addr_kind}


@app.post("/api/rooms/{room_id}/next-round")
async def api_next_round(room_id: str, req: NextRoundReq) -> dict[str, Any]:
    """Explicit user gate: advance to Round N+1 (with optional user comment/images) for all enabled non-paused members."""
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    if orchestrator.is_room_busy(room_id):
        return {"ok": False, "busy": True}
    if not req.target_seats and not any(seats.is_available(s) for s in room["seats"]):
        raise HTTPException(status_code=409, detail=agents.NOBODY_TO_ASK)

    if req.client_request_id:
        existing = storage.get_message_by_client_request_id(req.client_request_id)
        if existing and existing["room_id"] == room_id:
            return {"ok": True, "deduplicated": True, "message": existing, "started": False, "round": existing["round_num"]}

    next_round_num = int(room.get("current_round", 0)) + 1
    comment = req.comment.strip()
    attachments = _room_attachments(room_id, req.attachments)
    saved_msg = None
    if comment or attachments:
        saved_msg = storage.add_message(
            room_id=room_id,
            sender="user",
            sender_label="Вы",
            content=comment or "(Прикреплено изображение)",
            via="ui",
            round_num=next_round_num,
            meta={"images": attachments} if attachments else {},
            client_request_id=req.client_request_id,
        )
        await ws_manager.broadcast({"type": "message_created", "room_id": room_id, "message": saved_msg})
        if comment:
            captured = memory.auto_capture_from_message(comment, source=f"room:{room_id}")
            if captured["preferences"] or captured["reminders"]:
                await ws_manager.broadcast({"type": "memory_captured", "room_id": room_id, **captured})

    res = orchestrator.start_next_round(
        room_id,
        user_text=comment,
        target_seats=req.target_seats,
        advance_round_counter=True,
    )
    return {"ok": bool(res.get("started")), "message": saved_msg, **res}


@app.post("/api/rooms/{room_id}/consolidate")
async def api_consolidate_spec(room_id: str, req: ConsolidateReq) -> dict[str, Any]:
    """Ask a chosen member to summarize & write the unified specification with user preface."""
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    if orchestrator.is_room_busy(room_id):
        return {"ok": False, "busy": True}

    seat = _require_seat(room_id, req.seat_id)
    preface = req.preface.strip()
    attachments = _room_attachments(room_id, req.attachments)
    cur_round = max(1, int(room.get("current_round", 0)))

    user_content = f"📋 **Свести итоги / спецификацию → {seat['name']}**"
    if preface:
        user_content += f"\n\n{preface}"

    saved_msg = storage.add_message(
        room_id=room_id,
        sender="user",
        sender_label="Вы",
        content=user_content,
        via="ui",
        round_num=cur_round,
        meta={"images": attachments, "consolidate_target": seat["id"]},
    )
    await ws_manager.broadcast({"type": "message_created", "room_id": room_id, "message": saved_msg})

    res = orchestrator.start_consolidate(room_id, seat_id=seat["id"], preface=preface)
    return {"ok": bool(res.get("started")), "message": saved_msg, **res}


# ---------- Image Uploads & Local Image Serving ----------

@app.post("/api/rooms/{room_id}/upload-image")
async def api_upload_image(room_id: str, req: UploadImageReq) -> dict[str, Any]:
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")

    m = re.match(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", req.data_url.strip(), re.DOTALL)
    if not m:
        raise HTTPException(status_code=400, detail="Ожидается изображение в формате data:image/...;base64")

    subtype = m.group(1).lower()
    ext_map = {"png": ".png", "jpeg": ".jpg", "jpg": ".jpg", "webp": ".webp", "gif": ".gif", "bmp": ".bmp"}
    ext = ext_map.get(subtype, ".png")
    try:
        raw = base64.b64decode(m.group(2))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Ошибка декодирования изображения: {exc}")

    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Изображение больше 20 МБ")

    upload_dir = safe_paths.room_uploads(room_id)
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(req.filename or "image").stem)[:32] or "image"
    fname = f"{safe_stem}_{uuid.uuid4().hex[:8]}{ext}"
    fpath = (upload_dir / fname).resolve()
    fpath.write_bytes(raw)

    return {
        "ok": True,
        "name": req.filename or fname,
        "path": str(fpath),
        "url": f"/api/uploads/{room_id}/{fname}",
    }


@app.get("/api/uploads/{room_id}/{filename}")
async def api_get_upload(room_id: str, filename: str) -> Any:
    try:
        upload_dir = safe_paths.room_uploads(room_id)
        target = (upload_dir / filename).resolve()
    except (PermissionError, OSError, ValueError):
        raise HTTPException(status_code=403, detail="Недопустимый путь")
    if target.parent != upload_dir:
        raise HTTPException(status_code=403, detail="Недопустимый путь")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return FileResponse(str(target))


@app.get("/api/local-image")
async def api_get_local_image(path: str = Query(...), room_id: str = Query("")) -> Any:
    """Serve an image strictly from the room's project folder or its uploads."""
    # Messages saved by v1 have no room_id in the URL: they fall back to the open room.
    room = storage.get_room(room_id or storage.get_active_room_id())
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    try:
        target = Path(path).resolve()
        allowed = target.suffix.lower() in agents.IMAGE_EXTENSIONS and safe_paths.is_allowed_image(target, room)
    except (OSError, ValueError):
        raise HTTPException(status_code=403, detail="Недопустимый путь")
    if not allowed:
        raise HTTPException(status_code=403, detail="Доступны только изображения из папки проекта и загрузок комнаты")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Изображение не найдено")
    return FileResponse(str(target))


@app.post("/api/rooms/{room_id}/cancel")
async def api_cancel_room(room_id: str) -> dict[str, Any]:
    cancelled = await orchestrator.cancel_room(room_id)
    return {"ok": True, "cancelled": cancelled}


@app.post("/api/rooms/{room_id}/resume-round")
async def api_resume_round(room_id: str) -> dict[str, Any]:
    """Resume an interrupted round after crash/restart without losing already received replies (SPEC §9.3)."""
    res = orchestrator.resume_interrupted_round(room_id)
    if not res.get("started") and not res.get("already_complete"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Не удалось продолжить раунд")
    return {"ok": True, **res}


# ---------- Memory, Global Ctrl+K Search, and Preferences (SPEC §6) ----------

class PreferenceReq(BaseModel):
    key: str
    value: str


@app.get("/api/search")
async def api_global_search(q: str = Query(""), room_id: str = Query(""), limit: int = Query(25, ge=1, le=60)) -> dict[str, Any]:
    return memory.global_search(q, active_room_id=room_id or storage.get_active_room_id(), limit=limit)


@app.get("/api/memory/search")
async def api_memory_search(
    q: str = Query(""),
    room_id: str = Query(""),
    max_results: int = Query(5, ge=1, le=5),
) -> dict[str, Any]:
    return memory.search_history(q, room_id=room_id, max_results=max_results)


@app.get("/api/memory/messages/{message_id}")
async def api_memory_read_message(message_id: int, room_id: str = Query(""), seat_id: str = Query("")) -> dict[str, Any]:
    res = memory.read_message(message_id, caller_room_id=room_id, caller_seat_id=seat_id)
    if not res.get("ok"):
        raise HTTPException(status_code=403 if res.get("blocked") else 404, detail=res.get("error", "Не найдено"))
    return res


@app.get("/api/messages/{message_id}/citations")
async def api_message_citations(message_id: int) -> dict[str, Any]:
    return {"citations": memory.get_citations(message_id)}


@app.get("/api/preferences")
async def api_list_preferences() -> dict[str, Any]:
    return {"preferences": memory.list_preferences()}


@app.put("/api/preferences")
async def api_set_preference(req: PreferenceReq) -> dict[str, Any]:
    try:
        item = memory.set_preference(req.key, req.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"preference": item, "preferences": memory.list_preferences()}


@app.delete("/api/preferences/{key}")
async def api_delete_preference(key: str) -> dict[str, Any]:
    memory.delete_preference(key)
    return {"ok": True, "preferences": memory.list_preferences()}


# ---------- Two-level folder permissions (SPEC §7.2) ----------

class GrantPermissionReq(BaseModel):
    path: str
    trust_level: Literal[1, 2] = 1
    allow_remote_write: bool = False
    remember: bool = True


class RevokePermissionReq(BaseModel):
    path: str


@app.get("/api/permissions")
async def api_list_permissions(include_revoked: bool = Query(False)) -> dict[str, Any]:
    return {"permissions": permissions.list_permissions(include_revoked=include_revoked)}


@app.post("/api/permissions")
async def api_grant_permission(req: GrantPermissionReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if authorization:
        raise HTTPException(status_code=403, detail="Права папок меняет только пользователь в окне приложения")
    try:
        item = permissions.grant(req.path, req.trust_level, allow_remote_write=req.allow_remote_write, remember=req.remember)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"permission": item, "permissions": permissions.list_permissions()}


@app.post("/api/permissions/revoke")
async def api_revoke_permission(req: RevokePermissionReq, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if authorization:
        raise HTTPException(status_code=403, detail="Права папок меняет только пользователь в окне приложения")
    ok = permissions.revoke(req.path)
    await ws_manager.broadcast({"type": "rooms_updated"})
    return {"ok": ok, "permissions": permissions.list_permissions()}


@app.post("/api/permissions/revoke-all")
async def api_revoke_all_permissions(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if authorization:
        raise HTTPException(status_code=403, detail="Права папок меняет только пользователь в окне приложения")
    count = permissions.revoke_all()
    await ws_manager.broadcast({"type": "rooms_updated"})
    return {"ok": True, "revoked": count, "permissions": permissions.list_permissions()}


# ---------- Round snapshots & safe selective rollback (SPEC §7.3) ----------

class RollbackReq(BaseModel):
    files: list[str] | None = None
    force_files: list[str] | None = None
    merge: bool = False


class PruneSnapshotsReq(BaseModel):
    max_age_days: int = 30


@app.get("/api/rooms/{room_id}/snapshots")
async def api_list_snapshots(room_id: str) -> dict[str, Any]:
    if not storage.get_room(room_id):
        raise HTTPException(status_code=404, detail="Комната не найдена")
    return {"snapshots": storage.list_round_snapshots(room_id)}


@app.get("/api/rooms/{room_id}/snapshots/{snapshot_id}/diff")
async def api_snapshot_diff(room_id: str, snapshot_id: int) -> dict[str, Any]:
    snap = storage.get_round_snapshot(room_id, snapshot_id)
    if not snap:
        raise HTTPException(status_code=404, detail="Снимок не найден")
    try:
        patch = await asyncio.to_thread(Snapshots(snap["project_dir"]).patch, snap["pre_commit"], snap["post_commit"])
    except (SnapshotError, OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(status_code=410, detail=f"Diff больше недоступен: {exc}") from exc
    return {"snapshot": snap, "patch": patch}


@app.post("/api/rooms/{room_id}/snapshots/{snapshot_id}/rollback")
async def api_rollback_snapshot(
    room_id: str, snapshot_id: int, req: RollbackReq, authorization: str | None = Header(default=None)
) -> dict[str, Any]:
    if authorization:
        raise HTTPException(status_code=403, detail="Откат подтверждает только пользователь в окне приложения")
    snap = storage.get_round_snapshot(room_id, snapshot_id)
    if not snap:
        raise HTTPException(status_code=404, detail="Снимок не найден")
    try:
        result = await asyncio.to_thread(
            Snapshots(snap["project_dir"]).rollback,
            snap["pre_commit"],
            snap["post_commit"],
            files=req.files,
            post_hashes=snap["post_hashes"],
            force_files=req.force_files,
            merge=req.merge,
        )
    except (SnapshotError, OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result["restored"] or result["deleted"] or result["merged"]:
        storage.mark_snapshot_rolled_back(snapshot_id)
        await ws_manager.broadcast({"type": "project_files_maybe_changed", "room_id": room_id})
    return result


@app.post("/api/snapshots/prune")
async def api_prune_snapshots(req: PruneSnapshotsReq) -> dict[str, Any]:
    removed = await asyncio.to_thread(Snapshots.prune_old, req.max_age_days)
    return {"ok": True, "removed": removed}


# ---------- Task cards & closed-loop execution (SPEC §18) ----------

class CreateTaskReq(BaseModel):
    title: str = ""
    goal: str = ""
    decision: str = ""
    steps: list[str] = []
    acceptance_criteria: list[str] = []
    minority_risks: list[str] | None = None
    executor_seat_id: str = ""
    reviewer_seat_id: str = ""
    review_mode: Literal["peer", "self", "none"] = "peer"
    source_room_id: str = ""
    launch_path: Literal["internal", "external"] = "internal"
    max_iterations: int = 3
    budget_limit_usd: float | None = None


class ApproveTaskReq(BaseModel):
    executor_seat_id: str = ""


class UpdateTaskReq(BaseModel):
    title: str | None = None
    goal: str | None = None
    content: str | None = None
    status: str | None = None
    executor_seat_id: str | None = None
    reviewer_seat_id: str | None = None
    review_mode: Literal["peer", "self", "none"] | None = None
    max_iterations: int | None = None
    budget_limit_usd: float | None = None
    clear_budget_limit: bool = False
    log_entry: str = ""
    error: str | None = None


@app.get("/api/rooms/{room_id}/tasks")
async def api_list_room_tasks(room_id: str) -> dict[str, Any]:
    return {"tasks": tasks.list_tasks(room_id)}


@app.post("/api/rooms/{room_id}/tasks")
async def api_create_task(room_id: str, req: CreateTaskReq) -> dict[str, Any]:
    item = tasks.create_task(
        room_id,
        title=req.title,
        goal=req.goal,
        decision=req.decision,
        steps=req.steps,
        acceptance_criteria=req.acceptance_criteria,
        minority_risks=req.minority_risks,
        executor_seat_id=req.executor_seat_id,
        reviewer_seat_id=req.reviewer_seat_id,
        review_mode=req.review_mode,
        source_room_id=req.source_room_id,
        launch_path=req.launch_path,
        max_iterations=req.max_iterations,
        budget_limit_usd=req.budget_limit_usd,
    )
    await ws_manager.broadcast({"type": "task_updated", "room_id": room_id, "task": item})
    return {"task": item}


@app.get("/api/tasks/{task_id}")
async def api_get_task(task_id: str) -> dict[str, Any]:
    item = tasks.get_task(task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    return {"task": item}


@app.post("/api/tasks/{task_id}/approve")
async def api_approve_task(task_id: str, req: ApproveTaskReq) -> dict[str, Any]:
    item = tasks.approve_task(task_id, executor_seat_id=req.executor_seat_id)
    await ws_manager.broadcast({"type": "task_updated", "room_id": item["room_id"], "task": item})
    return {"task": item}


@app.post("/api/tasks/{task_id}/run")
async def api_run_task(task_id: str) -> dict[str, Any]:
    item = tasks.get_task(task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    if orchestrator.is_room_busy(item["room_id"]):
        raise HTTPException(status_code=409, detail="Совет сейчас занят другим ходом.")
    if item["status"] != "approved":
        raise HTTPException(status_code=400, detail="Сначала утвердите задание («утверждено»).")
    result = await tasks.run_task_loop(orchestrator, task_id, ws_manager.broadcast)
    return {"task": result}


@app.patch("/api/tasks/{task_id}")
async def api_update_task(task_id: str, req: UpdateTaskReq) -> dict[str, Any]:
    item = tasks.update_task(
        task_id,
        title=req.title,
        goal=req.goal,
        content=req.content,
        status=req.status,
        executor_seat_id=req.executor_seat_id,
        reviewer_seat_id=req.reviewer_seat_id,
        review_mode=req.review_mode,
        max_iterations=req.max_iterations,
        budget_limit_usd=req.budget_limit_usd,
        clear_budget_limit=req.clear_budget_limit,
        error=req.error,
        log_entry=req.log_entry,
    )
    await ws_manager.broadcast({"type": "task_updated", "room_id": item["room_id"], "task": item})
    return {"task": item}


class TerminalExecReq(BaseModel):
    command: str


@app.post("/api/rooms/{room_id}/terminal/exec", dependencies=[Depends(_only_local_pc)])
async def api_terminal_exec(room_id: str, req: TerminalExecReq) -> dict[str, Any]:
    """Run an interactive shell command in the room's project folder for Work Mode Terminal."""
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    cmd = (req.command or "").strip()
    if not cmd:
        raise HTTPException(status_code=400, detail="Пустая команда")
    cwd = (room.get("project_dir") or "").strip()
    if not cwd or not Path(cwd).is_dir():
        raise HTTPException(
            status_code=400,
            detail="Сначала выберите существующую папку проекта в шапке режима «Работа» (запуск команд вне папки проекта запрещён).",
        )

    def _run() -> dict[str, Any]:
        shell_cmd = ["powershell.exe", "-NoProfile", "-Command", cmd] if sys.platform == "win32" else ["/bin/sh", "-lc", cmd]
        proc = subprocess.run(
            shell_cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout[:30000],
            "stderr": proc.stderr[:15000],
            "cwd": cwd,
        }

    try:
        return await asyncio.to_thread(_run)
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": "Команда превысила лимит 60 секунд.", "cwd": cwd}


# ---------- The member that writes: approvals and changes ----------

class ApprovalReq(BaseModel):
    verdict: Literal["once", "turn", "deny"]


@app.post("/api/rooms/{room_id}/approvals/{card_id}")
async def api_answer_approval(
    room_id: str, card_id: str, req: ApprovalReq, authorization: str | None = Header(default=None)
) -> dict[str, bool]:
    if authorization:  # the token of local helpers, the MCP bridge of the agents among them: only a window may answer
        raise HTTPException(status_code=403, detail="Команду разрешает только пользователь в окне приложения")
    if not orchestrator.approvals.answer(room_id, card_id, req.verdict):
        raise HTTPException(status_code=404, detail="Этот вопрос уже закрыт")
    return {"ok": True}


@app.get("/api/rooms/{room_id}/messages/{message_id}/diff")
async def api_message_diff(room_id: str, message_id: int) -> dict[str, str]:
    message = storage.get_message(room_id, message_id)
    changes = message["meta"].get("changes") if message else None
    if not changes or not changes["files"]:
        raise HTTPException(status_code=404, detail="Изменений в этом сообщении нет")
    try:
        patch = await asyncio.to_thread(Snapshots(changes["project_dir"]).patch, changes["before"], changes["after"])
    except (SnapshotError, OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(status_code=410, detail=f"Diff больше недоступен: {exc}") from exc
    return {"patch": patch}


# ---------- Handoff & AI-Synthesized Verdict ----------

@app.get("/api/rooms/{room_id}/handoff")
async def api_get_handoff(room_id: str) -> dict[str, Any]:
    res = agents.build_handoff_brief(room_id)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error", "Ошибка"))
    return res


@app.post("/api/rooms/{room_id}/verdict")
async def api_synthesize_verdict(room_id: str, req: SynthesizeVerdictReq) -> dict[str, Any]:
    res = await orchestrator.synthesize_verdict(room_id, req.seat_id)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Ошибка синтеза вердикта"))
    return res


@app.post("/api/rooms/{room_id}/handoff/save")
async def api_save_handoff(room_id: str, req: SaveHandoffReq) -> dict[str, Any]:
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    proj = room.get("project_dir", "")
    if not proj or not Path(proj).is_dir():
        raise HTTPException(status_code=400, detail="Сначала выберите папку проекта.")

    safe_name = Path(req.filename or "COUNCIL_DECISION.md").name
    if not safe_name.endswith(".md"):
        safe_name += ".md"
    target = (Path(proj).resolve() / safe_name).resolve()
    try:
        target.relative_to(Path(proj).resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="Недопустимое имя файла.")

    content = req.content.strip() or agents.build_handoff_brief(room_id).get("content", "")
    target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(target), "filename": safe_name}


# ---------- Project Folder & File Explorer ----------

@app.post("/api/project/pick-folder")
async def api_pick_folder(req: PickFolderReq) -> dict[str, Any]:
    selected = await asyncio.to_thread(project_context.pick_folder_native, req.initial_dir)
    return {"path": selected}


@app.get("/api/rooms/{room_id}/project/tree")
async def api_room_project_tree(room_id: str) -> dict[str, Any]:
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    return project_context.list_project_tree(room.get("project_dir", ""))


@app.get("/api/rooms/{room_id}/project/file")
async def api_room_project_file(
    room_id: str,
    path: str = Query(...),
    start_line: int = Query(1, ge=1),
    end_line: int = Query(400, ge=1),
) -> dict[str, Any]:
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    try:
        return project_context.read_project_file(
            room.get("project_dir", ""),
            path,
            start_line=start_line,
            end_line=end_line,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/rooms/{room_id}/project/search")
async def api_room_project_search(
    room_id: str,
    q: str = Query(""),
    max_results: int = Query(40, ge=1, le=100),
) -> dict[str, Any]:
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    return project_context.search_project(room.get("project_dir", ""), q, max_results=max_results)


class SaveProjectFileReq(BaseModel):
    path: str
    content: str


@app.post("/api/rooms/{room_id}/project/save-file")
async def api_room_project_save_file(
    room_id: str, req: SaveProjectFileReq, authorization: str | None = Header(default=None)
) -> dict[str, Any]:
    """Save an edited file or artifact card directly into the room's project folder (SPEC §10.4, §10.5)."""
    if authorization:
        raise HTTPException(status_code=403, detail="Файлы из редактора сохраняет только пользователь в окне приложения")
    room = storage.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Комната не найдена")
    proj = room.get("project_dir", "")
    if not proj or not Path(proj).is_dir():
        raise HTTPException(status_code=400, detail="Сначала выберите папку проекта.")
    try:
        target = project_context._safe_resolve(proj, req.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if target.is_dir():
        raise HTTPException(status_code=400, detail="Указана папка, а не файл.")
    if project_context.hidden_from_models(proj)(target):
        raise HTTPException(status_code=403, detail="Нельзя перезаписывать секретные или служебные файлы.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(req.content, encoding="utf-8")
    await ws_manager.broadcast({"type": "project_files_maybe_changed", "room_id": room_id})
    return {"ok": True, "path": target.relative_to(Path(proj).resolve()).as_posix()}


# ---------- Voice, AI Polish, and 1-on-1 Personal Assistant (SPEC §8) ----------

class VoiceSettingsReq(BaseModel):
    engine: Literal["auto", "local", "groq", "openai", "browser"] | None = None
    model: str | None = None
    language: Literal["ru", "en", "auto"] | None = None
    polish_enabled: bool | None = None
    tts_enabled: bool | None = None


class TranscribeReq(BaseModel):
    audio_b64: str
    filename: str = "dictation.webm"
    engine: str | None = None
    language: str | None = None


class PolishReq(BaseModel):
    text: str


class AssistantChatReq(BaseModel):
    room_id: str = ""
    seat_id: str = ""
    message: str
    history: list[dict[str, str]] = []


@app.get("/api/voice/status")
async def api_voice_status() -> dict[str, Any]:
    return voice.voice_status()


@app.put("/api/voice/settings")
async def api_voice_settings(req: VoiceSettingsReq) -> dict[str, Any]:
    from .voice.engine import configure_voice

    result = configure_voice(
        engine=req.engine,
        model=req.model,
        language=req.language,
        polish_enabled=req.polish_enabled,
        tts_enabled=req.tts_enabled,
    )
    await ws_manager.broadcast({"type": "voice_settings", "tts_enabled": result["tts_enabled"]})
    return result


@app.post("/api/voice/transcribe")
async def api_voice_transcribe(req: TranscribeReq) -> dict[str, Any]:
    return await voice.transcribe_audio(
        req.audio_b64, filename=req.filename, engine=req.engine, language=req.language
    )


class VoiceInstallReq(BaseModel):
    model: str | None = None


@app.post("/api/voice/install", dependencies=[Depends(_only_local_pc)])
async def api_voice_install(req: VoiceInstallReq) -> dict[str, Any]:
    return {"install": voice.start_local_install(req.model), "status": voice.voice_status()}


@app.get("/api/voice/install-status")
async def api_voice_install_status() -> dict[str, Any]:
    return {"install": voice.install_status(), "status": voice.voice_status()}


class CreateReminderReq(BaseModel):
    title: str
    remind_at: str
    note: str = ""


class UpdateReminderReq(BaseModel):
    status: Literal["pending", "fired", "done"]


@app.get("/api/reminders")
async def api_list_reminders(include_done: bool = Query(False)) -> dict[str, Any]:
    return {"reminders": memory.list_reminders(include_done=include_done)}


@app.post("/api/reminders")
async def api_create_reminder(req: CreateReminderReq) -> dict[str, Any]:
    try:
        item = memory.create_reminder(req.title, req.remind_at, note=req.note, source="manual")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"reminder": item, "reminders": memory.list_reminders()}


@app.patch("/api/reminders/{reminder_id}")
async def api_update_reminder(reminder_id: str, req: UpdateReminderReq) -> dict[str, Any]:
    item = memory.update_reminder_status(reminder_id, req.status)
    if not item:
        raise HTTPException(status_code=404, detail="Напоминание не найдено")
    return {"reminder": item, "reminders": memory.list_reminders()}


@app.delete("/api/reminders/{reminder_id}")
async def api_delete_reminder(reminder_id: str) -> dict[str, Any]:
    memory.delete_reminder(reminder_id)
    return {"reminders": memory.list_reminders()}


@app.post("/api/voice/polish")
async def api_voice_polish(req: PolishReq) -> dict[str, Any]:
    return await voice.polish_transcript(req.text)


@app.post("/api/voice/command")
async def api_voice_command(req: PolishReq) -> dict[str, Any]:
    cmd = voice.detect_local_command(req.text)
    return {"command": cmd, "zero_tokens": True}


@app.post("/api/voice/speech-text")
async def api_voice_speech_text(req: PolishReq) -> dict[str, str]:
    """Normalize text for natural Russian TTS pronunciation (Ywon speech-text + stress rules)."""
    return {
        "speech": assistant_core.speech_ru.prepare_speech_ru(req.text, keep_stress_marks=False),
        "speech_stressed": assistant_core.speech_ru.prepare_speech_ru(req.text, keep_stress_marks=True),
    }


class AssistantPermsReq(BaseModel):
    open_links_apps: bool | None = None
    read_screen: bool | None = None
    input_control: bool | None = None
    app_control: bool | None = None
    overlay_autostart: bool | None = None
    target_mode: Literal["ai_council", "antigravity", "codex", "claude"] | None = None


@app.get("/api/assistant/permissions")
async def api_get_assistant_perms() -> dict[str, Any]:
    return {"permissions": assistant_core.computer.get_permissions()}


def _is_local_pc_session(request: Request, authorization: str | None) -> bool:
    """True only for the local PC browser/overlay session — NEVER for remote paired devices, tunnels, or MCP/bearer."""
    if authorization:
        return False
    if auth.is_remote_host(request.headers.get("host")):
        return False
    sess = session_from_headers(request.headers)
    if sess and auth.device_id_for_session(sess):
        return False
    return True


@app.put("/api/assistant/permissions", dependencies=[Depends(_only_local_pc)])
async def api_set_assistant_perms(req: AssistantPermsReq) -> dict[str, Any]:
    perms = assistant_core.computer.set_permissions(req.model_dump(exclude_none=True))
    await ws_manager.broadcast({"type": "assistant_permissions_updated", "permissions": perms})
    return {"permissions": perms}


@app.get("/api/assistant/overlay/status")
async def api_overlay_status() -> dict[str, Any]:
    return assistant_core.overlay.overlay_manager.status()


@app.post("/api/assistant/overlay/start", dependencies=[Depends(_only_local_pc)])
async def api_overlay_start(request: Request) -> dict[str, Any]:
    host = request.headers.get("host", f"127.0.0.1:{config.DEFAULT_PORT}")
    port = int(urlsplit(f"//{host}").port or config.DEFAULT_PORT)
    code = auth.issue_code()
    widget_url = f"http://{host}/auth/bootstrap?code={code}&next=/?widget=1"
    return assistant_core.overlay.overlay_manager.start(widget_url, port=port)


@app.post("/api/assistant/overlay/stop", dependencies=[Depends(_only_local_pc)])
async def api_overlay_stop() -> dict[str, Any]:
    # Keep the event loop available for Electron's WebSocket close handshake.
    return await asyncio.to_thread(assistant_core.overlay.overlay_manager.stop)


@app.post("/api/assistant/overlay/open-main", dependencies=[Depends(_only_local_pc)])
async def api_overlay_open_main(request: Request, section: str = "assistant") -> dict[str, Any]:
    """Mint a fresh one-time bootstrap code on demand and open the main AI Council window."""
    host = request.headers.get("host", f"127.0.0.1:{config.DEFAULT_PORT}")
    code = auth.issue_code()
    fresh_url = f"http://{host}/auth/bootstrap?code={code}"
    if section in ("assistant", "council", "settings"):
        fresh_url += f"&next=/?open={section}"
    webbrowser.open(fresh_url)
    return {"ok": True}


@app.get("/api/assistant/overlay/pending", dependencies=[Depends(_only_local_pc)])
async def api_overlay_pending() -> dict[str, Any]:
    return {"cards": [card for room in storage.list_rooms() for card in orchestrator.approvals.pending(room["id"])]}


@app.get("/api/assistant/history")
async def api_assistant_history() -> dict[str, Any]:
    asst_room = storage.ensure_assistant_room()
    summary, _ = assistant_core.awareness.get_rolling_summary()
    return {
        "room": asst_room,
        "messages": storage.get_messages(asst_room["id"], limit=100),
        "rolling_summary": summary,
        "permissions": assistant_core.computer.get_permissions(),
    }


@app.post("/api/assistant/chat")
async def api_assistant_chat(
    req: AssistantChatReq,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Persistent unified Assistant chat with rolling compression, local-only PC control, real target routing, and verified council actions."""
    text = req.message.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Пустое сообщение")
    if local_cmd := voice.detect_local_command(text):
        if local_cmd == "stop_speaking" and _is_local_pc_session(request, authorization):
            await ws_manager.broadcast({"type": "assistant_stop_speaking"})
        return {"reply": "", "command": local_cmd, "zero_tokens": True}

    try:
        return await _assistant_turn(req, text, _is_local_pc_session(request, authorization))
    except Exception:
        await ws_manager.broadcast({"type": "assistant_turn_failed"})
        raise


async def _assistant_turn(req: AssistantChatReq, text: str, is_local_pc: bool) -> dict[str, Any]:
    asst_room = storage.ensure_assistant_room()
    rid = asst_room["id"]
    user_saved = storage.add_message(rid, "user", "Вы", text, via="assistant", round_num=0)
    await ws_manager.broadcast({"type": "assistant_message_created", "message": user_saved})

    captured = memory.auto_capture_from_message(text, source="assistant")
    if captured["preferences"] or captured["reminders"]:
        await ws_manager.broadcast({"type": "memory_captured", **captured})

    # Local-only 0-token embedded PC control (strictly blocked for remote paired phones / tunnels!)
    if is_local_pc:
        direct = assistant_core.computer.try_direct_pc_action(text)
        if direct is not None:
            reply_text = direct.get("message") or direct.get("error") or "Готово."
            meta: dict[str, Any] = {}
            if direct.get("url"):
                meta["images"] = [{"name": "screenshot.png", "path": direct.get("path", ""), "url": direct["url"]}]
            saved = storage.add_message(rid, "assistant", "Ювон", reply_text, via="assistant", round_num=0, meta=meta)
            await ws_manager.broadcast({"type": "assistant_message_created", "message": saved})
            return {
                "reply": reply_text,
                "speech": assistant_core.speech_ru.prepare_speech_ru(reply_text),
                "seat_id": "assistant",
                "seat_name": "Ювон",
                "provider_id": "local_pc",
                "model": "0-token",
                "command": None,
                "captured": captured,
                "pc_action": direct,
                "message": saved,
                "zero_tokens": True,
            }

    # Resolve seat with REAL target_mode routing (antigravity / codex / claude / ai_council)
    source_room = storage.get_room(req.room_id) if req.room_id else asst_room
    source_room = source_room or asst_room
    perms = assistant_core.computer.get_permissions()
    target_mode = perms.get("target_mode", "ai_council")
    pool = [s for s in (source_room["seats"] + asst_room["seats"]) if s["transport"] != "mcp"]

    seat: dict[str, Any] | None = None
    if target_mode in ("antigravity", "codex", "claude"):
        desired_provider = f"cli_{target_mode}"
        seat = next((s for s in pool if s["provider_id"] == desired_provider and seats.is_available(s)), None)
        if not seat:
            raise HTTPException(
                status_code=409,
                detail=f"Выбран исполнитель «{target_mode}», но его CLI сейчас не установлен или не выполнен вход. Проверьте «Настройки → Подключения» или переключите исполнителя на AI Council.",
            )
    else:
        seat = next((s for s in source_room["seats"] if s["id"] == req.seat_id and seats.is_available(s)), None) or next(
            (s for s in pool if seats.is_available(s)),
            None,
        )
    if not seat:
        raise HTTPException(status_code=409, detail=agents.NOBODY_TO_ASK)

    prompt, sys_parts = assistant_core.awareness.build_assistant_prompt(
        rid,
        seat["name"],
        text,
        exclude_msg_id=int(user_saved["id"]),
        active_room=source_room if source_room["id"] != rid else None,
    )
    turn_req = agents.TurnRequest(
        prompt=prompt,
        project_dir=source_room.get("project_dir", ""),
        model=seat["model"],
        effort=seat["effort"],
        web=source_room["web_search_enabled"],
        system=sys_parts,
    )
    res = await orchestrator._run_turn(rid, seat, turn_req, title=f"Помощник {seat['name']}")
    orchestrator._record_usage(rid, seat, [res])
    if res.is_error:
        raise HTTPException(status_code=400, detail=res.content)

    clean_reply, actions = assistant_core.awareness.extract_and_strip_actions(res.content)
    executed_actions: list[dict[str, Any]] = []
    for act in actions:
        kind = act.get("action")
        if kind == "open_url" and act.get("url"):
            if not is_local_pc:
                executed_actions.append({"action": kind, "ok": False, "error": "Открытие сайтов на ПК доступно только с локального компьютера."})
            else:
                executed_actions.append({"action": kind, **assistant_core.computer.open_url(str(act["url"]))})
        elif kind == "open_settings" and act.get("tab"):
            executed_actions.append({"action": kind, "ok": True, "tab": str(act["tab"])})
        elif kind == "create_council" and perms.get("app_control"):
            new_room = storage.create_room(title=str(act.get("title") or "Новый совет"), room_kind="council")
            q = str(act.get("question") or "").strip()
            round_ok = True
            round_err = ""
            if q:
                storage.add_message(new_room["id"], "user", "Вы", q, via="assistant", round_num=1)
                r_res = orchestrator.start_next_round(new_room["id"], user_text=q, advance_round_counter=True)
                if not r_res.get("started"):
                    round_ok = False
                    round_err = r_res.get("error") or ("Комната занята" if r_res.get("busy") else "Не удалось запустить раунд совета")
            await ws_manager.broadcast({"type": "rooms_updated"})
            executed_actions.append({"action": kind, "ok": round_ok, "room_id": new_room["id"], **({"error": round_err} if round_err else {})})
        elif kind == "send_to_council" and perms.get("app_control") and act.get("room_id") and act.get("question"):
            trid = str(act["room_id"])
            if storage.get_room(trid):
                q = str(act["question"]).strip()
                storage.add_message(trid, "user", "Вы", q, via="assistant", round_num=1)
                r_res = orchestrator.start_next_round(trid, user_text=q, advance_round_counter=True)
                ok_started = bool(r_res.get("started"))
                err_msg = "" if ok_started else (r_res.get("error") or ("Комната сейчас занята" if r_res.get("busy") else "Не удалось запустить обсуждение"))
                executed_actions.append({"action": kind, "ok": ok_started, "room_id": trid, **({"error": err_msg} if err_msg else {})})
            else:
                executed_actions.append({"action": kind, "ok": False, "error": f"Комната {trid} не найдена"})

    saved = storage.add_message(rid, seat["id"], seat["name"], clean_reply, via="assistant", round_num=0)
    await ws_manager.broadcast({"type": "assistant_message_created", "message": saved})
    await ws_manager.broadcast({"type": "rooms_updated"})
    return {
        "reply": clean_reply,
        "speech": assistant_core.speech_ru.prepare_speech_ru(clean_reply),
        "seat_id": seat["id"],
        "seat_name": seat["name"],
        "provider_id": seat["provider_id"],
        "model": seat["model"],
        "command": None,
        "captured": captured,
        "actions": executed_actions,
        "message": saved,
    }


# ---------- Doctor diagnostics, built-in docs, and UI preferences (SPEC §11) ----------

class DoctorFixReq(BaseModel):
    fix_id: str


class UiPrefsReq(BaseModel):
    theme: Literal["dark", "light"] | None = None
    lang: Literal["ru", "en"] | None = None
    wizard_done: bool | None = None
    hall_compact: bool | None = None
    feed_view: Literal["columns", "feed"] | None = None


@app.get("/api/doctor")
async def api_doctor(lang: str = "ru") -> dict[str, Any]:
    return await doctor.run_diagnostics("en" if lang == "en" else "ru")


@app.post("/api/doctor/fix")
async def api_doctor_fix(req: DoctorFixReq, authorization: str | None = Header(default=None), lang: str = "ru") -> dict[str, Any]:
    if authorization:
        raise HTTPException(status_code=403, detail="Починку запускает только пользователь в окне приложения")
    res = await doctor.autofix(req.fix_id)
    return {**res, "diagnostics": await doctor.run_diagnostics("en" if lang == "en" else "ru")}


@app.get("/api/doctor/report")
async def api_doctor_report() -> dict[str, str]:
    return {"report": await doctor.sanitized_report()}


@app.get("/api/docs")
async def api_list_docs(lang: Literal["ru", "en"] = Query("ru")) -> dict[str, Any]:
    folder = DOCS_DIR / lang
    if not folder.is_dir():
        folder = DOCS_DIR / "ru"
    items: list[dict[str, str]] = []
    if folder.is_dir():
        for path in sorted(folder.glob("*.md")):
            first = next((ln.lstrip("# ").strip() for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()), path.stem)
            items.append({"slug": path.stem, "title": first})
    return {"lang": lang, "docs": items}


@app.get("/api/docs/{slug}")
async def api_read_doc(slug: str, lang: Literal["ru", "en"] = Query("ru")) -> dict[str, Any]:
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]", "", slug)
    target = (DOCS_DIR / lang / f"{safe_slug}.md").resolve()
    root = (DOCS_DIR / lang).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404, detail="Статья справки не найдена")
    return {"slug": safe_slug, "lang": lang, "content": target.read_text(encoding="utf-8")}


@app.get("/api/ui/prefs")
async def api_get_ui_prefs() -> dict[str, Any]:
    raw = json.loads(storage.get_setting("ui_prefs", "{}") or "{}")
    return {
        "theme": raw.get("theme", "dark"),
        "lang": raw.get("lang", "ru"),
        "wizard_done": bool(raw.get("wizard_done", False)),
        "hall_compact": bool(raw.get("hall_compact", False)),
        "feed_view": raw.get("feed_view", "columns"),
    }


@app.put("/api/ui/prefs")
async def api_set_ui_prefs(req: UiPrefsReq) -> dict[str, Any]:
    cur = await api_get_ui_prefs()
    for k, v in req.model_dump(exclude_unset=True).items():
        if v is not None:
            cur[k] = v
    storage.set_setting("ui_prefs", json.dumps(cur, ensure_ascii=False))
    return cur


# ---------- Agents & MCP Setup ----------

@app.get("/api/agents/status")
async def api_agents_status() -> dict[str, Any]:
    apis = connections.overview()
    return {
        "cli": agents.discover_binaries(),
        "quotas": storage.get_quotas(),
        "quota_groups": {p.id: p.quota_group for p in agents.REGISTRY.values()} | {c["app"]: c["quota_group"] for c in apis["connected"]},
        "connections": apis,
        "web_search": {**web_tools.settings(), "engines": web_tools.ENGINES, "need_key": web_tools.WITH_KEY},
        "mcp_presence": orchestrator.get_mcp_presence(),
        "mcp_setup": mcp_installer.get_mcp_setup_status(DEFAULT_PORT),
    }


@app.post("/api/agents/refresh")
async def api_agents_refresh() -> dict[str, Any]:
    """Ask the installed CLIs for their current models and limits. Takes seconds, so the page calls it after it has opened."""
    await orchestrator.refresh_agents()
    return await api_agents_status()


@app.get("/api/models")
async def api_models() -> dict[str, Any]:
    """Catalogues of all connected APIs. Large, so it is asked for only when the user opens the list."""
    return {"models": connections.catalog()}


@app.put("/api/models/favorite")
async def api_favorite_model(req: FavoriteReq) -> dict[str, Any]:
    connections.set_favorite(req.provider_id, req.model, req.on)
    return {"ok": True}


@app.post("/api/connections")
async def api_connect(req: ConnectReq) -> dict[str, Any]:
    done = await connections.connect(req.app, req.name, req.base_url, req.key)
    await orchestrator.refresh_quotas(connections.resolve(done["id"]))
    return {**done, "status": await api_agents_status()}


@app.post("/api/connections/detect")
async def api_detect_local() -> dict[str, Any]:
    return {"found": await connections.detect_local()}


@app.delete("/api/connections/{app_id}")
async def api_disconnect(app_id: str) -> dict[str, Any]:
    connections.disconnect(app_id)
    return {"status": await api_agents_status()}


@app.put("/api/web-search")
async def api_web_search(req: WebSearchReq) -> dict[str, Any]:
    web_tools.configure(req.engine, req.searxng_url, req.key)
    return {"status": await api_agents_status()}


@app.delete("/api/web-search/{engine}/key")
async def api_forget_search_key(engine: str) -> dict[str, Any]:
    web_tools.forget_key(engine)
    return {"status": await api_agents_status()}


@app.post("/api/open-link")
async def api_open_link(req: OpenLinkReq) -> dict[str, Any]:
    """Sources open in the user's own browser: the application window never leaves this server."""
    parts = urlsplit(req.url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise HTTPException(status_code=400, detail="Открываются только адреса http и https.")
    return {"ok": await asyncio.to_thread(webbrowser.open, req.url)}


@app.post("/api/agents/{agent_id}/login")
async def api_agent_login(agent_id: str) -> dict[str, Any]:
    return agents.launch_cli_login(agent_id)


@app.post("/api/mcp/install/{app_id}")
async def api_mcp_install(app_id: str) -> dict[str, Any]:
    res = mcp_installer.install_mcp_for_app(app_id, DEFAULT_PORT)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Ошибка установки"))
    return res


@app.post("/api/mcp/uninstall/{app_id}")
async def api_mcp_uninstall(app_id: str) -> dict[str, Any]:
    res = mcp_installer.uninstall_mcp_for_app(app_id)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Ошибка удаления"))
    return res


# ---------- Connections to MCP servers (SPEC §19) ----------

def _only_window(authorization: str | None = Header(default=None)) -> None:
    """Which programs run and what may be sent is decided by the user, not by the helpers that hold the token of the start."""
    if authorization:
        raise HTTPException(status_code=403, detail="Подключения меняет только пользователь в окне приложения")


class AddIntegrationReq(BaseModel):
    name: str
    transport: Literal["stdio", "http", "sse"]
    target: str
    args: list[str] = []
    env: dict[str, str] = {}
    headers: dict[str, str] = {}


class ImportReq(BaseModel):
    sources: list[str]
    room_id: str = ""


class ChangeIntegrationReq(BaseModel):
    """Only the sent fields change."""
    level: integrations.Level = "read"
    enabled: bool = True


class ToolReadsReq(BaseModel):
    tool: str
    reads: bool


class ChooseReq(BaseModel):
    ids: list[str] | None  # None: a member goes back to the choice of the room
    seat_id: str = ""


def _project_of(room_id: str) -> str:
    room = storage.get_room(room_id) if room_id else None
    return room["project_dir"] if room else ""


@app.get("/api/integrations")
async def api_integrations() -> dict[str, Any]:
    return {"integrations": integrations.overview()}


@app.post("/api/integrations", dependencies=[Depends(_only_window)])
async def api_add_integration(req: AddIntegrationReq) -> dict[str, Any]:
    """A server that does not answer is not kept: the form with the mistake stays open."""
    new = integrations.add(req.name, integrations.Server(req.transport, req.target.strip(), req.args, req.env, req.headers))
    try:
        await orchestrator.hub.refresh(new)
    except SignInNeeded:
        pass  # the card of the connection offers to sign in
    except BaseException:
        await orchestrator.hub.remove(new)
        raise
    return {"id": new, **await api_integrations()}


@app.get("/api/integrations/import", dependencies=[Depends(_only_window)])
async def api_import_list(room_id: str = "") -> dict[str, Any]:
    return {"found": await asyncio.to_thread(importer.candidates, _project_of(room_id))}


@app.post("/api/integrations/import", dependencies=[Depends(_only_window)])
async def api_import(req: ImportReq) -> dict[str, Any]:
    ids, problems = await asyncio.to_thread(importer.take, req.sources, _project_of(req.room_id))
    # What does not answer right now stays in the list with its reason
    await asyncio.gather(*(orchestrator.hub.refresh(i) for i in ids), return_exceptions=True)
    return {"added": len(ids), "problems": problems, **await api_integrations()}


@app.patch("/api/integrations/{integration_id}", dependencies=[Depends(_only_window)])
async def api_change_integration(integration_id: str, req: ChangeIntegrationReq) -> dict[str, Any]:
    if "level" in req.model_fields_set:
        integrations.set_level(integration_id, req.level)
    if "enabled" in req.model_fields_set:
        integrations.set_enabled(integration_id, req.enabled)
        if not req.enabled:
            await orchestrator.hub.close(integration_id)
    return await api_integrations()


@app.put("/api/integrations/{integration_id}/tool", dependencies=[Depends(_only_window)])
async def api_tool_reads(integration_id: str, req: ToolReadsReq) -> dict[str, Any]:
    integrations.set_reads(integration_id, req.tool, req.reads)
    return await api_integrations()


@app.post("/api/integrations/{integration_id}/refresh", dependencies=[Depends(_only_window)])
async def api_refresh_integration(integration_id: str) -> dict[str, Any]:
    await orchestrator.hub.refresh(integration_id)
    return await api_integrations()


@app.post("/api/integrations/{integration_id}/sign-in", dependencies=[Depends(_only_window)])
async def api_sign_in_integration(integration_id: str) -> dict[str, Any]:
    await orchestrator.hub.sign_in(integration_id)
    return await api_integrations()


@app.delete("/api/integrations/{integration_id}", dependencies=[Depends(_only_window)])
async def api_remove_integration(integration_id: str) -> dict[str, Any]:
    await orchestrator.hub.remove(integration_id)
    return await api_integrations()


@app.put("/api/rooms/{room_id}/integrations", dependencies=[Depends(_only_window)])
async def api_choose_integrations(room_id: str, req: ChooseReq) -> dict[str, Any]:
    if not storage.get_room(room_id):
        raise HTTPException(status_code=404, detail="Комната не найдена")
    if req.seat_id:
        _require_seat(room_id, req.seat_id)
    integrations.choose(room_id, req.ids, req.seat_id)
    return await _seats_changed(room_id)


# A CLI in a running turn: mcp_bridge.py --turn. The token of the turn is the only key here, see TURN_PATHS in security/auth.py.

class TurnCallReq(BaseModel):
    name: str
    args: dict[str, Any] | None = None


@app.get("/api/turn/tools")
async def api_turn_tools(x_council_turn: str = Header(default="")) -> dict[str, Any]:
    gate = orchestrator.turns.gate(x_council_turn)
    if not gate:
        raise HTTPException(status_code=403, detail="Ход уже закончен")
    return {"tools": [t.as_dict() for t in gate.specs()], "only_reads": all(tool["reads"] for _, tool in gate.tools().values())}


@app.post("/api/turn/call")
async def api_turn_call(req: TurnCallReq, x_council_turn: str = Header(default="")) -> dict[str, Any]:
    if not orchestrator.turns.gate(x_council_turn):
        raise HTTPException(status_code=403, detail="Ход уже закончен")
    text, ok = await orchestrator.turns.run(x_council_turn, req.name, req.args)
    return {"text": text, "ok": ok}


# ---------- Internal Endpoints Used by mcp_bridge.py ----------

def _resolve_mcp_room(room_id: str) -> dict[str, Any]:
    rid = room_id.strip() if room_id else storage.get_active_room_id()
    room = storage.get_room(rid)
    if not room:
        raise HTTPException(status_code=404, detail=f"Комната не найдена: {rid}")
    return room


async def _touch_presence(agent_header: str | None) -> None:
    if agent_header and agent_header in agents.AGENT_CATALOG:
        orchestrator.record_mcp_heartbeat(agent_header)
        await ws_manager.broadcast(
            {
                "type": "mcp_presence",
                "presence": orchestrator.get_mcp_presence(),
            }
        )


def _seat_of_app(room: dict[str, Any], app_id: str) -> dict[str, Any]:
    """The bridge only names its app. The MCP member of that app answers; without one, the only member on its CLI."""
    same_app = [s for s in room["seats"] if s["app"] == app_id]
    seat = next((s for s in same_app if s["transport"] == "mcp"), same_app[0] if len(same_app) == 1 else None)
    if not seat:
        name = agents.AGENT_CATALOG[app_id]["name"]
        raise HTTPException(
            status_code=409,
            detail=f"В комнате «{room['title']}» никто не отвечает из приложения {name}. "
            f"Выберите у одного из участников подключение «{name}: приложение (MCP)».",
        )
    return seat


def _compute_mcp_round_context(room: dict[str, Any], app_id: str) -> dict[str, Any]:
    seat = _seat_of_app(room, app_id)
    seat_id, names = seat["id"], {s["id"]: s["name"] for s in room["seats"]}
    summary = storage.get_round_summary(room["id"])
    cur_round = summary["round"]
    status = summary["status"]
    already_replied = seat_id in summary["responded"]
    is_active = seat_id in summary["active"]
    your_turn = bool(cur_round > 0 and status == "collecting" and is_active and not already_replied)

    msgs = storage.get_messages(room["id"], limit=120)
    real_msgs = [m for m in msgs if m["sender"] != "system" and not m.get("is_error")]

    prev_round = max(0, cur_round - 1)
    # SPEC §5.2 Anti-Anchoring: during independent Round 1, colleagues' Round 1 replies are strictly hidden!
    isolate_r1 = cur_round == 1 and status == "collecting"
    other_replies = [
        {
            "id": m["id"],
            "sender": m["sender"],
            "sender_label": m["sender_label"],
            "round_num": m["round_num"],
            "content": m["content"],
            "stance": m.get("stance"),
            "is_pass": bool(m.get("meta", {}).get("is_pass")),
        }
        for m in real_msgs
        if m["sender_type"] == "seat"
        and m["sender"] != seat_id
        and (m["round_num"] == prev_round if prev_round > 0 else (not isolate_r1 and m["round_num"] == 1))
    ]
    user_messages = [
        {
            "id": m["id"],
            "round_num": m["round_num"],
            "content": m["content"],
        }
        for m in real_msgs
        if m["sender"] == "user" and m["round_num"] >= prev_round
    ]

    request = connections.MCP_APPS[app_id].request(room["id"]) if seat["transport"] == "mcp" else ""
    if request:
        your_turn = True

    gate_status = (
        "your_turn"
        if your_turn
        else "idle"
        if cur_round == 0
        else "waiting_for_other_agents"
        if (already_replied and status == "collecting")
        else "waiting_for_user_gate"
    )

    return {
        "room_id": room["id"],
        "room_title": room["title"],
        "project_dir": room["project_dir"],
        "pinned_files": room["pinned_files"],
        "your_name": seat["name"],
        "recommended_model_config": {"model": seat["model"], "effort": seat["effort"]},
        "current_round": cur_round,
        "round_status": status,
        "gate_status": gate_status,
        "your_turn": your_turn,
        "council_request": request,
        "internet_allowed": room["web_search_enabled"],
        "responded_in_current_round": [names[s] for s in summary["responded"] if s in names],
        "pending_in_current_round": [names[s] for s in summary["pending"]],
        "user_messages": user_messages,
        "other_agents_previous_round_replies": other_replies,
    }


@app.get("/api/mcp/status")
async def api_mcp_status(x_council_agent: str | None = Header(default=None)) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    rid = storage.get_active_room_id()
    room = storage.get_room(rid)
    msgs = storage.get_messages(rid, limit=5) if room else []
    return {
        "active_room": room,
        "round_summary": storage.get_round_summary(rid) if room else {},
        "latest_message_id": msgs[-1]["id"] if msgs else 0,
        "mcp_presence": orchestrator.get_mcp_presence(),
    }


@app.get("/api/mcp/round-context")
async def api_mcp_round_context(
    room_id: str = Query(""),
    wait_seconds: int = Query(0, ge=0, le=25),
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    agent_id = x_council_agent if x_council_agent in agents.AGENT_CATALOG else "antigravity"
    await _touch_presence(agent_id)
    room = _resolve_mcp_room(room_id)
    ctx = _compute_mcp_round_context(room, agent_id)

    if not ctx["your_turn"] and wait_seconds > 0:
        deadline = asyncio.get_running_loop().time() + wait_seconds
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.6)
            room = _resolve_mcp_room(room["id"])
            ctx = _compute_mcp_round_context(room, agent_id)
            if ctx["your_turn"]:
                break
    return ctx


@app.get("/api/mcp/messages")
async def api_mcp_messages(
    room_id: str = Query(""),
    since_id: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    wait_seconds: int = Query(0, ge=0, le=25),
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    room = _resolve_mcp_room(room_id)
    msgs = storage.get_messages(room["id"], since_id=since_id, limit=limit)
    if not msgs and wait_seconds > 0:
        deadline = asyncio.get_running_loop().time() + wait_seconds
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.6)
            msgs = storage.get_messages(room["id"], since_id=since_id, limit=limit)
            if msgs:
                break
    # Phase 1 Anti-Anchoring (SPEC §5.2): hide colleagues' Round 1 answers while Round 1 is collecting
    if int(room.get("current_round") or 0) == 1 and room.get("round_status") == "collecting" and x_council_agent in agents.AGENT_CATALOG:
        try:
            caller_seat_id = _seat_of_app(room, x_council_agent)["id"]
        except HTTPException:
            caller_seat_id = ""
        msgs = [
            m for m in msgs
            if not (m.get("round_num") == 1 and m.get("sender_type") == "seat" and m["sender"] != caller_seat_id)
        ]
    return {
        "room_id": room["id"],
        "room_title": room["title"],
        "project_dir": room["project_dir"],
        "pinned_files": room["pinned_files"],
        "current_round": room["current_round"],
        "round_status": room["round_status"],
        "round_summary": storage.get_round_summary(room["id"]),
        "messages": msgs,
    }


@app.get("/api/mcp/memory/search")
async def api_mcp_memory_search(
    q: str = Query(""),
    room_id: str = Query(""),
    max_results: int = Query(5, ge=1, le=5),
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    room = _resolve_mcp_room(room_id)
    return memory.search_history(q, room_id=room["id"], max_results=max_results)


@app.get("/api/mcp/memory/message/{message_id}")
async def api_mcp_memory_read_message(
    message_id: int,
    room_id: str = Query(""),
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    room = _resolve_mcp_room(room_id)
    caller_seat_id = ""
    if x_council_agent in agents.AGENT_CATALOG:
        try:
            caller_seat_id = _seat_of_app(room, x_council_agent)["id"]
        except HTTPException:
            pass
    res = memory.read_message(message_id, caller_room_id=room["id"], caller_seat_id=caller_seat_id)
    if not res.get("ok"):
        raise HTTPException(status_code=403 if res.get("blocked") else 404, detail=res.get("error", "Не найдено"))
    return res


@app.get("/api/mcp/tasks/{task_id}")
async def api_mcp_get_task(task_id: str, x_council_agent: str | None = Header(default=None)) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    item = tasks.get_task(task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    return {"task": item}


@app.post("/api/mcp/tasks/{task_id}")
async def api_mcp_update_task(
    task_id: str, req: UpdateTaskReq, x_council_agent: str | None = Header(default=None)
) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    item = tasks.update_task(task_id, status=req.status, error=req.error, log_entry=req.log_entry)
    await ws_manager.broadcast({"type": "task_updated", "room_id": item["room_id"], "task": item})
    return {"task": item}


@app.post("/api/mcp/post")
async def api_mcp_post(
    req: McpPostReq,
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    agent_id = req.agent_id if req.agent_id in agents.AGENT_CATALOG else (x_council_agent or "antigravity")
    if agent_id not in agents.AGENT_CATALOG:
        agent_id = "antigravity"
    await _touch_presence(agent_id)
    room = _resolve_mcp_room(req.room_id)
    seat = _seat_of_app(room, agent_id)
    content = req.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Пустой текст ответа")

    if seat["transport"] == "mcp" and connections.MCP_APPS[agent_id].deliver(room["id"], content):
        return {"ok": True, "room_id": room["id"], "delivered": "Ответ на поручение совета принят."}

    cur_round = int(room.get("current_round", 0))
    if cur_round == 0:
        cur_round = 1
        storage.update_room(room["id"], current_round=1, round_status="collecting")

    is_pass, pass_note = agents.parse_pass_response(content)
    detected_images = agents.extract_local_image_paths(content, room)
    msg = storage.add_message(
        room_id=room["id"],
        sender=seat["id"],
        sender_label=seat["name"],
        content=pass_note if is_pass else content,
        via="mcp",
        round_num=cur_round,
        meta={"is_pass": is_pass, "pass_note": pass_note, "images": detected_images},
    )
    await ws_manager.broadcast({"type": "message_created", "room_id": room["id"], "message": msg})
    summary = await orchestrator.check_and_update_round_gate(room["id"])
    return {
        "ok": True,
        "room_id": room["id"],
        "round_num": cur_round,
        "round_summary": summary,
        "message": msg,
    }


@app.get("/api/mcp/project/tree")
async def api_mcp_project_tree(
    room_id: str = Query(""),
    max_files: int = Query(200, ge=1, le=500),
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    room = _resolve_mcp_room(room_id)
    return project_context.list_project_tree(room.get("project_dir", ""), max_files=max_files, for_model=True)


@app.get("/api/mcp/project/file")
async def api_mcp_project_file(
    path: str = Query(...),
    start_line: int = Query(1, ge=1),
    end_line: int = Query(350, ge=1),
    room_id: str = Query(""),
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    room = _resolve_mcp_room(room_id)
    try:
        return project_context.read_project_file(
            room.get("project_dir", ""),
            path,
            start_line=start_line,
            end_line=end_line,
            for_model=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/mcp/project/search")
async def api_mcp_project_search(
    q: str = Query(""),
    max_results: int = Query(40, ge=1, le=100),
    room_id: str = Query(""),
    x_council_agent: str | None = Header(default=None),
) -> dict[str, Any]:
    await _touch_presence(x_council_agent)
    room = _resolve_mcp_room(room_id)
    return project_context.search_project(room.get("project_dir", ""), q, max_results=max_results, for_model=True)


# ---------- WebSocket ----------

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        await ws.send_text(
            json.dumps(
                {
                    "type": "hello",
                    "active_room_id": storage.get_active_room_id(),
                    "presence": orchestrator.get_mcp_presence(),
                }
            )
        )
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)
