"""Backend process of the desktop app: started by the Tauri shell, packaged with PyInstaller.

    council-sidecar                       serve; prints `AIC_READY {"url": ...}`; exits when stdin closes
    council-sidecar --mcp-bridge ...      stdio MCP bridge for desktop AI apps
    council-sidecar --pick-folder [dir]   OS folder dialog
"""

from __future__ import annotations

import json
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
    if mode == "--mcp-bridge":
        import mcp_bridge

        del sys.argv[1]
        mcp_bridge.main()
    elif mode == "--pick-folder":
        from backend.project_context import run_folder_dialog

        print(run_folder_dialog(*sys.argv[2:3]), end="")
    else:
        serve()


if __name__ == "__main__":
    main()
