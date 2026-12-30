"""Smoke test of the packaged backend: cold start time, size, sign-in, clean exit. Used locally and in CI."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import suppress
from http.cookiejar import CookieJar
from pathlib import Path

import psutil


def status(opener: urllib.request.OpenerDirector, url: str) -> int:
    try:
        with opener.open(url, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def own_link(tmp: str) -> str:
    runtime = next(Path(tmp).glob("runtime-*.json"))
    base = "http://127.0.0.1:" + runtime.stem.removeprefix("runtime-")
    request = urllib.request.Request(base + "/api/auth/bootstrap-code", method="POST",
                                     headers={"Authorization": "Bearer " + json.loads(runtime.read_text(encoding="utf-8"))["token"]})
    with urllib.request.urlopen(request, timeout=5) as response:
        return f"{base}/auth/bootstrap?code={json.load(response)['code']}"


def explain(tmp: str, pids: list[int]) -> None:
    """What was left when the app did not close: the build machine is out of reach, so everything goes to the log."""
    for pid in pids:
        with suppress(psutil.Error):
            p = psutil.Process(pid)
            print(pid, p.status(), " ".join(p.cmdline())[:200], file=sys.stderr)
            if sys.platform == "darwin":
                stacks = subprocess.run(["/usr/bin/sample", str(pid), "1", "-mayDie"], capture_output=True, text=True, errors="replace").stdout
                main = re.split(r"\n    \d+ Thread_", stacks.partition("Call graph:")[2])[1:2]
                # Where the main thread stands is at the end of its branch
                print("\n".join(line.lstrip(" +!:|")[:180] for line in "".join(main).splitlines()[-45:]), file=sys.stderr)
    print("left:", [p.name for p in (Path(tmp) / "youWon").iterdir() if p.is_file()], file=sys.stderr)
    for log in (Path(tmp) / "youWon" / "shell.log", Path(tmp) / "youWon" / "voice.log", *Path(tmp).glob("logs/*.log")):
        if log.is_file():
            print(f"--- {log.name}", log.read_text(encoding="utf-8", errors="replace")[-3000:], file=sys.stderr)


def run(exe: Path, tmp: str) -> dict[str, float]:
    env = {**os.environ, "AI_COUNCIL_DATA_DIR": tmp, "AI_COUNCIL_LEGACY_DIR": str(Path(tmp) / "none")}
    started = time.monotonic()
    proc = subprocess.Popen([str(exe)], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        line = next((ln for ln in proc.stdout if ln.startswith("AIC_READY ")), "")
        ready = time.monotonic() - started
        assert line, "backend exited without AIC_READY"
        payload = json.loads(line.removeprefix("AIC_READY "))
        url = payload.get("url") or own_link(tmp)  # with its own shell the backend needs no window of Tauri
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
            assert json.load(response).get("running"), "the character is not shown"
        assert int(active.read_text()) == pid
        if payload.get("shell"):
            again = subprocess.run([str(exe)], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=30)
            assert again.returncode == 0 and "AIC_READY" in again.stdout and int(active.read_text()) == pid, "a second start must show the first window"
            assert len(list(Path(tmp).glob("runtime-*.json"))) == 1
        widget = psutil.Process(pid)
        processes = [widget, *widget.children(recursive=True)]
        rss = sum(child.memory_info().rss for child in processes if child.is_running())
        proc.stdin.close()
        if payload.get("shell"):
            time.sleep(2)
            assert proc.poll() is None and widget.is_running(), "the app must outlive its launcher"
            active.with_name(f"stop-{pid}").touch()
        stopping = time.monotonic()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            explain(tmp, [proc.pid, *[p.pid for p in processes]])
            raise
        print("shell.log:", (Path(tmp) / "youWon" / "shell.log").read_text(encoding="utf-8", errors="replace")[-2000:], file=sys.stderr)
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
