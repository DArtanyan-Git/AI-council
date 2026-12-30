"""Optional AI Polish («✨ Причесать») for dictated transcripts: removes filler words, fixes IT terms and punctuation (SPEC §8.4)."""

from __future__ import annotations

import re
from typing import Any

# Common Russian spoken IT terms & filler words for instant offline deterministic cleanup (0 tokens, <1 ms).
_FILLERS = re.compile(
    r"(?<!\w)(?:ну\s+типа|как\s+бы|короче\s+говоря|типа\s+того|значит\s+так|эм+|ээ+|мм+|аа+)(?!\w)[,\s]*",
    re.IGNORECASE | re.UNICODE,
)
_IT_TERMS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bклаудфл[еэ]р\b", re.I), "Cloudflare"),
    (re.compile(r"\bфаст\s*апи\b", re.I), "FastAPI"),
    (re.compile(r"\bопен\s*роутер\b|\bопен\s*раутер\b", re.I), "OpenRouter"),
    (re.compile(r"\bгит\s*хаб\b|\bгитхаб\b", re.I), "GitHub"),
    (re.compile(r"\bскл\s*лайт\b|\bэскьюлайт\b|\bsqlite\b", re.I), "SQLite"),
    (re.compile(r"\bсвелт\b|\bсвелте\b", re.I), "Svelte"),
    (re.compile(r"\bтайпскрипт\b|\bтайп\s*скрипт\b", re.I), "TypeScript"),
    (re.compile(r"\bтаури\b", re.I), "Tauri"),
    (re.compile(r"\bоллама\b", re.I), "Ollama"),
    (re.compile(r"\bвиспер\b|\bуиспер\b", re.I), "Whisper"),
    (re.compile(r"\bвебсокет\b|\bвеб\s*сокет\b", re.I), "WebSocket"),
    (re.compile(r"\bэмсипи\b|\bмсп\b", re.I), "MCP"),
    (re.compile(r"\bдокер\b", re.I), "Docker"),
    (re.compile(r"\bредис\b", re.I), "Redis"),
    (re.compile(r"\bпостгрес\b", re.I), "Postgres"),
    (re.compile(r"\bтейлскейл\b|\bтейл\s*скейл\b", re.I), "Tailscale"),
]


def deterministic_polish(text: str) -> str:
    """Fast local cleanup: trims filler words, normalizes IT terms, fixes spacing & capitalization."""
    out = (text or "").strip()
    if not out:
        return ""
    out = _FILLERS.sub(" ", out)
    for pattern, canonical in _IT_TERMS:
        out = pattern.sub(canonical, out)
    out = re.sub(r"\s+([,.;:!?])", r"\1", out)
    out = re.sub(r"([,.;:!?])(?=[А-Яа-яЁёA-Za-z])", r"\1 ", out)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    if out:
        out = out[0].upper() + out[1:]
    if out and out[-1] not in ".!?…":
        out += "."
    return out


async def polish_transcript(text: str, *, use_llm: bool = False) -> dict[str, Any]:
    """Clean up a dictated transcript. Uses deterministic local polish by default (instant, 0 tokens)."""
    cleaned = deterministic_polish(text)
    return {
        "original": text,
        "polished": cleaned,
        "mode": "local",
    }
