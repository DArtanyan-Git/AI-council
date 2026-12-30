"""Cross-platform CLI entry point for `uvx ai-council` / `ai-council --web` (SPEC §3.2, §13)."""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
import webbrowser

from . import config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-council",
        description="AI Council 2.0 — Your personal board of AI experts.",
    )
    parser.add_argument("--port", type=int, default=config.DEFAULT_PORT, help=f"Local HTTP port (default: {config.DEFAULT_PORT})")
    parser.add_argument("--web", action="store_true", help="Open AI Council in the default web browser (default mode).")
    parser.add_argument("--server-only", action="store_true", help="Run the local HTTP/WS server without opening a browser.")
    parser.add_argument("--no-browser", action="store_true", help="Alias for --server-only.")
    parser.add_argument("--no-widget", action="store_true", help="Do not auto-launch the 3D Ywon desktop overlay window.")
    parser.add_argument("--version", action="version", version=f"{config.APP_NAME} {config.APP_VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    import uvicorn

    from . import server
    from .security.vault import MaskingFilter

    logging.getLogger("uvicorn.access").addFilter(MaskingFilter())
    port = int(args.port)
    config.write_runtime(port, server.auth.master_token)

    open_browser = not (args.server_only or args.no_browser)
    if open_browser:
        code = server.auth.issue_code()
        url = f"http://127.0.0.1:{port}/auth/bootstrap?code={code}"

        # Also auto-start the always-on-top transparent 3D Ywon desktop overlay if enabled
        from . import assistant_core, storage

        storage.init_db()
        perms = assistant_core.computer.get_permissions()
        auto_widget = (
            not args.no_widget
            and bool(perms.get("overlay_autostart", True))
            and assistant_core.overlay.overlay_manager.is_supported()
        )
        widget_url = ""
        main_reopen_url = ""
        if auto_widget:
            wcode = server.auth.issue_code()
            mcode = server.auth.issue_code()
            widget_url = f"http://127.0.0.1:{port}/auth/bootstrap?code={wcode}&next=/?widget=1"
            main_reopen_url = f"http://127.0.0.1:{port}/auth/bootstrap?code={mcode}"

        def _open_later() -> None:
            time.sleep(0.85)
            webbrowser.open(url)
            if auto_widget and widget_url:
                time.sleep(0.4)
                assistant_core.overlay.overlay_manager.start(widget_url, main_url=main_reopen_url)

        threading.Thread(target=_open_later, daemon=True).start()
        print(f"AI Council {config.APP_VERSION} -> http://127.0.0.1:{port}/ (opening browser...)", flush=True)
    else:
        print(f"AI Council {config.APP_VERSION} listening on http://127.0.0.1:{port}/", flush=True)

    try:
        uvicorn.run(server.app, host="127.0.0.1", port=port, log_level="info")
    finally:
        config.clear_runtime(port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
