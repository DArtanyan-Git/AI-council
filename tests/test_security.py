"""P0 DoD: foreign Origin and path traversal get 403; nothing works without signing in."""

from __future__ import annotations

import base64
import os

import pytest
from starlette.websockets import WebSocketDisconnect

from backend import agents, config, server, storage

BASE = "http://127.0.0.1:4317"
WS = "ws://127.0.0.1:4317/ws"  # a full URL: otherwise TestClient sends Host: testserver
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


@pytest.fixture
def room(user, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "ok.png").write_bytes(PNG)
    return user.post("/api/rooms", json={"title": "t", "project_dir": str(project)}).json()["room"]


# ---------- Host, Origin, authentication ----------

def test_health_is_public_and_says_nothing_private(anon):
    assert set(anon.get("/api/health").json()) == {"ok", "app", "version"}


@pytest.mark.parametrize("path", ["/api/rooms", "/api/agents/status", "/api/mcp/status", "/openapi.json", "/docs", "/"])
def test_everything_else_needs_a_session(anon, path):
    assert anon.get(path).status_code == 401


@pytest.mark.parametrize("host", ["evil.example", "evil.example:4317", "127.0.0.1.evil.example", "169.254.169.254"])
def test_foreign_host_is_rejected_even_when_signed_in(user, host):
    assert user.get("/api/rooms", headers={"Host": host}).status_code == 400


@pytest.mark.parametrize("host", ["localhost:4317", "[::1]:4317"])
def test_loopback_names_are_accepted(anon, bearer, host):
    assert anon.get("/api/rooms", headers={**bearer, "Host": host}).status_code == 200


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://127.0.0.1:9999", "http://127.0.0.1:4317.evil.example"])
def test_foreign_origin_gets_403(user, bearer, origin):
    assert user.post("/api/rooms", json={}, headers={"Origin": origin}).status_code == 403
    assert user.post("/api/rooms", json={}, headers={"Origin": origin, **bearer}).status_code == 403


def test_own_origin_works(user):
    assert user.post("/api/rooms", json={}, headers={"Origin": BASE}).status_code == 200


def test_cookie_flags(anon, bearer):
    code = anon.post("/api/auth/bootstrap-code", headers=bearer).json()["code"]
    cookie = anon.get(f"/auth/bootstrap?code={code}").headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "aic_session_4317=" in cookie


def test_bootstrap_code_works_once_and_expires(anon, bearer, monkeypatch):
    code = anon.post("/api/auth/bootstrap-code", headers=bearer).json()["code"]
    assert anon.get(f"/auth/bootstrap?code={code}").status_code == 303
    assert anon.get(f"/auth/bootstrap?code={code}").status_code == 403
    monkeypatch.setattr("backend.security.auth.BOOTSTRAP_TTL", -1)
    stale = anon.post("/api/auth/bootstrap-code", headers=bearer).json()["code"]
    assert anon.get(f"/auth/bootstrap?code={stale}").status_code == 403


def test_browser_session_cannot_mint_codes(user):
    assert user.post("/api/auth/bootstrap-code").status_code == 403


def test_wrong_bearer(anon):
    for value in ("Bearer wrong", "Bearer ", "Basic abc", "Bearer ключ".encode()):
        assert anon.get("/api/rooms", headers={"Authorization": value}).status_code == 401


# ---------- WebSocket ----------

def _ws_rejected(client, headers):
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(WS, headers=headers):
            pass
    assert caught.value.code == 1008  # refused by the guard, not by the Host check


def test_websocket_rejects_before_accept(user, anon, bearer):
    _ws_rejected(user, {"Origin": "http://evil.example"})
    _ws_rejected(user, {})  # cookie, but no Origin: not a browser
    user.cookies.clear()
    _ws_rejected(user, {"Origin": BASE})  # right Origin, no session


def test_websocket_accepts_own_window_and_local_helper(user, bearer):
    with user.websocket_connect(WS, headers={"Origin": BASE}) as ws:
        assert ws.receive_json()["type"] == "hello"
    user.cookies.clear()
    with user.websocket_connect(WS, headers=bearer) as ws:
        assert ws.receive_json()["type"] == "hello"


# ---------- Files ----------

def test_upload_route_cannot_reach_the_database(user, room):
    assert config.db_path().is_file()
    for rid in ("%2e%2e", "..%5c", "%2e", "..%2f"):
        response = user.get(f"/api/uploads/{rid}/council.db")
        assert response.status_code in (403, 404) and b"SQLite" not in response.content
    assert user.get("/api/uploads/%2e%2e/council.db").status_code == 403
    # Off Windows a backslash is part of the name: the path stays in the room folder and is simply missing.
    escape = user.get(f"/api/uploads/{room['id']}/..%5c..%5ccouncil.db")
    assert escape.status_code == (403 if os.name == "nt" else 404)


def test_local_image_is_limited_to_the_room(user, room, tmp_path):
    outside = tmp_path / "secret.png"
    outside.write_bytes(PNG)
    project = tmp_path / "project"
    (tmp_path / "project-evil").mkdir()
    (tmp_path / "project-evil" / "x.png").write_bytes(PNG)
    (project / "notes.txt").write_text("x")

    def status(path, rid=room["id"]):
        return user.get("/api/local-image", params={"path": str(path), "room_id": rid}).status_code

    assert status(project / "ok.png") == 200
    assert status(outside) == 403
    assert status(project / ".." / "secret.png") == 403
    assert status(tmp_path / "project-evil" / "x.png") == 403  # prefix trick
    assert status(project / "notes.txt") == 403
    assert status("bad\0path.png") == 403
    other = user.post("/api/rooms", json={"title": "other"}).json()["room"]
    assert status(project / "ok.png", other["id"]) == 403  # another room's project


def test_upload_roundtrip_and_foreign_attachments_dropped(user, room, tmp_path):
    data = "data:image/png;base64," + base64.b64encode(PNG).decode()
    up = user.post(f"/api/rooms/{room['id']}/upload-image", json={"filename": "a.png", "data_url": data}).json()
    assert user.get(up["url"]).content == PNG
    secret = tmp_path / "secret.png"
    secret.write_bytes(PNG)
    sent = user.post(
        f"/api/rooms/{room['id']}/messages",
        json={"content": "hi", "mode": "note", "attachments": [{k: up[k] for k in ("name", "path", "url")}, {"path": str(secret), "name": "s", "url": "u"}]},
    ).json()["message"]
    assert [i["path"] for i in sent["meta"]["images"]] == [up["path"]]


def test_agent_images_are_imported_only_from_agent_folders(user, room, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".gemini").mkdir(parents=True)
    (home / ".gemini" / "art.png").write_bytes(PNG)
    (home / "private.png").write_bytes(PNG)
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    text = f"![a](<{home / '.gemini' / 'art.png'}>) ![b](<{home / 'private.png'}>)"
    found = agents.extract_local_image_paths(text, storage.get_room(room["id"]))
    assert len(found) == 1 and "art" in found[0]["name"]
    assert user.get(found[0]["url"]).content == PNG


# ---------- Read-only by default ----------

def test_new_rooms_are_readonly_and_bad_modes_are_refused(user, room):
    assert room["access_mode"] == "readonly"
    assert user.patch(f"/api/rooms/{room['id']}", json={"access_mode": "yolo"}).status_code == 422


@pytest.mark.parametrize("resume", ["", "sess-1"])
@pytest.mark.parametrize("mode", ["readonly", "", "unknown"])
@pytest.mark.parametrize("agent,needles", [
    ("claude", ["--permission-mode plan"]),
    ("antigravity", ["--mode plan"]),
    ("codex", ["read-only"]),
])
def test_cli_never_gets_write_flags_unless_full(agent, needles, mode, resume, monkeypatch):
    import asyncio

    seen: list[str] = []

    async def fake_exec(*cmd, **_):
        seen.append(" ".join(cmd))
        raise OSError("stop here")

    monkeypatch.setattr(agents.REGISTRY[agent], "find", lambda: "x.exe")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    async def run():
        req = agents.TurnRequest(prompt="p", access_mode=mode, session_id=resume)
        return [ev async for ev in agents.REGISTRY[agent].stream(req)]

    assert asyncio.run(run())[-1].type == "error"
    assert "dangerously" not in " ".join(seen)
    assert all(n in seen[-1] for n in needles)  # the first start of a new file only asks for its version


def test_sources_open_only_web_pages(user, monkeypatch):
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", lambda url: opened.append(url) or True)
    for bad in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "calc.exe", "https://", "https://a:b@c.org/"):
        assert user.post("/api/open-link", json={"url": bad}).status_code == 400
    assert user.post("/api/open-link", json={"url": "https://python.org/"}).json() == {"ok": True}
    assert opened == ["https://python.org/"]


def test_internet_switch_of_a_room(user):
    room = user.post("/api/rooms", json={"title": "t"}).json()["room"]
    assert room["web_search_enabled"] is True
    changed = user.patch(f"/api/rooms/{room['id']}", json={"web_search_enabled": False}).json()["room"]
    assert changed["web_search_enabled"] is False
    assert user.patch(f"/api/rooms/{room['id']}", json={"title": "x"}).json()["room"]["web_search_enabled"] is False
