from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_app_settings,
    get_authenticated_context,
    get_db_session,
    get_redis_manager,
    get_trace_analytics_service,
    get_trace_publisher,
)
from app.core.config import Settings
from app.core.errors import ForbiddenError
from app.core.redis import RedisManager
from app.observability.dead_letter import DeadLetterWriter
from app.observability.trace_analytics import TraceAnalyticsService, resolve_time_window
from app.observability.trace_consumer import TraceStreamConsumer
from app.observability.trace_publisher import TracePublisher
from app.observability.trace_retention import cleanup_expired_traces
from app.workers.worker_health import list_active_workers

router = APIRouter(prefix="/api/observability", tags=["Observability"])


def _resolve_scope_team(
    auth: AuthenticatedContext,
    team_id: uuid.UUID | None,
) -> uuid.UUID | None:
    is_platform = (getattr(auth.api_key, "role", "admin") or "admin") == "platform_admin"
    if team_id is not None and team_id != auth.team.id and not is_platform:
        raise ForbiddenError("Team admins can only access metrics for their own team.")
    return team_id if is_platform else auth.team.id


@router.get("/overview")
async def get_overview(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    return await analytics.get_overview(session, start=start, end=end, team_id=scoped_team)


@router.get("/metrics/requests")
async def get_request_metrics(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    interval: Annotated[str, Query(pattern=r"^(minute|hour|day)$")] = "hour",
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    return await analytics.get_request_timeseries(
        session, start=start, end=end, interval=interval, team_id=scoped_team
    )


@router.get("/metrics/latency")
async def get_latency_metrics(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    provider: str | None = None,
    model: str | None = None,
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    return await analytics.get_latency_metrics(
        session, start=start, end=end, team_id=scoped_team, provider=provider, model=model
    )


@router.get("/metrics/cost")
async def get_cost_metrics(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    return await analytics.get_cost_metrics(session, start=start, end=end, team_id=scoped_team)


@router.get("/metrics/tokens")
async def get_token_metrics(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    return await analytics.get_token_metrics(session, start=start, end=end, team_id=scoped_team)


@router.get("/providers")
async def get_provider_metrics(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    items = await analytics.get_provider_metrics(session, start=start, end=end, team_id=scoped_team)
    return {"window_start": start.isoformat(), "window_end": end.isoformat(), "providers": items}


@router.get("/teams")
async def get_team_metrics(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    items = await analytics.get_team_metrics(session, start=start, end=end, team_id=scoped_team)
    return {"window_start": start.isoformat(), "window_end": end.isoformat(), "teams": items}


@router.get("/cache")
async def get_cache_metrics(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    analytics: Annotated[TraceAnalyticsService, Depends(get_trace_analytics_service)],
    time_from: Annotated[datetime | None, Query(alias="from")] = None,
    time_to: Annotated[datetime | None, Query(alias="to")] = None,
    team_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    start, end = resolve_time_window(time_from, time_to)
    scoped_team = _resolve_scope_team(auth, team_id)
    return await analytics.get_cache_metrics(session, start=start, end=end, team_id=scoped_team)


@router.get("/workers/health")
async def get_worker_health(
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    redis_manager: Annotated[RedisManager, Depends(get_redis_manager)],
    publisher: Annotated[TracePublisher, Depends(get_trace_publisher)],
) -> dict[str, Any]:
    redis_ok, _ = await redis_manager.check_connectivity()
    workers: list[dict[str, Any]] = []
    stream_info: dict[str, Any] = {
        "stream_name": settings.trace_stream_name,
        "consumer_group": settings.trace_consumer_group,
        "stream_length": 0,
        "pending_messages": 0,
        "oldest_pending_age_ms": None,
        "registered_consumers": 0,
        "consumer_lag": None,
    }
    dlq_length = 0

    if redis_ok:
        consumer = TraceStreamConsumer(
            redis_manager=redis_manager,
            stream_name=settings.trace_stream_name,
            consumer_group=settings.trace_consumer_group,
            consumer_name="health-probe",
        )
        stream_info = await consumer.stream_info()
        workers = await list_active_workers(redis_manager)
        dlq_length = await DeadLetterWriter(redis_manager, settings.trace_dlq_stream_name).length()

    total_processed = sum(int(w.get("processed_count", 0)) for w in workers)
    total_failed = sum(int(w.get("failed_count", 0)) for w in workers)

    status = "healthy" if (redis_ok and len(workers) > 0) else ("degraded" if redis_ok else "redis_unavailable")
    return {
        "status": status,
        "active_worker_count": len(workers),
        "workers": workers,
        **stream_info,
        "dead_letter_count": dlq_length,
        "worker_processed_count": total_processed,
        "worker_failed_count": total_failed,
        "publisher": {
            "enabled": publisher.enabled,
            "published_count": publisher.metrics.published_count,
            "dropped_count": publisher.metrics.dropped_count,
            "error_count": publisher.metrics.error_count,
        },
    }


@router.post("/retention/cleanup")
async def run_trace_retention_cleanup(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    role = getattr(auth.api_key, "role", "admin") or "admin"
    if role not in {"admin", "platform_admin"}:
        raise ForbiddenError("Admin role required to trigger trace retention cleanup.")
    deleted = await cleanup_expired_traces(session, retention_days=settings.trace_retention_days)
    return {"retention_days": settings.trace_retention_days, "deleted_traces": deleted}
