"""Centralized atomic budget reservation before launching N parallel API members (SPEC §5.6)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from .. import storage
from ..providers.base import BaseProvider
from ..providers.http_common import HttpProvider

DEFAULT_MAX_OUTPUT_TOKENS = 4096
FALLBACK_PRICE_IN = 0.000003   # $3 / 1M tokens conservative fallback when API model has no listed price
FALLBACK_PRICE_OUT = 0.000015  # $15 / 1M tokens


class BudgetExceededError(RuntimeError):
    """Raised before a round starts if the atomic reservation would exceed room_budget_limit_usd."""

    def __init__(self, room_id: str, needed_usd: float, remaining_usd: float, limit_usd: float) -> None:
        self.room_id = room_id
        self.needed_usd = needed_usd
        self.remaining_usd = remaining_usd
        self.limit_usd = limit_usd
        super().__init__(
            f"Резерв раунда (${needed_usd:.4f}) превышает остаток бюджета комнаты "
            f"(${remaining_usd:.4f} из ${limit_usd:.2f}). Поднимите лимит или переключитесь на профиль «Эконом»."
        )


@dataclass
class BudgetReservation:
    room_id: str
    per_seat: dict[str, float] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return sum(self.per_seat.values())


def estimate_max_cost(
    provider: BaseProvider,
    model: str,
    est_input_tokens: int,
    max_output_tokens: int | None = None,
) -> float:
    """Upper-bound cost estimate for one turn. Free, local, and subscription turns always reserve $0."""
    caps = provider.capabilities(model)
    if caps.billing_type != "api_payg":
        return 0.0
    if isinstance(provider, HttpProvider):
        info = provider.info(model)
        price_in = info.price_in if info.price_in is not None else FALLBACK_PRICE_IN
        price_out = info.price_out if info.price_out is not None else FALLBACK_PRICE_OUT
        out_tokens = max_output_tokens or min(info.max_output or DEFAULT_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS)
    else:
        price_in, price_out = FALLBACK_PRICE_IN, FALLBACK_PRICE_OUT
        out_tokens = max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS
    return max(0.0, est_input_tokens * price_in + out_tokens * price_out)


class BudgetManager:
    """Per-room asyncio.Lock protecting parallel budget reservations."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._reserved: dict[str, dict[str, float]] = {}  # room_id -> {seat_id: reserved_usd}

    def _lock(self, room_id: str) -> asyncio.Lock:
        lock = self._locks.get(room_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[room_id] = lock
        return lock

    def reserved_total(self, room_id: str) -> float:
        return sum(self._reserved.get(room_id, {}).values())

    async def reserve(self, room_id: str, estimates: dict[str, float]) -> BudgetReservation:
        """Atomically reserve max estimated cost for all seats in a round.

        Raises BudgetExceededError without reserving anything if the room's budget would be exceeded.
        """
        async with self._lock(room_id):
            room = storage.get_room(room_id)
            if not room:
                return BudgetReservation(room_id)
            limit = room.get("budget_limit_usd")
            needed = sum(max(0.0, float(v)) for v in estimates.values())
            if limit is not None:
                spent = float(room.get("budget_spent_usd") or 0.0)
                active = self.reserved_total(room_id)
                remaining = max(0.0, float(limit) - spent - active)
                if needed > remaining + 1e-9:
                    raise BudgetExceededError(room_id, needed, remaining, float(limit))

            bucket = self._reserved.setdefault(room_id, {})
            for sid, amount in estimates.items():
                if amount > 0:
                    bucket[sid] = bucket.get(sid, 0.0) + amount
            return BudgetReservation(room_id, {sid: float(a) for sid, a in estimates.items() if a > 0})

    async def settle(self, room_id: str, seat_id: str, reserved_usd: float) -> None:
        """Release a seat's reservation after its turn finishes (actual cost is booked by storage.add_usage)."""
        if reserved_usd <= 0:
            return
        async with self._lock(room_id):
            bucket = self._reserved.get(room_id)
            if not bucket or seat_id not in bucket:
                return
            left = bucket[seat_id] - reserved_usd
            if left <= 1e-9:
                bucket.pop(seat_id, None)
            else:
                bucket[seat_id] = left
            if not bucket:
                self._reserved.pop(room_id, None)

    async def release(self, reservation: BudgetReservation) -> None:
        """Release an entire reservation (e.g. when a round is cancelled or fails before per-seat settle)."""
        if not reservation.per_seat:
            return
        async with self._lock(reservation.room_id):
            bucket = self._reserved.get(reservation.room_id)
            if not bucket:
                return
            for sid, amount in reservation.per_seat.items():
                if sid in bucket:
                    left = bucket[sid] - amount
                    if left <= 1e-9:
                        bucket.pop(sid, None)
                    else:
                        bucket[sid] = left
            if not bucket:
                self._reserved.pop(reservation.room_id, None)

    def seat_remaining(self, room: dict[str, Any], seat_id: str, seat_reserved: float = 0.0) -> float | None:
        """Remaining USD available to one seat, accounting for other parallel seats' reservations."""
        limit = room.get("budget_limit_usd")
        if limit is None:
            return None
        spent = float(room.get("budget_spent_usd") or 0.0)
        other_reserved = sum(
            amt for sid, amt in self._reserved.get(room["id"], {}).items() if sid != seat_id
        )
        return max(0.0, float(limit) - spent - other_reserved)
