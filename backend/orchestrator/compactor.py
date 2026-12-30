"""Discussion Board (summary_board_json) rolling compaction and Session Rollover policy (SPEC §5.3, §5.5)."""

from __future__ import annotations

from typing import Any

from .stance import Stance, parse_stance

DEFAULT_ROLLOVER_RATIO = 0.65
DEFAULT_ROLLOVER_ROUNDS = 6
DEFAULT_CONTEXT_WINDOW = 128_000


def empty_board() -> dict[str, Any]:
    return {
        "goal": "",
        "agreed": [],
        "disagreements": [],
        "minority_risks": [],
        "open_questions": [],
        "rounds_covered": 0,
        "decisions_by_round": [],
    }


def _dedup_append(target: list[str], item: str, limit: int = 12) -> None:
    norm = item.strip()
    if not norm:
        return
    low = norm.casefold()
    if any(existing.casefold() == low for existing in target):
        return
    target.append(norm)
    if len(target) > limit:
        del target[:-limit]


def update_discussion_board(
    current_board: dict[str, Any] | None,
    round_messages: list[dict[str, Any]],
    round_num: int,
) -> dict[str, Any]:
    """Deterministically update the structured Discussion Board after a round finishes.

    Preserves minority risks and disagreements so rolling compaction never loses critical warnings.
    """
    board = empty_board()
    if isinstance(current_board, dict):
        for k in board:
            if k in current_board and isinstance(current_board[k], type(board[k])):
                board[k] = list(current_board[k]) if isinstance(board[k], list) else current_board[k]

    # Goal comes from the first user message if not set yet
    if not board["goal"]:
        for m in round_messages:
            if m.get("sender") == "user" and (m.get("content") or "").strip():
                goal_text = " ".join(m["content"].split())
                board["goal"] = goal_text[:320] + ("…" if len(goal_text) > 320 else "")
                break

    round_summaries: list[str] = []
    round_verdicts: dict[str, int] = {}

    for m in round_messages:
        if m.get("sender_type") != "seat" or m.get("is_error"):
            continue
        label = m.get("sender_label") or m.get("sender") or "Участник"
        is_pass = bool(m.get("is_pass") or (m.get("meta") or {}).get("is_pass"))
        stance = Stance.from_dict(m.get("stance"))
        if stance is None:
            _, stance = parse_stance(m.get("content") or "", is_pass=is_pass)

        round_verdicts[stance.verdict] = round_verdicts.get(stance.verdict, 0) + 1
        if stance.summary:
            round_summaries.append(f"{label} ({stance.verdict}): {stance.summary}")

        if stance.verdict == "agree" and stance.summary:
            _dedup_append(board["agreed"], stance.summary, limit=12)
        elif stance.verdict == "propose":
            if stance.summary:
                _dedup_append(board["agreed"], stance.summary, limit=12)
            for pt in stance.points[:2]:
                _dedup_append(board["agreed"], pt, limit=12)
        elif stance.verdict in ("disagree", "partial") and stance.summary:
            _dedup_append(board["disagreements"], f"{label}: {stance.summary}", limit=10)
            for pt in stance.points[:2]:
                _dedup_append(board["agreed"], pt, limit=12)

        for risk in stance.risks:
            _dedup_append(board["minority_risks"], f"{label}: {risk}", limit=12)

        for q in stance.open_questions:
            _dedup_append(board["open_questions"], q, limit=8)

    if round_num > board["rounds_covered"]:
        board["rounds_covered"] = round_num

    if round_summaries:
        entry = {
            "round": round_num,
            "verdicts": round_verdicts,
            "highlights": round_summaries[:5],
        }
        existing_rounds = [r for r in board["decisions_by_round"] if r.get("round") != round_num]
        existing_rounds.append(entry)
        board["decisions_by_round"] = existing_rounds[-6:]

    return board


def format_board(board: dict[str, Any] | None) -> str:
    """Render the Discussion Board into a compact prompt block."""
    if not isinstance(board, dict) or not any(
        board.get(k) for k in ("goal", "agreed", "disagreements", "minority_risks", "open_questions")
    ):
        return ""
    lines: list[str] = ["=== ДОСКА ДИСКУССИИ ==="]
    if board.get("goal"):
        lines.append(f"Цель: {board['goal']}")
    if board.get("agreed"):
        lines.append("Принято / ключевые тезисы:")
        lines.extend(f"- {item}" for item in board["agreed"][-10:])
    if board.get("disagreements"):
        lines.append("Разногласия:")
        lines.extend(f"- {item}" for item in board["disagreements"][-6:])
    if board.get("minority_risks"):
        lines.append("Риски меньшинства (обязательно учесть):")
        lines.extend(f"- {item}" for item in board["minority_risks"][-8:])
    if board.get("open_questions"):
        lines.append("Открытые вопросы:")
        lines.extend(f"- {item}" for item in board["open_questions"][-5:])
    return "\n".join(lines)


def should_rollover(
    context_tokens_est: int,
    context_window: int = DEFAULT_CONTEXT_WINDOW,
    rounds_since_rollover: int = 0,
    *,
    threshold_ratio: float = DEFAULT_ROLLOVER_RATIO,
    max_rounds: int = DEFAULT_ROLLOVER_ROUNDS,
) -> bool:
    """Decide whether a seat session should roll over to a fresh session seeded with the Discussion Board (SPEC §5.5)."""
    window = context_window if context_window > 0 else DEFAULT_CONTEXT_WINDOW
    if rounds_since_rollover >= max_rounds:
        return True
    return context_tokens_est >= int(window * threshold_ratio)
