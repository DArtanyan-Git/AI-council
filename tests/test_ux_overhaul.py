"""Tests for the 7-Block UX & Embedded Ywon Assistant Overhaul:
- Room kinds (council, work, chat, assistant), ensure_assistant_room, busy flag
- Localized seat names (RU/EN)
- Editable task cards (source_room_id, reviewer_seat_id, review_mode, max_iterations=0 unlimited)
- Interactive project terminal execution (/api/rooms/{id}/terminal/exec)
- Embedded Ywon core: Russian speech normalization + stress, commitment detection,
  PC control permissions + 0-token actions, persistent unified assistant chat + rolling summary.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

from backend import seats, storage
from backend.assistant_core import awareness, commitments, speech_ru


def test_room_kinds_and_assistant_room(user):
    storage.init_db()
    r_work = user.post("/api/rooms", json={"title": "Work Proj", "room_kind": "work"}).json()["room"]
    r_chat = user.post("/api/rooms", json={"title": "Free Chat", "room_kind": "chat"}).json()["room"]
    assert r_work["room_kind"] == "work"
    assert r_chat["room_kind"] == "chat"

    listing = user.get("/api/rooms").json()
    assert "assistant_room_id" in listing
    kinds = {r["id"]: r["room_kind"] for r in listing["rooms"]}
    assert kinds[r_work["id"]] == "work"
    assert kinds[r_chat["id"]] == "chat"
    assert kinds[listing["assistant_room_id"]] == "assistant"
    assert all("busy" in r for r in listing["rooms"])


def test_localized_seat_names_ru_and_en(user):
    storage.init_db()
    user.put("/api/ui/prefs", json={"lang": "ru"})
    r_ru = user.post("/api/rooms", json={"title": "RU Council"}).json()["room"]
    assert r_ru["seats"][0]["name"] == "Нокс"

    user.put("/api/ui/prefs", json={"lang": "en"})
    r_en = user.post("/api/rooms", json={"title": "EN Council"}).json()["room"]
    assert r_en["seats"][0]["name"] == "Nox"


def test_editable_task_card_with_source_room_and_unlimited_iterations(user, tmp_path):
    storage.init_db()
    proj = tmp_path / "workproj"
    proj.mkdir()
    user.post("/api/permissions", json={"path": str(proj), "trust_level": 2})

    council = storage.create_room(title="Arch Council", project_dir=str(proj), room_kind="council")
    storage.update_room(council["id"], summary_digest="## Итог\nПерейти на SQLite WAL и добавить тесты.")

    work = storage.create_room(title="Main Project", project_dir=str(proj), room_kind="work")
    seat_ids = [s["id"] for s in work["seats"]]

    res = user.post(
        f"/api/rooms/{work['id']}/tasks",
        json={
            "title": "Implement WAL",
            "goal": "Switch SQLite to WAL mode",
            "source_room_id": council["id"],
            "executor_seat_id": seat_ids[0],
            "reviewer_seat_id": seat_ids[1] if len(seat_ids) > 1 else seat_ids[0],
            "review_mode": "peer",
            "max_iterations": 0,
        },
    )
    assert res.status_code == 200
    task = res.json()["task"]
    assert task["max_iterations"] == 0
    assert task["review_mode"] == "peer"
    assert "SQLite WAL" in task["content"]

    upd = user.patch(
        f"/api/tasks/{task['id']}",
        json={
            "title": "Implement WAL v2",
            "goal": "Updated goal",
            "review_mode": "self",
            "max_iterations": 0,
        },
    )
    assert upd.status_code == 200
    ut = upd.json()["task"]
    assert ut["title"] == "Implement WAL v2"
    assert ut["goal"] == "Updated goal"
    assert ut["review_mode"] == "self"
    assert ut["max_iterations"] == 0


def test_interactive_terminal_exec(user, tmp_path):
    storage.init_db()
    proj = tmp_path / "termproj"
    proj.mkdir()
    room = storage.create_room(title="Term Room", project_dir=str(proj), room_kind="work")

    res = user.post(f"/api/rooms/{room['id']}/terminal/exec", json={"command": "echo hello_council"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["returncode"] == 0
    assert "hello_council" in data["stdout"]
    assert str(proj) in data["cwd"]


def test_speech_ru_normalization_and_stress():
    out = speech_ru.prepare_speech_ru("Запусти GitHub API 25% в https://example.com за 15 мин", keep_stress_marks=True)
    assert "https://" not in out
    assert "гитхаб" in out.lower() or "гитх+аб" in out.lower()
    assert "двадцать пять процентов" in out.lower()
    assert "пятнадцать" in out.lower()


def test_commitment_detection_russian():
    now = datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc)
    hit = commitments.detect_commitment("Через неделю к зубному записаться", now=now)
    assert hit is not None
    assert "зубному" in hit["title"].lower()
    assert hit["remind_at"].startswith("2026-05-17")

    hit2 = commitments.detect_commitment("Напомни завтра в 15:30 позвонить в банк", now=now)
    assert hit2 is not None
    assert "позвонить" in hit2["title"].lower()

    # Questions and past tense should NOT create false commitments
    assert commitments.detect_commitment("А ты напомнишь завтра?", now=now) is None
    assert commitments.detect_commitment("Вчера сходил к зубному", now=now) is None


def test_assistant_pc_permissions_and_persistent_chat(user):
    storage.init_db()
    # Default permissions: open_links_apps is True
    p = user.get("/api/assistant/permissions").json()["permissions"]
    assert p["open_links_apps"] is True
    assert p["target_mode"] == "ai_council"

    # Disable open_links_apps -> YouTube command explains exact setting to turn on
    user.put("/api/assistant/permissions", json={"open_links_apps": False})
    r_blocked = user.post("/api/assistant/chat", json={"message": "Открой YouTube"}).json()
    assert "Безопасность" in r_blocked["reply"]
    assert r_blocked["zero_tokens"] is True

    # Enable open_links_apps -> executes webbrowser.open directly (0 tokens!)
    user.put("/api/assistant/permissions", json={"open_links_apps": True, "target_mode": "antigravity"})
    with patch("webbrowser.open", return_value=True) as mock_open:
        r_ok = user.post("/api/assistant/chat", json={"message": "Открой YouTube"}).json()
        assert mock_open.called
        assert "youtube.com" in mock_open.call_args[0][0]
        assert r_ok["zero_tokens"] is True

    # Persistent unified history preserves both exchanges!
    hist = user.get("/api/assistant/history").json()
    assert len(hist["messages"]) >= 4
    assert hist["permissions"]["target_mode"] == "antigravity"

    # Rolling summary compression works when history exceeds 12+6 messages
    aroom = storage.ensure_assistant_room()
    for i in range(12):
        storage.add_message(aroom["id"], "user", "Вы", f"Повседневная просьба {i}", round_num=0)
        storage.add_message(aroom["id"], "assistant", "Ювон", f"Ответ помощника {i}", round_num=0)
    summary = awareness.compress_assistant_history(aroom["id"], keep_recent=12)
    assert summary and "Повседневная просьба" in summary


def test_desktop_overlay_status_and_bootstrap_widget_redirect(user):
    from backend import server

    st = user.get("/api/assistant/overlay/status").json()
    assert "supported" in st and "running" in st

    # Safe bootstrap redirect to standalone transparent 3D Ywon widget
    code_ok = server.auth.issue_code()
    r1 = user.get(f"/auth/bootstrap?code={code_ok}&next=/?widget=1", follow_redirects=False)
    assert r1.status_code == 303
    assert r1.headers["location"] == "/?widget=1"

    # Untrusted external redirect must always fall back to /
    code_ext = server.auth.issue_code()
    r2 = user.get(f"/auth/bootstrap?code={code_ext}&next=https://evil.example/", follow_redirects=False)
    assert r2.status_code == 303
    assert r2.headers["location"] == "/"


def test_p0_overlay_manager_no_deadlock_and_crash_recovery():
    """Verify repeated start() never deadlocks (RLock) and crashed child process is cleaned up."""
    from unittest.mock import MagicMock
    from backend import config
    from backend.assistant_core.overlay import OverlayManager

    import subprocess

    mgr = OverlayManager()
    fake_proc = MagicMock(pid=12345)
    fake_proc.poll.return_value = None  # simulates running process
    with patch.object(OverlayManager, "is_supported", return_value=True), patch("subprocess.Popen", return_value=fake_proc):
        r1 = mgr.start("http://127.0.0.1:4317/auth/bootstrap?code=a&next=/?widget=1", port=4317)
        assert r1["ok"] is True and r1["running"] is True
        args, options = subprocess.Popen.call_args
        assert args[0][-1].endswith("desktop-ywon")
        assert all("code=" not in part for part in args[0])
        assert options["env"]["COUNCIL_YWON_URL"].endswith("&next=/?widget=1")
        # Second start while running MUST return immediately without deadlocking!
        r2 = mgr.start("http://127.0.0.1:4317/auth/bootstrap?code=b&next=/?widget=1", port=4317)
        assert r2["ok"] is True and r2["already_running"] is True

    # Simulate process crash
    fake_proc.poll.return_value = 1
    (config.data_dir() / "youWon" / "shell.log").write_text("Electron crashed", encoding="utf-8")
    st = mgr.status()
    assert st["running"] is False
    assert "Electron crashed" in st["error"]

    # Stop cleans up safely
    assert mgr.stop()["ok"] is True


def test_p0_pc_command_parser_rejects_negations_and_explanations():
    """Verify negations and explanations NEVER trigger real PC actions."""
    from backend.assistant_core import computer

    with (
        patch.object(computer, "capture_screenshot", side_effect=AssertionError("must not screenshot")),
        patch.object(computer, "get_clipboard", side_effect=AssertionError("must not read clipboard")),
        patch.object(computer, "media_or_volume", side_effect=AssertionError("must not touch volume")),
        patch.object(computer, "open_url", side_effect=AssertionError("must not open url")),
    ):
        assert computer.try_direct_pc_action("Не делай снимок экрана") is None
        assert computer.try_direct_pc_action("Объясни, как работает буфер обмена") is None
        assert computer.try_direct_pc_action("Не надо, чтобы было без звука") is None
        assert computer.try_direct_pc_action("Не открывай YouTube") is None
        assert computer.try_direct_pc_action("Расскажи про скриншот экрана") is None


def test_p0_overlay_autostart_persists_and_remote_cannot_run_pc_actions(user):
    from backend import server
    from backend.assistant_core import computer

    storage.init_db()
    # overlay_autostart=False MUST persist!
    res = user.put("/api/assistant/permissions", json={"overlay_autostart": False}).json()
    assert res["permissions"]["overlay_autostart"] is False
    assert computer.get_permissions()["overlay_autostart"] is False

    # Re-enable open_links_apps, then simulate a remote paired phone session
    user.put("/api/assistant/permissions", json={"open_links_apps": True, "overlay_autostart": True})
    with (
        patch.object(server.auth, "is_remote_host", return_value=True),
        patch("webbrowser.open", side_effect=AssertionError("remote device must NOT open local browser!")) as mock_open,
    ):
        # Remote chat must skip local 0-token PC action (goes to LLM -> 200/400/409 in isolated test env)
        r = user.post("/api/assistant/chat", json={"message": "Открой YouTube"})
        assert not mock_open.called
        assert r.status_code in (200, 400, 409)


def test_p1_commitments_reject_negations_and_past_time_today():
    now_evening = datetime(2026, 5, 10, 18, 15, tzinfo=timezone.utc)
    assert commitments.detect_commitment("Не напоминай завтра о встрече", now=now_evening) is None
    assert commitments.detect_commitment("Напомни сегодня в 10:00 позвонить", now=now_evening) is None
    # Future time today still works!
    ok = commitments.detect_commitment("Напомни сегодня в 20:30 позвонить", now=now_evening)
    assert ok is not None and "20:30" in ok["remind_at"]


def test_p1_prompt_does_not_duplicate_current_message():
    storage.init_db()
    aroom = storage.ensure_assistant_room()
    msg = storage.add_message(aroom["id"], "user", "Вы", "Уникальный проверочный запрос 99123", round_num=0)
    prompt, _ = awareness.build_assistant_prompt(
        aroom["id"], "Ювон", "Уникальный проверочный запрос 99123", exclude_msg_id=int(msg["id"])
    )
    assert prompt.count("Уникальный проверочный запрос 99123") == 1


def test_p1_terminal_rejects_missing_project_dir(user):
    storage.init_db()
    room = storage.create_room(title="No Folder Work", project_dir="", room_kind="work")
    res = user.post(f"/api/rooms/{room['id']}/terminal/exec", json={"command": "echo nope"})
    assert res.status_code == 400
    assert "папку проекта" in res.json()["detail"].lower()


def test_desktop_rejects_nonlocal_bootstrap():
    from backend.assistant_core.overlay import OverlayManager

    manager = OverlayManager()
    with patch.object(OverlayManager, "is_supported", return_value=True), patch("subprocess.Popen") as launch:
        assert not manager.start("https://example.org/auth/bootstrap?code=test")["ok"]
        assert not manager.start("http://127.0.0.1:1234/auth/bootstrap?code=test", port=4317)["ok"]
        launch.assert_not_called()


def test_overlay_recovers_pending_cards(user):
    from backend import server

    rid = user.get("/api/rooms").json()["active_room_id"]
    card = {"id": "card", "room_id": rid, "command": "example"}
    with patch.object(server.orchestrator.approvals, "pending", side_effect=lambda room: [card] if room == rid else []):
        assert user.get("/api/assistant/overlay/pending").json() == {"cards": [card]}
    assert user.get("/api/assistant/overlay/pending").json() == {"cards": []}
