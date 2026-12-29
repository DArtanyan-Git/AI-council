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


def status(opener: urllib.request.OpenerDirector, url: str) -> int:
    try:
        with opener.open(url, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def run(exe: Path) -> dict[str, float]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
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
            proc.stdin.close()
            stopping = time.monotonic()
            proc.wait(timeout=10)
            return {"ready_s": round(ready, 2), "stop_s": round(time.monotonic() - stopping, 2)}
        finally:
            if proc.poll() is None:
                proc.kill()


if __name__ == "__main__":
    exe = Path(sys.argv[1]).resolve()
    size = sum(f.stat().st_size for f in exe.parent.rglob("*") if f.is_file())
    print(json.dumps({"size_mb": round(size / 1e6, 1), "first": run(exe), "second": run(exe)}))
