from __future__ import annotations

import hashlib
import math
import random
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.database.models import ABExperiment, ABExperimentResult


@dataclass(frozen=True)
class ABAssignment:
    experiment_id: uuid.UUID
    experiment_name: str
    variant: str  # "A" | "B"
    provider: str
    model: str


def choose_ab_variant(
    experiment: ABExperiment,
    *,
    sticky_key: str | None = None,
) -> ABAssignment:
    """Assign Variant A or B by deterministic sticky hash or weighted random split.

    ``traffic_split_percent`` is the percentage of traffic sent to Variant B (0–100).
    """
    split_b = max(0, min(100, int(experiment.traffic_split_percent)))
    if sticky_key and sticky_key.strip():
        digest = hashlib.sha256(f"{experiment.id}:{sticky_key.strip()}".encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % 100
    else:
        bucket = random.randint(0, 99)

    if bucket < split_b:
        return ABAssignment(
            experiment_id=experiment.id,
            experiment_name=experiment.name,
            variant="B",
            provider=experiment.variant_b_provider,
            model=experiment.variant_b_model,
        )
    return ABAssignment(
        experiment_id=experiment.id,
        experiment_name=experiment.name,
        variant="A",
        provider=experiment.variant_a_provider,
        model=experiment.variant_a_model,
    )


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


class ABRoutingService:
    """Manages team-scoped A/B routing experiments and online variant metrics."""

    async def get_active_experiment(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
    ) -> ABExperiment | None:
        return (
            await session.execute(
                select(ABExperiment)
                .where(ABExperiment.team_id == team_id, ABExperiment.status == "active")
                .order_by(ABExperiment.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def create_experiment(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        name: str,
        variant_a_provider: str,
        variant_a_model: str,
        variant_b_provider: str,
        variant_b_model: str,
        traffic_split_percent: int = 50,
    ) -> ABExperiment:
        exp = ABExperiment(
            team_id=team_id,
            name=name.strip(),
            variant_a_provider=variant_a_provider.strip().lower(),
            variant_a_model=variant_a_model.strip(),
            variant_b_provider=variant_b_provider.strip().lower(),
            variant_b_model=variant_b_model.strip(),
            traffic_split_percent=max(0, min(100, int(traffic_split_percent))),
            status="active",
        )
        session.add(exp)
        await session.commit()
        await session.refresh(exp)
        return exp

    async def list_experiments(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
    ) -> list[ABExperiment]:
        return list(
            (
                await session.execute(
                    select(ABExperiment)
                    .where(ABExperiment.team_id == team_id)
                    .order_by(ABExperiment.created_at.desc())
                )
            )
            .scalars()
            .all()
        )

    async def update_status(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        experiment_id: uuid.UUID,
        status: str,
    ) -> ABExperiment:
        exp = (
            await session.execute(
                select(ABExperiment).where(
                    ABExperiment.id == experiment_id,
                    ABExperiment.team_id == team_id,
                )
            )
        ).scalar_one_or_none()
        if exp is None:
            raise NotFoundError(f"A/B experiment '{experiment_id}' not found.", code="ab_experiment_not_found")
        exp.status = status
        await session.commit()
        await session.refresh(exp)
        return exp

    async def record_result(
        self,
        session: AsyncSession,
        *,
        experiment_id: uuid.UUID,
        request_id: str,
        variant: str,
        provider: str,
        model: str,
        latency_ms: float,
        ttft_ms: float | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        cost_inr: Decimal = Decimal("0"),
        succeeded: bool = True,
        error_code: str | None = None,
    ) -> None:
        session.add(
            ABExperimentResult(
                experiment_id=experiment_id,
                request_id=request_id,
                variant=variant,
                provider=provider,
                model=model,
                latency_ms=Decimal(f"{max(0.0, latency_ms):.2f}"),
                ttft_ms=Decimal(f"{max(0.0, ttft_ms):.2f}") if ttft_ms is not None else None,
                input_tokens=max(0, int(input_tokens)),
                output_tokens=max(0, int(output_tokens)),
                total_tokens=max(0, int(total_tokens)),
                cost_inr=cost_inr,
                succeeded=bool(succeeded),
                error_code=error_code,
            )
        )
        await session.commit()

    async def get_metrics(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        experiment_id: uuid.UUID,
    ) -> dict[str, Any]:
        exp = (
            await session.execute(
                select(ABExperiment).where(
                    ABExperiment.id == experiment_id,
                    ABExperiment.team_id == team_id,
                )
            )
        ).scalar_one_or_none()
        if exp is None:
            raise NotFoundError(f"A/B experiment '{experiment_id}' not found.", code="ab_experiment_not_found")

        rows = (
            await session.execute(
                select(ABExperimentResult).where(ABExperimentResult.experiment_id == experiment_id)
            )
        ).scalars().all()

        def _summarize(variant: str, provider: str, model: str) -> dict[str, Any]:
            subset = [r for r in rows if r.variant == variant]
            count = len(subset)
            successes = sum(1 for r in subset if r.succeeded)
            lats = [float(r.latency_ms) for r in subset]
            ttfts = [float(r.ttft_ms) for r in subset if r.ttft_ms is not None]
            total_cost = sum((Decimal(str(r.cost_inr)) for r in subset), Decimal("0"))
            total_tokens = sum(int(r.total_tokens) for r in subset)
            return {
                "variant": variant,
                "provider": provider,
                "model": model,
                "requests": count,
                "success_count": successes,
                "error_count": count - successes,
                "success_rate_percent": round((successes / count) * 100.0, 2) if count else None,
                "avg_latency_ms": round(sum(lats) / count, 2) if count else None,
                "p50_latency_ms": _percentile(lats, 50),
                "p95_latency_ms": _percentile(lats, 95),
                "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 2) if ttfts else None,
                "total_tokens": total_tokens,
                "avg_tokens": round(total_tokens / count, 1) if count else None,
                "total_cost_inr": str(total_cost),
                "avg_cost_inr": str((total_cost / Decimal(count)).quantize(Decimal("0.000001")))
                if count
                else "0.000000",
            }

        var_a = _summarize("A", exp.variant_a_provider, exp.variant_a_model)
        var_b = _summarize("B", exp.variant_b_provider, exp.variant_b_model)

        # Recommend a winner only when both variants have observations.
        winner: str | None = None
        if var_a["requests"] > 0 and var_b["requests"] > 0:
            if (var_a["success_rate_percent"] or 0) != (var_b["success_rate_percent"] or 0):
                winner = "A" if (var_a["success_rate_percent"] or 0) > (var_b["success_rate_percent"] or 0) else "B"
            elif (var_a["p95_latency_ms"] or 0) != (var_b["p95_latency_ms"] or 0):
                winner = "A" if (var_a["p95_latency_ms"] or 0) < (var_b["p95_latency_ms"] or 0) else "B"
            else:
                winner = "A" if Decimal(var_a["avg_cost_inr"]) <= Decimal(var_b["avg_cost_inr"]) else "B"

        return {
            "experiment": {
                "id": str(exp.id),
                "name": exp.name,
                "status": exp.status,
                "traffic_split_percent": exp.traffic_split_percent,
                "created_at": exp.created_at.isoformat(),
            },
            "total_requests": len(rows),
            "variants": {"A": var_a, "B": var_b},
            "leading_variant": winner,
        }
