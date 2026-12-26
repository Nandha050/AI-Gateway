from __future__ import annotations

import json
import math
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import EvaluationValidationError, NotFoundError, UnsupportedModelError
from app.database.models import (
    EvaluationCase,
    EvaluationDataset,
    EvaluationResult,
    EvaluationRun,
    EvaluationRunStatus,
    Prompt,
    PromptVersion,
)
from app.evaluations.evaluation_runner import EvaluationRunner
from app.evaluations.metrics import compute_configuration_breakdown
from app.providers.registry import ProviderRegistry
from app.schemas.evaluations import (
    EvaluationReportResponse,
    EvaluationResultItem,
    EvaluationRunCreate,
    EvaluationRunResponse,
)


def serialize_run(r: EvaluationRun) -> EvaluationRunResponse:
    return EvaluationRunResponse(
        id=r.id,
        team_id=r.team_id,
        dataset_id=r.dataset_id,
        dataset_name=r.dataset_name,
        dataset_version=r.dataset_version,
        run_name=r.run_name,
        status=r.status,  # type: ignore[arg-type]
        configuration=json.loads(r.configuration or "{}"),
        spending_limit_inr=r.spending_limit_inr,
        total_cases=r.total_cases,
        completed_cases=r.completed_cases,
        failed_cases=r.failed_cases,
        progress_percentage=r.progress_percentage,
        total_cost_inr=r.total_cost_inr,
        total_tokens=r.total_tokens,
        metrics_summary=json.loads(r.metrics_summary or "{}"),
        error_message=r.error_message,
        started_at=r.started_at,
        completed_at=r.completed_at,
        created_by=r.created_by,
        created_at=r.created_at,
    )


def serialize_result(r: EvaluationResult) -> EvaluationResultItem:
    return EvaluationResultItem(
        id=r.id,
        run_id=r.run_id,
        case_id=r.case_id,
        case_number=r.case_number,
        prompt_id=r.prompt_id,
        prompt_version_id=r.prompt_version_id,
        prompt_version_number=r.prompt_version_number,
        requested_model=r.requested_model,
        actual_provider=r.actual_provider,
        actual_model=r.actual_model,
        generated_output=r.generated_output,
        scores=json.loads(r.scores or "{}"),
        input_tokens=r.input_tokens,
        output_tokens=r.output_tokens,
        total_tokens=r.total_tokens,
        actual_cost_inr=r.actual_cost_inr,
        latency_ms=r.latency_ms,
        status=r.status,
        error_code=r.error_code,
        error_message=r.error_message,
        created_at=r.created_at,
    )


class EvaluationService:
    """Validates, launches, cancels, and reports team-isolated evaluation runs."""

    def __init__(self, *, settings: Settings, registry: ProviderRegistry) -> None:
        self._settings = settings
        self._registry = registry

    def _validate_models(self, models: list[str]) -> None:
        for model in models:
            cleaned = model.strip()
            if not cleaned:
                raise EvaluationValidationError("Model name cannot be empty.", param="models")
            if cleaned.lower() == "auto":
                continue
            try:
                self._registry.resolve_for_model(cleaned)
            except UnsupportedModelError as exc:
                raise EvaluationValidationError(
                    f"Model '{cleaned}' is not registered or configured on this gateway.",
                    code="model_not_available",
                    param="models",
                ) from exc

    async def create_and_start_run(
        self,
        session: AsyncSession,
        *,
        runner: EvaluationRunner,
        team_id: uuid.UUID,
        api_key_id: uuid.UUID | None,
        payload: EvaluationRunCreate,
        actor_id: str,
        execute_inline: bool = False,
    ) -> EvaluationRunResponse:
        dataset = (
            await session.execute(
                select(EvaluationDataset).where(
                    EvaluationDataset.id == payload.dataset_id,
                    EvaluationDataset.team_id == team_id,
                )
            )
        ).scalar_one_or_none()
        if dataset is None:
            raise NotFoundError(
                f"Evaluation dataset '{payload.dataset_id}' not found for this team.",
                code="dataset_not_found",
            )

        case_count = int(
            (
                await session.execute(
                    select(func.count(EvaluationCase.id)).where(
                        EvaluationCase.dataset_id == dataset.id
                    )
                )
            ).scalar_one()
            or 0
        )
        if case_count == 0:
            raise EvaluationValidationError(
                "Evaluation dataset contains no test cases.",
                code="empty_dataset",
                param="dataset_id",
            )

        prompt = (
            await session.execute(
                select(Prompt).where(Prompt.id == payload.prompt_id, Prompt.team_id == team_id)
            )
        ).scalar_one_or_none()
        if prompt is None:
            raise NotFoundError(
                f"Prompt '{payload.prompt_id}' not found for this team.",
                code="prompt_not_found",
            )

        versions = (
            await session.execute(
                select(PromptVersion).where(
                    PromptVersion.prompt_id == prompt.id,
                    PromptVersion.id.in_(payload.prompt_version_ids),
                )
            )
        ).scalars().all()
        if len(versions) != len(set(payload.prompt_version_ids)):
            raise EvaluationValidationError(
                "One or more prompt_version_ids do not belong to the specified prompt.",
                code="invalid_prompt_versions",
                param="prompt_version_ids",
            )

        if not payload.allow_drafts:
            drafts = [v.version_number for v in versions if v.status == "draft"]
            if drafts:
                raise EvaluationValidationError(
                    f"Draft versions not permitted in this run: {drafts}",
                    code="draft_versions_disallowed",
                )

        self._validate_models(payload.models)

        if "llm_judge" in payload.scorers:
            judge = (payload.judge_model or self._settings.eval_llm_judge_model).strip()
            if not judge:
                raise EvaluationValidationError(
                    "Scorer 'llm_judge' requires judge_model or EVAL_LLM_JUDGE_MODEL to be configured.",
                    code="judge_model_not_configured",
                    param="judge_model",
                )
            if judge.lower() != "auto":
                try:
                    self._registry.resolve_for_model(judge)
                except UnsupportedModelError as exc:
                    raise EvaluationValidationError(
                        f"Configured judge model '{judge}' is not available on this gateway.",
                        code="judge_model_unavailable",
                        param="judge_model",
                    ) from exc

        spending_limit = (
            payload.spending_limit_inr
            if payload.spending_limit_inr is not None
            else self._settings.eval_default_spending_limit_inr
        )
        max_concurrency = min(payload.max_concurrency, self._settings.eval_max_concurrency)
        total_items = case_count * len(versions) * len(payload.models)

        cfg = {
            "prompt_id": str(prompt.id),
            "prompt_slug": prompt.slug,
            "prompt_version_ids": [str(v.id) for v in versions],
            "prompt_version_numbers": [v.version_number for v in versions],
            "models": [m.strip() for m in payload.models],
            "scorers": list(payload.scorers),
            "routing_strategy": payload.routing_strategy,
            "max_concurrency": max_concurrency,
            "case_timeout_seconds": (
                payload.case_timeout_seconds or self._settings.eval_case_timeout_seconds
            ),
            "judge_model": (payload.judge_model or self._settings.eval_llm_judge_model).strip() or None,
            "judge_criteria": payload.judge_criteria,
            "weights": payload.weights.model_dump(),
        }

        run = EvaluationRun(
            team_id=team_id,
            dataset_id=dataset.id,
            dataset_name=dataset.name,
            dataset_version=dataset.dataset_version,
            run_name=payload.name.strip(),
            status=EvaluationRunStatus.QUEUED.value,
            configuration=json.dumps(cfg),
            spending_limit_inr=spending_limit,
            total_cases=total_items,
            created_by=actor_id,
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)

        if execute_inline:
            await runner.execute_run(run.id, api_key_id=api_key_id)
            await session.refresh(run)
        else:
            runner.start_background(run.id, api_key_id=api_key_id)

        return serialize_run(run)

    async def get_run_row(
        self, session: AsyncSession, team_id: uuid.UUID, run_id: uuid.UUID
    ) -> EvaluationRun:
        run = (
            await session.execute(
                select(EvaluationRun).where(
                    EvaluationRun.id == run_id, EvaluationRun.team_id == team_id
                )
            )
        ).scalar_one_or_none()
        if run is None:
            raise NotFoundError(
                f"Evaluation run '{run_id}' not found for this team.",
                code="eval_run_not_found",
            )
        return run

    async def list_runs(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        filters = [EvaluationRun.team_id == team_id]
        total = int(
            (await session.execute(select(func.count(EvaluationRun.id)).where(*filters))).scalar_one()
            or 0
        )
        rows = (
            await session.execute(
                select(EvaluationRun)
                .where(*filters)
                .order_by(EvaluationRun.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        return {
            "items": [serialize_run(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, math.ceil(total / page_size)) if total else 1,
        }

    async def get_run(
        self, session: AsyncSession, *, team_id: uuid.UUID, run_id: uuid.UUID
    ) -> EvaluationRunResponse:
        return serialize_run(await self.get_run_row(session, team_id, run_id))

    async def cancel_run(
        self,
        session: AsyncSession,
        *,
        runner: EvaluationRunner,
        team_id: uuid.UUID,
        run_id: uuid.UUID,
    ) -> EvaluationRunResponse:
        run = await self.get_run_row(session, team_id, run_id)
        if run.status in {
            EvaluationRunStatus.COMPLETED.value,
            EvaluationRunStatus.FAILED.value,
            EvaluationRunStatus.CANCELLED.value,
        }:
            return serialize_run(run)
        runner.request_cancel(run.id)
        run.status = EvaluationRunStatus.CANCELLED.value
        await session.commit()
        await session.refresh(run)
        return serialize_run(run)

    async def list_results(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        run_id: uuid.UUID,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        await self.get_run_row(session, team_id, run_id)
        filters = [EvaluationResult.run_id == run_id]
        total = int(
            (await session.execute(select(func.count(EvaluationResult.id)).where(*filters))).scalar_one()
            or 0
        )
        rows = (
            await session.execute(
                select(EvaluationResult)
                .where(*filters)
                .order_by(
                    EvaluationResult.prompt_version_number.asc(),
                    EvaluationResult.requested_model.asc(),
                    EvaluationResult.case_number.asc(),
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        return {
            "items": [serialize_result(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, math.ceil(total / page_size)) if total else 1,
        }

    async def build_report(
        self, session: AsyncSession, *, team_id: uuid.UUID, run_id: uuid.UUID
    ) -> EvaluationReportResponse:
        run = await self.get_run_row(session, team_id, run_id)
        cfg = json.loads(run.configuration or "{}")
        weights = cfg.get("weights") or {"quality": 0.6, "latency": 0.2, "cost": 0.2}
        results = (
            await session.execute(
                select(EvaluationResult).where(EvaluationResult.run_id == run.id)
            )
        ).scalars().all()
        configs, winners = compute_configuration_breakdown(results, weights=weights)
        return EvaluationReportResponse(
            run=serialize_run(run),
            configurations=configs,
            winners=winners,
            scoring_methodology={
                "scorers": cfg.get("scorers", []),
                "weights": weights,
                "notes": (
                    "All quality, latency (avg/P50/P95), token, and INR cost metrics are "
                    "calculated strictly from actual persisted gateway responses."
                ),
            },
        )
