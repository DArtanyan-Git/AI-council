"""OS-specific data locations (SPEC §3.3). Stdlib only: mcp_bridge.py imports this module too."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tarfile
from pathlib import Path
from typing import Any

APP_NAME = "AI Council"
APP_VERSION = "2.0.0"
APP_ROOT = Path(__file__).resolve().parent.parent
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", APP_ROOT))
DEFAULT_PORT = 4317


def data_dir() -> Path:
    """Resolve <DATA_DIR>. AI_COUNCIL_DATA_DIR overrides it for tests and portable mode."""
    override = os.environ.get("AI_COUNCIL_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "ai-council"


def shell_root() -> Path:
    """The folder with desktop-ywon, characters and assets. In the Mac app they travel as one archive: Electron.app is full of
    links and signatures that a copy into another bundle breaks. The first start of a version unpacks it."""
    archive = next(RESOURCE_ROOT.glob("shell-*.tar"), None)
    if archive is None:
        return RESOURCE_ROOT
    place = data_dir() / "runtime" / archive.stem
    if not place.is_dir():
        place.parent.mkdir(parents=True, exist_ok=True)
        draft = place.with_name(f"{place.name}.{os.getpid()}")
        with tarfile.open(archive) as tar:
            tar.extractall(draft, filter="tar")
        try:
            draft.rename(place)
        except OSError:  # another start was faster
            if not place.is_dir():
                raise
        for other in place.parent.iterdir():
            if other != place:
                shutil.rmtree(other, ignore_errors=True)
    return place


def db_path() -> Path:
    return data_dir() / "council.db"


def uploads_dir() -> Path:
    return data_dir() / "uploads"


def logs_dir() -> Path:
    return data_dir() / "logs"


def legacy_data_dir() -> Path:
    """Where v1 kept its data. Only ever read from, never written to or deleted."""
    override = os.environ.get("AI_COUNCIL_LEGACY_DIR", "").strip()
    return Path(override) if override else APP_ROOT / "data"


# ---------- Runtime file: how local helpers (launcher, MCP bridge) find and authenticate to the server ----------

def runtime_file(port: int) -> Path:
    return data_dir() / f"runtime-{port}.json"


running_port = DEFAULT_PORT  # where this process listens, for the helpers it starts itself


def write_runtime(port: int, token: str) -> Path:
    global running_port
    running_port = port
    path = runtime_file(port)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"port": port, "pid": os.getpid(), "token": token}, fh)
    os.replace(tmp, path)
    return path


def read_runtime(port: int) -> dict[str, Any]:
    try:
        data = json.loads(runtime_file(port).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def clear_runtime(port: int) -> None:
    """Remove the runtime file, but only if this process wrote it."""
    if read_runtime(port).get("pid") == os.getpid():
        runtime_file(port).unlink(missing_ok=True)
