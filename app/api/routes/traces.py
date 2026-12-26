from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
)
from app.core.errors import ForbiddenError, NotFoundError
from app.database.models import RequestTrace, TraceProviderAttempt
from app.observability.trace_repository import TraceRepository
from app.schemas.observability import (
    TraceDetailResponse,
    TraceListResponse,
    TraceProviderAttemptItem,
    TraceSummaryItem,
)

router = APIRouter(prefix="/api/traces", tags=["Traces"])
_repo = TraceRepository()


def _is_platform_admin(auth: AuthenticatedContext) -> bool:
    return (getattr(auth.api_key, "role", "admin") or "admin") == "platform_admin"


def _serialize_summary(row: RequestTrace) -> TraceSummaryItem:
    return TraceSummaryItem(
        id=row.id,
        event_id=row.event_id,
        request_id=row.request_id,
        trace_id=row.trace_id,
        team_id=row.team_id,
        api_key_id=row.api_key_id,
        request_type=row.request_type,
        requested_model=row.requested_model,
        actual_provider=row.actual_provider,
        actual_model=row.actual_model,
        routing_strategy=row.routing_strategy,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        total_tokens=row.total_tokens,
        cost_inr=row.cost_inr,
        usage_is_estimated=row.usage_is_estimated,
        latency_ms=row.latency_ms,
        time_to_first_token_ms=row.time_to_first_token_ms,
        cache_status=row.cache_status,
        cache_hit=row.cache_hit,
        cache_similarity=row.cache_similarity,
        fallback=row.fallback,
        retry_count=row.retry_count,
        provider_attempt_count=row.provider_attempt_count,
        guardrail_actions=json.loads(row.guardrail_actions or "[]"),
        status=row.status,
        http_status_code=row.http_status_code,
        error_code=row.error_code,
        error_category=row.error_category,
        prompt_id=row.prompt_id,
        prompt_version_id=row.prompt_version_id,
        evaluation_run_id=row.evaluation_run_id,
        started_at=row.started_at,
        completed_at=row.completed_at,
        created_at=row.created_at,
    )


def _build_real_timeline(
    row: RequestTrace,
    attempts: list[TraceProviderAttempt],
) -> list[dict[str, Any]]:
    """Build timeline strictly from events that actually occurred (never fabricated)."""
    timeline: list[dict[str, Any]] = [
        {"stage": "request_received", "timestamp": row.started_at.isoformat(), "detail": f"{row.request_type} ({row.requested_model})"},
    ]
    guardrails = json.loads(row.guardrail_actions or "[]")
    for g in guardrails:
        timeline.append(
            {
                "stage": f"guardrail_{g.get('guardrail_type', 'check')}",
                "detail": f"{g.get('action', '')} ({g.get('rule_identifier', '')})",
            }
        )
    if row.cache_status == "HIT":
        timeline.append(
            {
                "stage": "cache_hit",
                "detail": f"similarity={row.cache_similarity:.4f}" if row.cache_similarity is not None else "semantic hit",
            }
        )
    elif row.cache_status == "MISS":
        timeline.append({"stage": "cache_miss", "detail": "No match above similarity threshold"})

    if row.routing_strategy and not row.cache_hit:
        timeline.append({"stage": "routing_selected", "detail": f"strategy={row.routing_strategy}"})

    for att in attempts:
        stage = "fallback_attempt" if att.fallback_triggered else "provider_attempt"
        detail = f"{att.provider}/{att.model} status={att.status}"
        if att.error_code:
            detail += f" error={att.error_code}"
        if att.retry_number > 0:
            detail += f" retries={att.retry_number}"
        if att.chaos_triggered:
            detail += " chaos=true"
        timeline.append({"stage": stage, "detail": detail})

    timeline.append(
        {
            "stage": "response_completed",
            "timestamp": row.completed_at.isoformat(),
            "detail": f"status={row.status} http={row.http_status_code} latency_ms={row.latency_ms}",
        }
    )
    timeline.append(
        {
            "stage": "trace_persisted",
            "timestamp": row.created_at.isoformat(),
            "detail": f"event_id={row.event_id}",
        }
    )
    return timeline


@router.get("", response_model=TraceListResponse)
async def search_traces(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    team_id: uuid.UUID | None = None,
    provider: str | None = None,
    model: str | None = None,
    status: str | None = None,
    request_type: str | None = None,
    cache_hit: bool | None = None,
    fallback: bool | None = None,
    request_id: str | None = None,
    prompt_id: uuid.UUID | None = None,
    evaluation_run_id: str | None = None,
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    sort: Annotated[str, Query(pattern=r"^(created_at_desc|created_at_asc|latency_desc|cost_desc)$")] = "created_at_desc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 20,
) -> TraceListResponse:
    if team_id is not None and team_id != auth.team.id and not _is_platform_admin(auth):
        raise ForbiddenError("Team admins can only view traces for their own team.")

    effective_team_id = team_id if _is_platform_admin(auth) else auth.team.id
    filters: list[Any] = []
    if effective_team_id is not None:
        filters.append(RequestTrace.team_id == effective_team_id)
    if provider:
        filters.append(RequestTrace.actual_provider == provider.strip().lower())
    if model:
        filters.append(RequestTrace.actual_model == model.strip())
    if status:
        filters.append(RequestTrace.status == status.strip().lower())
    if request_type:
        filters.append(RequestTrace.request_type == request_type.strip().lower())
    if cache_hit is not None:
        filters.append(RequestTrace.cache_hit == cache_hit)
    if fallback is not None:
        filters.append(RequestTrace.fallback == fallback)
    if request_id:
        filters.append(RequestTrace.request_id.ilike(f"%{request_id.strip()}%"))
    if prompt_id is not None:
        filters.append(RequestTrace.prompt_id == prompt_id)
    if evaluation_run_id:
        filters.append(RequestTrace.evaluation_run_id == evaluation_run_id.strip())
    if time_from is not None:
        filters.append(RequestTrace.created_at >= time_from)
    if time_to is not None:
        filters.append(RequestTrace.created_at <= time_to)

    total = int(
        (await session.execute(select(func.count(RequestTrace.id)).where(*filters))).scalar_one()
        or 0
    )

    order_map = {
        "created_at_desc": RequestTrace.created_at.desc(),
        "created_at_asc": RequestTrace.created_at.asc(),
        "latency_desc": RequestTrace.latency_ms.desc(),
        "cost_desc": RequestTrace.cost_inr.desc(),
    }
    rows = (
        await session.execute(
            select(RequestTrace)
            .where(*filters)
            .order_by(order_map[sort])
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return TraceListResponse(
        items=[_serialize_summary(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, math.ceil(total / page_size)) if total else 1,
    )


@router.get("/{trace_id}", response_model=TraceDetailResponse)
async def get_trace_detail(
    trace_id: str,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TraceDetailResponse:
    scoped_team = None if _is_platform_admin(auth) else auth.team.id
    row, attempts = await _repo.get_trace_with_attempts(
        session, trace_id=trace_id, team_id=scoped_team
    )
    if row is None:
        raise NotFoundError(f"Trace '{trace_id}' not found.", code="trace_not_found")

    summary = _serialize_summary(row)
    return TraceDetailResponse(
        **summary.model_dump(),
        attempts=[
            TraceProviderAttemptItem(
                id=a.id,
                attempt_number=a.attempt_number,
                provider=a.provider,
                model=a.model,
                routing_strategy=a.routing_strategy,
                started_at=a.started_at,
                completed_at=a.completed_at,
                latency_ms=a.latency_ms,
                input_tokens=a.input_tokens,
                output_tokens=a.output_tokens,
                cost_inr=a.cost_inr,
                status=a.status,
                error_code=a.error_code,
                fallback_triggered=a.fallback_triggered,
                retry_number=a.retry_number,
                chaos_triggered=a.chaos_triggered,
            )
            for a in attempts
        ],
        timeline=_build_real_timeline(row, attempts),
    )
