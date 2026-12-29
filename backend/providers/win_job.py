"""Windows Job Object: every process started by a member stays in one group, whoever its parent was."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

EXTENDED_LIMITS = 9
KILL_ON_CLOSE = 0x2000
SET_QUOTA_AND_TERMINATE = 0x0101


class _Basic(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER), ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
    ]


class _Extended(ctypes.Structure):
    _fields_ = [
        ("Basic", _Basic), ("IoInfo", ctypes.c_ulonglong * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateJobObjectW.restype = _k32.OpenProcess.restype = wintypes.HANDLE
_k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
_k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]


class Job:
    def __init__(self, pid: int) -> None:
        self._handle = _k32.CreateJobObjectW(None, None)
        # Until release() the group also dies with this app, even if the app crashes.
        # No "breakaway" flag: with it, commands started through Node silently leave the group.
        self._limit(KILL_ON_CLOSE)
        process = _k32.OpenProcess(SET_QUOTA_AND_TERMINATE, False, pid)
        if process:  # otherwise the program has already finished
            _k32.AssignProcessToJobObject(self._handle, process)
            _k32.CloseHandle(process)

    def _limit(self, flags: int) -> None:
        info = _Extended()
        info.Basic.LimitFlags = flags
        _k32.SetInformationJobObject(self._handle, EXTENDED_LIMITS, ctypes.byref(info), ctypes.sizeof(info))

    def kill(self) -> None:
        _k32.TerminateJobObject(self._handle, 1)

    def release(self) -> None:
        """Let go without killing: a CLI may leave a shared background server for its next start."""
        self._limit(0)
        _k32.CloseHandle(self._handle)
