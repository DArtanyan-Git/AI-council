"""OS sleep prevention while remote access is active (SPEC §9).

- Windows: SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
- macOS: caffeinate -i -s
- Linux: reports unsupported/no-op safely

Includes an idle timeout (default 60 minutes) that automatically releases the wake lock when no remote
activity occurs, and writes a lightweight <DATA_DIR>/remote_active.flag so the Tauri desktop shell knows
to minimize to tray instead of killing the server on window close.
"""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .. import config

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def _flag_path() -> Path:
    return config.data_dir() / "remote_active.flag"


class WakeLockManager:
    def __init__(self, idle_minutes: int = 60) -> None:
        self._lock = threading.Lock()
        self._reasons: set[str] = set()
        self._idle_minutes = max(5, min(720, int(idle_minutes)))
        self._last_activity = time.monotonic()
        self._active = False
        self._caffeinate: subprocess.Popen[bytes] | None = None
        self._timer: threading.Timer | None = None

    def set_idle_minutes(self, minutes: int) -> int:
        with self._lock:
            self._idle_minutes = max(5, min(720, int(minutes)))
            if self._active:
                self._schedule_idle_check()
            return self._idle_minutes

    def acquire(self, reason: str = "remote") -> dict[str, Any]:
        with self._lock:
            self._reasons.add(reason)
            self._last_activity = time.monotonic()
            if not self._active:
                self._enable_os_lock()
                self._active = True
            self._write_flag(True)
            self._schedule_idle_check()
            return self._status_unlocked()

    def release(self, reason: str | None = None) -> dict[str, Any]:
        with self._lock:
            if reason is None:
                self._reasons.clear()
            else:
                self._reasons.discard(reason)
            if not self._reasons and self._active:
                self._disable_os_lock()
                self._active = False
                self._cancel_timer()
                self._write_flag(False)
            return self._status_unlocked()

    def touch_activity(self) -> None:
        with self._lock:
            self._last_activity = time.monotonic()
            if self._reasons and not self._active:
                self._enable_os_lock()
                self._active = True
                self._schedule_idle_check()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._status_unlocked()

    def _status_unlocked(self) -> dict[str, Any]:
        idle_s = max(0, int(time.monotonic() - self._last_activity)) if self._reasons else 0
        return {
            "active": self._active,
            "reasons": sorted(self._reasons),
            "idle_minutes": self._idle_minutes,
            "idle_seconds": idle_s,
            "platform": sys.platform,
        }

    def _schedule_idle_check(self) -> None:
        self._cancel_timer()
        # Check every 30s (or shorter in tests when idle_minutes is overridden)
        delay = min(30.0, max(1.0, self._idle_minutes * 60.0))
        t = threading.Timer(delay, self._check_idle)
        t.daemon = True
        t.start()
        self._timer = t

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _check_idle(self) -> None:
        with self._lock:
            if not self._active:
                return
            elapsed = time.monotonic() - self._last_activity
            if elapsed >= self._idle_minutes * 60.0:
                self._disable_os_lock()
                self._active = False
                self._cancel_timer()
            else:
                self._schedule_idle_check()

    def _enable_os_lock(self) -> None:
        if sys.platform == "win32":
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            except Exception:
                pass
        elif sys.platform == "darwin":
            exe = shutil.which("caffeinate")
            if exe and self._caffeinate is None:
                try:
                    self._caffeinate = subprocess.Popen([exe, "-i", "-s"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    self._caffeinate = None

    def _disable_os_lock(self) -> None:
        if sys.platform == "win32":
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            except Exception:
                pass
        elif self._caffeinate is not None:
            try:
                self._caffeinate.terminate()
                self._caffeinate.wait(timeout=3)
            except Exception:
                pass
            self._caffeinate = None

    @staticmethod
    def _write_flag(enabled: bool) -> None:
        flag = _flag_path()
        try:
            if enabled:
                flag.parent.mkdir(parents=True, exist_ok=True)
                flag.write_text("active", encoding="utf-8")
            else:
                flag.unlink(missing_ok=True)
        except OSError:
            pass


wake_lock = WakeLockManager()
