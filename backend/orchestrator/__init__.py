"""Orchestrator helpers for P2: <stance> protocol, discussion board compaction, session rollover, and atomic budgets."""

from .budget import BudgetExceededError, BudgetManager, BudgetReservation
from .compactor import format_board, should_rollover, update_discussion_board
from .stance import (
    MAX_STANCE_CHARS,
    STANCE_INSTRUCTION,
    Stance,
    check_consensus,
    format_stance_compact,
    parse_stance,
)

__all__ = [
    "BudgetExceededError",
    "BudgetManager",
    "BudgetReservation",
    "MAX_STANCE_CHARS",
    "STANCE_INSTRUCTION",
    "Stance",
    "check_consensus",
    "format_board",
    "format_stance_compact",
    "parse_stance",
    "should_rollover",
    "update_discussion_board",
]
