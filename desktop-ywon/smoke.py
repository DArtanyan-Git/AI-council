"""End-to-end desktop check. No external model, shell command or real approval. `voice` and `talk` need
downloaded models (COUNCIL_MODELS), `voice` a recording too (COUNCIL_SMOKE_WAV), so they run only when asked."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def electron(script: str, profile: Path, port: int, login: str, seconds: int = 75, **extra: str) -> None:
    from backend.assistant_core.overlay import ELECTRON

    url = f"http://127.0.0.1:{port}/auth/bootstrap?code={login}&next=/?widget=1"
    env = dict(os.environ, COUNCIL_SMOKE="1", COUNCIL_MUTE="1", COUNCIL_YWON_PROFILE=str(profile),
               COUNCIL_YWON_URL=url, COUNCIL_YWON_OWNER=str(os.getpid()), **extra)
    # Electron is a window program: without a pipe its messages are lost
    child = subprocess.Popen([str(ELECTRON), str(ROOT / "desktop-ywon" / script)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    late = threading.Timer(seconds, child.kill)
    late.start()
    try:
        assert child.stdout
        for line in child.stdout:
            print(line.decode("utf-8", "replace"), end="", flush=True)
        code = child.wait()
    finally:
        late.cancel()
        child.kill()
    if code:
        raise SystemExit(f"{script}: {code}")


async def run(profile: Path, part: str) -> None:
    os.environ.update(AI_COUNCIL_DATA_DIR=str(profile), AI_COUNCIL_LEGACY_DIR=str(profile / "empty"))
    from backend import assistant_core, server, storage

    async def nobody() -> None:
        """No real model gets ready here: it would take the processor of the check and tokens of the user."""
        await assistant_core.dialog._hands_ready()

    assistant_core.dialog.warm = nobody
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    instance = uvicorn.Server(uvicorn.Config(server.app, log_level="warning", access_log=False))
    task = asyncio.create_task(instance.serve(sockets=[sock]))
    try:
        while not instance.started:
            if task.done():
                await task
                raise RuntimeError("Server did not start")
            await asyncio.sleep(.1)
        room = storage.ensure_assistant_room()
        decision = asyncio.create_task(server.orchestrator.approvals.ask(
            room["id"], room["seats"][0]["id"], str(profile), "Тест интерфейса", "Тестовый запрос"
        ))
        if part in ("", "character"):
            await asyncio.to_thread(electron, "smoke.cjs", profile / "desktop", port, server.auth.issue_code())
            assert await asyncio.wait_for(decision, 5) == "deny"
            print("Council received deny")
        if part in ("", "shell"):
            # Attached to the program this check runs from: whichever of them is open now
            from backend.assistant_core import companion

            target = next((t for t in companion.TARGETS if companion.presence.alive(t)), "")
            if not target:
                raise RuntimeError("Open one of the AI apps (Claude, Codex, Antigravity, Cursor, VS Code) for this check")
            shell = profile / "shell"
            await asyncio.to_thread(electron, "smoke-shell.cjs", shell, port, server.auth.issue_code(), COUNCIL_SHELL_MODE="app", COUNCIL_CHARACTER="1", COUNCIL_SMOKE_TARGET=target)
            assert (shell / "shell-ok").exists()
            print("Window, tray and binding work, attached to", target)
        if part == "talk":
            await asyncio.to_thread(electron, "smoke-talk.cjs", profile / "talk", port, server.auth.issue_code(), seconds=200)
        if part == "voice":
            await asyncio.to_thread(electron, "smoke-voice.cjs", profile / "voice", port, server.auth.issue_code(), COUNCIL_CHARACTER="1", seconds=90)
            said = [m["content"] for m in storage.get_messages(room["id"], limit=10)]
            print("\n".join(said))
            assert len(said) >= 2
    finally:
        instance.should_exit = True
        await task


if __name__ == "__main__":
    # python desktop-ywon/smoke.py [character|shell|voice|talk] [folder to keep the pictures in]
    part, keep = (sys.argv[1:] + ["", ""])[:2]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        asyncio.run(run(Path(keep or temp).resolve(), part))
