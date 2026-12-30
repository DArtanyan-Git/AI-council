"""End-to-end desktop check. No external model, shell command or real approval."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def run(profile: Path) -> None:
    os.environ.update(AI_COUNCIL_DATA_DIR=str(profile), AI_COUNCIL_LEGACY_DIR=str(profile / "empty"))
    from backend import server, storage
    from backend.assistant_core.overlay import ELECTRON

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
        url = f"http://127.0.0.1:{port}/auth/bootstrap?code={server.auth.issue_code()}&next=/?widget=1"
        env = dict(os.environ, COUNCIL_SMOKE="1", COUNCIL_YWON_PROFILE=str(profile / "desktop"),
                   COUNCIL_YWON_URL=url, COUNCIL_YWON_OWNER=str(os.getpid()))
        await asyncio.to_thread(subprocess.run, [str(ELECTRON), str(ROOT / "desktop-ywon/smoke.cjs")],
                                env=env, check=True, timeout=75)
        assert await asyncio.wait_for(decision, 5) == "deny"
        print("Council received deny")
    finally:
        instance.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        asyncio.run(run(Path(temp)))
