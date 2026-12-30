"""Smoke test of the packaged backend: cold start time, size, sign-in, clean exit. Used locally and in CI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

import psutil


def status(opener: urllib.request.OpenerDirector, url: str) -> int:
    try:
        with opener.open(url, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def run(exe: Path, tmp: str) -> dict[str, float]:
    env = {**os.environ, "AI_COUNCIL_DATA_DIR": tmp, "AI_COUNCIL_LEGACY_DIR": str(Path(tmp) / "none")}
    started = time.monotonic()
    proc = subprocess.Popen([str(exe)], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        line = next((ln for ln in proc.stdout if ln.startswith("AIC_READY ")), "")
        ready = time.monotonic() - started
        assert line, "backend exited without AIC_READY"
        url = json.loads(line.removeprefix("AIC_READY "))["url"]
        base = url.split("/auth/")[0]
        signed = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        anon = urllib.request.build_opener()
        assert status(anon, base + "/api/rooms") == 401
        assert status(signed, url) == 200 and status(signed, base + "/api/rooms") == 200
        assert status(signed, base + "/static/app.js") == 200
        active = Path(tmp) / "youWon" / "active"
        deadline = time.monotonic() + 30
        while not active.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        assert active.exists(), "YouWon failed to start"
        time.sleep(2)
        pid = int(active.read_text())
        request = urllib.request.Request(base + "/api/assistant/overlay/start", data=b"{}",
                                         headers={"Origin": base, "Content-Type": "application/json"})
        with signed.open(request, timeout=5) as response:
            assert json.load(response).get("already_running"), "second launch was not suppressed"
        assert int(active.read_text()) == pid
        widget = psutil.Process(pid)
        processes = [widget, *widget.children(recursive=True)]
        rss = sum(child.memory_info().rss for child in processes if child.is_running())
        proc.stdin.close()
        stopping = time.monotonic()
        proc.wait(timeout=10)
        assert proc.returncode == 0, f"backend failed to shut down cleanly ({proc.returncode})"
        _, alive = psutil.wait_procs(processes, timeout=10)
        assert not active.exists() and not alive, f"YouWon did not exit: {alive}"
        return {"widget_rss_mb": round(rss / 1e6, 1), "ready_s": round(ready, 2), "stop_s": round(time.monotonic() - stopping, 2)}
    finally:
        if proc.poll() is None:
            proc.kill()


if __name__ == "__main__":
    exe = Path(sys.argv[1]).resolve()
    size = sum(f.stat().st_size for f in exe.parent.rglob("*") if f.is_file())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        first = run(exe, tmp)
        settings = Path(tmp) / "youWon" / "view.json"
        settings.write_text(json.dumps({"mode": "character", "size": "large"}))
        second = run(exe, tmp)
        assert json.loads(settings.read_text())["size"] == "large"
        print(json.dumps({"size_mb": round(size / 1e6, 1), "first": first, "second": second}))
