"""AI Council Desktop Launcher — starts the local server and opens a standalone desktop window."""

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
from typing import Callable

APP_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_ROOT))

if "--data-dir" in sys.argv[:-1]:  # the bridge of an AI app starts the character without the environment of the first start
    os.environ["AI_COUNCIL_DATA_DIR"] = sys.argv[sys.argv.index("--data-dir") + 1]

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
    if sys.platform == "darwin":
        script = "on run argv\ndisplay alert (item 1 of argv) message (item 2 of argv) as critical\nend run"
        subprocess.run(["/usr/bin/osascript", "-e", script, title, msg], check=False, capture_output=True)
        return
    try:
        ctypes.windll.user32.MessageBoxW(0, msg, title, 0x10)
    except Exception:
        pass


def _server_health(port: int = PORT, patience: float = 20) -> dict | None:
    """Health response of whatever AI Council server listens on the port, or None.

    A server that is still loading may be silent for a second or more. While its process lives, the answer is worth the
    wait: otherwise a second start would bring up a copy with the same data."""
    from backend import desktop_processes

    deadline = time.monotonic() + patience
    while True:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) and data.get("app") == config.APP_NAME else None
        except (OSError, ValueError):
            pass
        if time.monotonic() > deadline or config.read_runtime(port).get("pid") not in desktop_processes.processes():
            return None
        time.sleep(0.2)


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


def _open_running(port: int) -> bool:
    """Ask the running shell to show its window. False: there is no shell, a browser window has to do."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/desktop/open",
        method="POST",
        headers={"Authorization": f"Bearer {config.read_runtime(port).get('token', '')}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            return bool(json.loads(resp.read().decode("utf-8")).get("shell"))
    except (OSError, ValueError):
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


def _first_window_place() -> list[str]:
    """A moderate window in the middle of the screen."""
    try:
        area = (ctypes.c_long * 4)()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, area, 0)  # SPI_GETWORKAREA
        left, top, right, bottom = area
    except AttributeError:
        return ["--window-size=1200,800"]
    width, height = min(1280, int((right - left) * 0.8)), min(840, int((bottom - top) * 0.86))
    return [f"--window-size={width},{height}", f"--window-position={left + (right - left - width) // 2},{top + (bottom - top - height) // 2}"]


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
        "--no-first-run",
        "--no-default-browser-check",
    ]
    # Chrome itself remembers where the window was and whether it was maximized. Only the first start is ours to place.
    if not (profile_dir / "Default" / "Preferences").is_file():
        args += _first_window_place()
    return subprocess.Popen(args)


def main(shown: Callable[[], None] = lambda: None) -> None:
    """`shown` is called when there is something on the screen: the installed app closes its splash then."""
    _setup_streams()
    os.chdir(str(APP_ROOT))

    parser = argparse.ArgumentParser(description="AI Council Desktop App")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--server-only", action="store_true", help="Run only the backend HTTP/WS server without opening a window.")
    parser.add_argument("--companion", action="store_true", help="Only the character for the AI app it is attached to, without the main window.")
    parser.add_argument("--data-dir", default="", help="Folder of the data (the same as AI_COUNCIL_DATA_DIR).")
    parser.add_argument("--browser", action="store_true", help="Open the main window in Chrome or Edge instead of the desktop shell.")
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}"
    health = _server_health(args.port)
    if health is not None and "version" not in health:
        if not args.companion:
            _show_error_box(
                "AI Council",
                f"На порту {args.port} уже работает AI Council v1. Закройте его окно и запустите приложение снова.",
            )
        return
    if health is not None and args.companion:
        return  # the character is already here, or the user has the app open without it

    if health is not None and not args.server_only:  # a second launcher only shows the window of the first
        if args.browser or not _open_running(args.port):
            try:
                _launch_desktop_window(_window_url(args.port))
            except (OSError, ValueError, KeyError) as exc:
                _show_error_box("AI Council — Ошибка запуска", f"Не удалось войти в локальный сервер {url}: {exc}")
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

    from backend import storage
    from backend.assistant_core import overlay

    shell = overlay.overlay_manager
    if args.companion and not shell.is_supported():
        return

    config.write_runtime(args.port, server.auth.master_token)
    instance = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=args.port, log_config=None, access_log=False))
    server_error: list[str] = []

    def _serve() -> None:
        try:
            instance.run()
        except BaseException:  # uvicorn leaves with SystemExit when the port is taken
            server_error.append(traceback.format_exc())
            print(server_error[-1], file=sys.stderr, flush=True)

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not instance.started and not server_error and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not instance.started:
        details = server_error[0] if server_error else f"Сервер не ответил на {url}. Подробности в {LOG_FILE}"
        if not args.companion:
            _show_error_box("AI Council — Ошибка запуска", details[:1200])
        config.clear_runtime(args.port)
        return

    try:
        storage.init_db()
        if shell.is_supported() and not args.browser:
            started = time.monotonic()
            shell.start(_window_url(args.port) + "&next=/?widget=1", port=args.port,
                        mode="companion" if args.companion else "app", character=overlay.should_autostart_overlay())
            active = config.data_dir() / "youWon" / "active"
            waiting = True
            while shell.is_running():
                if waiting and active.is_file():
                    waiting = False
                    shown()
                time.sleep(0.3)
            # The shell left at once: this computer cannot run it, so the window opens in the browser as before
            if args.companion or not shell.status()["error"] or time.monotonic() - started > 20:
                return
        window = _launch_desktop_window(_window_url(args.port))
        shown()
        while window.poll() is None if window else True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError) as exc:
        _show_error_box("AI Council — Ошибка запуска", f"Не удалось войти в локальный сервер {url}: {exc}")
    finally:
        shell.stop()
        instance.should_exit = True
        thread.join(timeout=8)
        config.clear_runtime(args.port)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        _setup_streams()
        err = traceback.format_exc()
        print(err, file=sys.stderr, flush=True)
        _show_error_box("AI Council — Ошибка запуска", err[:1200])
