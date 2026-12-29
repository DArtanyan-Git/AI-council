"""Which files the server may hand out, and where agent-made images may be imported from."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

from .. import config

# Folders where the CLIs save pictures they generate. Nothing outside them is ever imported.
AGENT_OUTPUT_DIRS = (".gemini", ".codex", ".claude")


def room_uploads(room_id: str) -> Path:
    """Upload folder of one room. Rejects ids such as '..' that would climb out of uploads/."""
    root = config.uploads_dir().resolve()
    target = (root / room_id).resolve()
    if target.parent != root:
        raise PermissionError("Недопустимый идентификатор комнаты")
    return target


def is_within(path: Path, root: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


def is_allowed_image(path: Path, room: dict[str, Any]) -> bool:
    """True only inside this room's project folder or this room's uploads."""
    project = room.get("project_dir") or ""
    if project and Path(project).is_dir() and is_within(path, Path(project)):
        return True
    return is_within(path, room_uploads(room["id"]))


def import_agent_image(path: Path, room_id: str) -> Path | None:
    """Copy a picture an agent generated in its own folder into the room's uploads."""
    source = path.resolve()
    if not any(is_within(source, Path.home() / d) for d in AGENT_OUTPUT_DIRS):
        return None
    folder = room_uploads(room_id)
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:8]
    target = folder / f"{source.stem[:32]}_{digest}{source.suffix.lower()}"
    try:
        shutil.copy2(source, target)
    except OSError:
        return None
    return target
