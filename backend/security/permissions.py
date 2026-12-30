"""Two-level folder permissions, revocation, and safety warnings (SPEC §7.2)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from .. import storage


def normalize_folder(path: str) -> str:
    if not path or not path.strip():
        return ""
    return os.path.normcase(str(Path(path).resolve()))


def is_inside_temp(path: str) -> bool:
    """True when `path` sits inside the OS temp folder (Codex workspace-write also allows %TEMP%, SPEC §7.2)."""
    if not path or not path.strip():
        return False
    try:
        target = Path(path).resolve()
        temp_roots = {Path(tempfile.gettempdir()).resolve()}
        for env_key in ("TEMP", "TMP", "TMPDIR"):
            if val := os.environ.get(env_key):
                temp_roots.add(Path(val).resolve())
        return any(target == root or target.is_relative_to(root) for root in temp_roots)
    except (OSError, ValueError):
        return False


def folder_warnings(path: str) -> list[str]:
    warnings: list[str] = []
    if is_inside_temp(path):
        warnings.append(
            "Папка находится внутри временного каталога (%TEMP%): режим Codex workspace-write "
            "разрешает запись и в соседние временные папки."
        )
    return warnings


def get_permission(path: str) -> dict[str, Any] | None:
    norm = normalize_folder(path)
    if not norm:
        return None
    with storage.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM folder_permissions WHERE path_normalized = ?", (norm,)
        ).fetchone()
    return _row_to_perm(row) if row else None


def _row_to_perm(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "path": row["path_normalized"],
        "trust_level": int(row["trust_level"]),
        "allow_remote_write": bool(row["allow_remote_write"]),
        "remember": bool(row["remember"]),
        "granted_at": row["granted_at"],
        "revoked_at": row["revoked_at"],
        "active": row["revoked_at"] is None,
        "warnings": folder_warnings(row["path_normalized"]),
    }


def list_permissions(include_revoked: bool = False) -> list[dict[str, Any]]:
    where = "" if include_revoked else "WHERE revoked_at IS NULL"
    with storage.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM folder_permissions {where} ORDER BY granted_at DESC"
        ).fetchall()
    return [_row_to_perm(r) for r in rows]


def grant(
    path: str,
    trust_level: int = 1,
    *,
    allow_remote_write: bool = False,
    remember: bool = True,
) -> dict[str, Any]:
    """Grant Level 1 (readonly) or Level 2 (read & edit) access to a project folder."""
    if trust_level not in (1, 2):
        raise ValueError("Уровень доступа может быть только 1 (Чтение) или 2 (Чтение и изменение).")
    norm = normalize_folder(path)
    if not norm:
        raise ValueError("Путь к папке не указан.")
    now = storage.utc_now()
    with storage.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO folder_permissions (path_normalized, trust_level, allow_remote_write, remember, granted_at, revoked_at)
            VALUES (?, ?, ?, ?, ?, NULL)
            ON CONFLICT(path_normalized) DO UPDATE SET
                trust_level = excluded.trust_level,
                allow_remote_write = excluded.allow_remote_write,
                remember = excluded.remember,
                granted_at = excluded.granted_at,
                revoked_at = NULL
            """,
            (norm, trust_level, int(allow_remote_write), int(remember), now),
        )
        if trust_level == 1:
            # Downgrade any rooms pointing to this folder back to readonly
            for r in conn.execute("SELECT id, project_dir FROM rooms WHERE access_mode = 'full'").fetchall():
                if normalize_folder(r["project_dir"]) == norm:
                    conn.execute("UPDATE rooms SET access_mode = 'readonly', yolo_mode = 0, updated_at = ? WHERE id = ?", (now, r["id"]))
        row = conn.execute("SELECT * FROM folder_permissions WHERE path_normalized = ?", (norm,)).fetchone()
    return _row_to_perm(row)


def revoke(path: str) -> bool:
    """Revoke access to one folder and immediately downgrade all rooms using it to readonly."""
    norm = normalize_folder(path)
    if not norm:
        return False
    now = storage.utc_now()
    with storage.get_conn() as conn:
        cur = conn.execute(
            "UPDATE folder_permissions SET trust_level = 1, allow_remote_write = 0, revoked_at = ? "
            "WHERE path_normalized = ? AND revoked_at IS NULL",
            (now, norm),
        )
        for r in conn.execute("SELECT id, project_dir FROM rooms WHERE access_mode = 'full' OR yolo_mode = 1").fetchall():
            if normalize_folder(r["project_dir"]) == norm:
                conn.execute(
                    "UPDATE rooms SET access_mode = 'readonly', yolo_mode = 0, updated_at = ? WHERE id = ?",
                    (now, r["id"]),
                )
        return cur.rowcount > 0


def revoke_all() -> int:
    """Revoke all folder write permissions and downgrade every room to readonly (SPEC §7.2)."""
    now = storage.utc_now()
    with storage.get_conn() as conn:
        cur = conn.execute(
            "UPDATE folder_permissions SET trust_level = 1, allow_remote_write = 0, revoked_at = ? WHERE revoked_at IS NULL",
            (now,),
        )
        conn.execute("UPDATE rooms SET access_mode = 'readonly', yolo_mode = 0, updated_at = ?", (now,))
        return cur.rowcount


def write_allowed_for_folder(path: str) -> bool:
    """True if the folder has an active Level 2 permission (or no folder is set)."""
    norm = normalize_folder(path)
    if not norm:
        return True
    perm = get_permission(norm)
    if perm is None:
        return False
    return perm["active"] and perm["trust_level"] == 2
