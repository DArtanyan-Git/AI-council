"""Claude Code CLI: `claude -p --output-format stream-json`."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

from .base import CouncilTools, Quota, StreamEvent, ToolUse, TurnRequest, Usage
from .cli_common import CliParser, CliProvider, council_tool, existing_file, short, turn_share
from .live import ClaudeLive

WINDOW_LABELS = {"five_hour": "5 ч", "seven_day": "7 дн"}


def describe_tool(name: str, args: dict[str, Any]) -> ToolUse:
    if name.startswith(f"mcp__{CouncilTools.server}__"):
        return council_tool(name.rpartition("__")[2], args)
    if name in ("Read", "NotebookRead"):
        return ToolUse(name, "reading_file", Path(str(args.get("file_path") or "")).name)
    if name in ("WebSearch", "WebFetch"):
        return ToolUse(name, "searching_web", short(args.get("query") or args.get("url")), url=str(args.get("url") or ""))
    if name in ("Grep", "Glob"):
        return ToolUse(name, "running_tool", short(args.get("pattern")))
    return ToolUse(name, "running_tool", short(args.get("command") or args.get("file_path") or name))


class ClaudeParser(CliParser):
    def __init__(self, agent_id: str, req: TurnRequest) -> None:
        super().__init__(agent_id, req)
        self.billing = "subscription"
        self.running: dict[str, ToolUse] = {}

    def feed(self, ev: dict[str, Any]) -> Iterator[StreamEvent]:
        kind = ev.get("type")
        if ev.get("parent_tool_use_id"):
            return  # a sub-agent's own steps, its totals still arrive in the final usage
        if kind == "system" and ev.get("subtype") == "init":
            self.result.session_id = str(ev.get("session_id") or "")
            # "none" means the subscription login; anything else is a key that is billed per token.
            if ev.get("apiKeySource") not in (None, "", "none"):
                self.billing = "api_payg"
            yield StreamEvent("status", status="thinking")
        elif kind == "stream_event":
            inner = ev.get("event") or {}
            block, delta = inner.get("content_block") or {}, inner.get("delta") or {}
            if inner.get("type") == "content_block_start" and block.get("type") == "text":
                yield StreamEvent("status", status="drafting")
            elif delta.get("type") == "text_delta" and delta.get("text"):
                yield StreamEvent("text_delta", text=delta["text"])
        elif kind == "assistant":
            yield from self._assistant(ev.get("message") or {})
        elif kind == "user":
            for part in self._parts(ev.get("message") or {}):
                tool = self.running.pop(str(part.get("tool_use_id")), None)
                if tool:
                    yield from self.tool_finished(replace(tool, ok=not part.get("is_error")))
        elif kind == "rate_limit_event":
            yield from self._limits(ev.get("rate_limit_info") or {})
        elif kind == "result":
            self._result(ev)

    @staticmethod
    def _parts(message: dict[str, Any]) -> list[dict[str, Any]]:
        content = message.get("content")
        return [p for p in content if isinstance(p, dict)] if isinstance(content, list) else []

    def _assistant(self, message: dict[str, Any]) -> Iterator[StreamEvent]:
        model = str(message.get("model") or "")
        if model and not model.startswith("<"):  # "<synthetic>" is the CLI speaking, not a model
            self.result.model_used = model
        for part in self._parts(message):
            if part.get("type") == "tool_use":
                tool = describe_tool(str(part.get("name")), part.get("input") or {})
                self.running[str(part.get("id"))] = tool
                yield from self.tool_started(tool)

    def _limits(self, info: dict[str, Any]) -> Iterator[StreamEvent]:
        if info.get("status") == "rejected" and not info.get("isUsingOverage"):
            self.result.quota_exceeded = True
        quotas = [
            Quota(key, WINDOW_LABELS.get(key, key), round(float(w["utilization"]) * 100, 1), w.get("resetsAt"))
            for key, w in (info.get("unifiedWindows") or {}).items()
            if isinstance(w, dict) and w.get("utilization") is not None
        ]
        if quotas:
            yield StreamEvent("quota_update", quotas=quotas)

    def _result(self, ev: dict[str, Any]) -> None:
        res = self.result
        res.session_id = str(ev.get("session_id") or res.session_id)
        # A command left in the background ends after the answer, and the CLI speaks once more. That remark must not replace the answer
        said, text = res.content.strip(), str(ev.get("result") or "").strip()
        failed = ev.get("is_error") and not said
        res.content = said if said and ev.get("is_error") else "\n\n".join(t for t in (said, text) if t)
        res.denied_actions += [
            str(d.get("tool_name") or "tool") for d in ev.get("permission_denials") or [] if isinstance(d, dict)
        ]
        if failed:
            reasons = [str(e) for e in ev.get("errors") or []]
            self.error = text or "\n".join(reasons) or str(ev.get("subtype") or "error")
        else:
            res.quota_exceeded = False
        u = ev.get("usage") or {}
        # Tokens are per run, but total_cost_usd keeps growing when a session is resumed.
        cost = None
        if ev.get("total_cost_usd") is not None:
            total = {"cost_usd": float(ev["total_cost_usd"])}
            share = turn_share(total, res.session_totals, res.resumed)
            cost, res.session_totals = (share["cost_usd"] if share else None), total
        used = Usage(
            int(u.get("input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0),
            int(u.get("cache_creation_input_tokens") or 0), int(u.get("output_tokens") or 0),
            cost_usd=cost, is_estimated=self.billing == "subscription", billing=self.billing,
        )
        res.usage = res.usage + used if res.usage else used


class ClaudeCli(CliProvider):
    id = "claude"
    name = "Claude"
    subtitle = "Anthropic Claude"
    color = "#f59e0b"
    quota_group = "cli:claude:default"
    login_args = ["auth", "login"]
    static_models = [
        {"value": "", "label": "По умолчанию (из Claude)"},
        {"value": "opus", "label": "Opus (макс. глубина)"},
        {"value": "sonnet", "label": "Sonnet (баланс)"},
        {"value": "haiku", "label": "Haiku (быстрая)"},
        {"value": "fable", "label": "Fable"},
    ]
    efforts = [
        {"value": "", "label": "По умолчанию"},
        {"value": "low", "label": "Low"},
        {"value": "medium", "label": "Medium"},
        {"value": "high", "label": "High"},
        {"value": "xhigh", "label": "Extra High (xhigh)"},
        {"value": "max", "label": "Max"},
    ]

    def find(self) -> str:
        roaming = os.environ.get("APPDATA", "")
        return existing_file([
            str(Path(roaming) / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe") if roaming else "",
            shutil.which("claude.exe") or "", shutil.which("claude.cmd") or "", shutil.which("claude") or "",
        ])

    def parser(self, req: TurnRequest) -> ClaudeParser:
        return ClaudeParser(self.id, req)

    def quick(self, model: str, effort: str) -> tuple[str, str]:
        return model or "haiku", "low"

    def live(self, req: TurnRequest) -> ClaudeLive | None:
        exe = self.find()
        return ClaudeLive(self, exe, req) if exe else None

    def command(self, exe: str, req: TurnRequest) -> list[str]:
        cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        if req.access_mode == "full":
            # SPEC §7.2: scoped acceptEdits by default (WITHOUT bare Write/Edit in --allowedTools!); YOLO is opt-in.
            cmd += ["--dangerously-skip-permissions"] if req.yolo else ["--permission-mode", "acceptEdits"]
        elif req.acts:  # the plan mode refuses every tool that is not marked as reading
            cmd += ["--permission-mode", "default", "--disallowedTools", "Edit,Write,NotebookEdit,Bash"]
        else:
            cmd += ["--permission-mode", "plan", "--disallowedTools", "Edit,Write,NotebookEdit"]
        if req.model:
            # In plan mode the CLI runs Sonnet under the alias "haiku", but takes the full name as it is.
            alias = req.model == "haiku" and req.access_mode != "full" and not req.acts
            cmd += ["--model", "claude-haiku-5-5" if alias else req.model]
        if req.effort:
            cmd += ["--effort", req.effort]
        if req.session_id:
            cmd += ["--resume", req.session_id]
        # Without the permission `-p` refuses the web tools: there is nobody to ask.
        web, allowed = "WebSearch,WebFetch", []
        if req.web:
            allowed.append(web)
        else:
            cmd += ["--disallowedTools", web]
        # The servers from the user's own settings would send without asking: connections come through the council only
        cmd.append("--strict-mcp-config")
        if req.council:
            server = {"type": "stdio", "command": req.council.command, "args": req.council.args, "timeout": req.council.timeout * 1000}
            cmd += ["--mcp-config", json.dumps({"mcpServers": {req.council.server: server}}, ensure_ascii=False)]
            allowed.append(f"mcp__{req.council.server}")
        if allowed:
            cmd += ["--allowedTools", ",".join(allowed)]
        for folder in (req.project_dir, *req.extra_dirs):
            if folder and Path(folder).is_dir():
                cmd += ["--add-dir", folder]
        return cmd
