"""P4 verification tests: Mobile PWA, QR pairing, dynamic trusted hosts, tunnels, Wake Lock,
privacy-first Telegram Bot, Telegram Mini App initData HMAC, and CLI/release packaging (SPEC §9, §13, §14).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import cli, config, remote, server, storage
from backend.security import vault

BASE = "http://127.0.0.1:4317"
WS = "ws://127.0.0.1:4317/ws"


@pytest.fixture(autouse=True)
def _clean_remote_state():
    """Ensure every test starts and ends with clean trusted hosts, wake lock, and tunnel state."""
    server.auth.clear_trusted_hosts()
    server.auth.revoke_all_devices()
    remote.wake_lock.release()
    yield
    server.auth.clear_trusted_hosts()
    server.auth.revoke_all_devices()
    remote.wake_lock.release()


def _signed_init_data(bot_token: str, user_obj: dict, auth_date: int | None = None) -> str:
    params = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user_obj, separators=(",", ":")),
    }
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    params["hash"] = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(params)


# ---------- 1. Dynamic Trusted Hosts & QR Pairing ----------

def test_qr_pairing_flow_persistence_revocation_and_remote_pc_guard(user, anon):
    # Generate QR pairing token from local PC
    res = user.post("/api/remote/pair/start", json={"device_name": "iPhone 16", "allow_write": False})
    assert res.status_code == 200
    data = res.json()
    assert "<svg" in data["qr_svg"] and len(data["pin"]) == 6
    token = data["pair_url"].split("token=")[1]

    # Register a simulated Cloudflare Tunnel host
    server.auth.add_trusted_host("council.trycloudflare.com")
    # Unregistered host is still blocked with 400
    assert anon.get("/api/health", headers={"Host": "evil.trycloudflare.com"}).status_code == 400

    # Phone redeems the one-time QR token over HTTPS tunnel
    phone = TestClient(server.app, base_url="https://council.trycloudflare.com")
    pair_resp = phone.get(
        f"/auth/pair?token={token}",
        headers={"X-Forwarded-Proto": "https"},
        follow_redirects=False,
    )
    assert pair_resp.status_code == 303
    cookie_hdr = pair_resp.headers["set-cookie"].lower()
    assert "httponly" in cookie_hdr and "samesite=strict" in cookie_hdr and "secure" in cookie_hdr

    # Second use of the same QR token fails
    assert anon.get(f"/auth/pair?token={token}").status_code == 403

    # Phone can access rooms using its paired session cookie
    assert phone.get("/api/rooms", headers={"Origin": "https://council.trycloudflare.com"}).status_code == 200

    # Phone CANNOT mint new QR codes or approve Telegram devices (PC-only guard!)
    assert phone.post(
        "/api/remote/pair/start",
        json={"device_name": "Rogue"},
        headers={"Origin": "https://council.trycloudflare.com"},
    ).status_code == 403

    # Paired device persists in SQLite and immediate revocation cuts access
    devices = user.get("/api/remote/devices").json()["devices"]
    assert len(devices) == 1 and devices[0]["device_name"] == "iPhone 16" and devices[0]["channel"] == "pwa"
    dev_id = devices[0]["id"]
    assert user.post(f"/api/remote/devices/{dev_id}/revoke").status_code == 200
    assert phone.get("/api/rooms").status_code == 401


def test_short_lived_ws_token_auth_and_origin_guard(user):
    ws_token = user.post("/api/auth/ws-token").json()["ws_token"]
    assert ws_token

    # Fresh unauthenticated client with valid one-time ws_token and same-origin succeeds once
    fresh = TestClient(server.app, base_url=BASE)
    with fresh.websocket_connect(f"{WS}?ws_token={ws_token}", headers={"Origin": BASE}) as ws:
        assert ws.receive_json()["type"] == "hello"

    # Reusing the same ws_token is rejected
    with pytest.raises(WebSocketDisconnect) as caught:
        with fresh.websocket_connect(f"{WS}?ws_token={ws_token}", headers={"Origin": BASE}):
            pass
    assert caught.value.code == 1008

    # Valid ws_token with foreign Origin is still rejected
    ws_token2 = user.post("/api/auth/ws-token").json()["ws_token"]
    with pytest.raises(WebSocketDisconnect) as caught2:
        with fresh.websocket_connect(f"{WS}?ws_token={ws_token2}", headers={"Origin": "http://evil.example"}):
            pass
    assert caught2.value.code == 1008


# ---------- 2. Privacy-First Telegram Bot & Idempotency ----------

@pytest.mark.anyio
async def test_telegram_pc_confirmation_privacy_first_and_voice_idempotency(user, monkeypatch):
    sent_messages: list[dict] = []
    started_rounds: list[tuple[str, str]] = []

    async def fake_api_call(self, token, method, payload, http_timeout=15.0):
        if method == "sendMessage":
            sent_messages.append(payload)
            return {"ok": True, "result": {"message_id": len(sent_messages)}}
        if method == "answerCallbackQuery":
            return {"ok": True}
        if method == "getFile":
            return {"ok": True, "result": {"file_path": "voice/file_1.ogg"}}
        return {"ok": True, "result": {"username": "ai_council_test_bot"}}

    async def fake_download(self, token, file_id):
        return b"OggS-fake-audio"

    async def fake_transcribe(audio_bytes, filename="audio.ogg", polish=True):
        return {"text": "Проверь архитектуру кэша, пожалуйста.", "engine": "local_whisper"}

    def fake_start_round(room_id, user_text="", **_):
        started_rounds.append((room_id, user_text))
        return {"started": True}

    monkeypatch.setattr(remote.TelegramBotBridge, "_api_call", fake_api_call)
    monkeypatch.setattr(remote.TelegramBotBridge, "_download_file", fake_download)
    monkeypatch.setattr("backend.voice.transcribe_audio", fake_transcribe)
    monkeypatch.setattr(server.orchestrator, "start_next_round", fake_start_round)

    # Save token into keyring
    assert user.post("/api/remote/telegram/config", json={"token": "123456:TEST_TOKEN"}).status_code == 200

    # 1. Unapproved user sends /start -> triggers PC confirmation code, zero access
    res1 = await server.telegram_bot.handle_update(
        {"message": {"message_id": 10, "from": {"id": 99001, "username": "owner_tg"}, "chat": {"id": 99001}, "text": "/start"}},
        token="123456:TEST_TOKEN",
    )
    assert res1["action"] == "pair_requested"
    code = res1["code"]
    assert len(code) == 6
    assert any(code in m["text"] for m in sent_messages)

    # 2. Owner confirms on PC screen
    approved = user.post("/api/remote/telegram/approve", json={"code": code, "allow_write": False})
    assert approved.status_code == 200
    assert approved.json()["device"]["telegram_user_id"] == "99001"

    # 3. Default privacy mode (`notifications_only`) blocks sending raw text to Telegram / council
    res2 = await server.telegram_bot.handle_update(
        {"message": {"message_id": 11, "from": {"id": 99001}, "chat": {"id": 99001}, "text": "Секретный код"}},
        token="123456:TEST_TOKEN",
    )
    assert res2["action"] == "blocked_privacy_mode"
    assert not started_rounds

    # Notification in privacy mode never leaks seat message text
    server.telegram_bot._running = True
    try:
        before_count = len(sent_messages)
        await server.telegram_bot.notify_event({
            "type": "message_created",
            "room_id": storage.get_active_room_id(),
            "message": {"sender_type": "seat", "sender_label": "Нокс", "content": "SECRET_SOURCE_CODE_123"},
        })
        assert len(sent_messages) == before_count  # NOT sent in privacy mode!

        await server.telegram_bot.notify_event({
            "type": "round_updated",
            "room_id": storage.get_active_room_id(),
            "summary": {"round_status": "consensus_reached", "current_round": 2},
        })
        assert len(sent_messages) == before_count + 1
        assert "консенсус" in sent_messages[-1]["text"]
    finally:
        server.telegram_bot._running = False

    # 4. Enabling full mode without confirmation is rejected
    assert user.post("/api/remote/telegram/config", json={"privacy_mode": "full", "full_confirmed": False}).status_code == 400
    assert user.post("/api/remote/telegram/config", json={"privacy_mode": "full", "full_confirmed": True}).status_code == 200

    # 5. Voice `.ogg` message is transcribed & idempotent on retry (same chat_id + message_id)
    voice_update = {
        "message": {
            "message_id": 42,
            "from": {"id": 99001},
            "chat": {"id": 99001},
            "voice": {"file_id": "voice_abc"},
        }
    }
    first = await server.telegram_bot.handle_update(voice_update, token="123456:TEST_TOKEN")
    second = await server.telegram_bot.handle_update(voice_update, token="123456:TEST_TOKEN")
    assert first["action"] == "message_sent" and first["result"]["idempotent"] is False
    assert second["action"] == "message_sent" and second["result"]["idempotent"] is True
    assert len(started_rounds) == 1
    assert "архитектуру кэша" in started_rounds[0][1]


# ---------- 3. Telegram Mini App initData HMAC-SHA256 ----------

def test_telegram_webapp_hmac_verification(anon):
    bot_token = "987654:MINIAPP_TEST_SECRET"
    vault.set_secret("telegram_bot_token", bot_token)
    remote.pairing.add_device("Owner TG", "telegram", telegram_user_id="777001")

    valid_data = _signed_init_data(bot_token, {"id": 777001, "username": "marina"})
    resp = anon.post("/api/remote/telegram/webapp-auth", json={"init_data": valid_data})
    assert resp.status_code == 200
    assert resp.json()["telegram_user_id"] == "777001"
    assert "httponly" in resp.headers["set-cookie"].lower()

    # Tampered signature fails
    assert anon.post("/api/remote/telegram/webapp-auth", json={"init_data": valid_data + "x"}).status_code == 403

    # Expired auth_date fails
    stale_data = _signed_init_data(bot_token, {"id": 777001}, auth_date=int(time.time()) - 3600)
    assert anon.post("/api/remote/telegram/webapp-auth", json={"init_data": stale_data}).status_code == 403

    # Valid signature for an unconfirmed Telegram user fails
    stranger_data = _signed_init_data(bot_token, {"id": 888999, "username": "stranger"})
    assert anon.post("/api/remote/telegram/webapp-auth", json={"init_data": stranger_data}).status_code == 403


# ---------- 4. Tunnel (Tailscale) + Wake Lock + PWA + CLI + Doctor ----------

def test_tailscale_tunnel_and_wake_lock(user):
    res = user.post("/api/remote/tunnel/start", json={"mode": "tailscale", "tailscale_host": "my-pc.tail1234.ts.net"})
    assert res.status_code == 200
    st = res.json()["tunnel"]
    assert st["running"] is True
    assert st["public_url"] == "https://my-pc.tail1234.ts.net"
    assert server.auth.is_trusted_host("my-pc.tail1234.ts.net")
    assert remote.wake_lock.status()["active"] is True
    assert (config.data_dir() / "remote_active.flag").is_file()

    stopped = user.post("/api/remote/tunnel/stop").json()["tunnel"]
    assert stopped["running"] is False
    assert not server.auth.is_trusted_host("my-pc.tail1234.ts.net")
    assert remote.wake_lock.status()["active"] is False
    assert not (config.data_dir() / "remote_active.flag").is_file()


def test_pwa_manifest_service_worker_cli_and_doctor(user, anon):
    manifest = anon.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    mdata = manifest.json()
    assert mdata["name"] == "AI Council" and mdata["display"] == "standalone"

    sw = anon.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "/api/" in sw.text

    icon = anon.get("/static/icon.svg")
    assert icon.status_code == 200 and "<svg" in icon.text

    # CLI parser for `uvx ai-council`
    args = cli.build_parser().parse_args(["--web", "--port", "4455"])
    assert args.web is True and args.port == 4455

    # Doctor includes remote diagnostics and remote-access docs are served
    diag = user.get("/api/doctor").json()
    assert any(c["id"] == "remote" for c in diag["checks"])
    docs = user.get("/api/docs?lang=ru").json()["docs"]
    assert any(d["slug"] == "remote-access" for d in docs)
