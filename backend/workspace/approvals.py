"""Cards that ask the user before a command. The member waits; silence means no."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Awaitable, Callable

from .tools import Verdict

WAIT_SECONDS = 15 * 60


class Approvals:
    def __init__(self, broadcast: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self.broadcast = broadcast
        self._open: dict[str, tuple[dict[str, Any], asyncio.Future[Verdict]]] = {}

    def pending(self, room_id: str) -> list[dict[str, Any]]:
        return [card for card, _ in self._open.values() if card["room_id"] == room_id]

    async def ask(self, room_id: str, seat_id: str, folder: str, command: str, reason: str) -> Verdict:
        card = {"id": uuid.uuid4().hex, "room_id": room_id, "seat_id": seat_id, "folder": folder, "command": command, "reason": reason}
        answer: asyncio.Future[Verdict] = asyncio.get_running_loop().create_future()
        self._open[card["id"]] = card, answer
        try:
            await self.broadcast({"type": "approval_requested", "room_id": room_id, "approval": card})
            return await asyncio.wait_for(answer, WAIT_SECONDS)
        except asyncio.TimeoutError:
            return "deny"
        finally:
            del self._open[card["id"]]
            await self.broadcast({"type": "approval_closed", "room_id": room_id, "id": card["id"]})

    def answer(self, room_id: str, card_id: str, verdict: Verdict) -> bool:
        card, future = self._open.get(card_id, ({}, None))
        if future is None or future.done() or card["room_id"] != room_id:
            return False
        # What asks every time cannot be allowed in advance
        future.set_result("once" if verdict == "turn" and card["reason"] else verdict)
        return True
