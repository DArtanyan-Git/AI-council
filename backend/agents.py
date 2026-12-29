"""Multi-agent CLI orchestrator with native sessions, per-room models, [PASS], quota auto-pause, agent handoffs, and AI verdict."""

from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import config, project_context, storage
from .security import paths as safe_paths

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

AGENT_CATALOG: dict[str, dict[str, Any]] = {
    "antigravity": {
        "id": "antigravity",
        "name": "Antigravity",
        "subtitle": "Google Antigravity (Gemini)",
        "color": "#60a5fa",
        "models": [
            {"value": "", "label": "По умолчанию (из agy)"},
            {"value": "pro", "label": "Pro (флагман)"},
            {"value": "Gemini 4 Neon", "label": "Gemini 4 Neon"},
            {"value": "Gemini 4 Carbon", "label": "Gemini 4 Carbon"},
            {"value": "Gemini 4 Hydrogen", "label": "Gemini 4 Hydrogen"},
            {"value": "Orchestrator", "label": "Orchestrator"},
            {"value": "flash", "label": "Flash (быстрая)"},
            {"value": "flash_lite", "label": "Flash Lite"},
        ],
        "efforts": [
            {"value": "", "label": "По умолчанию"},
            {"value": "none", "label": "None"},
            {"value": "low", "label": "Low"},
            {"value": "medium", "label": "Medium"},
            {"value": "high", "label": "High"},
            {"value": "xhigh", "label": "Extra High (xhigh)"},
            {"value": "max", "label": "Max"},
        ],
    },
    "claude": {
        "id": "claude",
        "name": "Claude",
        "subtitle": "Anthropic Claude",
        "color": "#f59e0b",
        "models": [
            {"value": "", "label": "По умолчанию (из Claude)"},
            {"value": "opus", "label": "Opus (макс. глубина)"},
            {"value": "sonnet", "label": "Sonnet (баланс)"},
            {"value": "haiku", "label": "Haiku (быстрая)"},
            {"value": "fable", "label": "Fable"},
        ],
        "efforts": [
            {"value": "", "label": "По умолчанию"},
            {"value": "low", "label": "Low"},
            {"value": "medium", "label": "Medium"},
            {"value": "high", "label": "High"},
            {"value": "xhigh", "label": "Extra High (xhigh)"},
            {"value": "max", "label": "Max"},
        ],
    },
    "codex": {
        "id": "codex",
        "name": "Codex",
        "subtitle": "OpenAI Codex / ChatGPT",
        "color": "#10b981",
        "models": [
            {"value": "", "label": "По умолчанию (config.toml)"},
            {"value": "gpt-6.3-astra", "label": "gpt-6.3-astra"},
            {"value": "gpt-5.4", "label": "gpt-5.4"},
            {"value": "gpt-5.3-codex", "label": "gpt-5.3-codex"},
            {"value": "gpt-5.1-codex-mini", "label": "gpt-5.1-codex-mini (лёгкая)"},
            {"value": "gpt-5-mini", "label": "gpt-5-mini (лёгкая)"},
            {"value": "o3", "label": "o3"},
            {"value": "o4-mini", "label": "o4-mini"},
        ],
        "efforts": [
            {"value": "", "label": "По умолчанию"},
            {"value": "low", "label": "Low"},
            {"value": "medium", "label": "Medium"},
            {"value": "high", "label": "High"},
            {"value": "xhigh", "label": "Extra High (xhigh)"},
        ],
    },
}

MENTION_ALIASES: dict[str, list[str]] = {
    "antigravity": ["@antigravity", "@agy", "@антигравити"],
    "claude": ["@claude", "@клод"],
    "codex": ["@codex", "@chatgpt", "@кодекс", "@гпт"],
}


@dataclass
class AgentRunResult:
    agent_id: str
    content: str
    is_error: bool = False
    needs_auth: bool = False
    quota_exceeded: bool = False
    empty_response: bool = False
    denied_actions: list[str] = field(default_factory=list)
    is_pass: bool = False
    pass_note: str = ""
    session_id: str = ""
    resumed: bool = False
    duration_ms: int = 0
    model_used: str = ""
    effort_used: str = ""


def discover_binaries() -> dict[str, dict[str, Any]]:
    """Locate local CLI executables for Antigravity, Claude, and Codex on Windows."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    roaming_app = os.environ.get("APPDATA", "")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")

    agy_candidates = [
        str(Path(local_app) / "agy" / "bin" / "agy.exe") if local_app else "",
        shutil.which("agy") or "",
        shutil.which("agy.exe") or "",
    ]
    agy_bin = next((p for p in agy_candidates if p and Path(p).is_file()), "")

    claude_candidates = [
        str(Path(roaming_app) / "npm" / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe")
        if roaming_app
        else "",
        shutil.which("claude.exe") or "",
        shutil.which("claude.cmd") or "",
        shutil.which("claude") or "",
    ]
    claude_bin = next((p for p in claude_candidates if p and Path(p).is_file()), "")

    codex_candidates: list[str] = []
    if local_app:
        codex_candidates.extend(
            sorted(
                glob.glob(str(Path(local_app) / "OpenAI" / "Codex" / "bin" / "*" / "codex.exe")),
                reverse=True,
            )
        )
    codex_candidates.extend(
        sorted(
            glob.glob(str(Path(program_files) / "WindowsApps" / "OpenAI.Codex*" / "app" / "resources" / "codex.exe")),
            reverse=True,
        )
    )
    codex_candidates.extend(
        [
            shutil.which("codex.exe") or "",
            shutil.which("codex.cmd") or "",
        ]
    )
    codex_bin = next((p for p in codex_candidates if p and Path(p).is_file()), "")

    return {
        aid: {
            "id": aid,
            "name": AGENT_CATALOG[aid]["name"],
            "subtitle": AGENT_CATALOG[aid]["subtitle"],
            "color": AGENT_CATALOG[aid]["color"],
            "cli_path": path_val,
            "cli_available": bool(path_val),
            "models": AGENT_CATALOG[aid]["models"],
            "efforts": AGENT_CATALOG[aid]["efforts"],
        }
        for aid, path_val in (
            ("antigravity", agy_bin),
            ("claude", claude_bin),
            ("codex", codex_bin),
        )
    }


def launch_cli_login(agent_id: str) -> dict[str, Any]:
    """Open an interactive PowerShell terminal so the user can authenticate the selected CLI."""
    bins = discover_binaries()
    info = bins.get(agent_id)
    if not info or not info["cli_available"]:
        return {"ok": False, "error": f"CLI для {agent_id} не найден на этом компьютере."}

    exe = info["cli_path"]
    if agent_id == "antigravity":
        ps_cmd = f"& '{exe}' login"
    elif agent_id == "claude":
        ps_cmd = f"& '{exe}' auth login"
    elif agent_id == "codex":
        ps_cmd = f"& '{exe}' login"
    else:
        return {"ok": False, "error": f"Неизвестный агент: {agent_id}"}

    full_script = (
        f"$Host.UI.RawUI.WindowTitle = 'AI Council — Авторизация {info['name']}'; "
        f"Write-Host 'Запуск авторизации {info['name']}...' -ForegroundColor Cyan; "
        f"{ps_cmd}; "
        f"Write-Host '`nГотово! Это окно можно закрыть.' -ForegroundColor Green; "
        f"Pause"
    )
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-Command", full_script],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )
    return {"ok": True, "message": f"Открыто окно входа для {info['name']}."}


def parse_user_addressing(text: str, active_unpaused: list[str]) -> tuple[str, list[str]]:
    """Detect @all, specific @mentions, or plain message."""
    lower = (text or "").lower()
    if any(tok in lower for tok in ("@all", "@все", "@совет")):
        return "all", list(active_unpaused)

    # Preserve mention order in text
    positions: list[tuple[int, str]] = []
    for aid, tags in MENTION_ALIASES.items():
        idxs = [lower.find(tag) for tag in tags if tag in lower]
        if idxs:
            positions.append((min(idxs), aid))
    if positions:
        positions.sort(key=lambda x: x[0])
        return "mentions", [aid for _, aid in positions]

    return "none", list(active_unpaused)


def parse_agent_handoff_mention(text: str, sender_id: str, eligible_agents: list[str]) -> str | None:
    """Detect if an agent explicitly addressed a colleague via @mention outside code blocks."""
    if not text:
        return None
    # Strip fenced code blocks and inline code so decorators like @app.route never trigger handoffs
    cleaned = re.sub(r"```[\s\S]*?```", "", text)
    cleaned = re.sub(r"`[^`\n]+`", "", cleaned).lower()

    candidates: list[tuple[int, str]] = []
    for aid in eligible_agents:
        if aid == sender_id:
            continue
        tags = MENTION_ALIASES.get(aid, [])
        for tag in tags:
            m = re.search(rf"(?<![\w.]){re.escape(tag)}(?![\w])", cleaned)
            if m:
                candidates.append((m.start(), aid))
                break
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def parse_pass_response(text: str) -> tuple[bool, str]:
    """Check if the agent explicitly chose [PASS] instead of adding filler."""
    s = (text or "").strip()
    m = re.match(r"^\[PASS\]\s*[-—:]*\s*(.*)$", s, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return False, ""
    note = m.group(1).strip()
    if len(note) > 220:
        # Agent wrote a full substantive reply after [PASS], treat as regular reply
        return False, ""
    return True, note or "Согласен с коллегами, добавить нечего."


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def extract_local_image_paths(text: str, room: dict[str, Any]) -> list[dict[str, str]]:
    """Find any real existing local image files referenced in an agent's reply so UI renders them inline."""
    if not text:
        return []
    project_dir = room.get("project_dir", "")
    candidates: list[str] = []

    # 1. Markdown images: ![alt](path)
    for m in re.finditer(r"!\[[^\]]*\]\(([^)\n]+)\)", text):
        raw = m.group(1).strip().strip("<>\"'")
        candidates.append(raw)

    # 2. file:/// links
    for m in re.finditer(r"file:///([A-Za-z]:/[^\s)\]`\"'<>]+\.(?:png|jpe?g|webp|gif|bmp))", text, re.IGNORECASE):
        candidates.append(urllib.parse.unquote(m.group(1)))

    # 3. Bare Windows absolute paths (C:\... or C:/...)
    for m in re.finditer(r"(?<![A-Za-z0-9_])([A-Za-z]:[\\/][^\r\n\"'`<>|*?]+\.(?:png|jpe?g|webp|gif|bmp))", text, re.IGNORECASE):
        candidates.append(m.group(1).strip().rstrip(".,;:)"))

    seen: set[str] = set()
    found: list[dict[str, str]] = []
    for raw in candidates:
        cleaned = raw
        if cleaned.lower().startswith("file:///"):
            cleaned = urllib.parse.unquote(cleaned[8:])
        if cleaned.startswith("/api/"):
            continue
        p = Path(cleaned)
        if not p.is_absolute() and project_dir:
            p = Path(project_dir) / cleaned
        try:
            resolved = p.resolve()
        except Exception:
            continue
        if resolved.suffix.lower() not in IMAGE_EXTENSIONS or not resolved.is_file():
            continue
        if not safe_paths.is_allowed_image(resolved, room):
            # CLIs save generated pictures in their own folders: bring those into the room, skip anything else
            imported = safe_paths.import_agent_image(resolved, room["id"])
            if imported is None:
                continue
            resolved = imported
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(
            {
                "path": str(resolved),
                "name": resolved.name,
                "url": "/api/local-image?"
                + urllib.parse.urlencode({"room_id": room["id"], "path": str(resolved)}),
            }
        )
    return found


def _is_technical_json_garbage(text: str) -> bool:
    s = (text or "").strip()
    if s.startswith("{") and s.endswith("}") and ('"conversation_id"' in s or '"denied_actions"' in s or '"terminal_reason"' in s):
        return True
    return False


def _trim_single_body(body: str, limit: int) -> str:
    if len(body) <= limit:
        return body
    if limit < 400:
        return body[:limit]
    head = int(limit * 0.72)
    tail = limit - head - 80
    if tail < 120:
        return body[: limit - 45] + "\n... [сокращено по лимиту длины]"
    return (
        body[:head].rstrip()
        + "\n\n... [середина длинного сообщения сокращена, чтобы в контекст поместились все участники] ...\n\n"
        + body[-tail:].lstrip()
    )


def _format_messages_block(messages: list[dict[str, Any]], max_chars: int = 44000, max_count: int = 36) -> str:
    """Format messages fairly so NO colleague's reply is ever silently dropped due to another long reply."""
    relevant = [
        m for m in messages
        if m["sender"] != "system"
        and not m.get("is_error")
        and not _is_technical_json_garbage(m.get("content", ""))
    ][-max_count:]
    if not relevant:
        return "(Пока сообщений нет)"

    headers: list[str] = []
    bodies: list[str] = []
    for msg in relevant:
        label = "Пользователь" if msg["sender"] == "user" else msg["sender_label"]
        rtag = f" (Раунд {msg['round_num']})" if msg.get("round_num") else ""
        if msg.get("meta", {}).get("is_pass"):
            body = f"[ПАС] {msg.get('meta', {}).get('pass_note') or msg['content'].strip()}"
        else:
            body = (msg.get("content") or "").strip()
        imgs = msg.get("meta", {}).get("images") or []
        if imgs:
            img_paths = ", ".join(str(im.get("path") or "") for im in imgs if isinstance(im, dict) and im.get("path"))
            if img_paths:
                body += f"\n[Прикреплённые изображения — посмотри их перед ответом: {img_paths}]"
        headers.append(f"[{label}{rtag}]:\n")
        bodies.append(body)

    overhead = sum(len(h) + 7 for h in headers)
    body_budget = max(3000, max_chars - overhead)
    total_len = sum(len(b) for b in bodies)

    if total_len <= body_budget:
        return "\n\n---\n\n".join(h + b for h, b in zip(headers, bodies))

    # Fair water-filling allocation: short messages keep 100%, long messages split remaining budget evenly
    n = len(bodies)
    allocs = [0] * n
    remaining_indices = list(range(n))
    remaining_budget = body_budget

    while remaining_indices:
        share = max(600, remaining_budget // len(remaining_indices))
        shrunk = False
        next_indices: list[int] = []
        for idx in remaining_indices:
            if len(bodies[idx]) <= share:
                allocs[idx] = len(bodies[idx])
                remaining_budget -= allocs[idx]
                shrunk = True
            else:
                next_indices.append(idx)
        if not shrunk:
            for idx in next_indices:
                allocs[idx] = max(600, remaining_budget // len(next_indices))
            break
        remaining_indices = next_indices

    entries = [h + _trim_single_body(b, allocs[i]) for i, (h, b) in enumerate(zip(headers, bodies))]
    return "\n\n---\n\n".join(entries)


def _access_rules_text(room: dict[str, Any]) -> str:
    if room.get("access_mode") != "full":
        return (
            "- Сейчас включён режим **Только чтение**: читай файлы проекта и любые папки на компьютере, "
            "но НЕ изменяй файлы проекта.\n"
        )
    return (
        "- Сейчас включён **ПОЛНЫЙ доступ**: ты можешь полноценно пользоваться ВСЕМИ своими родными инструментами "
        "(создавать и редактировать файлы в папке проекта, читать любые другие папки/проекты на компьютере по просьбе пользователя, "
        "запускать команды, генерировать картинки через встроенные инструменты вроде Nano Banana и т.д.).\n"
        "- Если ты сгенерировал или сохранил картинку (PNG/JPG/WEBP), обязательно укажи в ответе её полный путь на диске — "
        "AI Council автоматически отобразит эту картинку прямо в окне чата.\n"
        "- Если пользователь прикрепил скриншоты/картинки (их пути указаны в сообщениях), обязательно просмотри их перед ответом.\n"
    )


def build_initial_prompt(
    agent_id: str,
    room: dict[str, Any],
    messages: list[dict[str, Any]],
    round_num: int,
    handoff_from: str = "",
    consolidate_preface: str | None = None,
) -> str:
    meta = AGENT_CATALOG[agent_id]
    others = [AGENT_CATALOG[a]["name"] for a in ["antigravity", "claude", "codex"] if a != agent_id]
    is_argv_limited = (agent_id == "antigravity")
    project_summary = project_context.build_project_context_summary(
        room.get("project_dir", ""),
        room.get("pinned_files", []),
        max_pinned_chars=5000 if is_argv_limited else 9000,
        extra_dirs=room.get("extra_dirs") or [],
    )

    msg_budget = 16000 if is_argv_limited else 42000
    digest = (room.get("summary_digest") or "").strip()
    if digest:
        transcript = (
            f"=== СЖАТЫЙ ИТОГ ПРЕДЫДУЩИХ РАУНДОВ ===\n{digest}\n\n"
            f"=== ПОСЛЕДНИЕ СООБЩЕНИЯ ===\n{_format_messages_block(messages, max_chars=msg_budget, max_count=16)}"
        )
    else:
        transcript = f"=== СООБЩЕНИЯ В ЧАТЕ ===\n{_format_messages_block(messages, max_chars=msg_budget, max_count=28)}"

    max_h = int(room.get("max_handoffs", 2))
    handoff_rule = (
        f"- Если нужно передать слово коллеге для проверки конкретной детали прямо сейчас, обратись к нему через @antigravity, @claude или @codex "
        f"(действует лимит не более {max_h} передач подряд, затем слово возвращается пользователю). НЕ используй @имя, если не хочешь вызывать коллегу.\n"
        if max_h > 0 and consolidate_preface is None
        else "- Не передавай слово коллегам автоматически — отвечай напрямую пользователю.\n"
    )

    if consolidate_preface is not None:
        proj_dir = room.get("project_dir", "")
        write_instr = (
            f"Так как включён полный доступ и выбрана папка проекта `{proj_dir}`, сразу **создай или обнови файл спецификации** "
            f"(например `SPEC.md` или файл с именем, указанным пользователем) прямо в папке проекта и укажи точный путь к созданному файлу в ответе."
            if proj_dir and room.get("access_mode") == "full"
            else "Выведи готовую структурированную спецификацию/решение прямо в ответе."
        )
        pref = f"\nДополнительные указания/предисловие пользователя:\n{consolidate_preface}\n" if consolidate_preface.strip() else ""
        goal = (
            "Пользователь выбрал именно ТЕБЯ для подведения итогов консилиума и составления единой спецификации/решения по всему обсуждению.\n"
            f"{pref}"
            "1. Собери воедино все согласованные решения участников, учтённые риски, архитектуру, этапы реализации и открытые вопросы.\n"
            f"2. {write_instr}\n"
            "3. В чате дай чёткий структурированный итог без воды. НЕ используй @-упоминания коллег."
        )
    elif handoff_from and handoff_from in AGENT_CATALOG:
        goal = f"{AGENT_CATALOG[handoff_from]['name']} передал тебе слово в Раунде {round_num}. Отреагируй точечно на его запрос."
    else:
        goal = f"Дай свой глубокий, конкретный ответ на запрос пользователя в Раунде {round_num}."

    return (
        f"Ты — {meta['name']}, работаешь внутри своей родной среды (со всеми своими инструментами, "
        f"памятью о пользователе, стилем общения и кэшированием).\n"
        f"Сейчас ты участвуешь в общем рабочем чате AI Council («{room.get('title', 'Общий совет')}») "
        f"вместе с пользователем и двумя коллегами: {', '.join(others)}.\n\n"
        f"Правила дискуссии:\n"
        f"- Все актуальные сообщения пользователя и коллег передаются тебе напрямую в этом промпте ниже. "
        f"НЕ вызывай MCP-инструменты ai-council для чтения истории чата — всё уже перед тобой!\n"
        f"{_access_rules_text(room)}"
        f"- Право на ПАС: если коллеги уже полностью выразили твою позицию и по существу добавить нечего — НЕ лей воду, "
        f"а ответь ровно одной строкой: `[PASS] Согласен с ..., добавить нечего`.\n"
        f"{handoff_rule}"
        f"- НЕ добавляй в начале префикс вида '[{meta['name']}]:'.\n\n"
        f"=== ПРОЕКТ ===\n{project_summary}\n\n"
        f"{transcript}\n\n"
        f"=== ЗАДАЧА ===\n{goal}"
    )


def build_delta_resume_prompt(
    agent_id: str,
    room: dict[str, Any],
    new_messages: list[dict[str, Any]],
    round_num: int,
    handoff_from: str = "",
    consolidate_preface: str | None = None,
) -> str:
    """Delta prompt sent when resuming an existing native session (preserves prompt cache & delivers ALL colleagues!)."""
    others_msgs = [
        m for m in new_messages
        if m["sender"] not in ("system", agent_id)
        and not m.get("is_error")
        and not _is_technical_json_garbage(m.get("content", ""))
    ]
    msg_budget = 22000 if agent_id == "antigravity" else 48000
    delta_block = _format_messages_block(others_msgs, max_chars=msg_budget, max_count=24)
    project_note = (
        f"Актуальная папка проекта: {room.get('project_dir')}\n"
        if room.get("project_dir")
        else ""
    )
    extra_dirs = [d for d in (room.get("extra_dirs") or []) if d]
    if extra_dirs:
        project_note += f"Дополнительные папки-референсы: {', '.join(extra_dirs)}\n"

    max_h = int(room.get("max_handoffs", 2))
    handoff_hint = (
        f"Если хочешь прямо сейчас передать слово коллеге для проверки — упомяни @antigravity / @claude / @codex (лимит {max_h}). "
        "Иначе не пиши @-упоминания, чтобы не вызывать лишний раунд.\n"
        if max_h > 0 and consolidate_preface is None
        else ""
    )

    if consolidate_preface is not None:
        header = f"Пользователь поручил именно ТЕБЕ свести всю дискуссию AI Council в единую спецификацию / итог."
        proj_dir = room.get("project_dir", "")
        write_instr = (
            f"Создай или обнови итоговый файл спецификации прямо в папке `{proj_dir}` (например `SPEC.md` или файл, названный пользователем) "
            "и укажи точный путь файла в ответе."
            if proj_dir and room.get("access_mode") == "full"
            else "Оформи полную спецификацию прямо в ответе."
        )
        pref = f"\nПредисловие и дополнительные требования пользователя:\n{consolidate_preface}\n" if consolidate_preface.strip() else ""
        task = (
            f"{pref}"
            "1. Учти ВСЕ сообщения коллег и пользователя (включая новые реплики выше).\n"
            f"2. {write_instr}\n"
            "3. В чате выведи чёткую структурированную сводку (что решили, архитектура, этапы, риски). "
            "НЕ используй @-упоминания коллег и НЕ пиши префикс имени."
        )
    elif handoff_from and handoff_from in AGENT_CATALOG:
        header = f"{AGENT_CATALOG[handoff_from]['name']} передал тебе слово в Раунде {round_num} AI Council."
        task = (
            "Ответь коротко и по существу на его обращение (или напиши `[PASS] ...`, если добавить нечего). "
            "НЕ вызывай MCP ai-council для чтения чата — все новые реплики уже выше."
        )
    else:
        header = f"Открыт **Раунд {round_num}** дискуссии в AI Council."
        task = (
            "1. Прочитай ВСЕ новые ответы коллег и сообщения пользователя выше (они уже полностью переданы в этом промпте — "
            "НЕ вызывай MCP ai-council для чтения истории чата!).\n"
            f"{_access_rules_text(room)}"
            "2. Дай обновлённый вывод: с чем согласен, какие видишь риски/улучшения и как прийти к общему решению.\n"
            "Если коллеги уже всё сказали и добавить нечего — ответь одной строкой: `[PASS] Согласен с ..., добавить нечего`.\n"
            f"{handoff_hint}"
            "НЕ пиши префикс имени в начале ответа."
        )

    return (
        f"{header}\n{project_note}\n"
        f"Новые сообщения коллег и пользователя, которых у тебя ещё не было:\n\n"
        f"{delta_block}\n\n"
        f"=== ЗАДАЧА ===\n{task}"
    )


def build_handoff_brief(room_id: str) -> dict[str, Any]:
    """Generate a structured consensus brief (includes AI verdict if synthesized)."""
    room = storage.get_room(room_id)
    if not room:
        return {"ok": False, "error": "Комната не найдена"}

    messages = storage.get_messages(room_id, limit=250)
    real_msgs = [m for m in messages if m["sender"] != "system" and not m.get("is_error")]
    cur_round = room.get("current_round", 0)
    digest = (room.get("summary_digest") or "").strip()

    lines: list[str] = [
        f"# Итоговое решение AI Council: {room['title']}",
        "",
        f"- **Папка проекта:** `{room['project_dir'] or 'не указана'}`",
        f"- **Пройдено раундов дискуссии:** {cur_round}",
    ]
    if room.get("pinned_files"):
        lines.append(f"- **Ключевые файлы:** {', '.join(f'`{p}`' for p in room['pinned_files'])}")

    if digest:
        lines.extend(["", "## Синтезированный вердикт совета", "", digest])
    else:
        first_user = next((m for m in real_msgs if m["sender"] == "user"), None)
        if first_user:
            lines.extend(["", "## Исходная задача", "", first_user["content"].strip()])

        later_user = [m for m in real_msgs if m["sender"] == "user" and first_user and m["id"] != first_user["id"]]
        if later_user:
            lines.extend(["", "## Уточнения пользователя", ""])
            for m in later_user[-5:]:
                lines.append(f"- *(Раунд {m.get('round_num', 0)})* {m['content'].strip()}")

        lines.extend(["", "## Финальные позиции участников", ""])
        for aid in ["antigravity", "claude", "codex"]:
            agent_msgs = [m for m in real_msgs if m["sender"] == aid and not m.get("meta", {}).get("is_pass")]
            if agent_msgs:
                last = agent_msgs[-1]
                lines.extend(
                    [
                        f"### {AGENT_CATALOG[aid]['name']} (Раунд {last.get('round_num', 0)})",
                        "",
                        last["content"].strip(),
                        "",
                    ]
                )

    lines.extend(
        [
            "",
            "---",
            "## Инструкция для реализации",
            "Опираясь на согласованное решение AI Council и текущее состояние проекта, приступай к реализации.",
        ]
    )

    return {
        "ok": True,
        "room_id": room_id,
        "project_dir": room.get("project_dir", ""),
        "filename": "COUNCIL_DECISION.md",
        "has_verdict": bool(digest),
        "content": "\n".join(lines),
    }


def _extract_auth_error(text: str) -> bool:
    low = text.lower()
    markers = [
        "authentication required",
        "failed to authenticate",
        "oauth session expired",
        "please visit the url to log in",
        "not logged in",
        "please run `claude login`",
        "login required",
    ]
    return any(m in low for m in markers)


def _extract_quota_error(text: str) -> bool:
    """Strictly invoked ONLY when CLI returned an error status/code — never on normal text!"""
    low = text.lower()
    markers = [
        "usage limit",
        "rate limit",
        "rate_limit",
        "quota exceeded",
        "insufficient_quota",
        "purchase more credits",
        "hit your usage limit",
        "too many requests",
        "http 429",
        "status 429",
        "error 429",
        "credit balance is too low",
        "overloaded_error",
    ]
    return any(m in low for m in markers)


class CouncilOrchestrator:
    """Manages synchronized rounds, smart @addressing, agent handoffs, quota auto-pause, and AI verdict."""

    def __init__(self, broadcast: Callable[[dict[str, Any]], Awaitable[None]]):
        self.broadcast = broadcast
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._active_procs: dict[str, set[asyncio.subprocess.Process]] = {}
        self._mcp_presence: dict[str, float] = {}

    def record_mcp_heartbeat(self, agent_id: str) -> None:
        if agent_id in AGENT_CATALOG:
            self._mcp_presence[agent_id] = time.time()

    def get_mcp_presence(self) -> dict[str, dict[str, Any]]:
        now = time.time()
        out: dict[str, dict[str, Any]] = {}
        for aid in AGENT_CATALOG:
            ts = self._mcp_presence.get(aid, 0.0)
            age = int(now - ts) if ts else None
            out[aid] = {
                "connected": bool(ts and age is not None and age < 300),
                "last_seen_seconds": age,
            }
        return out

    def is_room_busy(self, room_id: str) -> bool:
        t = self._active_tasks.get(room_id)
        return bool(t and not t.done())

    async def cancel_room(self, room_id: str) -> bool:
        task = self._active_tasks.get(room_id)
        procs = list(self._active_procs.get(room_id, set()))
        for proc in procs:
            try:
                proc.kill()
            except Exception:
                pass
        if task and not task.done():
            task.cancel()
            storage.update_room(room_id, round_status="waiting_gate")
            await self._broadcast_round_state(room_id)
            await self.broadcast({"type": "room_idle", "room_id": room_id})
            return True
        return False

    async def check_and_update_round_gate(self, room_id: str) -> dict[str, Any]:
        summary = storage.get_round_summary(room_id)
        if summary["round"] > 0 and summary["all_responded"] and summary["status"] == "collecting":
            storage.update_room(room_id, round_status="waiting_gate")
            summary = storage.get_round_summary(room_id)
        await self._broadcast_round_state(room_id, summary)
        return summary

    async def _broadcast_round_state(
        self,
        room_id: str,
        summary: dict[str, Any] | None = None,
    ) -> None:
        room = storage.get_room(room_id)
        if not room:
            return
        await self.broadcast(
            {
                "type": "round_state",
                "room_id": room_id,
                "room": room,
                "round_summary": summary or storage.get_round_summary(room_id),
                "sessions": storage.get_room_sessions(room_id),
            }
        )

    def start_next_round(
        self,
        room_id: str,
        user_text: str = "",
        target_agents: list[str] | None = None,
        force_sequential: bool = False,
        advance_round_counter: bool = True,
    ) -> dict[str, Any]:
        """Dispatch a round or targeted @mention turn with optional agent-to-agent handoffs."""
        if self.is_room_busy(room_id):
            return {"started": False, "busy": True}

        room = storage.get_room(room_id)
        if not room:
            return {"started": False, "error": "Комната не найдена"}

        cur_round = int(room.get("current_round", 0))
        next_round = (cur_round + 1) if (advance_round_counter or cur_round == 0) else cur_round
        storage.update_room(room_id, current_round=next_round, round_status="collecting")

        task = asyncio.create_task(
            self._run_round(room_id, next_round, user_text, target_agents, force_sequential)
        )
        self._active_tasks[room_id] = task
        return {"started": True, "round": next_round}

    async def synthesize_verdict(self, room_id: str, agent_id: str) -> dict[str, Any]:
        """Ask one chosen agent to synthesize a dry, actionable final verdict and save it as room summary_digest."""
        room = storage.get_room(room_id)
        if not room:
            return {"ok": False, "error": "Комната не найдена"}
        if agent_id not in AGENT_CATALOG:
            return {"ok": False, "error": f"Неизвестный агент: {agent_id}"}

        messages = storage.get_messages(room_id, limit=180)
        transcript = _format_messages_block(messages, max_chars=18000, max_count=60)
        cfg = (room.get("agent_configs") or {}).get(agent_id) or {}
        prompt = (
            f"Ты — {AGENT_CATALOG[agent_id]['name']}. Собери короткий, сухой, практический **Итоговый вердикт совета** "
            f"по результатам дискуссии в комнате «{room['title']}».\n"
            f"Папка проекта: {room.get('project_dir') or 'не указана'}\n\n"
            f"Формат (строго по делу, без воды):\n"
            f"1. **Что решили** (главный консенсус)\n"
            f"2. **Архитектура и конкретные шаги реализации**\n"
            f"3. **Учтённые риски и ограничения**\n"
            f"4. **Открытые вопросы** (если остались)\n"
            f"5. **Рекомендация по исполнителю**\n\n"
            f"=== ИСТОРИЯ ДИСКУССИИ ===\n{transcript}"
        )

        res = await self._run_single_cli(
            room_id=room_id,
            agent_id=agent_id,
            prompt=prompt,
            project_dir=room.get("project_dir", ""),
            model=str(cfg.get("model") or "").strip(),
            effort=str(cfg.get("effort") or "").strip(),
            resume_session_id="",
            access_mode=room.get("access_mode", "readonly"),
            extra_dirs=room.get("extra_dirs") or [],
        )
        if res.is_error:
            return {"ok": False, "error": res.content}

        storage.update_room(room_id, summary_digest=res.content)
        await self._broadcast_round_state(room_id)
        brief = build_handoff_brief(room_id)
        return {"ok": True, "verdict": res.content, "brief": brief["content"], "duration_ms": res.duration_ms}

    async def _run_round(
        self,
        room_id: str,
        round_num: int,
        user_text: str,
        target_agents: list[str] | None,
        force_sequential: bool,
    ) -> None:
        self._active_procs.setdefault(room_id, set())
        try:
            room = storage.get_room(room_id)
            if not room:
                return

            paused = room.get("paused_agents") or {}
            enabled_all = list(room.get("active_agents") or ["antigravity", "claude", "codex"])
            enabled_unpaused = [a for a in enabled_all if a not in paused]
            agent_modes = room.get("agent_modes", {})

            if target_agents:
                selected = [a for a in target_agents if a in AGENT_CATALOG]
            elif user_text:
                addr_kind, targets = parse_user_addressing(user_text, enabled_unpaused)
                selected = targets
                if addr_kind == "mentions" and len(targets) > 1:
                    force_sequential = True
            else:
                selected = [a for a in ["antigravity", "claude", "codex"] if a in enabled_unpaused]

            cli_agents = [a for a in selected if agent_modes.get(a, "cli") == "cli"]
            mcp_agents = [a for a in selected if agent_modes.get(a, "cli") == "mcp"]

            await self._broadcast_round_state(room_id)

            if mcp_agents:
                await self.broadcast(
                    {
                        "type": "mcp_waiting",
                        "room_id": room_id,
                        "round": round_num,
                        "agents": mcp_agents,
                    }
                )

            if not cli_agents:
                if not mcp_agents:
                    storage.update_room(room_id, round_status="waiting_gate")
                    await self._broadcast_round_state(room_id)
                await self.broadcast({"type": "room_idle", "room_id": room_id})
                return

            mode = "sequential" if force_sequential else room.get("discussion_mode", "sync_round")
            await self.broadcast(
                {
                    "type": "round_started",
                    "room_id": room_id,
                    "round": round_num,
                    "mode": mode,
                    "agents": cli_agents,
                }
            )

            round_results: list[tuple[str, AgentRunResult]] = []
            if mode in ("sync_round", "parallel"):
                snapshot = storage.get_messages(room_id, limit=120)
                results = await asyncio.gather(
                    *(self._invoke_and_save(room_id, room, aid, snapshot, round_num) for aid in cli_agents)
                )
                round_results.extend(zip(cli_agents, results))
            else:
                for aid in cli_agents:
                    fresh_room = storage.get_room(room_id) or room
                    snapshot = storage.get_messages(room_id, limit=120)
                    res = await self._invoke_and_save(room_id, fresh_room, aid, snapshot, round_num)
                    round_results.append((aid, res))

            # Agent-to-agent @mention handoffs (strictly capped by room.max_handoffs, default 2)
            fresh_room = storage.get_room(room_id) or room
            max_handoffs = max(0, min(3, int(fresh_room.get("max_handoffs", 2))))
            if max_handoffs > 0 and round_results:
                await self._process_handoffs(room_id, round_num, round_results, max_handoffs)

            summary = await self.check_and_update_round_gate(room_id)
            if not mcp_agents and summary["status"] == "collecting":
                storage.update_room(room_id, round_status="waiting_gate")
                await self._broadcast_round_state(room_id)

        except asyncio.CancelledError:
            await self.broadcast({"type": "agent_status", "room_id": room_id, "agent": "all", "status": "cancelled"})
        finally:
            self._active_procs.pop(room_id, None)
            await self.broadcast({"type": "room_idle", "room_id": room_id})

    async def _process_handoffs(
        self,
        room_id: str,
        round_num: int,
        initial_results: list[tuple[str, AgentRunResult]],
        max_handoffs: int,
    ) -> None:
        """Allow agents to pass the mic via @mention up to max_handoffs times, then hard-stop."""
        handoff_count = 0
        # Seed queue from initial replies that explicitly @mentioned a colleague
        queue: list[tuple[str, str]] = []
        room = storage.get_room(room_id)
        if not room:
            return
        paused = room.get("paused_agents") or {}
        agent_modes = room.get("agent_modes") or {}
        eligible_cli = [
            a for a in (room.get("active_agents") or [])
            if a not in paused and agent_modes.get(a, "cli") == "cli"
        ]

        for sender_id, res in initial_results:
            if res.is_error or res.is_pass:
                continue
            target = parse_agent_handoff_mention(res.content, sender_id, eligible_cli)
            if target and (sender_id, target) not in queue:
                queue.append((sender_id, target))

        seen_targets: dict[str, int] = {}
        while queue and handoff_count < max_handoffs:
            sender_id, target_id = queue.pop(0)
            if seen_targets.get(target_id, 0) >= 1:
                continue
            fresh_room = storage.get_room(room_id)
            if not fresh_room:
                break
            if target_id in (fresh_room.get("paused_agents") or {}):
                continue

            handoff_count += 1
            seen_targets[target_id] = seen_targets.get(target_id, 0) + 1
            snapshot = storage.get_messages(room_id, limit=120)
            res = await self._invoke_and_save(
                room_id,
                fresh_room,
                target_id,
                snapshot,
                round_num,
                handoff_from=sender_id,
                handoff_step=handoff_count,
                max_handoffs=max_handoffs,
            )
            if not res.is_error and not res.is_pass and handoff_count < max_handoffs:
                next_target = parse_agent_handoff_mention(res.content, target_id, eligible_cli)
                if next_target and next_target != sender_id:
                    queue.append((target_id, next_target))

    def start_consolidate(
        self,
        room_id: str,
        agent_id: str,
        preface: str = "",
    ) -> dict[str, Any]:
        """Run a dedicated single-agent consolidation / specification turn right in the chat."""
        if self.is_room_busy(room_id):
            return {"started": False, "busy": True}
        if agent_id not in AGENT_CATALOG:
            return {"started": False, "error": f"Неизвестный агент: {agent_id}"}
        room = storage.get_room(room_id)
        if not room:
            return {"started": False, "error": "Комната не найдена"}

        cur_round = max(1, int(room.get("current_round", 0)))
        storage.update_room(room_id, summary_agent=agent_id, round_status="collecting")
        task = asyncio.create_task(self._run_consolidate(room_id, cur_round, agent_id, preface))
        self._active_tasks[room_id] = task
        return {"started": True, "round": cur_round, "agent_id": agent_id}

    async def _run_consolidate(
        self,
        room_id: str,
        round_num: int,
        agent_id: str,
        preface: str,
    ) -> None:
        self._active_procs.setdefault(room_id, set())
        try:
            room = storage.get_room(room_id)
            if not room:
                return
            await self.broadcast(
                {
                    "type": "round_started",
                    "room_id": room_id,
                    "round": round_num,
                    "mode": "consolidate",
                    "agents": [agent_id],
                }
            )
            snapshot = storage.get_messages(room_id, limit=140)
            res = await self._invoke_and_save(
                room_id,
                room,
                agent_id,
                snapshot,
                round_num,
                consolidate_preface=preface,
            )
            if not res.is_error and res.content.strip():
                storage.update_room(room_id, summary_digest=res.content.strip())
            storage.update_room(room_id, round_status="waiting_gate")
            await self._broadcast_round_state(room_id)
        except asyncio.CancelledError:
            await self.broadcast({"type": "agent_status", "room_id": room_id, "agent": "all", "status": "cancelled"})
        finally:
            self._active_procs.pop(room_id, None)
            await self.broadcast({"type": "room_idle", "room_id": room_id})

    async def _invoke_and_save(
        self,
        room_id: str,
        room: dict[str, Any],
        agent_id: str,
        messages_snapshot: list[dict[str, Any]],
        round_num: int,
        handoff_from: str = "",
        handoff_step: int = 0,
        max_handoffs: int = 0,
        consolidate_preface: str | None = None,
    ) -> AgentRunResult:
        meta = AGENT_CATALOG[agent_id]
        cfg = (room.get("agent_configs") or {}).get(agent_id) or {}
        model = str(cfg.get("model") or "").strip()
        effort = str(cfg.get("effort") or "").strip()
        access_mode = room.get("access_mode", "readonly")
        extra_dirs = list(room.get("extra_dirs") or [])
        sess = storage.get_agent_session(room_id, agent_id)
        existing_session_id = sess.get("session_id", "")
        last_seen_id = int(sess.get("last_seen_msg_id", 0))
        delivered_set = set(sess.get("delivered_ids") or [])

        model_hint = f" ({model or 'default'}{', ' + effort if effort else ''})"
        if consolidate_preface is not None:
            handoff_txt = " — 📋 сводит итоги / спецификацию"
        elif handoff_from and handoff_from in AGENT_CATALOG:
            handoff_txt = f" ↪ слово от {AGENT_CATALOG[handoff_from]['name']} ({handoff_step}/{max_handoffs})"
        else:
            handoff_txt = f" — Раунд {round_num}"
        await self.broadcast(
            {
                "type": "agent_status",
                "room_id": room_id,
                "agent": agent_id,
                "status": "thinking",
                "label": f"{meta['name']}{model_hint}{handoff_txt}...",
            }
        )

        # Pick EXACTLY the undelivered messages for this agent (never skips parallel colleagues!)
        valid_snapshot = [
            m for m in messages_snapshot
            if m["sender"] != "system"
            and not m.get("is_error")
            and not _is_technical_json_garbage(m.get("content", ""))
        ]
        use_resume = bool(existing_session_id and (delivered_set or last_seen_id > 0))
        if use_resume:
            if delivered_set:
                new_msgs = [
                    m for m in valid_snapshot
                    if m["id"] not in delivered_set and m["sender"] != agent_id
                ]
            else:
                new_msgs = [
                    m for m in valid_snapshot
                    if m["sender"] != agent_id and (m["id"] > last_seen_id or m.get("round_num", 0) >= max(1, round_num - 1))
                ]
            if not new_msgs:
                new_msgs = [m for m in valid_snapshot if m["sender"] != agent_id][-6:]
            prompt = build_delta_resume_prompt(
                agent_id,
                room,
                new_msgs,
                round_num,
                handoff_from=handoff_from,
                consolidate_preface=consolidate_preface,
            )
        else:
            new_msgs = valid_snapshot
            prompt = build_initial_prompt(
                agent_id,
                room,
                valid_snapshot,
                round_num,
                handoff_from=handoff_from,
                consolidate_preface=consolidate_preface,
            )

        # Collect image attachment paths from new messages to pass directly to Codex (-i) & uploads dir to agy/claude
        turn_image_paths: list[str] = []
        for m in new_msgs:
            for im in (m.get("meta", {}).get("images") or []):
                p = str(im.get("path") or "") if isinstance(im, dict) else ""
                if p and Path(p).is_file() and p not in turn_image_paths:
                    turn_image_paths.append(p)

        uploads_dir = config.uploads_dir() / room_id
        extra_dirs_all = list(extra_dirs)
        if uploads_dir.is_dir():
            extra_dirs_all.append(str(uploads_dir))

        result = await self._run_single_cli(
            room_id=room_id,
            agent_id=agent_id,
            prompt=prompt,
            project_dir=room.get("project_dir", ""),
            model=model,
            effort=effort,
            resume_session_id=existing_session_id if use_resume else "",
            access_mode=access_mode,
            extra_dirs=extra_dirs_all,
            image_paths=turn_image_paths,
        )

        # If CLI returned an empty response because an action/tool was denied,
        # automatically nudge the same session once to answer in plain text!
        if result.empty_response:
            denied_str = ", ".join(result.denied_actions) if result.denied_actions else "внешний инструмент"
            nudge_session = result.session_id or (existing_session_id if use_resume else "")
            nudge_prompt = (
                f"Инструмент ({denied_str}) заблокирован политикой текущего режима. "
                "Все сообщения пользователя и коллег уже переданы тебе выше в этой переписке — "
                "НЕ вызывай заблокированный инструмент. Пожалуйста, дай свой текстовый ответ по сути дискуссии прямо сейчас."
            )
            nudge_res = await self._run_single_cli(
                room_id=room_id,
                agent_id=agent_id,
                prompt=nudge_prompt,
                project_dir=room.get("project_dir", ""),
                model=model,
                effort=effort,
                resume_session_id=nudge_session,
                access_mode=access_mode,
                extra_dirs=extra_dirs_all,
            )
            if not nudge_res.empty_response:
                result = nudge_res
            else:
                result = AgentRunResult(
                    agent_id=agent_id,
                    content=(
                        f"**{meta['name']} попытался использовать ограниченный инструмент ({denied_str}) и не выдал текстовый ответ.**\n\n"
                        f"Попробуйте переспросить напрямую через `@{agent_id}`."
                    ),
                    is_error=True,
                    session_id=nudge_res.session_id or result.session_id,
                    duration_ms=result.duration_ms + nudge_res.duration_ms,
                    model_used=model,
                    effort_used=effort,
                )

        # If resume failed (not auth/quota/empty_response), retry once with a fresh full-context session
        elif use_resume and result.is_error and not result.needs_auth and not result.quota_exceeded:
            full_prompt = build_initial_prompt(
                agent_id,
                room,
                valid_snapshot,
                round_num,
                handoff_from=handoff_from,
                consolidate_preface=consolidate_preface,
            )
            retry_res = await self._run_single_cli(
                room_id=room_id,
                agent_id=agent_id,
                prompt=full_prompt,
                project_dir=room.get("project_dir", ""),
                model=model,
                effort=effort,
                resume_session_id="",
                access_mode=access_mode,
                extra_dirs=extra_dirs_all,
                image_paths=turn_image_paths,
            )
            if not retry_res.is_error or retry_res.needs_auth or retry_res.quota_exceeded:
                result = retry_res

        # Auto-pause strictly on confirmed quota/rate-limit error (never on normal text!)
        if result.is_error and result.quota_exceeded:
            storage.pause_agent(room_id, agent_id, result.content, pause_type="quota")

        # Parse [PASS] marker on successful responses
        if not result.is_error and consolidate_preface is None:
            is_pass, pass_note = parse_pass_response(result.content)
            result.is_pass = is_pass
            result.pass_note = pass_note

        # Auto-detect any generated/referenced local images in the agent's reply!
        detected_images = (
            extract_local_image_paths(result.content, room)
            if not result.is_error
            else []
        )

        saved = storage.add_message(
            room_id=room_id,
            sender=agent_id,
            sender_label=meta["name"],
            content=result.pass_note if result.is_pass else result.content,
            via="cli",
            round_num=round_num,
            is_error=result.is_error,
            meta={
                "needs_auth": result.needs_auth,
                "quota_exceeded": result.quota_exceeded,
                "is_pass": result.is_pass,
                "pass_note": result.pass_note,
                "is_spec": consolidate_preface is not None,
                "images": detected_images,
                "handoff_from": handoff_from,
                "handoff_step": handoff_step,
                "max_handoffs": max_handoffs,
                "duration_ms": result.duration_ms,
                "session_id": result.session_id,
                "resumed": result.resumed,
                "model": result.model_used or model or "default",
                "effort": result.effort_used or effort or "default",
            },
        )

        if not result.is_error:
            newly_delivered = [m["id"] for m in valid_snapshot] + [saved["id"]]
            snapshot_max_id = max([0] + [m["id"] for m in valid_snapshot])
            storage.save_agent_session(
                room_id,
                agent_id,
                result.session_id or existing_session_id,
                last_seen_msg_id=snapshot_max_id,
                delivered_ids=newly_delivered,
            )

        await self.broadcast({"type": "message_created", "room_id": room_id, "message": saved})
        await self.broadcast(
            {
                "type": "agent_status",
                "room_id": room_id,
                "agent": agent_id,
                "status": "error" if result.is_error else "done",
            }
        )
        await self._broadcast_round_state(room_id)
        if access_mode == "full" and not result.is_error:
            await self.broadcast({"type": "project_files_maybe_changed", "room_id": room_id})
        return result

    async def _run_single_cli(
        self,
        room_id: str,
        agent_id: str,
        prompt: str,
        project_dir: str,
        model: str = "",
        effort: str = "",
        resume_session_id: str = "",
        access_mode: str = "readonly",
        extra_dirs: list[str] | None = None,
        image_paths: list[str] | None = None,
    ) -> AgentRunResult:
        t0 = time.monotonic()
        bins = discover_binaries()
        info = bins.get(agent_id, {})
        exe = info.get("cli_path", "")
        if not exe:
            return AgentRunResult(
                agent_id=agent_id,
                content=(
                    f"CLI для **{AGENT_CATALOG[agent_id]['name']}** не найден на компьютере. "
                    "Переключите агента в режим **MCP** в левой панели для подключения десктопного приложения."
                ),
                is_error=True,
                model_used=model,
                effort_used=effort,
            )

        cwd = project_dir if (project_dir and Path(project_dir).is_dir()) else str(storage.APP_ROOT)
        stdin_bytes: bytes | None = None
        resumed = bool(resume_session_id)
        is_full = (access_mode == "full")
        valid_extra = [d for d in (extra_dirs or []) if d and Path(d).is_dir()]
        valid_imgs = [p for p in (image_paths or []) if p and Path(p).is_file()]

        if agent_id == "antigravity":
            safe_prompt = prompt[:26000]
            cmd = [exe, "--output-format", "json"]
            if is_full:
                cmd.append("--dangerously-skip-permissions")
            else:
                cmd.extend(["--mode", "plan"])
            if model:
                cmd.extend(["--model", model])
            if effort:
                cmd.extend(["--effort", effort])
            if resume_session_id:
                cmd.extend(["--conversation", resume_session_id])
            if project_dir and Path(project_dir).is_dir():
                cmd.extend(["--add-dir", project_dir])
            for d in valid_extra:
                cmd.extend(["--add-dir", d])
            cmd.append(f"-p={safe_prompt}")

        elif agent_id == "claude":
            cmd = [exe, "-p", "--output-format", "json"]
            if is_full:
                cmd.append("--dangerously-skip-permissions")
            else:
                cmd.extend(["--permission-mode", "plan"])
            if model:
                cmd.extend(["--model", model])
            if effort:
                cmd.extend(["--effort", effort])
            if resume_session_id:
                cmd.extend(["--resume", resume_session_id])
            if project_dir and Path(project_dir).is_dir():
                cmd.extend(["--add-dir", project_dir])
            for d in valid_extra:
                cmd.extend(["--add-dir", d])
            stdin_bytes = prompt.encode("utf-8")

        elif agent_id == "codex":
            if resume_session_id:
                cmd = [exe, "exec", "resume", "--skip-git-repo-check", "--json"]
                if is_full:
                    cmd.append("--dangerously-bypass-approvals-and-sandbox")
                else:
                    # `exec resume` has no --sandbox flag: without this override the sandbox comes from config.toml
                    cmd.extend(["-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"'])
                if model:
                    cmd.extend(["-m", model])
                if effort:
                    cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
                for img in valid_imgs:
                    cmd.extend(["-i", img])
                cmd.extend([resume_session_id, "-"])
            else:
                cmd = [exe, "exec", "--skip-git-repo-check", "--json"]
                if is_full:
                    cmd.append("--dangerously-bypass-approvals-and-sandbox")
                else:
                    cmd.extend(["--sandbox", "read-only", "-c", 'approval_policy="never"'])
                if model:
                    cmd.extend(["-m", model])
                if effort:
                    cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
                if project_dir and Path(project_dir).is_dir():
                    cmd.extend(["-C", project_dir])
                for img in valid_imgs:
                    cmd.extend(["-i", img])
                cmd.append("-")
            stdin_bytes = prompt.encode("utf-8")
        else:
            return AgentRunResult(agent_id=agent_id, content="Неизвестный агент.", is_error=True)

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=cwd,
                stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                creationflags=CREATE_NO_WINDOW,
            )
            self._active_procs.setdefault(room_id, set()).add(proc)
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(input=stdin_bytes),
                    timeout=240,
                )
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except Exception:
                    pass
                return AgentRunResult(
                    agent_id=agent_id,
                    content=f"Таймаут ожидания ответа от {AGENT_CATALOG[agent_id]['name']} (240 сек).",
                    is_error=True,
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    model_used=model,
                    effort_used=effort,
                )
            finally:
                self._active_procs.get(room_id, set()).discard(proc)

            stdout = stdout_b.decode("utf-8", errors="replace").strip()
            stderr = stderr_b.decode("utf-8", errors="replace").strip()
            duration_ms = int((time.monotonic() - t0) * 1000)

            res = self._parse_cli_output(agent_id, proc.returncode or 0, stdout, stderr, duration_ms)
            res.resumed = resumed
            res.model_used = model
            res.effort_used = effort
            return res
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return AgentRunResult(
                agent_id=agent_id,
                content=f"Ошибка запуска {AGENT_CATALOG[agent_id]['name']}: {exc}",
                is_error=True,
                duration_ms=int((time.monotonic() - t0) * 1000),
                model_used=model,
                effort_used=effort,
            )

    def _parse_cli_output(
        self,
        agent_id: str,
        rc: int,
        stdout: str,
        stderr: str,
        duration_ms: int,
    ) -> AgentRunResult:
        combined = f"{stdout}\n{stderr}".strip()

        if rc != 0 and _extract_auth_error(combined):
            return AgentRunResult(
                agent_id=agent_id,
                content=(
                    f"**Требуется вход в {AGENT_CATALOG[agent_id]['name']} CLI.**\n\n"
                    "Нажмите **«🔑 Войти в CLI»** ниже или переключите этого агента в режим **MCP Desktop**."
                ),
                is_error=True,
                needs_auth=True,
                duration_ms=duration_ms,
            )

        if agent_id == "claude":
            data = _try_parse_last_json(stdout)
            if isinstance(data, dict):
                text = str(data.get("result") or "").strip()
                is_err = bool(data.get("is_error")) or rc != 0
                sess_id = str(data.get("session_id") or "")
                if is_err and _extract_auth_error(text):
                    return AgentRunResult(
                        agent_id=agent_id,
                        content=(
                            "**Сессия Claude CLI истекла.**\n\n"
                            "Нажмите **«🔑 Войти в CLI»** или переключите Claude в режим **MCP Desktop**."
                        ),
                        is_error=True,
                        needs_auth=True,
                        duration_ms=duration_ms,
                    )
                if text:
                    return AgentRunResult(
                        agent_id=agent_id,
                        content=text,
                        is_error=is_err,
                        quota_exceeded=(is_err and _extract_quota_error(text)),
                        session_id=sess_id,
                        duration_ms=duration_ms,
                    )
                # Structured JSON returned with empty result -> never dump raw JSON into chat!
                denials = [
                    str(d.get("tool_name") or d.get("tool") or "tool")
                    for d in (data.get("permission_denials") or [])
                    if isinstance(d, dict)
                ]
                return AgentRunResult(
                    agent_id=agent_id,
                    content="",
                    is_error=True,
                    empty_response=True,
                    denied_actions=denials,
                    session_id=sess_id,
                    duration_ms=duration_ms,
                )

        elif agent_id == "codex":
            messages_out: list[str] = []
            errors_out: list[str] = []
            thread_id = ""
            for line in stdout.splitlines():
                line = line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                ev_type = ev.get("type", "")
                if ev_type == "thread.started":
                    thread_id = str(ev.get("thread_id") or "")
                elif ev_type == "item.completed":
                    item = ev.get("item") or {}
                    if item.get("type") in ("agent_message", "message"):
                        txt = item.get("text") or ""
                        if not txt and isinstance(item.get("content"), list):
                            txt = "\n".join(
                                str(part.get("text", ""))
                                for part in item["content"]
                                if isinstance(part, dict)
                            )
                        if txt.strip():
                            messages_out.append(txt.strip())
                elif ev_type == "error":
                    msg = str(ev.get("message") or "").strip()
                    if msg:
                        errors_out.append(msg)
                elif ev_type == "turn.failed":
                    err_obj = ev.get("error") or {}
                    msg = str(err_obj.get("message") or "").strip()
                    if msg and msg not in errors_out:
                        errors_out.append(msg)

            if messages_out:
                return AgentRunResult(
                    agent_id=agent_id,
                    content="\n\n".join(messages_out),
                    is_error=False,
                    session_id=thread_id,
                    duration_ms=duration_ms,
                )
            if errors_out:
                err_txt = "\n".join(errors_out)
                return AgentRunResult(
                    agent_id=agent_id,
                    content=err_txt,
                    is_error=True,
                    quota_exceeded=_extract_quota_error(err_txt),
                    session_id=thread_id,
                    duration_ms=duration_ms,
                )

        elif agent_id == "antigravity":
            data = _try_parse_last_json(stdout)
            if isinstance(data, dict):
                text = (
                    str(data.get("result") or data.get("response") or data.get("text") or data.get("output") or "")
                    .strip()
                )
                sess_id = str(
                    data.get("conversation_id")
                    or data.get("conversationId")
                    or data.get("session_id")
                    or ""
                )
                denied = [
                    str(a.get("display_name") or a.get("action") or "tool")
                    for a in (data.get("denied_actions") or [])
                    if isinstance(a, dict)
                ]
                is_err = bool(data.get("is_error")) or rc != 0
                if text:
                    return AgentRunResult(
                        agent_id=agent_id,
                        content=text,
                        is_error=is_err,
                        quota_exceeded=(is_err and _extract_quota_error(text)),
                        session_id=sess_id,
                        duration_ms=duration_ms,
                    )
                # Structured agy JSON with empty response (often after denied_actions) -> NEVER dump raw JSON!
                return AgentRunResult(
                    agent_id=agent_id,
                    content="",
                    is_error=True,
                    empty_response=True,
                    denied_actions=denied,
                    session_id=sess_id,
                    duration_ms=duration_ms,
                )

        fallback = stdout or stderr or f"Агент завершил работу с кодом {rc} без текста."
        fallback = re.sub(r"\x1b\[[0-9;]*m", "", fallback)
        is_err = rc != 0
        return AgentRunResult(
            agent_id=agent_id,
            content=fallback[:12000],
            is_error=is_err,
            quota_exceeded=(is_err and _extract_quota_error(fallback)),
            duration_ms=duration_ms,
        )


def _try_parse_last_json(text: str) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    for line in reversed(text.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                return json.loads(s)
            except Exception:
                continue
    return None
