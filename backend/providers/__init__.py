"""Backends of the council members. Everything outside this package works with BaseProvider only."""

from __future__ import annotations

from .base import BaseProvider, CouncilTools, Quota, StreamEvent, ToolUse, TurnRequest, TurnResult, Usage
from .cli_antigravity import AntigravityCli
from .cli_claude import ClaudeCli
from .cli_codex import CodexCli
from .cli_common import CliProvider

REGISTRY: dict[str, CliProvider] = {p.id: p for p in (AntigravityCli(), ClaudeCli(), CodexCli())}

__all__ = [
    "REGISTRY", "BaseProvider", "CliProvider", "CouncilTools", "Quota", "StreamEvent", "ToolUse", "TurnRequest", "TurnResult", "Usage",
]
