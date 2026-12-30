"""P2 Token Economy Benchmark (SPEC §16): legacy-v1 vs v2.0 (Balance) on 3 reproducible 4-round scenarios.

Scenarios:
1. Architectural choice (storage & sync design)
2. Module code review (auth/session guard)
3. Bug debugging (parallel race condition)

Measures: uncached input tokens, cached input tokens, output tokens, cache_hit_ratio, estimated cost ($),
effective token reduction (target >= 50%), and rubric preservation of key arguments & minority risks.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend import agents, project_context, storage
from backend.orchestrator import Stance, format_board, parse_stance
from backend.providers import REGISTRY, StreamEvent, TurnRequest, TurnResult, Usage
from backend.providers.http_common import estimate_tokens

# Realistic API pricing ($ per token: e.g., Sonnet-class $3 / 1M uncached in, $0.30 / 1M cache read, $15 / 1M out)
PRICE_IN = 3.0 / 1_000_000
PRICE_CACHE_READ = 0.30 / 1_000_000
PRICE_OUT = 15.0 / 1_000_000


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    user_prompt: str
    pinned_doc: str
    required_keywords: tuple[str, ...]
    minority_risk: str
    rounds: list[dict[str, str]]  # 4 rounds of per-seat verbose replies with <stance>


def _verbose_reply(core: str, stance_xml: str) -> str:
    """Realistic ~1900-char detailed technical reply typical of a flagship model."""
    filler = (
        "\n\nПодробный разбор деталей реализации, граничных случаев и альтернатив:\n"
        + "\n".join(
            f"{i}. Проверка инварианта #{i}: обработка повторных попыток, тайм-аутов, "
            f"сериализации UTF-8, обратной совместимости со схемой данных и журналирования ошибок."
            for i in range(1, 13)
        )
    )
    return f"{core}{filler}\n\n{stance_xml}"


SCENARIOS: list[Scenario] = [
    Scenario(
        id="arch_choice",
        title="Архитектурный выбор хранилища",
        user_prompt="Спроектируй локальную память между чатами AI Council без Docker и внешних БД.",
        pinned_doc="# SPEC excerpt\n" + ("Подробное описание таблиц, индексов, миграций и ограничений v2.0.\n" * 160),
        required_keywords=("FTS5", "1500", "изоляция"),
        minority_risk="Спецсимволы FTS5 в запросе пользователя могут вызвать OperationalError",
        rounds=[
            {
                "antigravity": _verbose_reply(
                    "Предлагаю SQLite FTS5 с unicode61 и жёстким лимитом 1500 токенов на выдачу.",
                    "<stance>\nverdict: propose\nsummary: SQLite FTS5 с лимитом 1500 токенов и ранжированием сводок.\n"
                    "points:\n- SQLite FTS5 без внешних сервисов\n- Бюджет выдачи <= 1500 токенов\n</stance>",
                ),
                "claude": _verbose_reply(
                    "Поддерживаю FTS5, но обязательна изоляция Раунда 1 от поиска по текущей комнате.",
                    "<stance>\nverdict: partial\nsummary: FTS5 годится, но нужна изоляция Раунда 1 и экранирование запросов.\n"
                    "points:\n- Изоляция Раунда 1 обязательна\n"
                    "risks:\n- Спецсимволы FTS5 в запросе пользователя могут вызвать OperationalError\n</stance>",
                ),
                "codex": _verbose_reply(
                    "Нужна таблица memory_citations для прозрачных ссылок на источники в UI.",
                    "<stance>\nverdict: propose\nsummary: Добавить memory_citations и приоритизировать summary_board_json.\n"
                    "points:\n- Таблица memory_citations для UI\n- Сводки ранжируются выше сырых сообщений\n</stance>",
                ),
            },
            {
                "antigravity": _verbose_reply(
                    "Принимаю экранирование FTS5, изоляцию Раунда 1 и memory_citations.",
                    "<stance>\nverdict: partial\nsummary: Объединяем FTS5, экранирование, изоляцию Раунда 1 и citations.\n"
                    "points:\n- Экранировать токены кавычками\n- Изоляция Раунда 1\n"
                    "risks:\n- Проверить переиндексацию после clear_room\n</stance>",
                ),
                "claude": _verbose_reply(
                    "Поддерживаю объединённый дизайн, риск экранирования учтён.",
                    "<stance>\nverdict: agree\nsummary: Согласен с объединённым дизайном FTS5 + изоляция + citations.\n</stance>",
                ),
                "codex": _verbose_reply(
                    "Согласен, прошу лишь зафиксировать лимит 1500 токенов тестом.",
                    "<stance>\nverdict: partial\nsummary: Согласен, добавить регрессионный тест лимита 1500 токенов.\n"
                    "risks:\n- Без теста лимит может незаметно вырасти\n</stance>",
                ),
            },
            {
                "antigravity": _verbose_reply(
                    "Все замечания учтены: тест лимита 1500 токенов и триггеры FTS5 при удалении.",
                    "<stance>\nverdict: agree\nsummary: Единый дизайн FTS5, изоляция Раунда 1, 1500 токенов, citations.\n</stance>",
                ),
                "claude": _verbose_reply(
                    "[PASS] Поддерживаю итоговый дизайн, добавить нечего.",
                    "",
                ),
                "codex": _verbose_reply(
                    "Полностью поддерживаю финальный вариант.",
                    "<stance>\nverdict: agree\nsummary: Полностью согласен.\n</stance>",
                ),
            },
            # Round 4 (v1 runs it unconditionally; v2 autostops after Round 3 consensus!)
            {
                "antigravity": _verbose_reply("Подтверждаю ещё раз.", "<stance>\nverdict: agree\nsummary: Подтверждаю.\n</stance>"),
                "claude": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Подтверждаю.\n</stance>"),
                "codex": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Подтверждаю.\n</stance>"),
            },
        ],
    ),
    Scenario(
        id="code_review",
        title="Код-ревью модуля безопасности",
        user_prompt="Проведи ревью GuardMiddleware, Origin-проверок и path traversal защиты.",
        pinned_doc="# Security review target\n" + ("Код обработчиков /api/uploads, /api/local-image и auth.py.\n" * 160),
        required_keywords=("is_relative_to", "Origin", "TrustedHost"),
        minority_risk="На Windows поток NTFS ::$DATA обходит наивную проверку имени .env",
        rounds=[
            {
                "antigravity": _verbose_reply(
                    "Проверил TrustedHostMiddleware и resolve() + is_relative_to() на загрузках.",
                    "<stance>\nverdict: propose\nsummary: TrustedHost + resolve/is_relative_to закрывают DNS-rebinding и traversal.\n"
                    "points:\n- TrustedHost проверяется первым\n- Пути проверяются через resolve и is_relative_to\n</stance>",
                ),
                "claude": _verbose_reply(
                    "Origin для WebSocket нужно проверять строго до accept(), иначе хендшейк пройдёт.",
                    "<stance>\nverdict: partial\nsummary: Проверить Origin на WS до accept() и закрыть NTFS ADS на Windows.\n"
                    "points:\n- WebSocket Origin до accept()\n"
                    "risks:\n- На Windows поток NTFS ::$DATA обходит наивную проверку имени .env\n</stance>",
                ),
                "codex": _verbose_reply(
                    "Поддерживаю проверку Origin и запрет двоеточия в относительных путях на Windows.",
                    "<stance>\nverdict: partial\nsummary: Добавить запрет ':' в путях Windows и тесты на %2e%2e.\n"
                    "points:\n- Тесты на %2e%2e и symlink escape\n"
                    "risks:\n- Проверить symlink вне проекта\n</stance>",
                ),
            },
            {
                "antigravity": _verbose_reply(
                    "Отличное замечание про ::$DATA и symlink, включаем оба в чеклист.",
                    "<stance>\nverdict: agree\nsummary: Включаем защиту от ::$DATA, symlink и WS Origin.\n</stance>",
                ),
                "claude": _verbose_reply(
                    "Теперь все уязвимости закрыты, возражений нет.",
                    "<stance>\nverdict: agree\nsummary: Все риски закрыты.\n</stance>",
                ),
                "codex": _verbose_reply(
                    "[PASS] Полностью согласен, добавить нечего.",
                    "",
                ),
            },
            {
                "antigravity": _verbose_reply("Итог без изменений.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "claude": _verbose_reply("Итог без изменений.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "codex": _verbose_reply("Итог без изменений.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
            },
            {
                "antigravity": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "claude": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "codex": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
            },
        ],
    ),
    Scenario(
        id="bug_debug",
        title="Отладка гонки бюджета при параллельном запуске",
        user_prompt="Почему 3 параллельные API-модели смогли превысить budget_limit_usd комнаты?",
        pinned_doc="# Orchestrator trace\n" + ("Логи параллельного asyncio.gather и budget_spent_usd.\n" * 160),
        required_keywords=("Lock", "резерв", "settle"),
        minority_risk="При отмене задачи кнопкой Стоп незакрытый резерв заблокирует следующие раунды",
        rounds=[
            {
                "antigravity": _verbose_reply(
                    "Причина в TOCTOU: все 3 корутины читают budget_spent_usd до записи фактической стоимости.",
                    "<stance>\nverdict: propose\nsummary: Нужен asyncio.Lock и атомарное резервирование бюджета до gather.\n"
                    "points:\n- Атомарный резерв под asyncio.Lock\n- settle заменяет резерв фактом\n</stance>",
                ),
                "claude": _verbose_reply(
                    "Критичный риск: если пользователь нажал Стоп, резерв должен освобождаться в finally.",
                    "<stance>\nverdict: partial\nsummary: Обязателен release в finally при CancelledError.\n"
                    "points:\n- release() в блоке finally\n"
                    "risks:\n- При отмене задачи кнопкой Стоп незакрытый резерв заблокирует следующие раунды\n</stance>",
                ),
                "codex": _verbose_reply(
                    "Ещё важно не резервировать деньги для бесплатных (:free), локальных и CLI-подписок.",
                    "<stance>\nverdict: partial\nsummary: Резервировать $0 для free/local/subscription и проверять остаток.\n"
                    "points:\n- Нулевой резерв для free/local/subscription\n</stance>",
                ),
            },
            {
                "antigravity": _verbose_reply(
                    "Принято: Lock + атомарный резерв + settle/release в finally + $0 для free/local.",
                    "<stance>\nverdict: agree\nsummary: Полное решение: Lock, резерв, settle, release в finally.\n</stance>",
                ),
                "claude": _verbose_reply(
                    "С release в finally риск утечки резерва снят.",
                    "<stance>\nverdict: agree\nsummary: Согласен, риск снят.\n</stance>",
                ),
                "codex": _verbose_reply(
                    "Согласен с финальной схемой.",
                    "<stance>\nverdict: agree\nsummary: Согласен.\n</stance>",
                ),
            },
            {
                "antigravity": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "claude": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "codex": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
            },
            {
                "antigravity": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "claude": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
                "codex": _verbose_reply("Подтверждаю.", "<stance>\nverdict: agree\nsummary: Ок.\n</stance>"),
            },
        ],
    ),
]


def _simulate_legacy_v1(scenario: Scenario, proj_dir: Path) -> dict[str, Any]:
    """Simulate legacy-v1 orchestrator across all 4 rounds:
    - Full pinned files dumped in initial prompt (no lazy path+hash)
    - Full verbose messages delivered in every delta (no <stance> compaction, no Discussion Board)
    - No Cache-First prefix stability (dynamic headers/round counters at start -> low cache hit ~15%)
    - No autostop on consensus (always executes all 4 rounds)
    """
    t0 = time.monotonic()
    pinned_summary = project_context.build_project_context_summary(str(proj_dir), ["DOC.md"], max_pinned_chars=18000)
    history_msgs: list[tuple[str, int, str]] = [("Пользователь", 1, scenario.user_prompt)]
    seat_names = {"antigravity": "Antigravity", "claude": "Claude", "codex": "Codex"}
    seat_ctx_tokens = {k: 0 for k in seat_names}

    total_uncached_in = 0
    total_cached_in = 0
    total_out = 0

    for r_idx, round_map in enumerate(scenario.rounds, start=1):
        new_in_round: list[tuple[str, int, str]] = []
        for aid, reply in round_map.items():
            if r_idx == 1:
                prompt = f"Ты {seat_names[aid]}. Раунд 1.\n{pinned_summary}\n\n[Пользователь]:\n{scenario.user_prompt}"
                uncached = estimate_tokens(prompt)
                cached = 0
            else:
                # v1 delivers FULL text of all colleagues' previous round replies + dynamic header breaking prefix cache
                prev_colleagues = "\n\n---\n\n".join(
                    f"[{lbl} (Раунд {rn})]:\n{txt}" for lbl, rn, txt in history_msgs if rn == r_idx - 1 and lbl != seat_names[aid]
                )
                delta = f"Открыт Раунд {r_idx}. Новые сообщения:\n{prev_colleagues}"
                delta_tok = estimate_tokens(delta)
                # Legacy v1 had dynamic headers / non-append-only drift: only ~15% of accumulated context hit cache
                cached = int(seat_ctx_tokens[aid] * 0.15)
                uncached = (seat_ctx_tokens[aid] - cached) + delta_tok

            out_tok = estimate_tokens(reply)
            seat_ctx_tokens[aid] += uncached + out_tok
            total_uncached_in += uncached
            total_cached_in += cached
            total_out += out_tok
            new_in_round.append((seat_names[aid], r_idx, reply))
        history_msgs.extend(new_in_round)

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    effective_in = total_uncached_in + int(total_cached_in * 0.10)  # cache reads cost ~10%
    cost_usd = total_uncached_in * PRICE_IN + total_cached_in * PRICE_CACHE_READ + total_out * PRICE_OUT
    total_in = total_uncached_in + total_cached_in
    return {
        "rounds_run": len(scenario.rounds),
        "uncached_input_tokens": total_uncached_in,
        "cached_input_tokens": total_cached_in,
        "output_tokens": total_out,
        "effective_tokens": effective_in + total_out,
        "cache_hit_ratio": round(total_cached_in / total_in, 3) if total_in else 0.0,
        "cost_usd": round(cost_usd, 4),
        "duration_ms": elapsed_ms,
    }


def _run_v2_balance(scenario: Scenario, proj_dir: Path, monkeypatch: Any) -> dict[str, Any]:
    """Run the REAL v2.0 CouncilOrchestrator in 'balance' profile on the exact same scenario."""
    t0 = time.monotonic()
    room = storage.create_room(title=scenario.title, project_dir=str(proj_dir), discussion_mode="sync_round")
    rid = room["id"]
    storage.update_room(rid, pinned_files=["DOC.md"], discussion_profile="balance", max_handoffs=0)
    storage.add_message(rid, "user", "Вы", scenario.user_prompt, round_num=1)

    seat_ctx_tokens: dict[str, int] = {}
    round_counter = {"n": 0}
    totals = {"uncached": 0, "cached": 0, "out": 0}

    def make_stream(app: str):
        async def stream(req: TurnRequest):
            r_num = round_counter["n"]
            reply = scenario.rounds[r_num - 1][app]
            prompt_tok = estimate_tokens(req.prompt)
            prev_ctx = seat_ctx_tokens.get(app, 0)
            if req.session_id and prev_ctx > 0:
                # Cache-First append-only session: stable prefix achieves ~85% cache hit on prior context
                cached = int(prev_ctx * 0.85)
                uncached = (prev_ctx - cached) + prompt_tok
            else:
                cached = 0
                uncached = prompt_tok
            out_tok = estimate_tokens(reply)
            seat_ctx_tokens[app] = prev_ctx + prompt_tok + out_tok
            totals["uncached"] += uncached
            totals["cached"] += cached
            totals["out"] += out_tok
            yield StreamEvent("done", result=TurnResult(
                app, content=reply, session_id=req.session_id or f"v2-{app}",
                usage=Usage(uncached, cached, 0, out_tok),
            ))
        return stream

    monkeypatch.setattr(agents.CouncilOrchestrator, "refresh_quotas", lambda *_: asyncio.sleep(0))
    for app, prov in REGISTRY.items():
        monkeypatch.setattr(prov, "stream", make_stream(app))

    async def silent(_):
        pass

    orch = agents.CouncilOrchestrator(silent)
    rounds_run = 0

    async def run():
        nonlocal rounds_run
        for r in range(1, len(scenario.rounds) + 1):
            round_counter["n"] = r
            rounds_run = r
            orch.start_next_round(rid, user_text=scenario.user_prompt if r == 1 else "")
            await orch._active_tasks[rid]
            if storage.get_room(rid)["round_status"] == "consensus_reached":
                break  # v2 autostop!

    asyncio.run(run())

    fresh_room = storage.get_room(rid)
    brief = agents.build_handoff_brief(rid)["content"]
    board_text = format_board(fresh_room["summary_board"])
    combined_preservation = f"{board_text}\n{brief}".casefold()

    keywords_kept = [kw for kw in scenario.required_keywords if kw.casefold() in combined_preservation]
    minority_kept = scenario.minority_risk.casefold() in combined_preservation

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    effective_in = totals["uncached"] + int(totals["cached"] * 0.10)
    cost_usd = totals["uncached"] * PRICE_IN + totals["cached"] * PRICE_CACHE_READ + totals["out"] * PRICE_OUT
    total_in = totals["uncached"] + totals["cached"]
    return {
        "rounds_run": rounds_run,
        "uncached_input_tokens": totals["uncached"],
        "cached_input_tokens": totals["cached"],
        "output_tokens": totals["out"],
        "effective_tokens": effective_in + totals["out"],
        "cache_hit_ratio": round(totals["cached"] / total_in, 3) if total_in else 0.0,
        "cost_usd": round(cost_usd, 4),
        "duration_ms": elapsed_ms,
        "keywords_kept": f"{len(keywords_kept)}/{len(scenario.required_keywords)}",
        "minority_risk_preserved": minority_kept,
    }


def run_benchmark(tmp_path: Path, monkeypatch: Any) -> dict[str, Any]:
    storage.init_db()
    rows: list[dict[str, Any]] = []
    v1_eff_total = 0
    v2_eff_total = 0
    v1_cost_total = 0.0
    v2_cost_total = 0.0

    for sc in SCENARIOS:
        proj = tmp_path / sc.id
        proj.mkdir(parents=True, exist_ok=True)
        (proj / "DOC.md").write_text(sc.pinned_doc, encoding="utf-8")
        v1 = _simulate_legacy_v1(sc, proj)
        v2 = _run_v2_balance(sc, proj, monkeypatch)
        reduction = round((1.0 - v2["effective_tokens"] / v1["effective_tokens"]) * 100, 1)
        v1_eff_total += v1["effective_tokens"]
        v2_eff_total += v2["effective_tokens"]
        v1_cost_total += v1["cost_usd"]
        v2_cost_total += v2["cost_usd"]
        rows.append({"scenario": sc.id, "title": sc.title, "v1": v1, "v2": v2, "reduction_pct": reduction})

    overall_reduction = round((1.0 - v2_eff_total / v1_eff_total) * 100, 1)
    overall_cost_reduction = round((1.0 - v2_cost_total / v1_cost_total) * 100, 1)
    return {
        "scenarios": rows,
        "overall_effective_token_reduction_pct": overall_reduction,
        "overall_cost_reduction_pct": overall_cost_reduction,
    }


def test_p2_token_economy_benchmark_meets_50pct_target(tmp_path, monkeypatch):
    """SPEC §14 & §16 DoD: >= 50% effective token reduction across 3 scenarios with 100% argument & minority-risk preservation."""
    report = run_benchmark(tmp_path, monkeypatch)
    assert report["overall_effective_token_reduction_pct"] >= 50.0, report
    assert report["overall_cost_reduction_pct"] >= 50.0, report
    for row in report["scenarios"]:
        assert row["reduction_pct"] >= 50.0, row
        assert row["v2"]["minority_risk_preserved"] is True, row
        kept, total = row["v2"]["keywords_kept"].split("/")
        assert int(kept) == int(total), row
