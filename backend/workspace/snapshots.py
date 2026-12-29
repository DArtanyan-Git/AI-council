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
