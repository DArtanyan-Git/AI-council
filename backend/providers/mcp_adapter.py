"""Members who answer from an app that is open on the computer: Claude Desktop, Antigravity or Codex through mcp_bridge.py.

The app comes for its turn by itself, so nothing can be launched. In a round the answer simply arrives as a message.
Where the council needs one particular answer (the summary or the verdict), stream() leaves the request in the box and
waits until the app posts the answer or the user presses Stop.
"""

from __future__ import annotations

import asyncio
import time
from typing import AsyncIterator

from .base import BaseProvider, Capabilities, StreamEvent, TurnRequest, TurnResult

PRESENT = 300  # seconds since the last call of the bridge


class McpApp(BaseProvider):
    static_models: list[dict[str, str]] = []
    efforts: list[dict[str, str]] = []

    def __init__(self, cli: BaseProvider) -> None:
        self.id, self.name, self.subtitle, self.color = cli.id, cli.name, cli.subtitle, cli.color
        self.quota_group = cli.quota_group  # the app and the CLI spend the same subscription
        self._seen = 0.0
        self._waiting: dict[str, tuple[str, asyncio.Future[str]]] = {}  # room -> request and its answer

    def heartbeat(self) -> None:
        self._seen = time.time()

    def presence(self) -> dict[str, object]:
        age = int(time.time() - self._seen) if self._seen else None
        return {"connected": self.available(), "last_seen_seconds": age}

    def available(self) -> bool:
        return time.time() - self._seen < PRESENT

    def capabilities(self, model: str = "") -> Capabilities:
        return Capabilities(False, True, True, True, True, False, "subscription", self.quota_group)

    def request(self, room_id: str) -> str:
        """What the council is waiting for in this room, empty when it waits for nothing in particular."""
        return self._waiting[room_id][0] if room_id in self._waiting else ""

    def deliver(self, room_id: str, content: str) -> bool:
        """Give the posted answer to whoever waits for it. False: it is an ordinary message."""
        waiting = self._waiting.pop(room_id, None)
        if not waiting or waiting[1].done():
            return False
        waiting[1].set_result(content)
        return True

    async def stream(self, req: TurnRequest) -> AsyncIterator[StreamEvent]:
        started = time.monotonic()
        room_id = req.cache_key.split(":")[1]
        answer: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._waiting[room_id] = (req.prompt, answer)
        try:
            yield StreamEvent("status", status="waiting_app", detail=self.name)
            text = (await answer).strip()
        finally:
            if self._waiting.get(room_id, ("", None))[1] is answer:
                del self._waiting[room_id]
        # The app does not tell which model it used or what it has spent.
        yield StreamEvent("done", result=TurnResult(
            self.id, text, model_used="", duration_ms=int((time.monotonic() - started) * 1000)))
