"""How a CLI reaches the connections (SPEC §19.3, §19.4): one server of tools, the council itself, for the time of one turn.

The CLI starts `mcp_bridge.py --turn <file>`. The file holds the address of this program and a token that opens only
the gate of this member and only until the turn ends. So a CLI never gets the keys of the user, never starts the
servers by itself, and every call is seen here.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
from contextlib import contextmanager
from typing import Any, Iterator

from .. import config, mcp_installer
from ..providers.base import CouncilTools
from ..providers.local_tools import ToolBox
from .gate import Gate


class Turns:
    def __init__(self) -> None:
        self._open: dict[str, tuple[Gate, set[asyncio.Task[Any]]]] = {}

    def gate(self, token: str) -> Gate | None:
        return self._open.get(token, (None, set()))[0]

    async def run(self, token: str, name: str, args: dict[str, Any] | None) -> tuple[str, bool]:
        """A call of a CLI. It ends together with the turn: a card must not outlive the member that asked."""
        gate, calls = self._open[token]
        box = ToolBox(gate.room_id)  # the same checks of the arguments as for the members on an API
        box.links = gate
        task = asyncio.create_task(box.run(name, args))
        calls.add(task)
        task.add_done_callback(calls.discard)
        await asyncio.wait({task})
        if task.cancelled():
            return "Ход остановлен.", False
        text, use = task.result()
        return text, use.ok

    @contextmanager
    def open(self, gate: Gate) -> Iterator[CouncilTools]:
        token = secrets.token_urlsafe(32)
        # The same folder every turn: a resumed session of the CLI remembers it
        folder = config.data_dir() / "turns" / f"{gate.room_id}-{gate.seat_id}"
        turn_file = folder / "turn.json"
        command = [mcp_installer.PYTHON_EXE, mcp_installer.BRIDGE_ARG, "--turn", str(turn_file)]
        self._open[token] = gate, set()
        try:
            (folder / ".agents").mkdir(parents=True, exist_ok=True)
            turn_file.write_text(json.dumps({"url": f"http://127.0.0.1:{config.running_port}", "token": token}), encoding="utf-8")
            # Antigravity finds its servers here. By default it drops a call after 3 minutes, and the user may still be reading a card
            entry = {"command": command[0], "args": command[1:], "timeoutSeconds": CouncilTools.timeout}
            (folder / ".agents" / "mcp_config.json").write_text(
                json.dumps({"mcpServers": {CouncilTools.server: entry}}, ensure_ascii=False), encoding="utf-8"
            )
            yield CouncilTools(str(folder), command[0], command[1:], lambda: gate.busy > 0)
        finally:
            _, calls = self._open.pop(token)
            for task in list(calls):
                task.cancel()
            shutil.rmtree(folder, ignore_errors=True)
