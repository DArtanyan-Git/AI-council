"""Project folder inspection, native Windows folder picker, safe file reading, and search."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from pathspec import GitIgnoreSpec

IGNORED_DIRS = {
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "env",
    ".env",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "out",
    "target",
    "bin",
    "obj",
    ".idea",
    ".vscode",
    ".vs",
    "coverage",
    ".turbo",
    ".cache",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svgz",
    ".pdf", ".zip", ".tar", ".gz", ".7z", ".rar", ".exe", ".dll", ".so",
    ".dylib", ".pyd", ".pyc", ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".mkv", ".webm", ".db", ".sqlite",
    ".sqlite3", ".bin", ".dat", ".pak", ".asar",
}

# Never shown to a model, whatever the project itself says: the text may leave the computer.
SECRET_FILES = [
    ".env", ".env.*", "!.env.example", "!.env.sample", "!.env.template", "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore",
    "*.jks", "*.kdbx", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "secrets.*", "credentials", "credentials*.json",
    "client_secret*.json", "service-account*.json", ".netrc", ".pgpass", ".npmrc", ".pypirc", ".git-credentials",
    ".aws/", ".ssh/", ".gnupg/", ".git/",  # .git: its settings may hold a password, its hooks are programs
]

STACK_SIGNATURES = {
    "package.json": "Node.js",
    "tsconfig.json": "TypeScript",
    "pyproject.toml": "Python",
    "requirements.txt": "Python",
    "Cargo.toml": "Rust",
    "go.mod": "Go",
    "pom.xml": "Java/Maven",
    "build.gradle": "Gradle",
    "Dockerfile": "Docker",
    "docker-compose.yml": "Docker Compose",
    "next.config.js": "Next.js",
    "next.config.mjs": "Next.js",
    "next.config.ts": "Next.js",
    "vite.config.ts": "Vite",
    "vite.config.js": "Vite",
    "pubspec.yaml": "Flutter",
}


def run_folder_dialog(initial_dir: str = "") -> str:
    """Show the dialog. Must run on the main thread of its own process (tkinter, and Cocoa on macOS)."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    folder = filedialog.askdirectory(title="Выберите папку проекта для AI Council", initialdir=initial_dir or None)
    root.destroy()
    return folder or ""


def pick_folder_native(initial_dir: str = "") -> str:
    """Open the OS folder dialog in a separate process."""
    if getattr(sys, "frozen", False):
        args = [sys.executable, "--pick-folder"]  # sys.executable is the packaged app: see desktop-tauri/sidecar/main.py
    else:
        code = "import sys; from backend.project_context import run_folder_dialog as d; print(d(*sys.argv[1:]), end='')"
        args = [sys.executable, "-X", "utf8", "-c", code]
    if initial_dir and Path(initial_dir).is_dir():
        args.append(initial_dir)

    proc = subprocess.run(
        args,
        cwd=None if getattr(sys, "frozen", False) else str(Path(__file__).resolve().parent.parent),
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=300,
    )
    return (proc.stdout or "").strip()


def _safe_resolve(project_dir: str, rel_path: str) -> Path:
    if not project_dir:
        raise ValueError("Папка проекта не выбрана.")
    root = Path(project_dir).resolve()
    if not root.is_dir():
        raise ValueError(f"Папка проекта не существует: {project_dir}")
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("Доступ за пределы выбранной папки проекта запрещён.") from exc
    if sys.platform == "win32" and ":" in str(target.relative_to(root)):  # `.env::$DATA` is another name of `.env`
        raise ValueError("Недопустимое имя файла.")
    return target


def hidden_from_models(project_dir: str) -> Callable[[Path], bool]:
    """Check for one project: secrets, whatever .gitignore and .councilignore of its root name, and links leading outside."""
    root = Path(project_dir).resolve()
    lines: list[str] = []
    for name in (".gitignore", ".councilignore"):
        try:
            lines += (root / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
    ignored, secret = GitIgnoreSpec.from_lines(lines), GitIgnoreSpec.from_lines(SECRET_FILES)

    def hidden(path: Path) -> bool:
        real = path.resolve()
        if not real.is_relative_to(root):
            return True
        # A link is judged both by its own name and by the file behind it
        for rel in {path.relative_to(root).as_posix(), real.relative_to(root).as_posix()}:
            name = f"{rel}/" if real.is_dir() else rel
            if ignored.match_file(name) or secret.match_file(name.lower()):
                return True
        return False

    return hidden


def list_project_tree(
    project_dir: str,
    max_files: int = 300,
    max_depth: int = 4,
    for_model: bool = False,
) -> dict[str, Any]:
    if not project_dir or not Path(project_dir).is_dir():
        return {
            "exists": False,
            "project_dir": project_dir,
            "name": "",
            "stack": [],
            "files": [],
            "tree": [],
            "total_files": 0,
            "truncated": False,
        }

    root = Path(project_dir).resolve()
    stack_set: list[str] = []
    flat_files: list[dict[str, Any]] = []
    truncated = False
    hidden = hidden_from_models(project_dir) if for_model else lambda _: False

    def walk_node(current: Path, depth: int) -> list[dict[str, Any]]:
        nonlocal truncated
        nodes: list[dict[str, Any]] = []
        if depth > max_depth:
            return nodes
        try:
            entries = sorted(
                current.iterdir(),
                key=lambda p: (not p.is_dir(), p.name.lower()),
            )
        except OSError:
            return nodes

        for entry in entries:
            name = entry.name
            if entry.is_dir():
                if name in IGNORED_DIRS or (name.startswith(".") and name not in {".github", ".claude"}) or hidden(entry):
                    continue
                children = walk_node(entry, depth + 1)
                nodes.append(
                    {
                        "name": name,
                        "path": entry.relative_to(root).as_posix(),
                        "type": "dir",
                        "children": children,
                    }
                )
            else:
                if depth == 0 and name in STACK_SIGNATURES:
                    label = STACK_SIGNATURES[name]
                    if label not in stack_set:
                        stack_set.append(label)
                if hidden(entry):
                    continue
                if len(flat_files) >= max_files:
                    truncated = True
                    continue
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0
                rel = entry.relative_to(root).as_posix()
                is_binary = entry.suffix.lower() in BINARY_EXTENSIONS
                item = {
                    "name": name,
                    "path": rel,
                    "type": "file",
                    "size": size,
                    "binary": is_binary,
                }
                flat_files.append(item)
                nodes.append(item)
        return nodes

    tree = walk_node(root, 0)
    return {
        "exists": True,
        "project_dir": str(root),
        "name": root.name,
        "stack": stack_set,
        "files": flat_files,
        "tree": tree,
        "total_files": len(flat_files),
        "truncated": truncated,
    }


def read_project_file(
    project_dir: str,
    rel_path: str,
    start_line: int = 1,
    end_line: int = 400,
    max_chars: int = 36000,
    for_model: bool = False,
) -> dict[str, Any]:
    target = _safe_resolve(project_dir, rel_path)
    if for_model and hidden_from_models(project_dir)(target):
        raise PermissionError(f"Файл закрыт для моделей (секрет или правило .gitignore / .councilignore): {rel_path}")
    if not target.is_file():
        raise FileNotFoundError(f"Файл не найден: {rel_path}")
    if target.suffix.lower() in BINARY_EXTENSIONS:
        raise ValueError(f"Бинарный файл нельзя прочитать как текст: {rel_path}")

    raw = target.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError(f"Файл похож на бинарный: {rel_path}")

    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total_lines = len(lines)
    s = max(1, start_line)
    e = min(total_lines, max(s, end_line))
    chunk = "\n".join(lines[s - 1 : e])
    truncated = e < total_lines
    if len(chunk) > max_chars:
        chunk = chunk[:max_chars] + "\n... [обрезано по лимиту размера]"
        truncated = True

    return {
        "path": target.relative_to(Path(project_dir).resolve()).as_posix(),
        "total_lines": total_lines,
        "start_line": s,
        "end_line": e,
        "truncated": truncated,
        "content": chunk,
    }


def search_project(
    project_dir: str,
    query: str,
    max_results: int = 40,
    case_sensitive: bool = False,
    for_model: bool = False,
) -> dict[str, Any]:
    if not project_dir or not Path(project_dir).is_dir():
        return {"query": query, "matches": [], "error": "Папка проекта не выбрана."}
    if not query.strip():
        return {"query": query, "matches": []}

    root = Path(project_dir).resolve()
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        # A model looks for plain text: its regular expression could hang the search for minutes
        pattern = re.compile(re.escape(query) if for_model else query, flags)
    except re.error:
        pattern = re.compile(re.escape(query), flags)
    hidden = hidden_from_models(project_dir) if for_model else lambda _: False

    matches: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if d not in IGNORED_DIRS and not (d.startswith(".") and d not in {".github", ".claude"})
            and not hidden(Path(dirpath) / d)
        ]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            if fpath.suffix.lower() in BINARY_EXTENSIONS or hidden(fpath):
                continue
            try:
                if fpath.stat().st_size > 1_000_000:
                    continue
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = fpath.relative_to(root).as_posix()
            for idx, line in enumerate(content.splitlines(), start=1):
                if pattern.search(line):
                    matches.append(
                        {
                            "path": rel,
                            "line": idx,
                            "text": line.strip()[:240],
                        }
                    )
                    if len(matches) >= max_results:
                        return {"query": query, "matches": matches, "truncated": True}

    return {"query": query, "matches": matches, "truncated": False}


def build_project_context_summary(
    project_dir: str,
    pinned_files: list[str] | None = None,
    max_pinned_chars: int = 18000,
    extra_dirs: list[str] | None = None,
) -> str:
    extra_valid = [str(Path(d).resolve()) for d in (extra_dirs or []) if d and Path(d).is_dir()]
    if not project_dir or not Path(project_dir).is_dir():
        base = "Основная папка проекта пока не выбрана."
        if extra_valid:
            base += "\nДополнительные папки-референсы:\n" + "\n".join(f"  - {d}" for d in extra_valid)
        return base

    info = list_project_tree(project_dir, max_files=140, max_depth=3, for_model=True)
    lines: list[str] = [
        f"Основная папка проекта: {info['project_dir']}",
    ]
    if extra_valid:
        lines.append("Дополнительные папки-референсы (можно читать и сравнивать):")
        lines.extend(f"  - {d}" for d in extra_valid)
    if info["stack"]:
        lines.append(f"Стек: {', '.join(info['stack'])}")

    file_paths = [f["path"] for f in info["files"][:90]]
    if file_paths:
        lines.append("Структура файлов (часть):")
        lines.extend(f"  - {p}" for p in file_paths)
        if info["truncated"] or len(info["files"]) > 90:
            lines.append("  ... (в папке есть ещё файлы; ты можешь читать любые файлы в этой директории)")

    pinned = list(pinned_files or [])
    # Automatically highlight README if nothing pinned and README exists
    if not pinned:
        for candidate in ("README.md", "readme.md", "CLAUDE.md", "AGENTS.md"):
            if (Path(project_dir) / candidate).is_file():
                pinned.append(candidate)
                break

    if pinned:
        used = 0
        lines.append("\nЗакреплённые ключевые файлы контекста:")
        for rel in pinned:
            if used >= max_pinned_chars:
                break
            try:
                res = read_project_file(project_dir, rel, start_line=1, end_line=220, max_chars=max_pinned_chars - used, for_model=True)
                used += len(res["content"])
                lines.append(f"\n--- ФАЙЛ: {rel} (строки {res['start_line']}-{res['end_line']} из {res['total_lines']}) ---")
                lines.append(res["content"])
            except Exception:
                continue

    return "\n".join(lines)


def build_cli_project_summary(
    project_dir: str,
    pinned_files: list[str] | None = None,
    extra_dirs: list[str] | None = None,
) -> str:
    """Lazy project summary for CLI agents (SPEC §5.5): pinned files are sent as path + size + sha256 hash."""
    extra_valid = [str(Path(d).resolve()) for d in (extra_dirs or []) if d and Path(d).is_dir()]
    if not project_dir or not Path(project_dir).is_dir():
        base = "Основная папка проекта пока не выбрана."
        if extra_valid:
            base += "\nДополнительные папки-референсы:\n" + "\n".join(f"  - {d}" for d in extra_valid)
        return base

    info = list_project_tree(project_dir, max_files=140, max_depth=3, for_model=True)
    lines: list[str] = [f"Основная папка проекта: {info['project_dir']}"]
    if extra_valid:
        lines.append("Дополнительные папки-референсы (можно читать и сравнивать):")
        lines.extend(f"  - {d}" for d in extra_valid)
    if info["stack"]:
        lines.append(f"Стек: {', '.join(info['stack'])}")

    file_paths = [f["path"] for f in info["files"][:60]]
    if file_paths:
        lines.append("Структура файлов (часть):")
        lines.extend(f"  - {p}" for p in file_paths)
        if info["truncated"] or len(info["files"]) > 60:
            lines.append("  ... (в папке есть ещё файлы; читай нужные своими инструментами)")

    pinned = list(pinned_files or [])
    if pinned:
        root = Path(project_dir).resolve()
        hidden = hidden_from_models(project_dir)
        meta_lines: list[str] = []
        for rel in pinned:
            try:
                target = _safe_resolve(project_dir, rel)
                if not target.is_file() or hidden(target):
                    continue
                raw = target.read_bytes()
                sha = hashlib.sha256(raw).hexdigest()[:16]
                rel_posix = target.relative_to(root).as_posix()
                meta_lines.append(f"  - {rel_posix} ({len(raw)} байт, sha256:{sha})")
            except Exception:
                continue
        if meta_lines:
            lines.append("\nЗакреплённые файлы (читай по мере необходимости; перечитывай только при смене sha256):")
            lines.extend(meta_lines)

    return "\n".join(lines)
