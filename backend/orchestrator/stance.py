"""Structured <stance> protocol, resilient fallback parser, compact formatting, and minority-safe consensus check (SPEC §5.3)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

VerdictKind = Literal["agree", "partial", "disagree", "propose"]
VALID_VERDICTS: set[str] = {"agree", "partial", "disagree", "propose"}

MAX_STANCE_CHARS = 800
MAX_SUMMARY_CHARS = 200
MAX_ITEM_CHARS = 120

STANCE_INSTRUCTION = (
    "- В самом конце ответа (кроме `[PASS]`) добавь компактный блок позиции (не длиннее 800 знаков):\n"
    "<stance>\n"
    "verdict: agree | partial | disagree | propose\n"
    "summary: Суть позиции в 1-2 предложениях (до 200 знаков)\n"
    "points:\n"
    "- Тезис (до 120 знаков)\n"
    "risks:\n"
    "- Конкретный риск или возражение (если есть)\n"
    "open_questions:\n"
    "- Открытый вопрос (если есть)\n"
    "</stance>\n"
)

_STANCE_RE = re.compile(r"<stance>\s*(.*?)\s*</stance>", re.IGNORECASE | re.DOTALL)
_RISK_KEYWORDS = re.compile(
    r"\b(риск|опасн|уязвим|проблем|возраж|нельзя|сломает|потер|утечк|недостат|ограничен|"
    r"risk|danger|vulnerab|problem|concern|disagree|break|leak|pitfall|caveat|blocker)",
    re.IGNORECASE,
)
_DISAGREE_KEYWORDS = re.compile(
    r"\b(не соглас|против|возража|ошибочн|неверн|категорически|disagree|oppose|wrong|reject)",
    re.IGNORECASE,
)
_AGREE_KEYWORDS = re.compile(
    r"\b(соглас|поддержива|подтвержда|полностью разделя|agree|support|concur|lgtm)",
    re.IGNORECASE,
)


@dataclass
class Stance:
    verdict: VerdictKind = "propose"
    summary: str = ""
    points: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    parsed_from_xml: bool = True

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Stance | None:
        if not isinstance(data, dict) or not data:
            return None
        verdict = str(data.get("verdict") or "propose").strip().lower()
        if verdict not in VALID_VERDICTS:
            verdict = "propose"
        return cls(
            verdict=verdict,  # type: ignore[arg-type]
            summary=str(data.get("summary") or "")[:MAX_SUMMARY_CHARS],
            points=[str(x)[:MAX_ITEM_CHARS] for x in (data.get("points") or []) if str(x).strip()][:6],
            risks=[str(x)[:MAX_ITEM_CHARS] for x in (data.get("risks") or []) if str(x).strip()][:6],
            open_questions=[str(x)[:MAX_ITEM_CHARS] for x in (data.get("open_questions") or []) if str(x).strip()][:4],
            parsed_from_xml=bool(data.get("parsed_from_xml", True)),
        )


def _clean_line(s: str, limit: int = MAX_ITEM_CHARS) -> str:
    cleaned = re.sub(r"\s+", " ", s.strip().lstrip("-*•–— ").strip())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _is_empty_marker(s: str) -> bool:
    low = s.strip().lower().strip(".-—()[]")
    return not low or low in {"нет", "none", "n/a", "отсутствуют", "нет рисков", "нет вопросов", "no", "null"}


def _parse_xml_body(body: str) -> Stance:
    verdict: VerdictKind = "propose"
    summary = ""
    lists: dict[str, list[str]] = {"points": [], "risks": [], "open_questions": []}
    current_list: str | None = None

    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = re.match(r"^(verdict|summary|points|risks|open_questions)\s*:\s*(.*)$", line, re.IGNORECASE)
        if m:
            key, val = m.group(1).lower(), m.group(2).strip()
            if key == "verdict":
                cand = val.split()[0].lower().strip(".,;:|") if val else "propose"
                if cand in VALID_VERDICTS:
                    verdict = cand  # type: ignore[assignment]
                current_list = None
            elif key == "summary":
                summary = _clean_line(val, MAX_SUMMARY_CHARS)
                current_list = None
            else:
                current_list = key
                if val and not _is_empty_marker(val):
                    lists[key].append(_clean_line(val, MAX_ITEM_CHARS))
        elif current_list and (line.startswith(("-", "*", "•", "–", "—")) or re.match(r"^\d+[.)]\s+", line)):
            item = re.sub(r"^\d+[.)]\s+", "", line)
            cleaned = _clean_line(item, MAX_ITEM_CHARS)
            if cleaned and not _is_empty_marker(cleaned):
                lists[current_list].append(cleaned)
        elif current_list is None and not summary:
            summary = _clean_line(line, MAX_SUMMARY_CHARS)

    return Stance(
        verdict=verdict,
        summary=summary,
        points=lists["points"][:6],
        risks=lists["risks"][:6],
        open_questions=lists["open_questions"][:4],
        parsed_from_xml=True,
    )


def _heuristic_stance(text: str) -> Stance:
    """Extract a usable Stance when a model omitted <stance>, so the round never breaks (SPEC §5.3)."""
    stripped = re.sub(r"```[\s\S]*?```", "", text or "").strip()
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]

    # First 1-2 non-heading sentences for summary
    prose = " ".join(ln.lstrip("# ").strip() for ln in lines[:4])
    sentences = re.split(r"(?<=[.!?])\s+", prose)
    summary = _clean_line(" ".join(sentences[:2]) if sentences else prose, MAX_SUMMARY_CHARS)

    points: list[str] = []
    risks: list[str] = []
    open_questions: list[str] = []

    for ln in lines:
        is_bullet = bool(re.match(r"^(?:[-*•–—]|\d+[.)])\s+", ln))
        item = _clean_line(re.sub(r"^\d+[.)]\s+", "", ln), MAX_ITEM_CHARS)
        if not item:
            continue
        if item.endswith("?") and len(open_questions) < 3:
            open_questions.append(item)
        elif _RISK_KEYWORDS.search(item) and len(risks) < 4:
            risks.append(item)
        elif is_bullet and len(points) < 4:
            points.append(item)

    if not points and summary:
        points.append(_clean_line(summary, MAX_ITEM_CHARS))

    head_sample = " ".join(lines[:3])
    if _DISAGREE_KEYWORDS.search(head_sample):
        verdict: VerdictKind = "disagree"
    elif _AGREE_KEYWORDS.search(head_sample):
        verdict = "partial" if risks else "agree"
    else:
        verdict = "propose"

    return Stance(
        verdict=verdict,
        summary=summary or "Позиция сформулирована в тексте ответа.",
        points=points,
        risks=risks,
        open_questions=open_questions,
        parsed_from_xml=False,
    )


def parse_stance(text: str, *, is_pass: bool = False, pass_note: str = "") -> tuple[str, Stance]:
    """Strip <stance>...</stance> for clean display and return (display_text, Stance).

    If the model forgot <stance>, falls back to a deterministic heuristic extractor.
    """
    if is_pass:
        note = _clean_line(pass_note or text or "Возражений нет.", MAX_SUMMARY_CHARS)
        return (pass_note or text).strip(), Stance(verdict="agree", summary=note, parsed_from_xml=True)

    matches = list(_STANCE_RE.finditer(text or ""))
    if matches:
        last = matches[-1]
        stance = _parse_xml_body(last.group(1))
        display = (text[: last.start()] + text[last.end() :]).strip()
        if not stance.summary and display:
            stance.summary = _heuristic_stance(display).summary
        return display or text.strip(), stance

    return (text or "").strip(), _heuristic_stance(text or "")


def format_stance_compact(
    seat_name: str,
    round_num: int,
    message_id: int,
    stance: Stance,
    *,
    is_pass: bool = False,
    changed_summary: str = "",
) -> str:
    """Compact <= 800 char representation of a colleague's stance for Round 2+ prompts (SPEC §5.3)."""
    if is_pass:
        return f"[{seat_name} (Раунд {round_num}, id:{message_id}) — ПАС]: {stance.summary}"

    parts: list[str] = [f"[{seat_name} (Раунд {round_num}, id:{message_id}) | verdict={stance.verdict}]:"]
    if stance.summary:
        parts.append(f"Суть: {stance.summary}")
    if stance.points:
        parts.append("Тезисы: " + "; ".join(stance.points))
    if stance.risks:
        parts.append("Риски: " + "; ".join(stance.risks))
    if stance.open_questions:
        parts.append("Вопросы: " + "; ".join(stance.open_questions))
    if changed_summary:
        parts.append(f"Правки: {changed_summary}")

    text = "\n".join(parts)
    if len(text) > MAX_STANCE_CHARS:
        text = text[: MAX_STANCE_CHARS - 1].rstrip() + "…"
    return text


def check_consensus(entries: list[tuple[str, str, Stance | None, bool]]) -> dict[str, Any]:
    """Evaluate consensus & minority-risk protection for a finished round (SPEC §5.3).

    `entries`: list of `(seat_id, seat_name, stance, is_pass)` for all active non-error respondents.
    Autostop triggers ONLY when every active respondent returned `agree` with NO risks (or `[PASS]`).
    Any risk raised with `disagree`/`partial` (or even `agree`/`propose`) blocks autostop and is preserved.
    """
    counts = {"agree": 0, "partial": 0, "disagree": 0, "propose": 0, "pass": 0}
    minority_risks: list[dict[str, str]] = []
    all_agree_clean = bool(entries)

    for seat_id, seat_name, stance, is_pass in entries:
        if is_pass:
            counts["pass"] += 1
            continue
        if stance is None:
            all_agree_clean = False
            continue
        counts[stance.verdict] = counts.get(stance.verdict, 0) + 1
        for risk in stance.risks:
            minority_risks.append({
                "seat_id": seat_id,
                "seat_name": seat_name,
                "verdict": stance.verdict,
                "risk": risk,
            })
        if stance.verdict != "agree" or stance.risks:
            all_agree_clean = False

    return {
        "consensus_reached": all_agree_clean and not minority_risks,
        "minority_risks": minority_risks,
        "counts": counts,
    }
