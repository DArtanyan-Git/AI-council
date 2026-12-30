"""Tools of an API member with the right to write: edits, patches, commands, the plan and a look at its own changes."""

from __future__ import annotations

import asyncio
import difflib
import os
import re
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal

from pathspec import GitIgnoreSpec

from .. import project_context
from ..providers.base import ToolUse
from ..providers.cli_common import short
from ..providers.local_tools import ToolBox, ToolSpec, _spec
from .commands import MAX_SECONDS, find_shell, reason_to_ask, run_command, shorten
from .snapshots import Snapshots, find_git

if TYPE_CHECKING:
    from ..web_tools import WebTools

Verdict = Literal["once", "turn", "deny"]
Approve = Callable[[str, str], Awaitable[Verdict]]  # command, why it asks every time -> the user's answer

MAX_STEPS = 60
MAX_TURN_SECONDS = 30 * 60
RULE_FILES = {".gitignore", ".councilignore"}  # they decide what the models may see

EDIT_TOOLS = [
    _spec("edit_file", "Заменить фрагмент файла. old_text должен дословно совпадать с файлом вместе с отступами и встречаться один раз: "
          "если фрагмент повторяется, возьми больше соседних строк или включи replace_all. Номера строк в него не входят.",
          ("path", "old_text", "new_text"),
          path=("string", "Путь относительно корня проекта."), old_text=("string", "Что заменить."),
          new_text=("string", "На что заменить. Пустая строка удаляет фрагмент."),
          replace_all=("boolean", "Заменить все вхождения. По умолчанию нет.")),
    _spec("write_file", "Создать файл или полностью переписать существующий. Существующий сначала прочитай; для небольших правок бери edit_file.",
          ("path", "content"),
          path=("string", "Путь относительно корня проекта. Недостающие папки создаются."), content=("string", "Всё содержимое файла.")),
    _spec("apply_patch", "Применить unified diff сразу к нескольким файлам: строки --- a/путь, +++ b/путь, @@. Применяется целиком или никак. "
          "Удалять и переименовывать файлы тоже можно им.", ("patch",), patch=("string", "Текст diff.")),
    _spec("find_files", "Найти файлы проекта по маске, например src/**/*.py или *.test.ts.", ("pattern",),
          pattern=("string", "Маска в стиле .gitignore.")),
    _spec("show_changes", "Показать diff всего, что изменилось в проекте с начала твоего хода. Проверь им свою работу перед ответом."),
    _spec("set_plan", "Записать или обновить список шагов. Пользователь видит его. Нужен, если шагов больше двух.", ("steps",),
          steps=("string", "По одному шагу в строке. В начале строки: [x] сделан, [>] в работе, [ ] впереди.")),
]


def command_tool() -> ToolSpec:
    return _spec(
        "run_command",
        f"Выполнить команду в корне проекта: тесты, сборка, git. Оболочка: {find_shell()[1]}. Ввода с клавиатуры нет, фоновые программы "
        "завершаются вместе с командой. Возвращает код выхода и вывод. Пользователь может отклонить команду: тогда не повторяй её.",
        ("command",), command=("string", "Команда."),
        timeout_seconds=("integer", f"Предел времени, по умолчанию 120, не больше {MAX_SECONDS}."),
    )


class WorkspaceTools(ToolBox):
    """One turn of the executor. Edits stay inside the project folder; commands wait for the user's approval."""

    max_steps = MAX_STEPS
    max_seconds = MAX_TURN_SECONDS
    in_order = True

    def __init__(
        self, room_id: str, project_dir: str, extra_dirs: list[str] | None, web: WebTools | None, before: str, approve: Approve,
        *, seat_id: str = "", isolate_round1: bool = False, enable_memory: bool = False,
    ) -> None:
        super().__init__(
            room_id, project_dir, extra_dirs, web,
            seat_id=seat_id, isolate_round1=isolate_round1, enable_memory=enable_memory,
        )
        self.snapshots = Snapshots(project_dir)
        self.before = before
        self.approve = approve
        self.allowed_for_turn = False
        self.plan: list[str] = []
        self._seen: set[Path] = set()  # files whose text the model knows
        self._command_tool = command_tool()

    def specs(self) -> list[ToolSpec]:
        return [*super().specs(), *EDIT_TOOLS, self._command_tool]

    def describe(self, name: str, args: dict[str, Any] | None, ok: bool = True, url: str = "") -> ToolUse:
        a = args or {}
        detail = {
            "edit_file": a.get("path"), "write_file": a.get("path"), "run_command": a.get("command"), "find_files": a.get("pattern"),
            "apply_patch": ", ".join(_patched_paths(str(a.get("patch") or ""))), "set_plan": _current_step(str(a.get("steps") or "").splitlines()), "show_changes": "свои правки",
        }.get(name)
        return super().describe(name, args, ok, url) if detail is None else ToolUse(name, "running_tool", short(detail), ok, url)

    async def _call(self, name: str, args: dict[str, Any]) -> str | None:
        if name == "run_command":
            return await self._command(**args)
        work = {
            "edit_file": self._edit, "write_file": self._write, "apply_patch": self._patch, "find_files": self._find,
            "show_changes": self._changes, "set_plan": self._set_plan,
        }.get(name)
        return await asyncio.to_thread(work, **args) if work else None

    # ---------- Edits ----------

    def _target(self, path: str) -> Path:
        root = Path(self.roots[0])
        given = Path(path)
        if given.is_absolute():
            real = given.resolve()
            if not real.is_relative_to(root):
                raise PermissionError("менять можно только файлы внутри папки проекта.")
            path = real.relative_to(root).as_posix()
        target = project_context._safe_resolve(str(root), path)
        if target == root or target.is_dir():
            raise ValueError(f"это папка: {path}")
        if project_context.hidden_from_models(str(root))(target):
            raise PermissionError(f"файл закрыт для моделей (секрет или правило .gitignore / .councilignore): {path}")
        if target.name in RULE_FILES and target.exists():
            raise PermissionError(f"{target.name} решает, какие файлы видны моделям, поэтому его меняет только пользователь.")
        return target

    def _read(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        text = super()._read(path, start_line, end_line)
        self._seen.add((Path(self.roots[0]) / path).resolve())
        return text

    @staticmethod
    def _load(target: Path) -> tuple[str, bool]:
        """Text with \\n line ends, and whether the file itself uses \\r\\n."""
        raw = target.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("файл не в UTF-8, править его как текст нельзя.") from None
        return text.replace("\r\n", "\n"), raw.count(b"\r\n") * 2 > raw.count(b"\n")

    def _save(self, target: Path, text: str, crlf: bool) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
        self._seen.add(target)

    def _edit(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
        target = self._target(path)
        if not target.is_file():
            raise ValueError(f"файла нет: {path}. Новый создай через write_file.")
        text, crlf = self._load(target)
        old, new = old_text.replace("\r\n", "\n"), new_text.replace("\r\n", "\n")
        count = text.count(old)
        if not count:
            raise ValueError("old_text в файле не найден." + _closest(text, old))
        if count > 1 and not replace_all:
            raise ValueError(f"old_text встречается {count} раза или больше. Добавь соседние строки или включи replace_all.")
        self._save(target, text.replace(old, new), crlf)
        line = text[: text.index(old)].count("\n") + 1
        return f"Готово: {path}, замен: {count}, первая в строке {line}."

    def _write(self, path: str, content: str) -> str:
        target = self._target(path)
        existed = target.is_file()
        if existed and target not in self._seen:
            raise ValueError("файл уже есть. Сначала прочитай его, чтобы не потерять чужой текст.")
        crlf = self._load(target)[1] if existed else False
        self._save(target, content.replace("\r\n", "\n"), crlf)
        return f"{'Переписан' if existed else 'Создан'}: {path}, строк: {len(content.splitlines())}."

    def _patch(self, patch: str) -> str:
        paths = _patched_paths(patch)
        if not paths:
            raise ValueError("в diff нет строк --- a/путь и +++ b/путь.")
        if "GIT binary patch" in patch or re.search(r"^(new |old |deleted )?(file )?mode 1[26]0000|^index .* 1[26]0000", patch, re.M):
            raise ValueError("бинарные правки и ссылки здесь не применяются.")
        for path in paths:
            self._target(path)
        ready = _tidy_patch(patch, {p for p in paths if (Path(self.roots[0]) / p).is_file() and self._load(Path(self.roots[0]) / p)[1]})
        # Git has the last word on what a header means: it must see the same files that have just been checked
        named = [n.split("\t", 2)[-1] for n in self._apply(ready, "--numstat", "-z").split("\0") if n]
        if not set(named) <= set(paths):
            raise ValueError("заголовки diff написаны неоднозначно. Нужны строки --- a/путь и +++ b/путь.")
        self._apply(ready)
        self._seen |= {(Path(self.roots[0]) / p).resolve() for p in paths}
        return "Применено: " + ", ".join(paths)

    def _apply(self, patch: str, *options: str) -> str:
        root = Path(self.roots[0])
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")} | {"GIT_CEILING_DIRECTORIES": str(root.parent), "LC_ALL": "C"}
        done = subprocess.run(
            [find_git(), "-c", "core.autocrlf=false", "apply", "--whitespace=nowarn", *options, "-"], cwd=root, env=env,
            input=patch.encode("utf-8"), capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if done.returncode:
            raise ValueError(f"diff не подошёл, ничего не изменено. {done.stderr.decode('utf-8', 'replace').strip()[:600]} Можно внести правку через edit_file.")
        return done.stdout.decode("utf-8", "replace")

    # ---------- Looking around ----------

    def _find(self, pattern: str) -> str:
        spec = GitIgnoreSpec.from_lines([pattern])
        files = project_context.list_project_tree(self.roots[0], max_files=20_000, max_depth=12, for_model=True)["files"]
        found = [f["path"] for f in files if spec.match_file(f["path"])]
        return "\n".join(found[:200]) + (f"\n… ещё {len(found) - 200}" if len(found) > 200 else "") or "Ничего не найдено."

    def _changes(self) -> str:
        return shorten(self.snapshots.patch(self.before, self.snapshots.take()), 12_000) or "Изменений нет."

    def _set_plan(self, steps: str) -> str:
        self.plan = [line.strip()[:200] for line in steps.splitlines() if line.strip()][:30]
        return "План записан."

    # ---------- Commands ----------

    async def _command(self, command: str, timeout_seconds: int = 120) -> str:
        reason = reason_to_ask(command)
        if reason or not self.allowed_for_turn:
            asked = time.monotonic()
            self.progress("ждёт вашего разрешения")
            verdict = await self.approve(command, reason)
            self.waited += time.monotonic() - asked  # the time of the user is not the time of the model
            if verdict == "deny":
                raise PermissionError("пользователь не разрешил эту команду. Не повторяй её и не ищи обходной путь: продолжи без неё или скажи, что нужно.")
            self.allowed_for_turn = self.allowed_for_turn or verdict == "turn"
        seconds = max(1, min(timeout_seconds, MAX_SECONDS))
        code, output = await run_command(command, self.roots[0], seconds, self.progress)
        head = f"Остановлена: не уложилась в {seconds} с." if code is None else f"Код выхода: {code}"
        return f"{head}\n{output or '(вывода нет)'}"


def _is_file_header(lines: list[str], i: int) -> bool:
    return lines[i].startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ ")


def _patched_paths(patch: str) -> list[str]:
    """Every path a diff names, in any of its headers. Lines inside the hunks are not headers."""
    found: dict[str, None] = {}
    lines, inside = patch.splitlines(), False
    for i, line in enumerate(lines):
        if line.startswith("@@ "):
            inside = True
        elif line.startswith("diff --git ") or _is_file_header(lines, i):
            inside = False
        if inside:
            continue
        if m := re.match(r"diff --git a/(.+) b/(.+)$", line) or re.match(r"(?:rename|copy) (?:from|to) (.+)$", line):
            found |= dict.fromkeys(m.groups())
        elif m := re.match(r"(?:---|\+\+\+) ([^\t]+)", line):
            found[re.sub(r"^[ab]/", "", m[1].strip())] = None
    return [p for p in found if p != "/dev/null"]


def _tidy_patch(patch: str, crlf: set[str]) -> str:
    """Models count the lines of a hunk badly and forget a/ and b/, so both are written anew. crlf: files with \\r\\n line ends."""
    lines, out = patch.replace("\r\n", "\n").rstrip("\n").split("\n"), []
    head, body, end = "", [], ""

    def close() -> None:
        while body and not body[-1]:  # an empty line between two files
            body.pop()
        if head:
            old = sum(not line.startswith(("+", "\\")) for line in body)
            new = sum(not line.startswith(("-", "\\")) for line in body)
            m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", head)
            if not m:
                raise ValueError(f"не понимаю заголовок {head[:80]}. Нужен вид @@ -1,5 +1,6 @@.")
            ends = ["" if line.startswith("\\") or after.startswith("\\") else end for line, after in zip(body, [*body[1:], ""])]
            out.extend([f"@@ -{m[1]},{old} +{m[2]},{new} @@", *(line + e for line, e in zip(body, ends))])
        body.clear()

    for i, line in enumerate(lines):
        if line.startswith("@@ "):
            close()
            head = line
        elif line.startswith("diff --git ") or _is_file_header(lines, i):
            close()
            head = ""
            out.append(_with_prefix(line, "a"))
            end = "\r" if crlf & set(_patched_paths("\n".join(lines[i:i + 2]))) else ""
        elif head:
            body.append(line)
        else:
            out.append(_with_prefix(line, "b"))
    close()
    return "\n".join(out) + "\n"


def _with_prefix(line: str, side: str) -> str:
    if not line.startswith(("--- ", "+++ ")) or line[4:].startswith(("a/", "b/", "/dev/null")):
        return line
    return f"{line[:4]}{side}/{line[4:]}"


def _current_step(plan: list[str]) -> str:
    return next((s[3:].strip() for s in plan if s.startswith("[>]")), "план работы")


def _closest(text: str, wanted: str) -> str:
    """The place the model probably meant. Usually only the indents or a couple of characters differ."""
    lines, size = text.split("\n"), wanted.count("\n") + 1
    first = next((line.strip() for line in wanted.split("\n") if line.strip()), "")
    near = difflib.get_close_matches(first, {line.strip() for line in lines if line.strip()}, 1, 0.6) if first else []
    if not near:
        return " Прочитай файл ещё раз."
    at = next(i for i, line in enumerate(lines) if line.strip() == near[0])
    return f" Похожее место, со строки {at + 1}:\n" + "\n".join(lines[max(0, at - 1): at + size + 1])[:1500]
