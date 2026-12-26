from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select

from app.core.config import Settings
from app.core.errors import BudgetExceededError
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.database.models import (
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationRunStatus,
    PromptVersion,
    Team,
)
from app.evaluations.metrics import compute_configuration_breakdown, compute_group_metrics
from app.evaluations.scorers.base import BaseScorer
from app.evaluations.scorers.contains_match import ContainsMatchScorer
from app.evaluations.scorers.exact_match import ExactMatchScorer
from app.evaluations.scorers.json_schema import JsonSchemaScorer
from app.evaluations.scorers.llm_judge import LLMJudgeScorer
from app.gateway.orchestrator import GatewayOrchestrator
from app.prompts.prompt_service import PromptService

logger = logging.getLogger(__name__)


class EvaluationRunner:
    """Background evaluation executor routing EVERY request through GatewayOrchestrator.

    Guarantees:
    - Bounded concurrency (asyncio.Semaphore).
    - Deduplication lock (Redis SET NX with in-memory fallback).
    - Real team budgets, guardrails, retries, fallback, and cost tracking stay active.
    - Evaluation cache isolation (bypass_cache=not EVAL_CACHE_ENABLED).
    - Spending cap per run + safe cancellation preserving partial results.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        db_manager: DatabaseManager,
        orchestrator: GatewayOrchestrator,
        prompt_service: PromptService,
        redis_manager: RedisManager | None = None,
    ) -> None:
        self._settings = settings
        self._db_manager = db_manager
        self._orchestrator = orchestrator
        self._prompt_service = prompt_service
        self._redis_manager = redis_manager
        self._active_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._cancel_flags: set[uuid.UUID] = set()
        self._in_memory_locks: set[uuid.UUID] = set()

    async def _acquire_lock(self, run_id: uuid.UUID) -> bool:
        if run_id in self._in_memory_locks:
            return False
        client = self._redis_manager.client if self._redis_manager is not None else None
        if client is not None:
            try:
                ok = await client.set(f"tomato:eval_lock:{run_id}", "1", nx=True, ex=3600)
                if not ok:
                    return False
            except Exception as exc:
                logger.warning("Redis eval lock unavailable; using in-process lock: %s", exc)
        self._in_memory_locks.add(run_id)
        return True

    async def _release_lock(self, run_id: uuid.UUID) -> None:
        self._in_memory_locks.discard(run_id)
        client = self._redis_manager.client if self._redis_manager is not None else None
        if client is not None:
            try:
                await client.delete(f"tomato:eval_lock:{run_id}")
            except Exception:
                pass

    def start_background(self, run_id: uuid.UUID, *, api_key_id: uuid.UUID | None) -> bool:
        if run_id in self._active_tasks and not self._active_tasks[run_id].done():
            return False
        task = asyncio.create_task(self.execute_run(run_id, api_key_id=api_key_id))
        self._active_tasks[run_id] = task
        task.add_done_callback(lambda _t: self._active_tasks.pop(run_id, None))
        return True

    def request_cancel(self, run_id: uuid.UUID) -> None:
        self._cancel_flags.add(run_id)

    async def shutdown(self) -> None:
        for run_id, task in list(self._active_tasks.items()):
            self._cancel_flags.add(run_id)
            task.cancel()
        if self._active_tasks:
            await asyncio.gather(*self._active_tasks.values(), return_exceptions=True)

    def _build_scorers(
        self,
        *,
        scorer_names: list[str],
        team: Team,
        api_key_id: uuid.UUID | None,
        run_id_str: str,
        judge_model: str | None,
        judge_criteria: str | None,
    ) -> list[BaseScorer]:
        scorers: list[BaseScorer] = []
        for name in scorer_names:
            if name == "exact_match":
                scorers.append(ExactMatchScorer())
            elif name == "contains_match":
                scorers.append(ContainsMatchScorer())
            elif name == "json_schema":
                scorers.append(JsonSchemaScorer())
            elif name == "llm_judge":
                resolved_judge = (judge_model or self._settings.eval_llm_judge_model).strip()
                scorers.append(
                    LLMJudgeScorer(
                        orchestrator=self._orchestrator,
                        team=team,
                        api_key_id=api_key_id,
                        judge_model=resolved_judge,
                        evaluation_run_id=run_id_str,
                        default_criteria=judge_criteria,
                    )
                )
        return scorers

    async def execute_run(
        self,
        run_id: uuid.UUID,
        *,
        api_key_id: uuid.UUID | None = None,
    ) -> None:
        if not await self._acquire_lock(run_id):
            logger.info("Skipping duplicate execution for eval run %s", run_id)
            return

        try:
            async with self._db_manager.session_factory() as session:
                run = await session.get(EvaluationRun, run_id)
                if run is None or run.status in {
                    EvaluationRunStatus.COMPLETED.value,
                    EvaluationRunStatus.CANCELLED.value,
                }:
                    return
                team = await session.get(Team, run.team_id)
                if team is None:
                    run.status = EvaluationRunStatus.FAILED.value
                    run.error_message = "Team no longer exists."
                    await session.commit()
                    return

                cfg = json.loads(run.configuration or "{}")
                dataset_id = run.dataset_id
                version_ids = [uuid.UUID(v) for v in cfg.get("prompt_version_ids", [])]
                models = list(cfg.get("models", []))
                scorer_names = list(cfg.get("scorers", ["exact_match", "contains_match"]))
                routing_strategy = cfg.get("routing_strategy")
                max_concurrency = min(
                    max(1, int(cfg.get("max_concurrency", 2))),
                    self._settings.eval_max_concurrency,
                )
                timeout_s = float(
                    cfg.get("case_timeout_seconds") or self._settings.eval_case_timeout_seconds
                )
                judge_model = cfg.get("judge_model")
                judge_criteria = cfg.get("judge_criteria")
                weights = cfg.get("weights") or {"quality": 0.6, "latency": 0.2, "cost": 0.2}
                spending_limit = (
                    Decimal(str(run.spending_limit_inr))
                    if run.spending_limit_inr is not None
                    else None
                )

                cases = (
                    await session.execute(
                        select(EvaluationCase)
                        .where(EvaluationCase.dataset_id == dataset_id)
                        .order_by(EvaluationCase.case_number.asc())
                    )
                ).scalars().all()
                versions = (
                    await session.execute(
                        select(PromptVersion).where(PromptVersion.id.in_(version_ids))
                    )
                ).scalars().all()

                work_items = [
                    (case, version, model)
                    for version in versions
                    for model in models
                    for case in cases
                ]

                run.status = EvaluationRunStatus.RUNNING.value
                run.started_at = datetime.now(timezone.utc)
                run.total_cases = len(work_items)
                await session.commit()

            scorers = self._build_scorers(
                scorer_names=scorer_names,
                team=team,
                api_key_id=api_key_id,
                run_id_str=str(run_id),
                judge_model=judge_model,
                judge_criteria=judge_criteria,
            )

            sem = asyncio.Semaphore(max_concurrency)
            state_lock = asyncio.Lock()
            completed_count = 0
            failed_count = 0
            spent_inr = Decimal("0")
            total_tokens = 0
            budget_stopped = False

            async def _run_one(
                case: EvaluationCase,
                version: PromptVersion,
                requested_model: str,
            ) -> None:
                nonlocal completed_count, failed_count, spent_inr, total_tokens, budget_stopped

                async with sem:
                    if run_id in self._cancel_flags or budget_stopped:
                        return

                    if spending_limit is not None and spent_inr >= spending_limit:
                        budget_stopped = True
                        res = EvaluationResult(
                            run_id=run_id,
                            case_id=case.id,
                            case_number=case.case_number,
                            prompt_id=version.prompt_id,
                            prompt_version_id=version.id,
                            prompt_version_number=version.version_number,
                            requested_model=requested_model,
                            status="budget_exceeded",
                            error_code="eval_spending_limit_reached",
                            error_message=(
                                f"Evaluation spending limit ({spending_limit} INR) reached."
                            ),
                        )
                        async with state_lock:
                            failed_count += 1
                            completed_count += 1
                            await self._persist_progress(
                                run_id, res, completed_count, failed_count, len(work_items), spent_inr, total_tokens
                            )
                        return

                    input_vars = json.loads(case.input_data or "{}")
                    eval_cfg = json.loads(case.evaluation_config or "{}")
                    started = time.monotonic()
                    case_cost: Decimal | None = None
                    case_tokens = 0
                    is_failed = False

                    try:
                        chat_req, default_strategy = self._prompt_service.build_chat_request(
                            version,
                            variables=input_vars,
                            model_override=requested_model,
                            stream=False,
                        )
                        response, trace = await asyncio.wait_for(
                            self._orchestrator.complete(
                                chat_req,
                                team=team,
                                api_key_id=api_key_id,
                                requested_strategy=routing_strategy or default_strategy,
                                bypass_cache=not self._settings.eval_cache_enabled,
                                usage_source="evaluation",
                                evaluation_run_id=str(run_id),
                                prompt_version_id=version.id,
                            ),
                            timeout=timeout_s,
                        )
                        latency_ms = round((time.monotonic() - started) * 1000.0, 2)
                        output_text = (
                            response.choices[0].message.content or "" if response.choices else ""
                        )

                        score_map: dict[str, Any] = {}
                        extra_judge_cost = Decimal("0")
                        extra_judge_tokens = 0
                        for scorer in scorers:
                            sres = await scorer.score(
                                output_text=output_text,
                                expected_output=case.expected_output,
                                evaluation_config=eval_cfg,
                            )
                            score_map[sres.name] = sres.to_dict()
                            extra_judge_cost += sres.judge_cost_inr
                            extra_judge_tokens += sres.judge_tokens

                        in_tok = response.usage.prompt_tokens if response.usage else None
                        out_tok = response.usage.completion_tokens if response.usage else None
                        tot_tok = response.usage.total_tokens if response.usage else None
                        case_cost = (
                            trace.actual_cost_inr + extra_judge_cost
                            if trace.actual_cost_inr is not None
                            else (extra_judge_cost if extra_judge_cost > Decimal("0") else None)
                        )
                        case_tokens = (tot_tok or 0) + extra_judge_tokens
                        res = EvaluationResult(
                            run_id=run_id,
                            case_id=case.id,
                            case_number=case.case_number,
                            prompt_id=version.prompt_id,
                            prompt_version_id=version.id,
                            prompt_version_number=version.version_number,
                            requested_model=requested_model,
                            actual_provider=trace.selected_provider or None,
                            actual_model=trace.selected_model or None,
                            generated_output=output_text,
                            scores=json.dumps(score_map),
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            total_tokens=tot_tok,
                            actual_cost_inr=case_cost,
                            latency_ms=latency_ms,
                            status="success",
                        )
                    except BudgetExceededError as exc:
                        budget_stopped = True
                        is_failed = True
                        res = EvaluationResult(
                            run_id=run_id,
                            case_id=case.id,
                            case_number=case.case_number,
                            prompt_id=version.prompt_id,
                            prompt_version_id=version.id,
                            prompt_version_number=version.version_number,
                            requested_model=requested_model,
                            latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                            status="budget_exceeded",
                            error_code=exc.code,
                            error_message=exc.message[:500],
                        )
                    except asyncio.TimeoutError:
                        is_failed = True
                        res = EvaluationResult(
                            run_id=run_id,
                            case_id=case.id,
                            case_number=case.case_number,
                            prompt_id=version.prompt_id,
                            prompt_version_id=version.id,
                            prompt_version_number=version.version_number,
                            requested_model=requested_model,
                            latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                            status="failed",
                            error_code="case_timeout",
                            error_message=f"Evaluation case timed out after {timeout_s}s.",
                        )
                    except Exception as exc:
                        err_code = getattr(exc, "code", None) or type(exc).__name__
                        is_failed = True
                        res = EvaluationResult(
                            run_id=run_id,
                            case_id=case.id,
                            case_number=case.case_number,
                            prompt_id=version.prompt_id,
                            prompt_version_id=version.id,
                            prompt_version_number=version.version_number,
                            requested_model=requested_model,
                            latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                            status="failed",
                            error_code=str(err_code)[:64],
                            error_message=str(exc)[:500],
                        )

                    # Persist strictly outside the execution try/except so progress is NEVER double-counted!
                    async with state_lock:
                        completed_count += 1
                        if is_failed:
                            failed_count += 1
                        if case_cost is not None:
                            spent_inr += case_cost
                        total_tokens += case_tokens
                        await self._persist_progress(
                            run_id,
                            res,
                            completed_count,
                            failed_count,
                            len(work_items),
                            spent_inr,
                            total_tokens,
                        )

            await asyncio.gather(*(_run_one(c, v, m) for c, v, m in work_items))

            # Finalize summary & terminal status from actual persisted results.
            async with self._db_manager.session_factory() as session:
                run = await session.get(EvaluationRun, run_id)
                if run is None:
                    return
                all_results = (
                    await session.execute(
                        select(EvaluationResult).where(EvaluationResult.run_id == run_id)
                    )
                ).scalars().all()
                overall_metrics = compute_group_metrics(all_results)
                configs, winners = compute_configuration_breakdown(all_results, weights=weights)
                run.metrics_summary = json.dumps(
                    {
                        "overall": overall_metrics,
                        "configurations": configs,
                        "winners": winners,
                    }
                )
                run.completed_at = datetime.now(timezone.utc)
                if run_id in self._cancel_flags:
                    run.status = EvaluationRunStatus.CANCELLED.value
                elif budget_stopped:
                    run.status = EvaluationRunStatus.FAILED.value
                    run.error_message = "Stopped due to team budget or evaluation spending limit."
                else:
                    run.status = EvaluationRunStatus.COMPLETED.value
                    run.progress_percentage = Decimal("100.00")
                await session.commit()
        except asyncio.CancelledError:
            async with self._db_manager.session_factory() as session:
                run = await session.get(EvaluationRun, run_id)
                if run is not None:
                    run.status = EvaluationRunStatus.CANCELLED.value
                    run.completed_at = datetime.now(timezone.utc)
                    await session.commit()
            raise
        except Exception as exc:
            logger.exception("Evaluation run %s failed unexpectedly", run_id)
            async with self._db_manager.session_factory() as session:
                run = await session.get(EvaluationRun, run_id)
                if run is not None:
                    run.status = EvaluationRunStatus.FAILED.value
                    run.error_message = str(exc)[:500]
                    run.completed_at = datetime.now(timezone.utc)
                    await session.commit()
        finally:
            self._cancel_flags.discard(run_id)
            await self._release_lock(run_id)

    async def _persist_progress(
        self,
        run_id: uuid.UUID,
        result: EvaluationResult,
        completed_count: int,
        failed_count: int,
        total_items: int,
        spent_inr: Decimal,
        total_tokens: int,
    ) -> None:
        async with self._db_manager.session_factory() as session:
            session.add(result)
            run = await session.get(EvaluationRun, run_id)
            if run is not None:
                run.completed_cases = completed_count
                run.failed_cases = failed_count
                run.total_cost_inr = spent_inr.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
                run.total_tokens = total_tokens
                pct = (
                    (Decimal(completed_count) / Decimal(total_items)) * Decimal("100")
                    if total_items > 0
                    else Decimal("100")
                )
                run.progress_percentage = pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            await session.commit()
