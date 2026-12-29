"""Shell commands of a member with the right to write. There is no sandbox here: a command can do whatever the user can.

What protects the user is the approval card before a command and the snapshot of the folder (SPEC §7.4). The list below
does not forbid anything: it only names the commands that ask every time, even when the user has allowed the rest.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Callable

from ..providers.cli_common import ANSI, launch
from ..security.vault import mask

MAX_OUTPUT = 8_000
MAX_SECONDS = 600
SECRET_NAMES = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|^AI_COUNCIL_|^_PYI", re.I)

# (what the card says, pattern)
ALWAYS_ASK = [
    ("Отправит данные наружу", re.compile(
        r"\bgit\b[^|;&\n]*\b(push|send-email)\b|\b(npm|pnpm|yarn|bun|cargo|poetry|uv|flit|hatch|gem|dotnet\s+nuget)\b[^|;&\n]*\b(publish|push)\b"
        r"|\btwine\b|\bgh\b|\bglab\b|\bdocker\b[^|;&\n]*\bpush\b|\b(vercel|netlify|firebase|flyctl|fly|heroku|wrangler|surge|railway)\b"
        r"|\b(kubectl|helm|terraform|ansible\S*|aws|gcloud|az)\b|\b(ssh|scp|sftp|rsync|ftp|nc|ncat|telnet|sendmail|mail)\b"
        r"|\b(curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|Send-MailMessage)\b", re.I)),
    ("Удалит файлы или отменит правки", re.compile(
        r"\b(rm|rmdir|rd|del|erase|unlink|shred|Remove-Item|ri|mkfs\S*|dd|diskpart)\b|\bfind\b[^|;\n]*-delete|\bformat\s+[a-z]:"
        r"|\bgit\b[^|;&\n]*\b(reset|clean|restore|checkout|switch|stash|rebase|filter-branch|filter-repo)\b|\bgit\b[^|;&\n]*\bbranch\b[^|;&\n]*\s-D\b", re.I)),
    ("Меняет систему или запускает программу с повышенными правами", re.compile(
        r"\b(sudo|su|doas|runas|reg|regedit|schtasks|crontab|shutdown|reboot|taskkill|kill|killall|pkill|Stop-Process|Set-ExecutionPolicy|netsh|sc|chown|icacls|setx)\b", re.I)),
    ("Может прочитать секреты", re.compile(
        r"(^|[\s/\\'\"=<@])\.env\b(?!\.(example|sample|template))|id_(rsa|dsa|ecdsa|ed25519)|\.(pem|p12|pfx|kdbx|keystore)\b|\.(ssh|aws|gnupg|netrc|npmrc|pypirc)\b"
        r"|credentials|runtime-\d+\.json|\bcmdkey\b|\bkeyring\b|\bprintenv\b|(^|[;&|]\s*)env\b", re.I)),
]


def reason_to_ask(command: str) -> str:
    """Why this command asks every time, or an empty string."""
    return "; ".join(text for text, pattern in ALWAYS_ASK if pattern.search(command))


def find_shell() -> tuple[list[str], str]:
    """The shell and its name for the model. On Windows Git Bash comes first: models write for it more reliably."""
    if sys.platform != "win32":
        return ["/bin/bash" if Path("/bin/bash").is_file() else "/bin/sh", "-c"], "bash"
    git = shutil.which("git")
    for folder in Path(git).resolve().parents if git else ():  # …\Git\cmd\git.exe or …\Git\mingw64\bin\git.exe
        if (folder / "bin" / "bash.exe").is_file() and (folder / "usr").is_dir():
            return [str(folder / "bin" / "bash.exe"), "-c"], "Git Bash на Windows"
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"], "Windows PowerShell 5.1 (без && и ||)"


def clean_env() -> dict[str, str]:
    """The output goes to somebody else's server, so keys from the environment stay out of the command."""
    env = {k: v for k, v in os.environ.items() if not SECRET_NAMES.search(k)}
    return env | {
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat", "NO_COLOR": "1",
    }


def shorten(text: str, limit: int = MAX_OUTPUT) -> str:
    """The beginning and the end: errors are usually summed up in the last lines."""
    if len(text) <= limit:
        return text
    head = limit // 3
    return f"{text[:head]}\n… пропущено {len(text) - limit} знаков …\n{text[-(limit - head):]}"


async def run_command(command: str, cwd: str, seconds: int, on_line: Callable[[str], None]) -> tuple[int | None, str]:
    """Exit code (None: stopped by the time limit) and the output. Nothing the command has started survives it."""
    shell, _ = find_shell()
    if shell[0] == "powershell.exe":
        command = f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {command}"
    chunks: list[bytes] = []
    code: int | None = None

    async def read(stream: asyncio.StreamReader) -> None:
        while chunk := await stream.read(65536):
            chunks.append(chunk)
            if len(chunks) > 400:  # an endless output must not fill the memory
                chunks[200:300] = []
            lines = chunk.decode("utf-8", "replace").strip().splitlines()
            if lines:
                on_line(ANSI.sub("", lines[-1]))

    async with launch([*shell, command], cwd, env=clean_env(), merge_errors=True, keep_children=False) as proc:
        assert proc.stdin and proc.stdout
        proc.stdin.close()
        reader = asyncio.create_task(read(proc.stdout))
        try:
            code = await asyncio.wait_for(proc.wait(), seconds)
            await asyncio.wait({reader}, timeout=2)  # a program left in the background may hold the output open
        except asyncio.TimeoutError:
            pass
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
    return code, mask(shorten(ANSI.sub("", b"".join(chunks).decode("utf-8", "replace")).replace("\r\n", "\n").strip()))
