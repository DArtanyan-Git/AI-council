"""Task cards (.council/tasks/<id>.md), approval lifecycle, and closed-loop executor + review runner (SPEC §18)."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal

from . import seats, storage
from .orchestrator.stance import Stance, parse_stance

if TYPE_CHECKING:
    from .agents import CouncilOrchestrator

TaskStatus = Literal["draft", "approved", "running", "reviewing", "done", "error"]
STATUS_RU: dict[str, str] = {
    "draft": "черновик",
    "approved": "утверждено",
    "running": "в работе",
    "reviewing": "проверка",
    "done": "готово",
    "error": "ошибка",
}
VALID_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"approved", "error"},
    "approved": {"running", "draft", "error"},
    "running": {"reviewing", "done", "error"},
    "reviewing": {"running", "done", "error"},
    "done": {"draft", "approved"},
    "error": {"draft", "approved"},
}


class TaskError(ValueError):
    """Text shown to the user."""


def _row_to_task(row: Any) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "room_id": row["room_id"],
        "project_dir": row["project_dir"],
        "file_path": row["file_path"],
        "title": row["title"],
        "status": row["status"],
        "status_label": STATUS_RU.get(row["status"], row["status"]),
        "executor_seat_id": row["executor_seat_id"],
        "reviewer_seat_id": row["reviewer_seat_id"] if "reviewer_seat_id" in keys else "",
        "review_mode": (row["review_mode"] or "peer") if "review_mode" in keys else "peer",
        "goal": (row["goal"] or "") if "goal" in keys else "",
        "launch_path": row["launch_path"],
        "iteration": int(row["iteration"] or 0),
        "max_iterations": int(row["max_iterations"]) if row["max_iterations"] is not None else 3,
        "budget_limit_usd": row["budget_limit_usd"],
        "budget_spent_usd": float(row["budget_spent_usd"] or 0.0),
        "snapshot_id": row["snapshot_id"],
        "error": row["error"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _task_file(project_dir: str, task_id: str) -> Path:
    root = Path(project_dir).resolve()
    folder = root / ".council" / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{task_id}.md"


def render_task_markdown(
    *,
    task_id: str,
    title: str,
    status: str,
    goal: str,
    decision: str,
    steps: list[str],
    acceptance_criteria: list[str],
    minority_risks: list[str],
    executor_name: str,
    max_iterations: int,
    budget_limit_usd: float | None,
    log_entries: list[str],
) -> str:
    lines = [
        f"# Задание {task_id}: {title}",
        "",
        f"- **Статус:** `{status}` ({STATUS_RU.get(status, status)})",
        f"- **Исполнитель:** {executor_name or 'не выбран'}",
        f"- **Лимит итераций:** {max_iterations}",
        f"- **Лимит бюджета:** {f'${budget_limit_usd:.2f}' if budget_limit_usd is not None else 'без лимита'}",
        "",
        "## Цель",
        "",
        goal.strip() or "(не указана)",
        "",
        "## Решение совета",
        "",
        decision.strip() or "(см. переписку комнаты)",
        "",
        "## Шаги",
        "",
        *([f"- [ ] {s}" for s in steps] if steps else ["- [ ] Реализовать решение совета и проверить тестами"]),
        "",
        "## Критерии готовности",
        "",
        *([f"- {c}" for c in acceptance_criteria] if acceptance_criteria else ["- Изменения соответствуют решению совета", "- Тесты проходят без ошибок"]),
        "",
        "## Риски меньшинства",
        "",
        *([f"- {r}" for r in minority_risks] if minority_risks else ["- Особых рисков меньшинства не зафиксировано"]),
        "",
        "## Журнал",
        "",
        *([f"- {entry}" for entry in log_entries] if log_entries else ["- Создано в статусе черновика"]),
        "",
    ]
    return "\n".join(lines)


def _append_log(file_path: str, entry: str, new_status: str | None = None) -> None:
    if not file_path:
        return
    p = Path(file_path)
    if not p.is_file():
        return
    text = p.read_text(encoding="utf-8")
    if new_status:
        text = re.sub(
            r"^- \*\*Статус:\*\* .*$",
            f"- **Статус:** `{new_status}` ({STATUS_RU.get(new_status, new_status)})",
            text,
            count=1,
            flags=re.MULTILINE,
        )
    if not text.endswith("\n"):
        text += "\n"
    text += f"- [{storage.utc_now()[:19]}Z] {entry}\n"
    p.write_text(text, encoding="utf-8")


def create_task(
    room_id: str,
    *,
    title: str = "",
    goal: str = "",
    decision: str = "",
    steps: list[str] | None = None,
    acceptance_criteria: list[str] | None = None,
    minority_risks: list[str] | None = None,
    executor_seat_id: str = "",
    reviewer_seat_id: str = "",
    review_mode: str = "peer",
    source_room_id: str = "",
    launch_path: str = "internal",
    max_iterations: int = 3,
    budget_limit_usd: float | None = None,
) -> dict[str, Any]:
    """Create a task card in draft status from a chosen council verdict or manually (SPEC §18.1)."""
    room = storage.get_room(room_id)
    if not room:
        raise TaskError("Комната не найдена.")
    src_room = storage.get_room(source_room_id) if source_room_id else room
    src_room = src_room or room

    board = src_room.get("summary_board") or {}
    task_id = f"task-{uuid.uuid4().hex[:8]}"
    resolved_title = (title or src_room["title"] or "Новое задание").strip()[:120]
    resolved_goal = (goal or board.get("goal") or "").strip()
    if not resolved_goal:
        msgs = storage.get_messages(src_room["id"], limit=50)
        first_user = next((m["content"] for m in msgs if m["sender"] == "user"), "")
        resolved_goal = first_user[:400]
    resolved_decision = (decision or src_room.get("summary_digest") or "").strip()
    resolved_risks = list(minority_risks if minority_risks is not None else (board.get("minority_risks") or []))

    # Pick executor: explicit > room's current executor > first available seat
    exec_seat = next((s for s in room["seats"] if s["id"] == executor_seat_id), None)
    if exec_seat is None:
        exec_seat = next((s for s in room["seats"] if s["is_executor"]), None)
    if exec_seat is None:
        exec_seat = next((s for s in room["seats"] if seats.is_available(s) and s["transport"] != "mcp"), None)
    exec_id = exec_seat["id"] if exec_seat else ""
    exec_name = exec_seat["name"] if exec_seat else ""

    rev_mode = review_mode if review_mode in ("peer", "self", "none") else "peer"
    max_iter = 0 if int(max_iterations) <= 0 else min(20, int(max_iterations))
    proj = (room.get("project_dir") or src_room.get("project_dir") or "").strip()
    file_path = ""
    md = render_task_markdown(
        task_id=task_id,
        title=resolved_title,
        status="draft",
        goal=resolved_goal,
        decision=resolved_decision,
        steps=steps or [],
        acceptance_criteria=acceptance_criteria or [],
        minority_risks=resolved_risks,
        executor_name=exec_name,
        max_iterations=max_iter,
        budget_limit_usd=budget_limit_usd,
        log_entries=[f"[{storage.utc_now()[:19]}Z] Карточка создана ({'из совета «' + src_room['title'] + '»' if source_room_id else 'вручную'})."],
    )
    if proj and Path(proj).is_dir():
        target = _task_file(proj, task_id)
        target.write_text(md, encoding="utf-8")
        file_path = str(target)

    now = storage.utc_now()
    with storage.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tasks (id, room_id, project_dir, file_path, title, status, executor_seat_id,
                               reviewer_seat_id, review_mode, goal, content_md, launch_path,
                               iteration, max_iterations, budget_limit_usd, budget_spent_usd, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, 0, ?, ?, 0, ?, ?)
            """,
            (task_id, room_id, proj, file_path, resolved_title, exec_id,
             reviewer_seat_id, rev_mode, resolved_goal, md, launch_path, max_iter, budget_limit_usd, now, now),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return {**_row_to_task(row), "content": md}


def get_task(task_id: str) -> dict[str, Any] | None:
    with storage.get_conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        return None
    item = _row_to_task(row)
    content = ""
    if item["file_path"] and Path(item["file_path"]).is_file():
        content = Path(item["file_path"]).read_text(encoding="utf-8", errors="replace")
    elif "content_md" in row.keys() and row["content_md"]:
        content = str(row["content_md"])
    return {**item, "content": content}


def list_tasks(room_id: str = "") -> list[dict[str, Any]]:
    with storage.get_conn() as conn:
        if room_id:
            rows = conn.execute("SELECT * FROM tasks WHERE room_id = ? ORDER BY updated_at DESC", (room_id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tasks ORDER BY updated_at DESC LIMIT 50").fetchall()
    return [_row_to_task(r) for r in rows]


def update_task(
    task_id: str,
    *,
    title: str | None = None,
    goal: str | None = None,
    content: str | None = None,
    status: str | None = None,
    executor_seat_id: str | None = None,
    reviewer_seat_id: str | None = None,
    review_mode: str | None = None,
    max_iterations: int | None = None,
    budget_limit_usd: float | None = None,
    clear_budget_limit: bool = False,
    iteration: int | None = None,
    budget_spent_usd: float | None = None,
    snapshot_id: int | None = None,
    error: str | None = None,
    log_entry: str = "",
) -> dict[str, Any]:
    task = get_task(task_id)
    if not task:
        raise TaskError(f"Задание {task_id} не найдено.")

    updates: list[str] = []
    params: list[Any] = []
    if title is not None and title.strip():
        updates.append("title = ?")
        params.append(title.strip()[:120])
    if goal is not None:
        updates.append("goal = ?")
        params.append(goal.strip()[:4000])
    if content is not None:
        updates.append("content_md = ?")
        params.append(content)
        if task["file_path"]:
            try:
                Path(task["file_path"]).write_text(content, encoding="utf-8")
            except OSError:
                pass
    if status is not None and status != task["status"]:
        if status not in STATUS_RU:
            raise TaskError(f"Неизвестный статус задания: {status}")
        if status not in VALID_TRANSITIONS.get(task["status"], set()):
            raise TaskError(f"Нельзя перевести задание из «{STATUS_RU[task['status']]}» в «{STATUS_RU[status]}».")
        updates.append("status = ?")
        params.append(status)
    if executor_seat_id is not None:
        updates.append("executor_seat_id = ?")
        params.append(executor_seat_id)
    if reviewer_seat_id is not None:
        updates.append("reviewer_seat_id = ?")
        params.append(reviewer_seat_id)
    if review_mode is not None and review_mode in ("peer", "self", "none"):
        updates.append("review_mode = ?")
        params.append(review_mode)
    if max_iterations is not None:
        updates.append("max_iterations = ?")
        params.append(0 if int(max_iterations) <= 0 else min(20, int(max_iterations)))
    if clear_budget_limit:
        updates.append("budget_limit_usd = NULL")
    elif budget_limit_usd is not None:
        updates.append("budget_limit_usd = ?")
        params.append(float(budget_limit_usd))
    if iteration is not None:
        updates.append("iteration = ?")
        params.append(int(iteration))
    if budget_spent_usd is not None:
        updates.append("budget_spent_usd = ?")
        params.append(float(budget_spent_usd))
    if snapshot_id is not None:
        updates.append("snapshot_id = ?")
        params.append(int(snapshot_id))
    if error is not None:
        updates.append("error = ?")
        params.append(error[:2000])

    if updates:
        updates.append("updated_at = ?")
        params.append(storage.utc_now())
        params.append(task_id)
        with storage.get_conn() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(updates)} WHERE id = ?", params)

    if log_entry or status:
        _append_log(task["file_path"], log_entry or f"Статус изменён на «{STATUS_RU.get(status or '', status)}».", status)

    return get_task(task_id)  # type: ignore[return-value]


def approve_task(task_id: str, executor_seat_id: str = "") -> dict[str, Any]:
    """Explicit user approval required before execution can begin (SPEC §18.1)."""
    task = get_task(task_id)
    if not task:
        raise TaskError(f"Задание {task_id} не найдено.")
    if task["status"] not in ("draft", "error"):
        raise TaskError(f"Утвердить можно только черновик или задание после ошибки (сейчас: {task['status_label']}).")
    return update_task(
        task_id,
        status="approved",
        executor_seat_id=executor_seat_id or task["executor_seat_id"],
        error="",
        log_entry="Задание утверждено пользователем.",
    )


async def run_task_loop(
    orchestrator: CouncilOrchestrator,
    task_id: str,
    broadcast: Callable[[dict[str, Any]], Awaitable[None]],
) -> dict[str, Any]:
    """Execute the closed-loop task workflow (SPEC §18.3):

    executor -> independent read-only review by other seats -> fix -> final review.
    The executor NEVER approves its own work. Stops cleanly on iteration limit or budget limit.
    """
    task = get_task(task_id)
    if not task:
        raise TaskError(f"Задание {task_id} не найдено.")
    if task["status"] != "approved":
        raise TaskError("Работа начинается только после утверждения задания пользователем («утверждено»).")

    room_id = task["room_id"]
    room = storage.get_room(room_id)
    if not room:
        raise TaskError("Комната задания не найдена.")

    exec_id = task["executor_seat_id"]
    exec_seat = next((s for s in room["seats"] if s["id"] == exec_id), None)
    if not exec_seat or exec_seat["transport"] == "mcp":
        raise TaskError("Выберите исполнителем участника с CLI или моделью по API.")

    review_mode = task.get("review_mode") or "peer"
    reviewer_id = task.get("reviewer_seat_id") or ""
    if review_mode == "none":
        reviewers: list[dict[str, Any]] = []
    elif review_mode == "self":
        reviewers = [exec_seat]
    else:
        chosen = [s for s in room["seats"] if s["id"] == reviewer_id and s["id"] != exec_id and seats.is_available(s) and s["transport"] != "mcp"]
        reviewers = chosen or [
            s for s in room["seats"]
            if s["id"] != exec_id and seats.is_available(s) and s["transport"] != "mcp"
        ]
        if not reviewers:
            raise TaskError("Для независимой проверки нужен хотя бы ещё один активный участник кроме исполнителя.")

    # Ensure only the task's executor has is_executor=True while running
    storage.update_seat(room_id, exec_id, is_executor=True)
    raw_max = int(task["max_iterations"]) if task["max_iterations"] is not None else 3
    max_iterations = 50 if raw_max <= 0 else raw_max
    budget_limit = task.get("budget_limit_usd")
    spent_start = float((storage.get_room(room_id) or {}).get("budget_spent_usd") or 0.0)

    def task_spent() -> float:
        cur = float((storage.get_room(room_id) or {}).get("budget_spent_usd") or 0.0)
        return max(0.0, cur - spent_start)

    feedback_from_review = ""
    last_review_issues: list[str] = []

    for iteration in range(1, max_iterations + 1):
        # Budget check before starting iteration
        spent_now = task_spent()
        if budget_limit is not None and spent_now >= float(budget_limit):
            msg = f"Остановлено по лимиту бюджета задания (${spent_now:.4f} / ${budget_limit:.2f})."
            updated = update_task(
                task_id,
                status="error",
                iteration=iteration - 1,
                budget_spent_usd=spent_now,
                error=msg,
                log_entry=msg,
            )
            await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})
            return updated

        updated = update_task(
            task_id,
            status="running",
            iteration=iteration,
            budget_spent_usd=spent_now,
            log_entry=f"Итерация {iteration}/{max_iterations}: запуск исполнителя {exec_seat['name']}.",
        )
        await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})

        # Step 1: Executor implements or fixes review issues
        fresh_task = get_task(task_id) or updated
        if iteration == 1:
            exec_prompt = (
                f"Выполни утверждённое задание `{task_id}` («{fresh_task['title']}»).\n\n"
                f"{fresh_task['content']}\n\n"
                "Внеси нужные правки, запусти тесты и опиши результат."
            )
        else:
            exec_prompt = (
                f"Итерация {iteration}/{max_iterations} задания `{task_id}` («{fresh_task['title']}»).\n"
                f"Независимые ревьюеры нашли замечания:\n{feedback_from_review}\n\n"
                "Исправь замечания, повторно запусти тесты и отчитайся о правках."
            )

        cur_round = max(1, int((storage.get_room(room_id) or {}).get("current_round") or 0) + 1)
        storage.update_room(room_id, current_round=cur_round, round_status="collecting")
        storage.add_message(room_id, "user", "Вы", exec_prompt, via="task", round_num=cur_round, phase="task_execute")
        fresh_room = storage.get_room(room_id) or room
        snapshot = storage.get_messages(room_id, limit=120)
        exec_res = await orchestrator._invoke_and_save(room_id, fresh_room, exec_id, snapshot, cur_round, phase="task_execute")

        spent_now = task_spent()
        if exec_res.is_error:
            err = f"Исполнитель завершился с ошибкой на итерации {iteration}: {exec_res.content[:400]}"
            updated = update_task(task_id, status="error", iteration=iteration, budget_spent_usd=spent_now, error=err, log_entry=err)
            storage.update_room(room_id, round_status="waiting_gate")
            await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})
            return updated

        # Check budget again before review
        if budget_limit is not None and spent_now >= float(budget_limit):
            msg = f"Остановлено после выполнения итерации {iteration} по лимиту бюджета (${spent_now:.4f} / ${budget_limit:.2f})."
            updated = update_task(task_id, status="error", iteration=iteration, budget_spent_usd=spent_now, error=msg, log_entry=msg)
            storage.update_room(room_id, round_status="waiting_gate")
            await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})
            return updated

        if not reviewers:
            updated = update_task(
                task_id,
                status="done",
                iteration=iteration,
                budget_spent_usd=spent_now,
                error="",
                log_entry=f"Итерация {iteration}: выполнено (без этапа внешней проверки).",
            )
            storage.update_room(room_id, round_status="waiting_gate")
            await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})
            return updated

        # Step 2: Review (peer or self)
        updated = update_task(
            task_id,
            status="reviewing",
            iteration=iteration,
            budget_spent_usd=spent_now,
            log_entry=f"Итерация {iteration}/{max_iterations}: независимая проверка ({', '.join(r['name'] for r in reviewers)}).",
        )
        await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})

        review_prompt = (
            f"Независимая проверка задания `{task_id}` (итерация {iteration}/{max_iterations}).\n"
            f"Исполнитель ({exec_seat['name']}) завершил работу. Проверь его ответ, изменённые файлы и результаты тестов.\n"
            "В блоке `<stance>` поставь `verdict: agree` без рисков, если работа принимается; "
            "или `verdict: disagree` / `partial` с конкретными пунктами в `risks:`, если нужны правки."
        )
        review_round = cur_round + 1
        storage.update_room(room_id, current_round=review_round, round_status="collecting")
        storage.add_message(room_id, "user", "Вы", review_prompt, via="task", round_num=review_round, phase="task_review")
        fresh_room = dict(storage.get_room(room_id) or room)
        # Verification phase MUST ALWAYS run read-only, even when review_mode == "self"!
        fresh_room["access_mode"] = "readonly"
        review_snapshot = storage.get_messages(room_id, limit=120)
        review_results = await asyncio.gather(
            *(orchestrator._invoke_and_save(room_id, fresh_room, r["id"], review_snapshot, review_round, phase="task_review") for r in reviewers)
        )

        # Evaluate reviews: ALL reviewers must EXPLICITLY approve (verdict == "agree" with no risks).
        # [PASS] is NEVER treated as approval of work quality!
        issues: list[str] = []
        all_approved = True
        for rev_seat, rev_res in zip(reviewers, review_results):
            if rev_res.is_error:
                all_approved = False
                issues.append(f"{rev_seat['name']}: ошибка проверки — {rev_res.content[:200]}")
                continue
            if rev_res.is_pass:
                all_approved = False
                issues.append(f"{rev_seat['name']}: пропустил проверку ([PASS]) — требуется явное подтверждение качества")
                continue
            _, st = parse_stance(rev_res.content, is_pass=rev_res.is_pass)
            if st.verdict != "agree" or st.risks:
                all_approved = False
                detail = "; ".join(st.risks) if st.risks else st.summary
                issues.append(f"{rev_seat['name']} ({st.verdict}): {detail}")

        spent_now = task_spent()
        if all_approved:
            updated = update_task(
                task_id,
                status="done",
                iteration=iteration,
                budget_spent_usd=spent_now,
                error="",
                log_entry=f"Итерация {iteration}/{max_iterations}: независимая проверка пройдена. Задание готово.",
            )
            storage.update_room(room_id, round_status="waiting_gate")
            await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})
            return updated

        last_review_issues = issues
        feedback_from_review = "\n".join(f"- {item}" for item in issues)
        update_task(
            task_id,
            iteration=iteration,
            budget_spent_usd=spent_now,
            log_entry=f"Итерация {iteration}/{max_iterations}: ревьюеры вернули на доработку ({len(issues)} замечаний).",
        )

    # Reached max_iterations without full approval: stop cleanly and report what remains (SPEC §18.3)
    spent_now = task_spent()
    remaining = "; ".join(last_review_issues) or "ревьюеры не подтвердили готовность"
    err = f"Достигнут лимит итераций ({max_iterations}). Осталось: {remaining}"
    updated = update_task(
        task_id,
        status="error",
        iteration=max_iterations,
        budget_spent_usd=spent_now,
        error=err,
        log_entry=err,
    )
    storage.update_room(room_id, round_status="waiting_gate")
    await broadcast({"type": "task_updated", "room_id": room_id, "task": updated})
    return updated
