"""Native always-on-top transparent desktop overlay window for the 3D Ywon Screen Assistant.

Runs in an isolated child process (`python -m backend.assistant_core.overlay --url ...`) using pywebview
(Edge WebView2 on Windows, WKWebView on macOS) so the 3D Ywon character / Arc Reactor stays floating on top
of the user's desktop even when the main AI Council window or browser is minimized.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any

# ---------- Parent-side Process Manager ----------


class OverlayManager:
    def __init__(self) -> None:
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._last_error: str = ""

    @staticmethod
    def is_supported() -> bool:
        return bool(importlib.util.find_spec("webview"))

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def status(self) -> dict[str, Any]:
        return {
            "supported": self.is_supported(),
            "running": self.is_running(),
            "error": self._last_error,
        }

    def start(self, bootstrap_url: str, main_url: str = "") -> dict[str, Any]:
        if not self.is_supported():
            self._last_error = "pywebview не установлен в текущем окружении Python"
            return {"ok": False, **self.status()}
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return {"ok": True, "already_running": True, **self.status()}
            self._last_error = ""
            cmd = [
                sys.executable,
                "-m",
                "backend.assistant_core.overlay",
                "--url",
                bootstrap_url,
            ]
            if main_url:
                cmd.extend(["--main-url", main_url])
            kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.PIPE,
                "text": True,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self._proc = subprocess.Popen(cmd, **kwargs)
            except Exception as exc:
                self._last_error = str(exc)
                self._proc = None
                return {"ok": False, **self.status()}
        return {"ok": True, **self.status()}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return {"ok": True, **self.status()}


overlay_manager = OverlayManager()


# ---------- Child-process Transparent Overlay Window ----------


def _win32_setup_window(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_LAYERED = 0x00080000
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_TOOLWINDOW | WS_EX_LAYERED) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        # Keep strictly always on top
        HWND_TOPMOST = -1
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_FRAMECHANGED = 0x0020
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_FRAMECHANGED)
    except Exception:
        pass


def _win32_set_click_through(hwnd: int, transparent: bool) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_LAYERED = 0x00080000
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_LAYERED
        if transparent:
            ex |= WS_EX_TRANSPARENT
        else:
            ex &= ~WS_EX_TRANSPARENT
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
    except Exception:
        pass


def _win32_find_hwnd_by_title(title: str) -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(ctypes.windll.user32.FindWindowW(None, title) or 0)
    except Exception:
        return 0


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _win32_cursor_and_rect(hwnd: int) -> tuple[int, int, int, int, int, int] | None:
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        user32 = ctypes.windll.user32
        pt = _POINT()
        rc = _RECT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        return (pt.x, pt.y, rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top)
    except Exception:
        return None


def _screen_size() -> tuple[int, int]:
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
        except Exception:
            pass
    return 1920, 1080


class _OverlayJsApi:
    def __init__(self, main_url: str) -> None:
        self.win: Any = None
        self.hwnd: int = 0
        self.main_url = main_url
        self._click_through = False

    def move_by(self, dx: float, dy: float) -> bool:
        if not self.win:
            return False
        try:
            nx = int(self.win.x + dx)
            ny = int(self.win.y + dy)
            self.win.move(nx, ny)
            return True
        except Exception:
            return False

    def move_to(self, x: float, y: float) -> bool:
        if not self.win:
            return False
        try:
            self.win.move(int(x), int(y))
            return True
        except Exception:
            return False

    def set_size(self, w: int, h: int) -> bool:
        if not self.win:
            return False
        try:
            self.win.resize(int(w), int(h))
            return True
        except Exception:
            return False

    def set_click_through(self, enabled: bool) -> bool:
        flag = bool(enabled)
        if flag == self._click_through:
            return True
        self._click_through = flag
        _win32_set_click_through(self.hwnd, flag)
        return True

    def open_main(self) -> bool:
        if self.main_url:
            import webbrowser

            webbrowser.open(self.main_url)
            return True
        return False

    def close_overlay(self) -> bool:
        if self.win:
            try:
                self.win.destroy()
            except Exception:
                pass
        return True


def _run_overlay_process(url: str, main_url: str) -> int:
    import webview

    title = "Ywon Screen Assistant"
    sw, sh = _screen_size()
    win_w, win_h = 540, 420
    start_x = max(16, sw - win_w - 20)
    start_y = max(40, sh - win_h - 64)

    api = _OverlayJsApi(main_url)
    win = webview.create_window(
        title=title,
        url=url,
        width=win_w,
        height=win_h,
        x=start_x,
        y=start_y,
        frameless=True,
        transparent=True,
        on_top=True,
        shadow=False,
        easy_drag=False,
        resizable=False,
        background_color="#000000",
        js_api=api,
    )
    api.win = win
    stop_flag = threading.Event()

    def _on_loaded() -> None:
        # Resolve HWND and apply toolwindow + topmost style
        for _ in range(20):
            hwnd = _win32_find_hwnd_by_title(title)
            if hwnd:
                api.hwnd = hwnd
                _win32_setup_window(hwnd)
                break
            time.sleep(0.1)

        # Global desktop cursor gaze & click-through loop (like ywon-widget main loop)
        def _cursor_loop() -> None:
            while not stop_flag.is_set():
                info = _win32_cursor_and_rect(api.hwnd)
                if info and api.win:
                    cx, cy, wx, wy, ww, wh = info
                    try:
                        api.win.evaluate_js(
                            f"window.__ywonDesktopCursor && window.__ywonDesktopCursor({cx},{cy},{wx},{wy},{ww},{wh})"
                        )
                    except Exception:
                        pass
                time.sleep(0.045)

        threading.Thread(target=_cursor_loop, daemon=True).start()

    def _on_closed() -> None:
        stop_flag.set()

    win.events.loaded += _on_loaded
    win.events.closed += _on_closed
    webview.start(debug=False)
    stop_flag.set()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ywon transparent always-on-top desktop overlay")
    parser.add_argument("--url", required=True)
    parser.add_argument("--main-url", default="")
    args = parser.parse_args(argv)
    return _run_overlay_process(args.url, args.main_url)


if __name__ == "__main__":
    raise SystemExit(main())
