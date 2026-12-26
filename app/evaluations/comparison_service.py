from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import EvaluationValidationError, NotFoundError
from app.database.models import EvaluationComparison, EvaluationResult, EvaluationRun
from app.evaluations.metrics import compute_configuration_breakdown
from app.schemas.evaluations import EvaluationCompareCreate, EvaluationCompareResponse


class ComparisonService:
    """Builds and persists real prompt-version & model comparisons across evaluation runs."""

    async def create_comparison(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        payload: EvaluationCompareCreate,
        actor_id: str,
    ) -> EvaluationCompareResponse:
        runs = (
            await session.execute(
                select(EvaluationRun).where(
                    EvaluationRun.team_id == team_id,
                    EvaluationRun.id.in_(payload.run_ids),
                )
            )
        ).scalars().all()
        if len(runs) != len(set(payload.run_ids)):
            raise EvaluationValidationError(
                "One or more evaluation run IDs were not found for this team.",
                code="invalid_run_ids",
                param="run_ids",
            )

        results = (
            await session.execute(
                select(EvaluationResult).where(
                    EvaluationResult.run_id.in_([r.id for r in runs])
                )
            )
        ).scalars().all()

        weights_dict = payload.weights.model_dump()
        configs, winners = compute_configuration_breakdown(results, weights=weights_dict)
        summary = {
            "runs": [
                {
                    "id": str(r.id),
                    "run_name": r.run_name,
                    "dataset_name": r.dataset_name,
                    "dataset_version": r.dataset_version,
                    "status": r.status,
                    "total_cost_inr": str(r.total_cost_inr),
                    "total_tokens": r.total_tokens,
                }
                for r in runs
            ],
            "configurations": configs,
            "winners": winners,
        }

        comp = EvaluationComparison(
            team_id=team_id,
            name=payload.name.strip(),
            run_ids=json.dumps([str(rid) for rid in payload.run_ids]),
            weights=json.dumps(weights_dict),
            summary=json.dumps(summary),
            created_by=actor_id,
        )
        session.add(comp)
        await session.commit()
        await session.refresh(comp)
        return self._to_response(comp)

    async def get_comparison(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        comparison_id: uuid.UUID,
    ) -> EvaluationCompareResponse:
        comp = (
            await session.execute(
                select(EvaluationComparison).where(
                    EvaluationComparison.id == comparison_id,
                    EvaluationComparison.team_id == team_id,
                )
            )
        ).scalar_one_or_none()
        if comp is None:
            raise NotFoundError(
                f"Evaluation comparison '{comparison_id}' not found for this team.",
                code="comparison_not_found",
            )
        return self._to_response(comp)

    def _to_response(self, comp: EvaluationComparison) -> EvaluationCompareResponse:
        return EvaluationCompareResponse(
            id=comp.id,
            team_id=comp.team_id,
            name=comp.name,
            run_ids=json.loads(comp.run_ids or "[]"),
            weights=json.loads(comp.weights or "{}"),
            summary=json.loads(comp.summary or "{}"),
            created_by=comp.created_by,
            created_at=comp.created_at,
        )
