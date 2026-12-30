"""Local cross-chat memory via SQLite FTS5, citations, global Ctrl+K search, and personal preferences (SPEC §6)."""

from __future__ import annotations

import json
import re
from typing import Any

from . import project_context, storage

MAX_MEMORY_TOKENS = 1500
CHARS_PER_TOKEN = 3  # conservative for Russian + code
MAX_MEMORY_CHARS = MAX_MEMORY_TOKENS * CHARS_PER_TOKEN  # 4500 chars
MAX_MEMORY_HITS = 5
MAX_PREFERENCES = 10


def _fts_query(raw: str) -> str:
    """Turn arbitrary user/model query text into a safe FTS5 MATCH expression."""
    tokens = re.findall(r"[\w]+", raw or "", re.UNICODE)
    if not tokens:
        return ""
    # Prefix match on longer tokens improves Russian inflection recall
    parts = [f'"{t}"*' if len(t) >= 4 else f'"{t}"' for t in tokens[:10]]
    return " OR ".join(parts)


def _is_round1_isolated(room_id: str) -> bool:
    """True while a room is actively collecting independent Round 1 replies (SPEC §5.2, §6.2)."""
    room = storage.get_room(room_id)
    if not room:
        return False
    return int(room.get("current_round") or 0) == 1 and room.get("round_status") == "collecting"


def search_history(
    query: str,
    room_id: str = "",
    *,
    max_results: int = MAX_MEMORY_HITS,
    max_tokens: int = MAX_MEMORY_TOKENS,
    isolate_round1: bool | None = None,
) -> dict[str, Any]:
    """Pull relevant fragments from past rooms and messages with a hard token cap (<= 1500 tokens).

    Ranks room summary boards higher than raw messages (SPEC §6.2).
    During independent Round 1, strictly excludes the current room and its in-flight Round 1 messages.
    """
    q = (query or "").strip()
    if not q:
        return {"query": q, "hits": [], "tokens_est": 0, "truncated": False}

    max_results = max(1, min(MAX_MEMORY_HITS, int(max_results)))
    char_budget = max(300, min(MAX_MEMORY_TOKENS, int(max_tokens)) * CHARS_PER_TOKEN)
    hide_current_room = _is_round1_isolated(room_id) if isolate_round1 is None else bool(isolate_round1 and room_id)

    terms = [t.casefold() for t in re.findall(r"[\w]+", q, re.UNICODE) if len(t) >= 2]
    candidates: list[tuple[float, dict[str, Any]]] = []

    with storage.get_conn() as conn:
        # 1. Summary boards & digests of rooms (ranked above raw messages)
        rooms_rows = conn.execute(
            "SELECT id, title, summary_board_json, summary_digest, updated_at FROM rooms ORDER BY updated_at DESC"
        ).fetchall()
        for r in rooms_rows:
            if hide_current_room and r["id"] == room_id:
                continue
            board_raw = r["summary_board_json"] or ""
            digest = r["summary_digest"] or ""
            combined = f"{r['title']} {board_raw} {digest}".casefold()
            score = sum(3.0 for t in terms if t in combined)
            if score <= 0:
                continue
            snippet_parts: list[str] = []
            try:
                board = json.loads(board_raw) if board_raw else {}
            except ValueError:
                board = {}
            if isinstance(board, dict):
                if board.get("goal"):
                    snippet_parts.append(f"Цель: {board['goal']}")
                if board.get("agreed"):
                    snippet_parts.append("Принято: " + "; ".join(board["agreed"][-3:]))
                if board.get("minority_risks"):
                    snippet_parts.append("Риски: " + "; ".join(board["minority_risks"][-3:]))
            if not snippet_parts and digest:
                snippet_parts.append(digest[:500])
            if snippet_parts:
                candidates.append((
                    score + 10.0,  # priority boost for room summaries
                    {
                        "kind": "summary_board",
                        "source_room_id": r["id"],
                        "room_title": r["title"],
                        "source_message_id": None,
                        "sender_label": "Доска дискуссии",
                        "round_num": 0,
                        "snippet": "\n".join(snippet_parts)[:800],
                    },
                ))

        # 2. FTS5 search over messages (content + stance_json)
        fts = _fts_query(q)
        if fts:
            try:
                rows = conn.execute(
                    """
                    SELECT m.id, m.room_id, r.title AS room_title, m.sender_label, m.round_num,
                           m.content, m.stance_json, bm25(messages_fts) AS rank
                    FROM messages_fts
                    JOIN messages m ON m.id = messages_fts.rowid
                    JOIN rooms r ON r.id = m.room_id
                    WHERE messages_fts MATCH ?
                      AND m.sender != 'system'
                      AND m.is_error = 0
                    ORDER BY rank
                    LIMIT 25
                    """,
                    (fts,),
                ).fetchall()
            except Exception:
                rows = []

            for row in rows:
                if hide_current_room and row["room_id"] == room_id:
                    continue
                # Stance-bearing messages rank slightly higher than raw chatter
                has_stance = bool((row["stance_json"] or "").strip())
                rank_score = -float(row["rank"] or 0.0) + (2.0 if has_stance else 0.0)
                text = (row["content"] or "").strip()
                if has_stance:
                    try:
                        st = json.loads(row["stance_json"])
                        summary = st.get("summary") or ""
                        if summary:
                            text = f"[Позиция: {st.get('verdict', '')}] {summary}\n{text[:400]}"
                    except ValueError:
                        pass
                candidates.append((
                    rank_score,
                    {
                        "kind": "stance" if has_stance else "message",
                        "source_room_id": row["room_id"],
                        "room_title": row["room_title"],
                        "source_message_id": int(row["id"]),
                        "sender_label": row["sender_label"],
                        "round_num": int(row["round_num"] or 0),
                        "snippet": text[:700],
                    },
                ))

    candidates.sort(key=lambda pair: -pair[0])

    selected: list[dict[str, Any]] = []
    used_chars = 0
    truncated = False
    for _, hit in candidates:
        if len(selected) >= max_results:
            truncated = True
            break
        room_left = char_budget - used_chars
        if room_left < 120:
            truncated = True
            break
        snip = hit["snippet"]
        if len(snip) > room_left:
            snip = snip[: room_left - 1].rstrip() + "…"
            truncated = True
        entry = {**hit, "snippet": snip}
        used_chars += len(snip) + 60
        selected.append(entry)

    return {
        "query": q,
        "hits": selected,
        "tokens_est": used_chars // CHARS_PER_TOKEN,
        "truncated": truncated,
    }


def read_message(
    message_id: int,
    caller_room_id: str = "",
    caller_seat_id: str = "",
    *,
    isolate_round1: bool | None = None,
    max_chars: int = 8000,
) -> dict[str, Any]:
    """Read the full text of one message (on-demand pull when Round 2+ delivered only <stance>, or from memory).

    Enforces Phase 1 Anti-Anchoring: a seat cannot peek at colleagues' Round 1 answers while Round 1 is collecting.
    """
    with storage.get_conn() as conn:
        row = conn.execute(
            """
            SELECT m.*, r.title AS room_title
            FROM messages m
            JOIN rooms r ON r.id = m.room_id
            WHERE m.id = ?
            """,
            (int(message_id),),
        ).fetchone()
    if not row:
        return {"ok": False, "error": f"Сообщение #{message_id} не найдено."}

    hide_r1 = _is_round1_isolated(caller_room_id) if isolate_round1 is None else bool(isolate_round1 and caller_room_id)
    if (
        hide_r1
        and row["room_id"] == caller_room_id
        and int(row["round_num"] or 0) == 1
        and row["sender_type"] == "seat"
        and row["seat_id"] != caller_seat_id
    ):
        return {
            "ok": False,
            "blocked": True,
            "error": "Ответы коллег в независимом Раунде 1 скрыты до его завершения.",
        }

    content = str(row["content"] or "")
    if len(content) > max_chars:
        content = content[:max_chars] + "\n… [обрезано по лимиту]"
    return {
        "ok": True,
        "id": int(row["id"]),
        "room_id": row["room_id"],
        "room_title": row["room_title"],
        "sender_label": row["sender_label"],
        "round_num": int(row["round_num"] or 0),
        "content": content,
        "created_at": row["created_at"],
    }


def record_citations(message_id: int, citations: list[dict[str, Any]]) -> None:
    """Save which memory sources informed a seat's reply (SPEC §6.2)."""
    if not citations:
        return
    seen: set[tuple[str, int | None]] = set()
    rows: list[tuple[int, str, int | None, str]] = []
    for c in citations:
        key = (str(c.get("source_room_id") or ""), c.get("source_message_id"))
        if not key[0] or key in seen:
            continue
        seen.add(key)
        rows.append((int(message_id), key[0], key[1], str(c.get("snippet") or "")[:300]))
    if not rows:
        return
    with storage.get_conn() as conn:
        conn.executemany(
            "INSERT INTO memory_citations (message_id, source_room_id, source_message_id, snippet) VALUES (?,?,?,?)",
            rows,
        )


def get_citations(message_id: int) -> list[dict[str, Any]]:
    with storage.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.message_id, c.source_room_id, c.source_message_id, c.snippet, r.title AS room_title
            FROM memory_citations c
            LEFT JOIN rooms r ON r.id = c.source_room_id
            WHERE c.message_id = ?
            """,
            (int(message_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def global_search(query: str, active_room_id: str = "", limit: int = 25) -> dict[str, Any]:
    """Powers Ctrl+K / Cmd+K palette across all rooms, decisions, messages (FTS5), and project files (SPEC §6.2)."""
    q = (query or "").strip()
    if not q:
        return {"query": q, "rooms": [], "messages": [], "files": []}

    q_low = q.casefold()
    rooms_hits: list[dict[str, Any]] = []
    msg_hits: list[dict[str, Any]] = []
    file_hits: list[dict[str, Any]] = []

    with storage.get_conn() as conn:
        for r in conn.execute(
            "SELECT id, title, project_dir, summary_board_json, summary_digest, updated_at FROM rooms ORDER BY updated_at DESC"
        ).fetchall():
            if q_low in f"{r['title']} {r['summary_board_json']} {r['summary_digest']}".casefold():
                rooms_hits.append({
                    "id": r["id"],
                    "title": r["title"],
                    "project_dir": r["project_dir"],
                    "updated_at": r["updated_at"],
                })
                if len(rooms_hits) >= limit:
                    break

        fts = _fts_query(q)
        if fts:
            try:
                rows = conn.execute(
                    """
                    SELECT m.id, m.room_id, r.title AS room_title, m.sender_label, m.round_num,
                           snippet(messages_fts, 0, '[', ']', '…', 24) AS snippet, m.created_at
                    FROM messages_fts
                    JOIN messages m ON m.id = messages_fts.rowid
                    JOIN rooms r ON r.id = m.room_id
                    WHERE messages_fts MATCH ? AND m.sender != 'system' AND m.is_error = 0
                    ORDER BY bm25(messages_fts)
                    LIMIT ?
                    """,
                    (fts, limit),
                ).fetchall()
                msg_hits = [dict(row) for row in rows]
            except Exception:
                msg_hits = []

    if active_room_id:
        room = storage.get_room(active_room_id)
        proj = room.get("project_dir", "") if room else ""
        if proj:
            tree = project_context.list_project_tree(proj, max_files=500, max_depth=5)
            file_hits = [
                {"path": f["path"], "size": f["size"]}
                for f in tree.get("files", [])
                if q_low in f["path"].casefold()
            ][:limit]

    return {"query": q, "rooms": rooms_hits, "messages": msg_hits, "files": file_hits}


# ---------- Level 4 memory: Personal user preferences (SPEC §6.1) ----------

def list_preferences() -> list[dict[str, str]]:
    with storage.get_conn() as conn:
        rows = conn.execute("SELECT key, value, updated_at FROM user_preferences ORDER BY key").fetchall()
    return [dict(r) for r in rows]


def set_preference(key: str, value: str) -> dict[str, str]:
    k = " ".join((key or "").split())[:60]
    v = " ".join((value or "").split())[:300]
    if not k or not v:
        raise ValueError("Укажите ключ и значение правила.")
    now = storage.utc_now()
    with storage.get_conn() as conn:
        existing = conn.execute("SELECT 1 FROM user_preferences WHERE key = ?", (k,)).fetchone()
        if not existing:
            count = conn.execute("SELECT COUNT(*) FROM user_preferences").fetchone()[0]
            if count >= MAX_PREFERENCES:
                raise ValueError(f"Можно сохранить не больше {MAX_PREFERENCES} личных правил.")
        conn.execute(
            """
            INSERT INTO user_preferences (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (k, v, now),
        )
    return {"key": k, "value": v, "updated_at": now}


def delete_preference(key: str) -> bool:
    with storage.get_conn() as conn:
        cur = conn.execute("DELETE FROM user_preferences WHERE key = ?", (key,))
        return cur.rowcount > 0


def format_preferences_block() -> str:
    """Stable block appended to the cached prefix: 5-10 concise personal rules (SPEC §6.1)."""
    prefs = list_preferences()
    if not prefs:
        return ""
    lines = ["=== ПРЕДПОЧТЕНИЯ ПОЛЬЗОВАТЕЛЯ ==="]
    lines.extend(f"- {p['key']}: {p['value']}" for p in prefs[:MAX_PREFERENCES])
    return "\n".join(lines)


# ---------- Reminders & automatic capture from chat / assistant ----------

def list_reminders(include_done: bool = False) -> list[dict[str, Any]]:
    where = "" if include_done else "WHERE status IN ('pending', 'fired')"
    with storage.get_conn() as conn:
        rows = conn.execute(
            f"SELECT id, title, note, remind_at, status, source, created_at, fired_at FROM reminders {where} ORDER BY remind_at ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def create_reminder(title: str, remind_at: str, note: str = "", source: str = "manual") -> dict[str, Any]:
    import uuid
    clean_title = " ".join((title or "").split())[:200]
    if not clean_title:
        raise ValueError("Укажите текст напоминания.")
    clean_at = (remind_at or "").strip()
    if not clean_at:
        raise ValueError("Укажите дату и время напоминания.")
    rid = uuid.uuid4().hex[:12]
    now = storage.utc_now()
    with storage.get_conn() as conn:
        conn.execute(
            "INSERT INTO reminders (id, title, note, remind_at, status, source, created_at) VALUES (?,?,?,?,?,?,?)",
            (rid, clean_title, (note or "").strip()[:400], clean_at, "pending", source, now),
        )
    return {
        "id": rid,
        "title": clean_title,
        "note": (note or "").strip()[:400],
        "remind_at": clean_at,
        "status": "pending",
        "source": source,
        "created_at": now,
        "fired_at": None,
    }


def update_reminder_status(reminder_id: str, status: str) -> dict[str, Any] | None:
    if status not in ("pending", "fired", "done"):
        raise ValueError("Некорректный статус напоминания.")
    now = storage.utc_now()
    with storage.get_conn() as conn:
        if status == "fired":
            conn.execute("UPDATE reminders SET status=?, fired_at=? WHERE id=?", (status, now, reminder_id))
        else:
            conn.execute("UPDATE reminders SET status=? WHERE id=?", (status, reminder_id))
        row = conn.execute(
            "SELECT id, title, note, remind_at, status, source, created_at, fired_at FROM reminders WHERE id=?",
            (reminder_id,),
        ).fetchone()
    return dict(row) if row else None


def delete_reminder(reminder_id: str) -> bool:
    with storage.get_conn() as conn:
        cur = conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        return cur.rowcount > 0


def due_reminders() -> list[dict[str, Any]]:
    """Return pending reminders whose scheduled time has arrived (UTC ISO comparison)."""
    now = storage.utc_now()
    with storage.get_conn() as conn:
        rows = conn.execute(
            "SELECT id, title, note, remind_at, status, source, created_at, fired_at FROM reminders WHERE status = 'pending' AND remind_at <= ? ORDER BY remind_at ASC",
            (now,),
        ).fetchall()
    return [dict(r) for r in rows]


def _parse_relative_time_ru(text: str) -> tuple[str | None, str]:
    """Parse common Russian/English time expressions into UTC ISO string and return (iso, cleaned_title)."""
    from datetime import datetime, timedelta, timezone

    now_local = datetime.now().astimezone()
    low = text.lower()
    target: datetime | None = None

    m = re.search(
        r"через\s+(?:(\d+)\s*)?(минут[уы]?|мин|час(?:а|ов)?|дн(?:я|ей)|день|недел[юиь]|неделю)",
        low,
    )
    if m:
        num = int(m.group(1) or 1)
        unit = m.group(2)
        if unit.startswith("мин"):
            target = now_local + timedelta(minutes=num)
        elif unit.startswith("час"):
            target = now_local + timedelta(hours=num)
        elif unit.startswith("дн") or unit == "день":
            target = now_local + timedelta(days=num)
        elif unit.startswith("недел"):
            target = now_local + timedelta(weeks=num)
    elif "послезавтра" in low:
        target = (now_local + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
    elif "завтра" in low or "tomorrow" in low:
        target = (now_local + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    else:
        m_en = re.search(r"in\s+(\d+)\s*(minute|min|hour|day|week)s?", low)
        if m_en:
            num = int(m_en.group(1))
            u = m_en.group(2)
            delta = (
                timedelta(minutes=num) if u.startswith("min")
                else timedelta(hours=num) if u == "hour"
                else timedelta(days=num) if u == "day"
                else timedelta(weeks=num)
            )
            target = now_local + delta

    if target is not None:
        m_hm = re.search(r"(?:в|at)\s*(\d{1,2})[:.](\d{2})", low)
        if m_hm:
            hh, mm = min(23, int(m_hm.group(1))), min(59, int(m_hm.group(2)))
            target = target.replace(hour=hh, minute=mm, second=0, microsecond=0)
        return target.astimezone(timezone.utc).isoformat(), text
    return None, text


def auto_capture_from_message(text: str, source: str = "chat") -> dict[str, Any]:
    """Automatically capture explicit memory ('запомни...') or reminder ('напомни...' / 'через неделю...') requests."""
    raw = (text or "").strip()
    captured: dict[str, Any] = {"preferences": [], "reminders": []}
    if not raw:
        return captured

    # 1. Explicit memory request: "запомни, что ..." / "запомни: ..." / "remember that ..."
    m_mem = re.search(r"(?:^|[.!?]\s*)(?:запомни(?:,?\s*что|\s*:)?|remember(?:\s+that|\s*:)?)\s+(.{4,240})", raw, re.I)
    if m_mem:
        fact = m_mem.group(1).strip().rstrip(".!?")
        if ":" in fact and len(fact.split(":", 1)[0]) <= 32:
            k, v = fact.split(":", 1)
        else:
            k = f"Заметка {len(list_preferences()) + 1}"
            v = fact
        try:
            saved = set_preference(k.strip(), v.strip())
            captured["preferences"].append(saved)
        except ValueError:
            pass

    # 2. Natural Russian/English commitment & reminder capture (ported from Ywon's commitment-detect)
    from .assistant_core.commitments import detect_commitment

    detected = detect_commitment(raw)
    if detected:
        try:
            rem = create_reminder(
                title=detected["title"],
                remind_at=detected["remind_at"],
                note=detected["note"],
                source=source,
            )
            captured["reminders"].append(rem)
        except ValueError:
            pass
    else:
        has_remind_word = bool(re.search(r"\b(?:напомни|напомнить|напоминание|remind\s+me)\b", raw, re.I))
        when_iso, _ = _parse_relative_time_ru(raw)
        if when_iso and has_remind_word:
            title = re.sub(r"^\s*(?:пожалуйста,?\s*)?(?:напомни(?:те)?(?:\s+мне)?|remind\s+me(?:\s+to)?)\s*", "", raw, flags=re.I).strip()
            title = title[:180] or raw[:180]
            try:
                rem = create_reminder(title=title, remind_at=when_iso, note=raw[:300], source=source)
                captured["reminders"].append(rem)
            except ValueError:
                pass

    return captured
