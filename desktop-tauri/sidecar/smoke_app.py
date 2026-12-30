"""Smoke test of the finished installer, CI only: install, open, check that the window signed in, close.

It really installs the app on Windows, so do not run it on a machine where AI Council is in use.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

MOUNT = Path("/Volumes/ai-council-smoke")


def install(bundle: Path) -> Path:
    """Put the app where a user would have it and return its executable."""
    if sys.platform == "win32":
        subprocess.run([str(next(bundle.glob("nsis/*.exe"))), "/S"], check=True, timeout=180)
        return Path(os.environ["LOCALAPPDATA"]) / "AI Council" / "ai-council.exe"
    dmg = next(bundle.glob("dmg/*.dmg"))
    subprocess.run(["hdiutil", "attach", str(dmg), "-nobrowse", "-mountpoint", str(MOUNT)], check=True, timeout=120)
    return MOUNT / "AI Council.app" / "Contents" / "MacOS" / "ai-council"


def wait(what: str, check: Callable[[], object], timeout: float) -> object:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if found := check():
            return found
        time.sleep(0.25)
    raise AssertionError(f"timed out: {what}")


def connected(port: int) -> bool:
    out = subprocess.run(["netstat", "-an"], capture_output=True, text=True, errors="replace").stdout
    return bool(re.search(rf"127\.0\.0\.1[.:]{port}\b.*ESTABLISHED", out))


def run(exe: Path, tmp: str) -> dict[str, float]:
    env = {**os.environ, "AI_COUNCIL_DATA_DIR": tmp, "AI_COUNCIL_LEGACY_DIR": str(Path(tmp) / "none")}
    started = time.monotonic()
    app = subprocess.Popen([str(exe)], env=env)
    try:
        runtime = wait("the backend did not start", lambda: next(Path(tmp).glob("runtime-*.json"), None), 60)
        port = int(re.search(r"\d+", runtime.name)[0])
        wait("the window did not connect", lambda: connected(port), 60)
        opened = time.monotonic() - started
        # Plain requests are dropped after 5 s of silence. A link that outlives that is the page's WebSocket,
        # and the server gives one only to a window that has signed in.
        time.sleep(12)
        shell = sys.platform in ("win32", "darwin")  # there the window belongs to desktop-ywon, and the launcher leaves
        assert app.poll() == (0 if shell else None), f"the launcher: {app.returncode}"
        assert connected(port), "the window has no live connection: it did not sign in"
        active = Path(tmp) / "youWon" / "active"
        assert active.exists(), "installed YouWon failed to start"
        # The window of Tauri only hides while YouWon is running, so YouWon goes first.
        stopping = time.monotonic()
        active.with_name("stop-" + str(int(active.read_text()))).touch()
        wait("YouWon did not exit", lambda: not active.exists(), 15)
        if not shell:
            app.terminate()
        wait("the app did not close", lambda: app.poll() is not None, 20)
        wait("the backend outlived the app", lambda: not runtime.exists(), 20)
        return {"window_s": round(opened, 2), "stop_s": round(time.monotonic() - stopping, 2)}
    finally:
        if app.poll() is None:
            app.kill()


if __name__ == "__main__":
    app_exe = install(Path(sys.argv[1]).resolve())
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            first = run(app_exe, tmp)
            if sys.platform == "win32":
                app_exe = install(Path(sys.argv[1]).resolve())
            print(json.dumps({"first": first, "second": run(app_exe, tmp)}))
    finally:
        if sys.platform == "darwin":
            subprocess.run(["hdiutil", "detach", str(MOUNT), "-force"], check=False)
