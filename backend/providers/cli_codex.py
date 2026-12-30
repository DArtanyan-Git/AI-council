"""Codex CLI: turns go through `codex exec --json`, limits and models through `codex app-server`."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tomllib
from pathlib import Path
from typing import Any, Iterator

from .. import config
from .base import CouncilTools, Quota, StreamEvent, ToolUse, TurnRequest, Usage, window_label
from .cli_common import CliParser, CliProvider, council_tool, existing_file, launch, short, turn_share
from .live import CodexLive

SHELL_WRAPPER = re.compile(r"""^"?[^"]*?(?:powershell|pwsh|bash|zsh|sh)(?:\.exe)?"?\s+-\w+\s+(.*)$""", re.I | re.S)


def describe_item(item: dict[str, Any]) -> ToolUse | None:
    kind = item.get("type")
    ok = item.get("status") not in ("failed", "declined")
    if kind == "command_execution":
        command = str(item.get("command") or "")
        inner = SHELL_WRAPPER.match(command)
        return ToolUse("shell", "running_tool", short((inner.group(1) if inner else command).strip("\"'")), ok)
    if kind == "web_search":
        action = item.get("action") if isinstance(item.get("action"), dict) else {}
        url = str(action.get("url") or "")
        return ToolUse("web_search", "searching_web", short(item.get("query") or url), ok, url)
    if kind == "file_change":
        files = [Path(str(c.get("path"))).name for c in item.get("changes") or [] if isinstance(c, dict)]
        return ToolUse("file_change", "running_tool", short(", ".join(files)), ok)
    if kind == "mcp_tool_call" and item.get("server") == CouncilTools.server:
        args = item.get("arguments")
        return council_tool(str(item.get("tool")), args if isinstance(args, dict) else {}, ok)
    if kind == "mcp_tool_call":
        return ToolUse(str(item.get("tool") or "mcp"), "running_tool", short(f"{item.get('server')}: {item.get('tool')}"), ok)
    return None


LIGHT = re.compile(r"affordable|lightweight|cost-efficient|easier tasks", re.I)


def own_servers() -> list[str]:
    """Names of the MCP servers in the user's config.toml."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        servers = tomllib.loads((home / "config.toml").read_text(encoding="utf-8")).get("mcp_servers")
    except (OSError, ValueError):
        return []
    return [n if re.fullmatch(r"[\w-]+", n) else json.dumps(n) for n in servers] if isinstance(servers, dict) else []


class CodexParser(CliParser):
    def __init__(self, agent_id: str, req: TurnRequest) -> None:
        super().__init__(agent_id, req)
        self.final: list[str] = []
        self.other: list[str] = []

    def feed(self, ev: dict[str, Any]) -> Iterator[StreamEvent]:
        kind, item = ev.get("type"), ev.get("item") or {}
        if kind == "thread.started":
            self.result.session_id = str(ev.get("thread_id") or "")
            yield StreamEvent("status", status="thinking")
        elif kind == "item.started":
            tool = describe_item(item)
            if tool:
                yield from self.tool_started(tool)
        elif kind == "item.completed":
            tool = describe_item(item)
            if tool:
                yield from self.tool_finished(tool)
            elif item.get("type") in ("agent_message", "message"):
                text = str(item.get("text") or "").strip()
                if text:
                    # "commentary" is what the agent says while working, "final_answer" is the reply itself.
                    (self.final if item.get("phase") == "final_answer" else self.other).append(text)
                    self.result.content = "\n\n".join(self.final or self.other)
                    yield StreamEvent("status", status="drafting")
                    yield StreamEvent("text_delta", text=text)
        elif kind == "error":
            # May be a passing "reconnecting": only counts if the turn never completes.
            self.error = str(ev.get("message") or "error").strip()
        elif kind == "turn.failed":
            self.error = str((ev.get("error") or {}).get("message") or self.error or "turn failed").strip()
        elif kind == "turn.completed":
            self.error = ""
            self._usage(ev.get("usage") or {})

    def _usage(self, u: dict[str, Any]) -> None:
        # Counters cover the whole thread, and input_tokens includes the cached part.
        total = {
            "input": int(u.get("input_tokens") or 0), "read": int(u.get("cached_input_tokens") or 0),
            "write": int(u.get("cache_write_input_tokens") or 0), "output": int(u.get("output_tokens") or 0),
        }
        share = turn_share(total, self.result.session_totals, self.result.resumed)
        self.result.session_totals = total
        if share:
            fresh = max(0, share["input"] - share["read"] - share["write"])
            self.result.usage = Usage(fresh, share["read"], share["write"], share["output"])


class CodexCli(CliProvider):
    id = "codex"
    name = "Codex"
    subtitle = "OpenAI Codex / ChatGPT"
    color = "#10b981"
    quota_group = "cli:codex:default"
    login_args = ["login"]
    light_model = ""  # what the catalogue calls fast and cheap
    static_models = [{"value": "", "label": "По умолчанию (config.toml)"}]
    efforts = [
        {"value": "", "label": "По умолчанию"},
        {"value": "low", "label": "Low"},
        {"value": "medium", "label": "Medium"},
        {"value": "high", "label": "High"},
        {"value": "xhigh", "label": "Extra High (xhigh)"},
    ]

    def find(self) -> str:
        local, programs = os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", "")
        # The folder name is a build hash, so the newest build is found by date, not by name.
        bundled = list(Path(local, "OpenAI", "Codex", "bin").glob("*/codex.exe")) if local else []
        store = list(Path(programs, "WindowsApps").glob("OpenAI.Codex*/app/resources/codex.exe")) if programs else []
        newest = [str(p) for group in (bundled, store) for p in sorted(group, key=lambda p: p.stat().st_mtime, reverse=True)]
        return existing_file([
            *newest, shutil.which("codex.exe") or "", shutil.which("codex.cmd") or "", shutil.which("codex") or "",
        ])

    def parser(self, req: TurnRequest) -> CodexParser:
        parser = CodexParser(self.id, req)
        parser.result.model_used = req.model or self.default_model
        return parser

    def quick(self, model: str, effort: str) -> tuple[str, str]:
        return model or self.light_model, "low"

    def live(self, req: TurnRequest) -> CodexLive | None:
        exe = self.find()
        return CodexLive(self, exe, req) if exe else None

    def live_options(self, req: TurnRequest) -> list[str]:
        return [*([] if req.web else ['web_search="disabled"']), *self._servers(req)]

    @staticmethod
    def _servers(req: TurnRequest) -> list[str]:
        """Servers, plugins and ChatGPT apps from the user's own settings would send without asking:
        connections come through the council only."""
        options = ["features.apps=false", "features.plugins=false", *(f"mcp_servers.{n}.enabled=false" for n in own_servers())]
        if req.council:
            at = f"mcp_servers.{req.council.server}"
            options += [f"{at}.{key}={json.dumps(value, ensure_ascii=False)}" for key, value in {
                "command": req.council.command, "args": req.council.args, "tool_timeout_sec": req.council.timeout,
                "startup_timeout_sec": 30, "default_tools_approval_mode": "approve",  # the council asks by itself
            }.items()]
        return options

    def command(self, exe: str, req: TurnRequest) -> list[str]:
        resume = bool(req.session_id)
        cmd = [exe, "exec", *(["resume"] if resume else []), "--skip-git-repo-check", "--json"]
        if req.access_mode == "full" and req.yolo:
            cmd.append("--dangerously-bypass-approvals-and-sandbox")
        elif req.access_mode == "full":
            # SPEC §7.2: scoped workspace-write by default; `exec resume` uses -c sandbox_mode="workspace-write"
            cmd += ["-c", 'sandbox_mode="workspace-write"'] if resume else ["--sandbox", "workspace-write"]
            cmd += ["-c", 'approval_policy="never"']
        else:
            # `exec resume` has no --sandbox flag: without the override the sandbox would come from config.toml
            cmd += ["-c", 'sandbox_mode="read-only"'] if resume else ["--sandbox", "read-only"]
            cmd += ["-c", 'approval_policy="never"']
        if req.model:
            cmd += ["-m", req.model]
        if req.effort:
            cmd += ["-c", f'model_reasoning_effort="{req.effort}"']
        if not resume and req.project_dir and Path(req.project_dir).is_dir():
            cmd += ["-C", req.project_dir]
        if not req.web:
            cmd += ["-c", 'web_search="disabled"']
        for option in self._servers(req):
            cmd += ["-c", option]
        for image in req.image_paths:
            if Path(image).is_file():
                cmd += ["-i", image]
        return [*cmd, *([req.session_id] if resume else []), "-"]

    async def _ask(self, methods: dict[str, dict[str, Any]], timeout: float = 20) -> dict[str, dict[str, Any]]:
        """Answers of a short-lived app-server. A method that failed or did not answer in time is absent."""
        exe = self.find()
        if not exe:
            return {}
        answers: dict[str, dict[str, Any]] = {}

        async def talk(proc: asyncio.subprocess.Process) -> None:
            def send(message: dict[str, Any]) -> None:
                proc.stdin.write((json.dumps(message) + "\n").encode())

            ids = dict(enumerate(methods, start=2))
            client = {"name": "ai-council", "title": config.APP_NAME, "version": config.APP_VERSION}
            send({"id": 1, "method": "initialize", "params": {"clientInfo": client}})
            while ids and (raw := await proc.stdout.readline()):
                message = json.loads(raw)
                if message.get("id") == 1 and "result" in message:
                    send({"method": "initialized"})
                    for n, method in ids.items():
                        send({"id": n, "method": method, "params": methods[method]})
                elif message.get("id") in ids and "method" not in message:
                    method = ids.pop(message["id"])
                    if isinstance(message.get("result"), dict):
                        answers[method] = message["result"]

        try:
            async with launch([exe, "app-server"]) as proc:
                # Nobody reads the log otherwise, and a full pipe would freeze the server.
                drain = asyncio.create_task(proc.stderr.read())
                try:
                    await asyncio.wait_for(talk(proc), timeout)
                finally:
                    drain.cancel()
                    await asyncio.gather(drain, return_exceptions=True)
        except (asyncio.TimeoutError, OSError, ValueError):
            pass  # whatever has been answered so far still counts
        return answers

    async def read_quotas(self) -> list[Quota]:
        limits = (await self._ask({"account/rateLimits/read": {}})).get("account/rateLimits/read", {}).get("rateLimits") or {}
        return [
            Quota(key, window_label(int(w.get("windowDurationMins") or 0)), float(w["usedPercent"]), w.get("resetsAt"))
            for key in ("primary", "secondary")
            if (w := limits.get(key)) and w.get("usedPercent") is not None
        ]

    async def list_models(self) -> list[dict[str, str]]:
        answers = await self._ask({"model/list": {}, "config/read": {}})
        found = [m for m in answers.get("model/list", {}).get("data") or [] if not m.get("hidden")]
        if not found:
            return self.static_models
        self.light_model = next((str(m["model"]) for m in found if LIGHT.search(str(m.get("description")))), "")
        standard = next((str(m["model"]) for m in found if m.get("isDefault")), "")
        # exec itself never names the model
        self.default_model = str((answers.get("config/read", {}).get("config") or {}).get("model") or standard)
        return [
            {"value": "", "label": f"По умолчанию ({self.default_model or 'config.toml'})"},
            *({"value": str(m["model"]), "label": str(m.get("displayName") or m["model"])} for m in found),
        ]
