"""Snapshots of a project folder in a separate git repository (SPEC §7.3). The project's own .git is never touched.

A snapshot is a git tree: taken before and after a turn, two of them give everything the turn has changed, commands
included. Secrets, files ignored by the project and large files are left out.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from .. import config, project_context

SKIPPED_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".next", ".nuxt", ".turbo", ".cache", ".gradle", ".idea", ".vs",
}
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 20_000
MAX_TOTAL_BYTES = 500 * 1024 * 1024
NO_GIT = "Нужен Git: без него нельзя сделать снимок папки и показать правки. Установите его с git-scm.com."
_locks: dict[str, threading.Lock] = {}


class SnapshotError(RuntimeError):
    """Text for the user."""


def find_git() -> str:
    return shutil.which("git") or ""


class Snapshots:
    def __init__(self, project_dir: str) -> None:
        self.root = Path(project_dir).resolve()
        key = hashlib.sha256(os.path.normcase(str(self.root)).encode()).hexdigest()[:20]
        self.git_dir = config.data_dir() / "snapshots" / key / ".git"
        self._lock = _locks.setdefault(key, threading.Lock())  # two rooms may work in one folder

    def _git(self, *args: str, data: bytes | None = None) -> bytes:
        exe = find_git()
        if not exe:
            raise SnapshotError(NO_GIT)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env |= {
            "GIT_DIR": str(self.git_dir), "GIT_WORK_TREE": str(self.root), "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C",
        }
        # The user's own git settings could change line endings or call other programs
        done = subprocess.run(
            [exe, "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "core.quotepath=false", "-c", "core.longpaths=true",
             "-c", "core.filemode=false", "-c", "gc.auto=0", *args],
            cwd=self.root, env=env, capture_output=True, timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            **({"input": data} if data is not None else {"stdin": subprocess.DEVNULL}),
        )
        if done.returncode != 0:
            raise SnapshotError(done.stderr.decode("utf-8", "replace").strip()[:600] or f"git {args[0]}: код {done.returncode}")
        return done.stdout

    def _files(self) -> list[str]:
        hidden = project_context.hidden_from_models(str(self.root))
        found: list[str] = []
        total = 0
        for folder, dirs, names in os.walk(self.root):
            here = Path(folder)
            dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS and not hidden(here / d)]
            for name in names:
                path = here / name
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                if size > MAX_FILE_BYTES or hidden(path):
                    continue
                total += size
                found.append(path.relative_to(self.root).as_posix())
                if len(found) > MAX_FILES or total > MAX_TOTAL_BYTES:
                    raise SnapshotError(
                        f"папка слишком большая для снимка (больше {MAX_FILES} файлов или {MAX_TOTAL_BYTES // 2**20} МБ). "
                        "Выберите папку поменьше или исключите лишнее в .gitignore."
                    )
        return found

    def take(self) -> str:
        """Store the current state of the folder and return the id of its tree."""
        if not self.root.is_dir():
            raise SnapshotError("папки проекта нет")
        with self._lock:
            if not (self.git_dir / "HEAD").is_file():
                self.git_dir.mkdir(parents=True, exist_ok=True)
                self._git("init", "-q")
            files = self._files()
            known = self._git("ls-files", "-z").decode("utf-8", "surrogateescape").split("\0")
            try:
                self._index({*files, *known} - {""})
            except SnapshotError:  # one file held by another program must not spoil the whole snapshot
                self._index({f for f in {*files, *known} - {""} if self._readable(f)})
            return self._git("write-tree").decode().strip()

    def _index(self, files: set[str]) -> None:
        self._git("update-index", "-z", "--add", "--remove", "--stdin", data="\0".join(sorted(files)).encode("utf-8", "surrogateescape"))

    def _readable(self, rel: str) -> bool:
        path = self.root / rel
        try:
            with open(path, "rb"):
                return True
        except FileNotFoundError:
            return True  # it is gone, and git has to know that
        except OSError:
            return False

    def changes(self, before: str, after: str) -> list[dict[str, Any]]:
        """Changed files: path, status (A, M, D) and the numbers of added and removed lines, None for binary ones."""
        if before == after:
            return []
        names = self._git("diff-tree", "-r", "-z", "--no-renames", "--name-status", before, after).decode("utf-8", "replace").split("\0")
        status = dict(zip(names[1::2], names[::2]))
        out = []
        for line in self._git("diff-tree", "-r", "-z", "--no-renames", "--numstat", before, after).decode("utf-8", "replace").split("\0"):
            if line:
                added, removed, path = line.split("\t", 2)
                out.append({
                    "path": path, "status": status.get(path, "M"),
                    "added": None if added == "-" else int(added), "removed": None if removed == "-" else int(removed),
                })
        return out

    def patch(self, before: str, after: str, max_chars: int = 400_000) -> str:
        """Unified diff between two snapshots."""
        for tree in (before, after):
            if not (tree.isalnum() and tree.isascii()):
                raise SnapshotError("неверный номер снимка")
        text = self._git("diff-tree", "-r", "-p", "--no-renames", "--no-ext-diff", "--no-textconv", before, after).decode("utf-8", "replace")
        return text if len(text) <= max_chars else text[:max_chars] + "\n… diff обрезан по размеру"

    def file_hashes(self, paths: list[str]) -> dict[str, str]:
        """SHA-256 of each changed file right after a round, used to detect manual edits before rollback (SPEC §7.3)."""
        out: dict[str, str] = {}
        for rel in paths:
            target = (self.root / rel).resolve()
            if not target.is_relative_to(self.root):
                continue
            if target.is_file():
                try:
                    out[rel] = hashlib.sha256(target.read_bytes()).hexdigest()
                except OSError:
                    continue
            else:
                out[rel] = "__deleted__"
        return out

    def _read_blob(self, tree: str, rel: str) -> bytes | None:
        if not (tree and tree.isalnum() and tree.isascii()):
            return None
        try:
            return self._git("show", f"{tree}:{rel}")
        except SnapshotError:
            return None

    def _current_hash(self, rel: str) -> str:
        target = (self.root / rel).resolve()
        if not target.is_relative_to(self.root):
            raise SnapshotError(f"Недопустимый путь: {rel}")
        if not target.is_file():
            return "__deleted__"
        return hashlib.sha256(target.read_bytes()).hexdigest()

    def _three_way_merge(self, current: bytes, base_after: bytes, target_before: bytes) -> tuple[bool, bytes]:
        """Attempt a 3-way merge preserving user's manual edits while reverting the agent's round changes."""
        import tempfile

        exe = find_git()
        if not exe:
            raise SnapshotError(NO_GIT)
        with tempfile.TemporaryDirectory(prefix="aic-merge-") as tmp:
            t = Path(tmp)
            f_cur, f_base, f_other = t / "current", t / "after", t / "before"
            f_cur.write_bytes(current)
            f_base.write_bytes(base_after)
            f_other.write_bytes(target_before)
            done = subprocess.run(
                [exe, "merge-file", "-p", "-L", "ваши правки", "-L", "после раунда", "-L", "до раунда",
                 str(f_cur), str(f_base), str(f_other)],
                capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return done.returncode == 0, done.stdout

    def rollback(
        self,
        before: str,
        after: str,
        *,
        files: list[str] | None = None,
        post_hashes: dict[str, str] | None = None,
        force_files: list[str] | None = None,
        merge: bool = False,
    ) -> dict[str, Any]:
        """Selectively roll back changed files from `after` back to `before`, NEVER clobbering user manual edits (SPEC §7.3).

        - Unchanged files (current hash == post_round hash) are cleanly restored to `before` (or deleted if Added).
        - Files edited manually by the user after the round are skipped by default (returned in `skipped_modified` with diff),
          unless `merge=True` (3-way merge; clean merges applied, conflicts skipped without overwriting) or listed in `force_files`.
        """
        import difflib

        if not self.root.is_dir():
            raise SnapshotError("папки проекта нет")
        changed = self.changes(before, after)
        by_path = {c["path"]: c for c in changed}
        selected = list(by_path) if files is None else [p for p in files if p in by_path]
        forced = set(force_files or [])
        hashes = post_hashes or {}

        restored: list[str] = []
        deleted: list[str] = []
        merged: list[str] = []
        skipped_modified: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []

        with self._lock:
            for rel in selected:
                info = by_path[rel]
                target = (self.root / rel).resolve()
                if not target.is_relative_to(self.root):
                    continue

                expected = hashes.get(rel)
                if expected is None:
                    after_blob = self._read_blob(after, rel)
                    expected = "__deleted__" if after_blob is None else hashlib.sha256(after_blob).hexdigest()

                actual = self._current_hash(rel)
                user_edited = (actual != expected) and (rel not in forced)

                before_blob = self._read_blob(before, rel)
                after_blob = self._read_blob(after, rel)

                if user_edited:
                    cur_bytes = target.read_bytes() if target.is_file() else b""
                    if merge and before_blob is not None and after_blob is not None and target.is_file():
                        clean, merged_bytes = self._three_way_merge(cur_bytes, after_blob, before_blob)
                        if clean:
                            target.write_bytes(merged_bytes)
                            merged.append(rel)
                            continue
                        conflicts.append({
                            "path": rel,
                            "reason": "Конфликт между откатом раунда и вашими ручными правками; файл сохранён без изменений.",
                            "conflict_preview": merged_bytes.decode("utf-8", "replace")[:6000],
                        })
                        continue
                    diff_txt = "".join(
                        difflib.unified_diff(
                            (after_blob or b"").decode("utf-8", "replace").splitlines(keepends=True),
                            cur_bytes.decode("utf-8", "replace").splitlines(keepends=True),
                            fromfile=f"after-round/{rel}",
                            tofile=f"current-user/{rel}",
                        )
                    )[:6000]
                    skipped_modified.append({
                        "path": rel,
                        "reason": "Файл был изменён вручную после раунда и не перезаписан.",
                        "diff": diff_txt,
                    })
                    continue

                if info["status"] == "A" or before_blob is None:
                    if target.is_file():
                        target.unlink()
                    deleted.append(rel)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(before_blob)
                    restored.append(rel)

        return {
            "ok": True,
            "restored": restored,
            "deleted": deleted,
            "merged": merged,
            "skipped_modified": skipped_modified,
            "conflicts": conflicts,
            "warning": "Снимки откатывают только локальные файлы в папке проекта и не отменяют внешние действия (API, удалённые БД, отправку писем).",
        }

    @classmethod
    def prune_old(cls, max_age_days: int = 30) -> int:
        """Remove unused shadow-git snapshot directories older than `max_age_days`."""
        import time

        root = config.data_dir() / "snapshots"
        if not root.is_dir():
            return 0
        cutoff = time.time() - max(1, max_age_days) * 86400
        removed = 0
        for child in root.iterdir():
            if not child.is_dir():
                continue
            try:
                if child.stat().st_mtime < cutoff:
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed
