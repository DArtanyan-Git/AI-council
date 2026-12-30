"""The character attached to another AI app (SPEC: Ywon as an overlay on an IDE).

Attached to nothing, the character belongs to AI Council and leaves with it. Attached to an app, it may stay without the
Council window for as long as that app is open, and comes back together with it: the MCP bridge, which the app starts by
itself, launches the character (see mcp_bridge.py). `companion.json` is what the bridge reads while no server is running.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

from .. import config

NONE = "ai_council"


@dataclass(frozen=True)
class Target:
    name: str
    exes: tuple[str, ...]  # programs whose open window means that the app is in use
    cli: bool = False  # AI Council can ask it directly (cli_<id>)


TARGETS = {
    "claude": Target("Claude", ("claude.exe",), True),
    "codex": Target("Codex", ("codex.exe",), True),
    "antigravity": Target("Antigravity", ("antigravity.exe", "antigravity ide.exe"), True),
    "cursor": Target("Cursor", ("cursor.exe",)),
    "vscode": Target("VS Code", ("code.exe", "code - insiders.exe")),
    "windsurf": Target("Windsurf", ("windsurf.exe",)),
}
PING_TTL = 25.0  # the bridge reports every 8 seconds


def link_file():
    return config.data_dir() / "companion.json"


def launcher() -> list[str]:
    """How the bridge starts the character without the main window."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--companion"]
    python = sys.executable
    if sys.platform == "win32" and python.lower().endswith("python.exe"):
        quiet = python[: -len("python.exe")] + "pythonw.exe"
        python = quiet if os.path.isfile(quiet) else python
    return [python, str(config.APP_ROOT / "run_app.py"), "--companion"]


def save_link(target: str, enabled: bool) -> None:
    """Remember for the bridges whom the character belongs to. Unattached or switched off: nobody may start it."""
    path = link_file()
    if target not in TARGETS or not enabled:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"agent": target, "command": launcher(), "port": config.running_port}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def visible_programs() -> set[str]:
    """Programs with an open window (minimized counts, hidden in the tray does not)."""
    if sys.platform != "win32":
        return set()
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    pids: set[int] = set()

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(hwnd: int, _: int) -> bool:
        if user32.IsWindowVisible(ctypes.c_void_p(hwnd)) and user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd)):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
            pids.add(pid.value)
        return True

    user32.EnumWindows(each, 0)
    names = set()
    for pid in pids:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        buffer, size = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
        if kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buffer, ctypes.byref(size)):
            names.add(os.path.basename(buffer.value).lower())
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    return names


class Presence:
    """Is the app the character is attached to open now?"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pings: dict[int, tuple[str, bool, float]] = {}
        self._seen: tuple[float, set[str]] = (-1e9, set())

    def ping(self, agent: str, pid: int, visible: bool, gone: bool = False) -> None:
        with self._lock:
            if gone:
                self._pings.pop(pid, None)
            else:
                self._pings[pid] = agent, visible, time.monotonic()

    def _programs(self) -> set[str]:
        at, names = self._seen
        if time.monotonic() - at > 3:
            names = visible_programs()
            self._seen = time.monotonic(), names
        return names

    def bridged(self, agent: str) -> bool:
        """An MCP bridge of this app is connected."""
        now = time.monotonic()
        with self._lock:
            self._pings = {pid: p for pid, p in self._pings.items() if now - p[2] < PING_TTL}
            return any(a == agent for a, _, _ in self._pings.values())

    def alive(self, agent: str) -> bool:
        if agent not in TARGETS:
            return False
        if self.bridged(agent):
            with self._lock:
                if any(a == agent and visible for a, visible, _ in self._pings.values()):
                    return True
        return bool(self._programs() & set(TARGETS[agent].exes))


presence = Presence()


def state() -> dict[str, Any]:
    """For the desktop shell: may the character stay without the main window?"""
    from . import computer

    perms = computer.get_permissions()
    target = perms["target_mode"]
    attached = target in TARGETS
    return {
        "target": target,
        "target_name": TARGETS[target].name if attached else "AI Council",
        "attached": attached,
        "alive": attached and presence.alive(target),
        "bridged": attached and presence.bridged(target),
        "character": bool(perms["overlay_autostart"]),
    }
