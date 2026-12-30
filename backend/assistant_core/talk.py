"""What makes the character answer without delay: the open conversation with a model, speech by sentences, and the clock."""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections import deque
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .. import storage
from ..providers.base import TurnRequest
from ..providers.cli_common import CliProvider
from ..providers.live import LiveCli, LiveError
from . import awareness
from .toolbox import AssistantToolBox

IDLE = 15 * 60  # seconds: an open CLI takes a few hundred megabytes

# ---------- Speech ----------

_END = re.compile(r"[.!?…]+[\"»”)\]]*(?=\s)|\n+")
_ABBREVIATION = re.compile(r"(?:^|[\s(«\"])(?:\w{1,2}|\d+|руб|тыс|млн|стр|напр|etc|e\.g|i\.e|mr|mrs|dr)\.$", re.I)
_CLAUSE = re.compile(r"[,;:—–]\s")
_TAG = re.compile(r"<council_action>[\s\S]*?</council_action>", re.I)
FIRST = 45  # letters: of a long first sentence the voice gets the beginning, it is ready to sound sooner


class Aloud:
    """Gives the voice each sentence as soon as the model has written it, not the whole answer at the end."""

    def __init__(self, send: Callable[[dict[str, Any]], Awaitable[None]], clock: Clock) -> None:
        self.id = uuid.uuid4().hex[:10]
        self._send, self._clock = send, clock
        self._buffer = ""
        self.said = False

    async def feed(self, piece: str | None) -> None:
        """None: the model has gone to use a tool, so the sentence is over."""
        if piece is None:
            await self._say(self._buffer)
            self._buffer = ""
            return
        self._clock.mark("model")
        self._buffer = _TAG.sub("", self._buffer + piece)
        while (cut := self._cut()) > 0:
            sentence, self._buffer = self._buffer[:cut], self._buffer[cut:]
            await self._say(sentence)

    def _cut(self) -> int:
        text = self._buffer
        tag = re.search(r"<(?=$|c)|```", text)  # an order for the app or code: the voice waits for its end
        whole = text[:tag.start()] if tag else text
        for m in _END.finditer(whole):
            if m[0][0] != "." or not _ABBREVIATION.search(whole[:m.start() + 1]):
                return m.end()
        if not self.said and len(whole) > FIRST:
            clause = next((m for m in _CLAUSE.finditer(whole) if m.start() > 20), None)
            return clause.end() if clause else 0
        return 0

    async def _say(self, text: str) -> None:
        text = re.sub(r"```[\s\S]*?(?:```|$)", " ", text)
        if not re.search(r"\w", text) or text.lstrip().startswith("<council"):
            return
        self.said = True
        self._clock.mark("sentence")
        await self._send({"type": "assistant_say", "id": self.id, "text": text.strip()})

    async def close(self) -> None:
        await self.feed(None)


# ---------- The clock ----------

@dataclass
class Clock:
    """Where the time of one answer goes, milliseconds from the moment the phrase has come."""

    who: str = ""
    started: float = field(default_factory=time.perf_counter)
    marks: dict[str, int] = field(default_factory=dict)
    tools: int = 0

    def mark(self, name: str) -> None:
        self.marks.setdefault(name, round((time.perf_counter() - self.started) * 1000))

    def done(self) -> dict[str, Any]:
        self.mark("total")
        took = {"at": storage.utc_now(), "who": self.who, "tools": self.tools, **self.marks}
        history.append(took)
        return took


history: deque[dict[str, Any]] = deque(maxlen=60)


def heard(took: dict[str, Any]) -> None:
    """The desktop shell adds what only it knows: the pause after the phrase, hearing and the start of the voice."""
    if history:
        history[-1].update({k: round(v) for k, v in took.items() if k in ("pause", "hearing", "voice", "sound") and isinstance(v, (int, float)) and 0 <= v < 600_000})


def summary() -> dict[str, Any]:
    """The middle of the last answers, apart for each one who answered."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for took in history:
        groups.setdefault(took["who"], []).append(took)

    def middle(rows: list[dict[str, Any]], name: str) -> int | None:
        values = sorted(r[name] for r in rows if name in r)
        return values[len(values) // 2] if values else None

    names = ("pause", "hearing", "ready", "model", "sentence", "voice", "sound", "total")
    return {
        "last": dict(history[-1]) if history else None,
        "groups": [{"who": who, "count": len(rows), **{n: middle(rows, n) for n in names}} for who, rows in groups.items()],
    }


# ---------- The open conversation ----------

class Conversation:
    """One open CLI. Started when the character appears or hears its name, so the phrase finds it ready."""

    def __init__(self) -> None:
        self.live: LiveCli | None = None
        self.box: AssistantToolBox | None = None
        self._key: Any = None
        self._gate: AbstractContextManager[Any] | None = None
        self._lock = asyncio.Lock()
        self._seen, self._facts, self._used = 0, "", 0.0
        self._sleeper: asyncio.Task[None] | None = None

    async def open(self, provider: CliProvider, base: TurnRequest, box: AssistantToolBox, turns: Any) -> bool:
        """Make the program ready. False: this CLI answers only the ordinary way."""
        key = (provider.id, base.model, base.effort, base.web, base.project_dir, tuple(base.system), tuple(t.name for t in box.specs()), box.computer_too)
        async with self._lock:
            self._used = time.monotonic()
            if self.live and self.live.alive and self._key == key and not self.live.worn:
                return True
            await self._close()
            gate = turns.open(box)
            base.council = gate.__enter__()
            live = provider.live(base)
            if live is None:
                gate.__exit__(None, None, None)
                return False
            try:
                await live.start()
            except (LiveError, OSError):
                gate.__exit__(None, None, None)
                raise
            except asyncio.CancelledError:
                await asyncio.shield(live.stop())
                gate.__exit__(None, None, None)
                raise
            self.live, self.box, self._gate, self._key = live, box, gate, key
            self._seen, self._facts = 0, ""
            if not self._sleeper or self._sleeper.done():
                self._sleeper = asyncio.create_task(self._sleep())
            return True

    def prompt(self, room_id: str, name: str, text: str, asked_id: int, active_room: dict[str, Any] | None) -> str:
        """The program remembers the conversation: tell only what is new since its last answer."""
        facts = awareness.facts(active_room)
        if not self._seen:
            prompt, _ = awareness.build_assistant_prompt(room_id, name, text, exclude_msg_id=asked_id, active_room=active_room, tools=True)
        else:
            missed = [m for m in storage.get_messages(room_id, limit=12) if self._seen < int(m["id"]) < asked_id and m["sender"] != "system"]
            parts = [facts] if facts != self._facts else []
            if missed:
                parts.append("=== БЕЗ ТЕБЯ ===\n" + awareness.dialogue(missed))
            prompt = "\n\n".join([*parts, awareness.question(text)])
        self._facts = facts
        return prompt

    def answered(self, message_id: int) -> None:
        self._seen, self._used = message_id, time.monotonic()

    async def close(self) -> None:
        async with self._lock:
            await self._close()

    async def _close(self) -> None:
        live, self.live, gate, self._gate, self.box, self._key = self.live, None, self._gate, None, None, None
        if live:
            await live.stop()
        if gate:
            with suppress(KeyError):
                gate.__exit__(None, None, None)

    async def _sleep(self) -> None:
        while self.live:
            await asyncio.sleep(30)
            if self.live and time.monotonic() - self._used > IDLE:
                await self.close()


conversation = Conversation()
