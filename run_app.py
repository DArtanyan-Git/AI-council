"""AI Council Windows Desktop Launcher — starts the local server and opens a standalone desktop window."""

from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
DATA_DIR = APP_ROOT / "data"
LOG_FILE = DATA_DIR / "launcher.log"
PORT = 4317


def _setup_streams() -> None:
    """Under pythonw.exe on Windows, sys.stdout/sys.stderr are None, which crashes uvicorn logging."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log_fh = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fh
        if sys.stderr is None:
            sys.stderr = log_fh


def _show_error_box(title: str, msg: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, msg, title, 0x10)
    except Exception:
        pass


def _is_server_running(port: int = PORT) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def _find_chromium_browser() -> str:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return ""


def _launch_desktop_window(url: str) -> subprocess.Popen[bytes] | None:
    browser = _find_chromium_browser()
    if not browser:
        webbrowser.open(url)
        return None

    profile_dir = DATA_DIR / "app_window_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    args = [
        browser,
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--window-size=1420,900",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    return subprocess.Popen(args)


def main() -> None:
    _setup_streams()
    os.chdir(str(APP_ROOT))
    if str(APP_ROOT) not in sys.path:
        sys.path.insert(0, str(APP_ROOT))

    import uvicorn

    parser = argparse.ArgumentParser(description="AI Council Windows Desktop App")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--server-only", action="store_true", help="Run only the backend HTTP/WS server without opening a window.")
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}"

    if args.server_only:
        uvicorn.run("backend.server:app", host="127.0.0.1", port=args.port, log_level="info")
        return

    already_running = _is_server_running(args.port)
    server_instance: uvicorn.Server | None = None
    server_error: list[str] = []

    if not already_running:
        config = uvicorn.Config(
            "backend.server:app",
            host="127.0.0.1",
            port=args.port,
            log_config=None,
            access_log=False,
        )
        server_instance = uvicorn.Server(config)

        def _serve() -> None:
            try:
                server_instance.run()
            except Exception:
                err = traceback.format_exc()
                server_error.append(err)
                print(err, file=sys.stderr, flush=True)

        t = threading.Thread(target=_serve, daemon=True)
        t.start()

        started = False
        for _ in range(60):
            if server_error:
                break
            if _is_server_running(args.port):
                started = True
                break
            time.sleep(0.15)

        if not started:
            details = server_error[0] if server_error else f"Сервер не ответил на {url}. Подробности в {LOG_FILE}"
            _show_error_box("AI Council — Ошибка запуска", details[:1200])
            return

    proc = _launch_desktop_window(url)
    if proc is not None and server_instance is not None:
        try:
            proc.wait()
        except KeyboardInterrupt:
            pass
        finally:
            server_instance.should_exit = True
            time.sleep(0.3)
    elif server_instance is not None:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            server_instance.should_exit = True


if __name__ == "__main__":
    try:
        main()
    except Exception:
        _setup_streams()
        err = traceback.format_exc()
        print(err, file=sys.stderr, flush=True)
        _show_error_box("AI Council — Ошибка запуска", err[:1200])
