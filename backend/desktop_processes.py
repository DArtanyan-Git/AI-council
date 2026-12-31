"""Which programs have a window on the screen (Windows and macOS). Light: the MCP bridge imports it on every start."""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys

WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
SHELLS = {"cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "wsl.exe", "windowsterminal.exe", "conhost.exe", "openconsole.exe"}


def window_pids() -> set[int]:
    """Owners of the open windows: a minimized one counts, one hidden in the tray does not."""
    if MAC:
        return _mac_window_pids()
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


def _mac_window_pids() -> set[int]:
    """Without any permission. Windows on the other desktops and minimized ones count, menus and panels (other layers) do not."""
    frameworks = "/System/Library/Frameworks/"
    cf = ctypes.CDLL(frameworks + "CoreFoundation.framework/CoreFoundation")
    cg = ctypes.CDLL(frameworks + "CoreGraphics.framework/CoreGraphics")
    pointer = ctypes.c_void_p
    cg.CGWindowListCopyWindowInfo.restype, cg.CGWindowListCopyWindowInfo.argtypes = pointer, [ctypes.c_uint32, ctypes.c_uint32]
    cg.CGRectMakeWithDictionaryRepresentation.restype, cg.CGRectMakeWithDictionaryRepresentation.argtypes = ctypes.c_bool, [pointer, pointer]
    cf.CFArrayGetCount.restype, cf.CFArrayGetCount.argtypes = ctypes.c_long, [pointer]
    cf.CFArrayGetValueAtIndex.restype, cf.CFArrayGetValueAtIndex.argtypes = pointer, [pointer, ctypes.c_long]
    cf.CFDictionaryGetValue.restype, cf.CFDictionaryGetValue.argtypes = pointer, [pointer, pointer]
    cf.CFNumberGetValue.restype, cf.CFNumberGetValue.argtypes = ctypes.c_bool, [pointer, ctypes.c_long, pointer]
    cf.CFRelease.argtypes = [pointer]
    keys = {name: pointer.in_dll(cg, "kCGWindow" + name) for name in ("OwnerPID", "Layer", "Bounds")}

    def number(window: int, key: str) -> int:
        value, found = ctypes.c_int32(-1), cf.CFDictionaryGetValue(window, keys[key])
        if found:
            cf.CFNumberGetValue(found, 3, ctypes.byref(value))  # kCFNumberSInt32Type
        return value.value

    windows = cg.CGWindowListCopyWindowInfo(16, 0)  # all windows but the desktop
    if not windows:
        return set()
    try:
        pids: set[int] = set()
        for i in range(cf.CFArrayGetCount(windows)):
            window = cf.CFArrayGetValueAtIndex(windows, i)
            rect, place = (ctypes.c_double * 4)(), cf.CFDictionaryGetValue(window, keys["Bounds"])
            if number(window, "Layer") == 0 and place and cg.CGRectMakeWithDictionaryRepresentation(place, rect) and rect[2] > 200 and rect[3] > 150:
                pids.add(number(window, "OwnerPID"))
        return pids
    finally:
        cf.CFRelease(windows)


def mac_name(path: str) -> str:
    """"/Applications/Visual Studio Code.app/Contents/MacOS/Electron" is "visual studio code"."""
    app = re.search(r"([^/]+)\.app/", path)
    return (app[1] if app else path.rsplit("/", 1)[-1]).strip().lower()


def _mac_processes() -> dict[int, tuple[int, str]]:
    try:
        lines = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, errors="replace", timeout=5).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return {}
    rows = [line.split(None, 2) for line in lines]
    return {int(r[0]): (int(r[1]), mac_name(r[2])) for r in rows if len(r) == 3 and r[0].isdigit() and r[1].isdigit()}


class _Entry(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_ulong), ("usage", ctypes.c_ulong), ("pid", ctypes.c_ulong), ("heap", ctypes.c_size_t), ("module", ctypes.c_ulong),
        ("threads", ctypes.c_ulong), ("parent", ctypes.c_ulong), ("priority", ctypes.c_long), ("flags", ctypes.c_ulong), ("name", ctypes.c_wchar * 260),
    ]


def processes() -> dict[int, tuple[int, str]]:
    """pid -> (parent, name of the program in lower case)."""
    if MAC:
        return _mac_processes()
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


def host_visible(process: int = 0, table: dict[int, tuple[int, str]] | None = None, windows: set[int] | None = None) -> bool:
    """Is the program that has started the process (this one by default) open on the screen? A program in a terminal is as visible
    as the terminal. A process that is gone has nobody."""
    if not WIN and not MAC:
        return True
    table, windows = processes() if table is None else table, window_pids() if windows is None else windows
    pid, seen = table.get(process or os.getpid(), (0, ""))[0], set()
    while pid in table and pid not in seen:
        seen.add(pid)
        parent, name = table[pid]
        if name == "explorer.exe":  # it has started everything, and its windows are always there
            return False
        # The terminal of a Mac is found by its window. Only tmux stands between the two
        if pid in windows or name in (SHELLS if WIN else {"tmux"}):
            return True
        pid = parent
    return False
