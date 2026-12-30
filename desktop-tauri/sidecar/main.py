"""Backend process of the desktop app: started by the Tauri shell, packaged with PyInstaller.

    council-sidecar                       serve. On Windows and macOS it owns the whole app: the window, the tray and the
                                          character are the shell desktop-ywon, the same as from the shortcut (run_app.py). It prints
                                          `AIC_READY {"shell": true}` and no longer needs Tauri. Elsewhere it prints
                                          `AIC_READY {"url": ...}` for the window of Tauri and exits when stdin closes
    council-sidecar --companion           only the character of an attached AI app (started by the MCP bridge)
    council-sidecar --mcp-bridge ...      stdio MCP bridge for desktop AI apps
    council-sidecar --pick-folder [dir]   OS folder dialog
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _free_port(preferred: int) -> int:
    """The usual port if it is free, otherwise any other: v1 or a second copy may be running."""
    for port in (preferred, 0):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return probe.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("Нет свободного порта")


def _running_port() -> int:
    """The port of AI Council that already works with the same data, or 0."""
    import run_app
    from backend import config

    for file in config.data_dir().glob("runtime-*.json"):
        port = file.stem.removeprefix("runtime-")
        if port.isdigit() and "version" in (run_app._server_health(int(port)) or {}):
            return int(port)
    return 0


def shown_by_running() -> bool:
    """A second start only shows the window of the first. Asked before the app is loaded: that alone takes seconds."""
    import run_app

    port = _running_port()
    return bool(port) and run_app._open_running(port)


def own_shell(companion: bool) -> None:
    import run_app
    from backend import config

    said = False

    def shown() -> None:
        nonlocal said
        if said:
            return
        said = True
        print('AIC_READY {"shell": true}', flush=True)
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # Tauri leaves now, and the pipe breaks

    sys.argv = [sys.argv[0], "--port", str(_running_port() or _free_port(config.DEFAULT_PORT)), *(["--companion"] if companion else [])]
    run_app.main(shown)
    shown()  # another copy was running: its window is on the screen


def serve() -> None:
    import uvicorn

    from backend import config, server

    port = _free_port(config.DEFAULT_PORT)

    class Server(uvicorn.Server):
        async def startup(self, sockets=None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                from backend import assistant_core, storage

                storage.init_db()
                url = f"http://127.0.0.1:{port}/auth/bootstrap?code={server.auth.issue_code()}"
                payload: dict[str, str] = {"url": url}
                if assistant_core.overlay.should_autostart_overlay():
                    widget = f"http://127.0.0.1:{port}/auth/bootstrap?code={server.auth.issue_code()}&next=/?widget=1"
                    assistant_core.overlay.overlay_manager.start(widget, port=port)
                print("AIC_READY " + json.dumps(payload), flush=True)

    instance = Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_config=None, access_log=False))

    def stop_with_parent() -> None:
        sys.stdin.buffer.read()  # returns when the shell exits, even if it crashed
        from backend import assistant_core

        assistant_core.overlay.overlay_manager.stop()
        instance.should_exit = True

    threading.Thread(target=stop_with_parent, daemon=True).start()
    config.write_runtime(port, server.auth.master_token)
    try:
        instance.run()
    finally:
        config.clear_runtime(port)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if "--data-dir" in sys.argv[:-1]:
        os.environ["AI_COUNCIL_DATA_DIR"] = sys.argv[sys.argv.index("--data-dir") + 1]
    if mode == "--mcp-bridge":
        import mcp_bridge

        del sys.argv[1]
        mcp_bridge.main()
    elif mode == "--pick-folder":
        from backend.project_context import run_folder_dialog

        print(run_folder_dialog(*sys.argv[2:3]), end="")
    elif mode != "--companion" and shown_by_running():
        print('AIC_READY {"shell": true}', flush=True)
    else:
        from backend.assistant_core import overlay

        if sys.platform in ("win32", "darwin") and overlay.overlay_manager.is_supported():
            own_shell(mode == "--companion")
        elif mode != "--companion":
            serve()


if __name__ == "__main__":
    main()
