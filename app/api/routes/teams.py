from __future__ import annotations

import math
import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_api_key_service,
    get_db_session,
    get_team_service,
    require_admin_access,
)
from app.core.errors import ForbiddenError, NotFoundError
from app.database.models import (
    ApiKey,
    ApiKeyStatus,
    GuardrailAuditLog,
    RequestTrace,
    Team,
    TeamBudget,
    TeamStatus,
    UsageRecord,
)
from app.schemas.routing import TeamRoutingPolicyUpdate
from app.schemas.team import (
    ApiKeyCreate,
    ApiKeyCreatedResponse,
    ApiKeyResponse,
    TeamCreate,
    TeamResponse,
)
from app.services.api_key_service import ApiKeyService
from app.services.team_service import TeamService

router = APIRouter(
    prefix="/internal",
    tags=["Internal (Admin / Development)"],
    dependencies=[Depends(require_admin_access)],
)

_PCT_QUANT = Decimal("0.01")


def _serialize_budget(budget: TeamBudget | None) -> dict[str, Any] | None:
    if budget is None:
        return None
    limit = Decimal(str(budget.budget_amount))
    spent = Decimal(str(budget.spent_amount))
    reserved = Decimal(str(budget.reserved_amount))
    remaining = max(Decimal("0"), limit - spent - reserved)
    pct = (
        ((spent / limit) * Decimal("100")).quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)
        if limit > Decimal("0")
        else Decimal("0.00")
    )
    return {
        "id": str(budget.id),
        "budget_amount": str(limit),
        "spent_amount": str(spent),
        "reserved_amount": str(reserved),
        "remaining_amount": str(remaining),
        "consumption_percent": str(pct),
        "currency": budget.currency,
        "budget_period": budget.budget_period,
        "hard_limit_enabled": budget.hard_limit_enabled,
        "period_start": budget.period_start.isoformat(),
        "period_end": budget.period_end.isoformat(),
    }


@router.get("/overview")
async def get_admin_overview(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Cross-team admin overview metrics (development only; zero secrets)."""
    total_teams = int((await session.execute(select(func.count(Team.id)))).scalar_one() or 0)
    active_teams = int(
        (
            await session.execute(
                select(func.count(Team.id)).where(Team.status == TeamStatus.ACTIVE.value)
            )
        ).scalar_one()
        or 0
    )
    total_keys = int((await session.execute(select(func.count(ApiKey.id)))).scalar_one() or 0)
    active_keys = int(
        (
            await session.execute(
                select(func.count(ApiKey.id)).where(ApiKey.status == ApiKeyStatus.ACTIVE.value)
            )
        ).scalar_one()
        or 0
    )

    usage_reqs, usage_tokens, usage_cost = (
        await session.execute(
            select(
                func.count(UsageRecord.id),
                func.coalesce(func.sum(UsageRecord.total_tokens), 0),
                func.coalesce(func.sum(UsageRecord.cost_inr), 0),
            )
        )
    ).one()

    trace_total, trace_cache_hits, trace_blocked, trace_rate_limited = (
        await session.execute(
            select(
                func.count(RequestTrace.id),
                func.count(RequestTrace.id).filter(RequestTrace.cache_hit.is_(True)),
                func.count(RequestTrace.id).filter(RequestTrace.status == "blocked"),
                func.count(RequestTrace.id).filter(RequestTrace.status == "rate_limited"),
            )
        )
    ).one()

    guardrail_total = int(
        (await session.execute(select(func.count(GuardrailAuditLog.id)))).scalar_one() or 0
    )
    cache_rate = (
        round((int(trace_cache_hits or 0) / int(trace_total)) * 100.0, 2)
        if int(trace_total or 0) > 0
        else 0.0
    )
    return {
        "total_teams": total_teams,
        "active_teams": active_teams,
        "total_api_keys": total_keys,
        "active_api_keys": active_keys,
        "total_requests": int(usage_reqs or 0),
        "total_tokens": int(usage_tokens or 0),
        "total_spent_inr": str(Decimal(str(usage_cost or 0))),
        "trace_count": int(trace_total or 0),
        "cache_hits": int(trace_cache_hits or 0),
        "cache_hit_rate_percent": cache_rate,
        "blocked_requests": int(trace_blocked or 0),
        "rate_limited_requests": int(trace_rate_limited or 0),
        "guardrail_events": guardrail_total,
    }


@router.get("/teams")
async def list_teams_admin(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """List all teams with aggregated key, budget, usage, and audit counts (no secrets)."""
    teams = (await session.execute(select(Team).order_by(Team.created_at.desc()))).scalars().all()
    if not teams:
        return {"teams": [], "total": 0}

    key_counts = {
        row[0]: (int(row[1]), int(row[2]))
        for row in (
            await session.execute(
                select(
                    ApiKey.team_id,
                    func.count(ApiKey.id),
                    func.count(ApiKey.id).filter(ApiKey.status == ApiKeyStatus.ACTIVE.value),
                ).group_by(ApiKey.team_id)
            )
        ).all()
    }
    usage_aggs = {
        row[0]: (int(row[1]), int(row[2]), Decimal(str(row[3])))
        for row in (
            await session.execute(
                select(
                    UsageRecord.team_id,
                    func.count(UsageRecord.id),
                    func.coalesce(func.sum(UsageRecord.total_tokens), 0),
                    func.coalesce(func.sum(UsageRecord.cost_inr), 0),
                ).group_by(UsageRecord.team_id)
            )
        ).all()
    }
    audit_counts = {
        row[0]: int(row[1])
        for row in (
            await session.execute(
                select(GuardrailAuditLog.team_id, func.count(GuardrailAuditLog.id)).group_by(
                    GuardrailAuditLog.team_id
                )
            )
        ).all()
    }
    budgets = {
        b.team_id: b
        for b in (
            await session.execute(select(TeamBudget).where(TeamBudget.is_active.is_(True)))
        ).scalars().all()
    }

    items: list[dict[str, Any]] = []
    for team in teams:
        total_keys, active_keys = key_counts.get(team.id, (0, 0))
        reqs, toks, spent = usage_aggs.get(team.id, (0, 0, Decimal("0")))
        budget = budgets.get(team.id)
        budget_info = _serialize_budget(budget)
        items.append(
            {
                "id": str(team.id),
                "name": team.name,
                "slug": team.slug,
                "status": team.status,
                "routing_policy": team.routing_policy,
                "created_at": team.created_at.isoformat(),
                "updated_at": team.updated_at.isoformat(),
                "api_key_count": total_keys,
                "active_key_count": active_keys,
                "total_requests": reqs,
                "total_tokens": toks,
                "total_spent_inr": str(spent),
                "guardrail_events": audit_counts.get(team.id, 0),
                "budget": budget_info,
            }
        )
    return {"teams": items, "total": len(items)}


@router.get("/teams/{team_id}")
async def get_team_detail_admin(
    team_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Detailed admin snapshot for a single team (masked keys only; never exposes hashes)."""
    team = (await session.execute(select(Team).where(Team.id == team_id))).scalar_one_or_none()
    if team is None:
        raise NotFoundError(f"Team '{team_id}' not found.", code="team_not_found")

    keys = (
        await session.execute(
            select(ApiKey).where(ApiKey.team_id == team_id).order_by(ApiKey.created_at.desc())
        )
    ).scalars().all()
    budget = (
        await session.execute(
            select(TeamBudget)
            .where(TeamBudget.team_id == team_id, TeamBudget.is_active.is_(True))
            .order_by(TeamBudget.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    usage_reqs, usage_in, usage_out, usage_tot, usage_cost = (
        await session.execute(
            select(
                func.count(UsageRecord.id),
                func.coalesce(func.sum(UsageRecord.input_tokens), 0),
                func.coalesce(func.sum(UsageRecord.output_tokens), 0),
                func.coalesce(func.sum(UsageRecord.total_tokens), 0),
                func.coalesce(func.sum(UsageRecord.cost_inr), 0),
            ).where(UsageRecord.team_id == team_id)
        )
    ).one()
    recent_usage = (
        await session.execute(
            select(UsageRecord)
            .where(UsageRecord.team_id == team_id)
            .order_by(UsageRecord.created_at.desc())
            .limit(15)
        )
    ).scalars().all()

    return {
        "team": {
            "id": str(team.id),
            "name": team.name,
            "slug": team.slug,
            "status": team.status,
            "routing_policy": team.routing_policy,
            "created_at": team.created_at.isoformat(),
            "updated_at": team.updated_at.isoformat(),
        },
        "api_keys": [
            {
                "id": str(k.id),
                "team_id": str(k.team_id),
                "name": k.name,
                "key_prefix": k.key_prefix,
                "status": k.status,
                "role": k.role,
                "rpm_limit": k.rpm_limit,
                "created_at": k.created_at.isoformat(),
                "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            }
            for k in keys
        ],
        "budget": _serialize_budget(budget),
        "usage": {
            "total_requests": int(usage_reqs or 0),
            "total_input_tokens": int(usage_in or 0),
            "total_output_tokens": int(usage_out or 0),
            "total_tokens": int(usage_tot or 0),
            "total_spent_inr": str(Decimal(str(usage_cost or 0))),
        },
        "recent_usage": [
            {
                "id": str(u.id),
                "request_id": u.request_id,
                "provider": u.provider,
                "model": u.model,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "total_tokens": u.total_tokens,
                "cost_inr": str(u.cost_inr),
                "request_status": u.request_status,
                "created_at": u.created_at.isoformat(),
            }
            for u in recent_usage
        ],
    }


@router.get("/audits")
async def list_admin_guardrail_audits(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    team_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """Admin team-wise guardrail audit log view (PII-free)."""
    filters: list[Any] = []
    if team_id is not None:
        filters.append(GuardrailAuditLog.team_id == team_id)
    total = int(
        (await session.execute(select(func.count(GuardrailAuditLog.id)).where(*filters))).scalar_one()
        or 0
    )
    rows = (
        await session.execute(
            select(GuardrailAuditLog, Team.name)
            .join(Team, Team.id == GuardrailAuditLog.team_id)
            .where(*filters)
            .order_by(GuardrailAuditLog.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return {
        "items": [
            {
                "id": str(row.id),
                "team_id": str(row.team_id),
                "team_name": team_name,
                "request_id": row.request_id,
                "guardrail_type": row.guardrail_type,
                "action": row.action,
                "rule_identifier": row.rule_identifier,
                "detection_result": row.detection_result,
                "created_at": row.created_at.isoformat(),
            }
            for row, team_name in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


@router.get("/traces")
async def list_admin_traces(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    team_id: uuid.UUID | None = None,
    provider: str | None = None,
    trace_status: Annotated[str | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """Admin team-wise trace log view across all teams (development only)."""
    filters: list[Any] = []
    if team_id is not None:
        filters.append(RequestTrace.team_id == team_id)
    if provider:
        filters.append(RequestTrace.actual_provider == provider.strip().lower())
    if trace_status:
        filters.append(RequestTrace.status == trace_status.strip().lower())
    total = int(
        (await session.execute(select(func.count(RequestTrace.id)).where(*filters))).scalar_one()
        or 0
    )
    rows = (
        await session.execute(
            select(RequestTrace, Team.name)
            .join(Team, Team.id == RequestTrace.team_id)
            .where(*filters)
            .order_by(RequestTrace.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return {
        "items": [
            {
                "id": str(row.id),
                "team_id": str(row.team_id),
                "team_name": team_name,
                "request_id": row.request_id,
                "requested_model": row.requested_model,
                "actual_provider": row.actual_provider,
                "actual_model": row.actual_model,
                "routing_strategy": row.routing_strategy,
                "total_tokens": row.total_tokens,
                "cost_inr": str(row.cost_inr) if row.cost_inr is not None else None,
                "latency_ms": row.latency_ms,
                "cache_status": row.cache_status,
                "cache_hit": row.cache_hit,
                "fallback": row.fallback,
                "status": row.status,
                "http_status_code": row.http_status_code,
                "error_code": row.error_code,
                "created_at": row.created_at.isoformat(),
            }
            for row, team_name in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


@router.post(
    "/teams",
    response_model=TeamResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_team(
    payload: TeamCreate,
    team_service: Annotated[TeamService, Depends(get_team_service)],
) -> TeamResponse:
    """Create a new team. Mounted only when ENVIRONMENT=development."""
    team = await team_service.create_team(payload)
    return TeamResponse.model_validate(team)


@router.post(
    "/teams/{team_id}/api-keys",
    response_model=ApiKeyCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_api_key(
    team_id: uuid.UUID,
    payload: ApiKeyCreate,
    api_key_service: Annotated[ApiKeyService, Depends(get_api_key_service)],
) -> ApiKeyCreatedResponse:
    """Generate a new API key for a team. Raw key is returned only once."""
    record, raw_key = await api_key_service.create_api_key(team_id, payload)
    return ApiKeyCreatedResponse(
        id=record.id,
        team_id=record.team_id,
        key_prefix=record.key_prefix,
        name=record.name,
        status=record.status,  # type: ignore[arg-type]
        created_at=record.created_at,
        last_used_at=record.last_used_at,
        api_key=raw_key,
    )


@router.post(
    "/api-keys/{key_id}/revoke",
    response_model=ApiKeyResponse,
)
async def revoke_api_key(
    key_id: uuid.UUID,
    api_key_service: Annotated[ApiKeyService, Depends(get_api_key_service)],
) -> ApiKeyResponse:
    """Revoke an existing API key."""
    record = await api_key_service.revoke_api_key(key_id)
    return ApiKeyResponse.model_validate(record)


class ChaosToggleRequest(BaseModel):
    enabled: bool


@router.get("/chaos")
async def get_chaos_status(request: Request) -> dict[str, Any]:
    """Return runtime chaos-testing flag (requires dev mode or TOMATO_CHAOS_ENABLED=true)."""
    settings = request.app.state.settings
    if not settings.is_development and not settings.tomato_chaos_enabled:
        raise ForbiddenError(
            "Chaos testing controls are disabled in this environment.",
            code="chaos_disabled",
        )
    return {
        "chaos_enabled": bool(settings.tomato_chaos_enabled),
        "environment": settings.environment,
    }


@router.put("/chaos")
async def set_chaos_status(
    payload: ChaosToggleRequest,
    request: Request,
) -> dict[str, Any]:
    """Toggle TOMATO_CHAOS_ENABLED in memory (dev only; blocked in prod unless pre-enabled)."""
    settings = request.app.state.settings
    if not settings.is_development and not settings.tomato_chaos_enabled:
        raise ForbiddenError(
            "Chaos testing controls are disabled in this environment.",
            code="chaos_disabled",
        )
    settings.tomato_chaos_enabled = bool(payload.enabled)
    return {
        "chaos_enabled": bool(settings.tomato_chaos_enabled),
        "environment": settings.environment,
    }


@router.patch(
    "/teams/{team_id}/routing-policy",
    response_model=TeamResponse,
)
async def update_team_routing_policy(
    team_id: uuid.UUID,
    payload: TeamRoutingPolicyUpdate,
    team_service: Annotated[TeamService, Depends(get_team_service)],
) -> TeamResponse:
    """Set or clear a team's default model: auto routing policy."""
    team = await team_service.set_routing_policy(team_id, payload.routing_policy)
    return TeamResponse.model_validate(team)
