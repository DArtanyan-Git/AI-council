"""Own the Electron desktop shell: the main window, the tray icon and the screen character with its voice.

One process shows all three. While it runs, the server talks to it through its WebSocket session (`desktop_command`).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import Any
from urllib.parse import urlsplit

from .. import config
from . import packs

ROOT = config.RESOURCE_ROOT / "desktop-ywon"
DIST = ROOT / "node_modules" / "electron" / "dist"
ELECTRON = DIST / ("electron.exe" if sys.platform == "win32" else
                   "Electron.app/Contents/MacOS/Electron" if sys.platform == "darwin" else "electron")


def should_autostart_overlay() -> bool:
    """Single source of truth used by cli.py, run_app.py, and desktop-tauri sidecar."""
    from . import computer

    if not OverlayManager.is_supported():
        return False
    return bool(computer.get_permissions().get("overlay_autostart", True))


class OverlayManager:
    def __init__(self) -> None:
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.RLock()
        self._last_error: str = ""
        self.visible = True  # the character; the window and the tray live without it
        self.mode = "widget"

    @staticmethod
    def is_supported() -> bool:
        return ELECTRON.is_file() and (ROOT / "vendor" / "overlay.js").is_file()

    def _poll_locked(self) -> bool:
        if self._proc is None:
            return False
        rc = self._proc.poll()
        if rc is None:
            return True
        # Process exited (cleanly or crashed) — harvest stderr and clear stale handle
        err_text = ""
        if self._proc.stderr is not None:
            try:
                err_text = (self._proc.stderr.read() or "").strip()
            except Exception:
                pass
        if rc != 0 and err_text:
            self._last_error = err_text[-400:]
        self._proc = None
        return False

    def is_running(self) -> bool:
        with self._lock:
            return self._poll_locked()

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._poll_locked()
            return {
                "supported": self.is_supported(),
                "running": running and self.visible,
                "shell": running,
                "error": self._last_error,
            }

    def start(self, bootstrap_url: str, port: int = 0, *, mode: str = "widget", character: bool = True) -> dict[str, Any]:
        """`app`: the window, the tray and the character. `companion`: the character of an attached AI app, the window opens
        when asked. `widget`: only the character, the window belongs to somebody else (a browser, Tauri)."""
        if not self.is_supported():
            with self._lock:
                self._last_error = "Установите Electron в desktop-ywon командой npm ci"
            return {"ok": False, **self.status()}

        url = urlsplit(bootstrap_url)
        if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost") or url.path != "/auth/bootstrap" or (port and url.port != port):
            return {"ok": False, **self.status(), "error": "Ожидается адрес локального сервера"}
        with self._lock:
            if self._poll_locked():
                return {
                    "ok": True,
                    "already_running": True,
                    "supported": True,
                    "running": True,
                    "error": self._last_error,
                }
            self._last_error = ""
            self.visible, self.mode = character, mode
            (config.data_dir() / "youWon").mkdir(parents=True, exist_ok=True)
            cmd = [str(ELECTRON), str(ROOT)]
            env = os.environ.copy()
            env.pop("ELECTRON_RUN_AS_NODE", None)
            env["COUNCIL_YWON_URL"] = bootstrap_url
            env["COUNCIL_YWON_OWNER"] = str(os.getpid())
            env["COUNCIL_YWON_PROFILE"] = str(config.data_dir() / "youWon")
            env["COUNCIL_SHELL_MODE"] = mode
            env["COUNCIL_CHARACTER"] = "1" if character else ""
            env["COUNCIL_MODELS"] = os.pathsep.join(map(str, packs.folders()))
            kwargs: dict[str, Any] = {
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.PIPE,
                "text": True,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self._proc = subprocess.Popen(cmd, **kwargs)
                (config.data_dir() / "youWon" / f"stop-{self._proc.pid}").unlink(missing_ok=True)
            except Exception as exc:
                self._last_error = str(exc)
                self._proc = None
                return {"ok": False, "supported": True, "running": False, "error": self._last_error}
            return {"ok": True, "supported": True, "running": True, "error": ""}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                (config.data_dir() / "youWon" / f"stop-{proc.pid}").touch()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return {"ok": True, **self.status()}


overlay_manager = OverlayManager()
