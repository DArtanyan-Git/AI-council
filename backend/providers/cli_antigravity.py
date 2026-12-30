"""Antigravity CLI (`agy`). The prompt goes through stdin: on the command line Windows cuts it at 32 767 characters."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .base import CouncilTools, Quota, StreamEvent, ToolUse, TurnRequest, Usage
from .cli_common import CliParser, CliProvider, council_tool, existing_file, run_once, short

LEVEL = re.compile(r"-(none|low|medium|high|xhigh|max)$")
WINDOW_LABELS = {"5h": "5 ч", "weekly": "7 дн"}


def describe_tool(name: str, args: dict[str, Any]) -> ToolUse:
    if name == "call_mcp_tool" and args.get("ServerName") == CouncilTools.server:
        inner = args.get("Arguments")
        return council_tool(str(args.get("ToolName")), inner if isinstance(inner, dict) else {})
    path = args.get("Path") or args.get("AbsolutePath") or args.get("TargetFile") or ""
    if name in ("read_file", "view_file"):
        return ToolUse(name, "reading_file", Path(str(path)).name)
    if name in ("search_web", "read_url_content"):
        return ToolUse(name, "searching_web", short(args.get("query") or args.get("Query") or args.get("Url")), url=str(args.get("Url") or ""))
    return ToolUse(name, "running_tool", short(args.get("CommandLine") or args.get("Query") or path or name))


NO_WEB = ["read_url(*)", "execute_url(*)"]


def own_servers() -> list[str]:
    """Names of the MCP servers in the user's settings of Antigravity."""
    try:
        path = Path.home() / ".gemini" / "config" / "mcp_config.json"
        return list(json.loads(path.read_text(encoding="utf-8-sig") or "{}").get("mcpServers") or {})
    except (OSError, ValueError, AttributeError):
        return []


class AntigravityParser(CliParser):
    def __init__(self, agent_id: str, req: TurnRequest) -> None:
        super().__init__(agent_id, req)
        self.running: set[Any] = set()

    def feed(self, ev: dict[str, Any]) -> Iterator[StreamEvent]:
        kind = ev.get("event")
        if kind == "init":
            self.result.session_id = str(ev.get("conversation_id") or "")
            yield StreamEvent("status", status="thinking")
        elif kind == "step_update":
            yield from self._step(ev.get("step_update") or {})
        elif kind == "result":
            final = ev.get("result") or {}
            self.result.session_id = str(final.get("conversation_id") or self.result.session_id)
            self.result.content = str(final.get("response") or "")
            self.result.denied_actions = [
                str(a.get("display_name") or a.get("action") or "tool")
                for a in final.get("denied_actions") or [] if isinstance(a, dict)
            ]
            if final.get("status") != "SUCCESS":
                self.error = str(final.get("error") or self.result.content or final.get("status") or "error")

    def _step(self, step: dict[str, Any]) -> Iterator[StreamEvent]:
        # The final result counts the whole conversation, so this turn is the sum of its own steps.
        if step.get("usage"):
            u = step["usage"]
            self.result.usage = (self.result.usage or Usage()) + Usage(
                int(u.get("input_tokens") or 0), int(u.get("cache_read_tokens") or 0), 0, int(u.get("output_tokens") or 0)
            )
        if step.get("step_type") == "tool":
            index, done = step.get("step_index"), step.get("state") != "ACTIVE"
            info = step.get("tool_info") or {}
            tool = describe_tool(str(step.get("tool_name")), info.get("parameters") or {})
            if index not in self.running:
                self.running.add(index)
                yield from self.tool_started(tool)
            if done:
                ok = step.get("state") == "DONE"
                yield from self.tool_finished(replace(tool, ok=ok))
        elif step.get("text_delta"):
            yield StreamEvent("status", status="drafting")
            yield StreamEvent("text_delta", text=step["text_delta"])


class AntigravityCli(CliProvider):
    id = "antigravity"
    name = "Antigravity"
    subtitle = "Google Antigravity (Gemini)"
    color = "#60a5fa"
    quota_group = "cli:antigravity:default"
    login_args = ["login"]
    static_models = [{"value": "", "label": "По умолчанию (из agy)"}]
    efforts = [
        {"value": "", "label": "По умолчанию"},
        {"value": "none", "label": "None"},
        {"value": "low", "label": "Low"},
        {"value": "medium", "label": "Medium"},
        {"value": "high", "label": "High"},
        {"value": "xhigh", "label": "Extra High (xhigh)"},
        {"value": "max", "label": "Max"},
    ]

    def find(self) -> str:
        local = os.environ.get("LOCALAPPDATA", "")
        return existing_file([
            str(Path(local) / "agy" / "bin" / "agy.exe") if local else "",
            shutil.which("agy") or "", shutil.which("agy.exe") or "",
        ])

    def quick(self, model: str, effort: str) -> tuple[str, str]:
        light = next((m["value"] for m in self.models if "flash" in m["value"].lower()), "")
        return model or light, "low"

    def parser(self, req: TurnRequest) -> AntigravityParser:
        return AntigravityParser(self.id, req)

    def stdin(self, req: TurnRequest) -> bytes:
        message = {"event": "user", "message": {"role": "user", "content": req.prompt}}
        return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")

    def command(self, exe: str, req: TurnRequest) -> list[str]:
        cmd = [exe, "--input-format", "stream-json", "--output-format", "stream-json"]
        if req.access_mode == "full":
            # SPEC §7.2: scoped accept-edits by default; YOLO is opt-in only.
            cmd += ["--dangerously-skip-permissions"] if req.yolo else ["--mode", "accept-edits"]
        else:
            cmd += ["--mode", "plan"]
        if req.model:
            cmd += ["--model", req.model]
        # A model without levels, or with the level in its name, refuses a separate --effort.
        if req.effort and not LEVEL.search(req.model) and "orchestrator" not in req.model:
            cmd += ["--effort", req.effort]
        if req.session_id:
            cmd += ["--conversation", req.session_id]
        # Its search has no permission of its own: without the internet only the prompt forbids it.
        # The servers from the user's own settings would send without asking: connections come through the council only.
        permissions = {"deny": [*([] if req.web else NO_WEB), *(f"mcp({n}/*)" for n in own_servers())]}
        if req.council:
            permissions["allow"] = [f"mcp({req.council.server}/*)"]
        cmd += ["--settings", json.dumps({"permissions": permissions}, ensure_ascii=False)]
        for folder in (req.project_dir, *req.extra_dirs, req.council.folder if req.council else ""):
            if folder and Path(folder).is_dir():
                cmd += ["--add-dir", folder]
        return [*cmd, "-p="]

    async def list_models(self) -> list[dict[str, str]]:
        exe = self.find()
        models: dict[str, str] = {}
        for line in (await run_once([exe, "models"]) if exe else "").splitlines():
            value, tab, label = line.partition("\t")
            if tab:
                models.setdefault(LEVEL.sub("", value.strip()), re.sub(r"\s*\((?:None|Low|Medium|High|XHigh|Max)\)$", "", label.strip()))
        return [*self.static_models, *({"value": v, "label": name} for v, name in models.items())]

    async def read_quotas(self) -> list[Quota]:
        exe = self.find()
        try:
            data = json.loads(await run_once([exe, "usage", "--json"]) if exe else "")
            groups = data["command"]["data"]["groups"]
        except (ValueError, KeyError, TypeError):
            return []
        quotas: list[Quota] = []
        for group in groups:
            for b in group.get("buckets") or []:
                if b.get("remaining_fraction") is None:
                    continue
                reset = b.get("reset_time")
                window = WINDOW_LABELS.get(b.get("window"), str(b.get("window")))
                quotas.append(Quota(
                    str(b.get("id")), f"{str(group.get('name')).removesuffix(' models').removesuffix(' Models')}, {window}",
                    round((1 - float(b["remaining_fraction"])) * 100, 1),
                    int(datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp()) if reset else None,
                ))
        return quotas
