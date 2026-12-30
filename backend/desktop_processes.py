"""Which programs have a window on the screen (Windows). Light: the MCP bridge imports it on every start."""

from __future__ import annotations

import ctypes
import os
import sys

WIN = sys.platform == "win32"
SHELLS = {"cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "wsl.exe", "windowsterminal.exe", "conhost.exe", "openconsole.exe"}


def window_pids() -> set[int]:
    """Owners of the open windows: a minimized one counts, one hidden in the tray does not."""
    if not WIN:
        return set()
    user32 = ctypes.windll.user32
    pids: set[int] = set()

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(hwnd: int, _: int) -> bool:
        if user32.IsWindowVisible(ctypes.c_void_p(hwnd)) and user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd)):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
            pids.add(pid.value)
        return True

    user32.EnumWindows(each, 0)
    return pids


class _Entry(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_ulong), ("usage", ctypes.c_ulong), ("pid", ctypes.c_ulong), ("heap", ctypes.c_size_t), ("module", ctypes.c_ulong),
        ("threads", ctypes.c_ulong), ("parent", ctypes.c_ulong), ("priority", ctypes.c_long), ("flags", ctypes.c_ulong), ("name", ctypes.c_wchar * 260),
    ]


def processes() -> dict[int, tuple[int, str]]:
    """pid -> (parent, name of the program in lower case)."""
    if not WIN:
        return {}
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snapshot = ctypes.c_void_p(kernel32.CreateToolhelp32Snapshot(2, 0))
    entry = _Entry()
    entry.size = ctypes.sizeof(entry)
    found: dict[int, tuple[int, str]] = {}
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        found[entry.pid] = entry.parent, entry.name.lower()
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return found


def visible_programs() -> set[str]:
    table = processes()
    return {table[pid][1] for pid in window_pids() if pid in table}


def host_visible() -> bool:
    """Is the program that has started this process open on the screen? A program in a terminal is as visible as the terminal."""
    if not WIN:
        return True
    table, windows = processes(), window_pids()
    pid, seen = table.get(os.getpid(), (0, ""))[0], set()
    while pid in table and pid not in seen:
        seen.add(pid)
        parent, name = table[pid]
        if name == "explorer.exe":  # it has started everything, and its windows are always there
            return False
        if pid in windows or name in SHELLS:
            return True
        pid = parent
    return False
