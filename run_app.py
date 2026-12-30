"""AI Council Windows Desktop Launcher — starts the local server and opens a standalone desktop window."""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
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
sys.path.insert(0, str(APP_ROOT))

from backend import config  # noqa: E402

LOG_FILE = config.logs_dir() / "launcher.log"
PORT = config.DEFAULT_PORT


def _setup_streams() -> None:
    """Under pythonw.exe on Windows, sys.stdout/sys.stderr are None, which crashes uvicorn logging."""
    if sys.stdout is None or sys.stderr is None:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.is_file() and LOG_FILE.stat().st_size > 1_000_000:
            os.replace(LOG_FILE, LOG_FILE.with_suffix(".old.log"))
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


def _server_health(port: int = PORT) -> dict | None:
    """Health response of whatever AI Council server listens on the port, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data if isinstance(data, dict) and data.get("app") == config.APP_NAME else None
    except (OSError, ValueError):
        return None


def _window_url(port: int) -> str:
    """Trade the server's local token for a one-time link that signs the window in."""
    base = f"http://127.0.0.1:{port}"
    req = urllib.request.Request(
        f"{base}/api/auth/bootstrap-code",
        method="POST",
        headers={"Authorization": f"Bearer {config.read_runtime(port).get('token', '')}"},
    )
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        return f"{base}/auth/bootstrap?code={json.loads(resp.read().decode('utf-8'))['code']}"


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

    profile_dir = config.data_dir() / "app_window_profile"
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

    parser = argparse.ArgumentParser(description="AI Council Windows Desktop App")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--server-only", action="store_true", help="Run only the backend HTTP/WS server without opening a window.")
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}"
    health = _server_health(args.port)
    if health is not None and "version" not in health:
        _show_error_box(
            "AI Council",
            f"На порту {args.port} уже работает AI Council v1. Закройте его окно и запустите приложение снова.",
        )
        return

    import uvicorn

    from backend import server
    from backend.security.vault import MaskingFilter

    if args.server_only:
        if health is not None:
            print(f"AI Council уже запущен на {url}", file=sys.stderr)
            return
        logging.getLogger("uvicorn.access").addFilter(MaskingFilter())
        config.write_runtime(args.port, server.auth.master_token)
        try:
            uvicorn.run(server.app, host="127.0.0.1", port=args.port, log_level="info")
        finally:
            config.clear_runtime(args.port)
        return

    already_running = health is not None
    server_instance: uvicorn.Server | None = None
    server_error: list[str] = []

    if not already_running:
        config.write_runtime(args.port, server.auth.master_token)
        uv_config = uvicorn.Config(
            server.app,
            host="127.0.0.1",
            port=args.port,
            log_config=None,
            access_log=False,
        )
        server_instance = uvicorn.Server(uv_config)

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
            if _server_health(args.port) is not None:
                started = True
                break
            time.sleep(0.15)

        if not started:
            details = server_error[0] if server_error else f"Сервер не ответил на {url}. Подробности в {LOG_FILE}"
            _show_error_box("AI Council — Ошибка запуска", details[:1200])
            config.clear_runtime(args.port)
            return

    try:
        window_url = _window_url(args.port)
    except (OSError, ValueError, KeyError) as exc:
        _show_error_box("AI Council — Ошибка запуска", f"Не удалось войти в локальный сервер {url}: {exc}")
        return

    # Unified 3D Ywon desktop overlay autostart (same setting as cli.py and desktop-tauri)
    from backend import assistant_core, storage as _storage

    _storage.init_db()
    # A second launcher only opens the panel. The running server owns its desktop assistant.
    if not already_running and assistant_core.overlay.should_autostart_overlay():
        try:
            w_url = _window_url(args.port) + "&next=/?widget=1"
            assistant_core.overlay.overlay_manager.start(w_url, port=args.port)
        except Exception:
            pass

    proc = _launch_desktop_window(window_url)
    if proc is not None and server_instance is not None:
        try:
            proc.wait()
            # Keep the assistant and its server alive after closing the main window.
            while assistant_core.overlay.overlay_manager.is_running():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            assistant_core.overlay.overlay_manager.stop()
            server_instance.should_exit = True
            time.sleep(0.3)
            config.clear_runtime(args.port)
    elif server_instance is not None:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            server_instance.should_exit = True
            config.clear_runtime(args.port)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        _setup_streams()
        err = traceback.format_exc()
        print(err, file=sys.stderr, flush=True)
        _show_error_box("AI Council — Ошибка запуска", err[:1200])
