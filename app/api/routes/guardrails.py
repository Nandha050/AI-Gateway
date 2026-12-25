from __future__ import annotations

import math
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_guardrail_audit_service,
    get_guardrail_engine,
)
from app.database.models import GuardrailAuditLog
from app.guardrails.guardrail_engine import GuardrailEngine
from app.schemas.guardrails import (
    GuardrailAuditItem,
    GuardrailAuditResponse,
    GuardrailPolicyResponse,
    GuardrailPolicyUpdate,
    GuardrailStatsResponse,
    GuardrailTestRequest,
    GuardrailTestResponse,
)
from app.services.guardrail_audit_service import GuardrailAuditService

router = APIRouter(prefix="/api/guardrails", tags=["Guardrails"])


@router.get("/policy", response_model=GuardrailPolicyResponse)
async def get_guardrail_policy(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    audit_service: Annotated[GuardrailAuditService, Depends(get_guardrail_audit_service)],
) -> GuardrailPolicyResponse:
    policy = await audit_service.get_effective_policy(session, auth.team.id)
    return GuardrailPolicyResponse(
        team_id=auth.team.id,
        pii_detection_enabled=policy.pii_detection_enabled,
        pii_action=policy.pii_action,  # type: ignore[arg-type]
        blocked_topics=policy.blocked_topics,
        topic_filter_action=policy.topic_filter_action,  # type: ignore[arg-type]
        input_validation_enabled=policy.input_validation_enabled,
        output_validation_enabled=policy.output_validation_enabled,
        json_repair_enabled=policy.json_repair_enabled,
        max_repair_attempts=policy.max_repair_attempts,
    )


@router.put("/policy", response_model=GuardrailPolicyResponse)
async def update_guardrail_policy(
    payload: GuardrailPolicyUpdate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    audit_service: Annotated[GuardrailAuditService, Depends(get_guardrail_audit_service)],
) -> GuardrailPolicyResponse:
    row = await audit_service.upsert_policy(
        session,
        auth.team.id,
        pii_detection_enabled=payload.pii_detection_enabled,
        pii_action=payload.pii_action,
        blocked_topics=payload.blocked_topics,
        topic_filter_action=payload.topic_filter_action,
        input_validation_enabled=payload.input_validation_enabled,
        output_validation_enabled=payload.output_validation_enabled,
        json_repair_enabled=payload.json_repair_enabled,
        max_repair_attempts=payload.max_repair_attempts,
    )
    policy = await audit_service.get_effective_policy(session, auth.team.id)
    return GuardrailPolicyResponse(
        team_id=auth.team.id,
        pii_detection_enabled=policy.pii_detection_enabled,
        pii_action=policy.pii_action,  # type: ignore[arg-type]
        blocked_topics=policy.blocked_topics,
        topic_filter_action=policy.topic_filter_action,  # type: ignore[arg-type]
        input_validation_enabled=policy.input_validation_enabled,
        output_validation_enabled=policy.output_validation_enabled,
        json_repair_enabled=policy.json_repair_enabled,
        max_repair_attempts=policy.max_repair_attempts,
        updated_at=row.updated_at,
    )


@router.get("/audit", response_model=GuardrailAuditResponse)
async def list_guardrail_audit(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    guardrail_type: str | None = None,
    action: str | None = None,
) -> GuardrailAuditResponse:
    filters = [GuardrailAuditLog.team_id == auth.team.id]
    if guardrail_type:
        filters.append(GuardrailAuditLog.guardrail_type == guardrail_type.strip().lower())
    if action:
        filters.append(GuardrailAuditLog.action == action.strip().lower())

    total = int(
        (
            await session.execute(select(func.count(GuardrailAuditLog.id)).where(*filters))
        ).scalar_one()
        or 0
    )
    rows = (
        await session.execute(
            select(GuardrailAuditLog)
            .where(*filters)
            .order_by(GuardrailAuditLog.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return GuardrailAuditResponse(
        items=[GuardrailAuditItem.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/stats", response_model=GuardrailStatsResponse)
async def get_guardrail_stats(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    audit_service: Annotated[GuardrailAuditService, Depends(get_guardrail_audit_service)],
) -> GuardrailStatsResponse:
    stats = await audit_service.get_stats(session, auth.team.id)
    return GuardrailStatsResponse(**stats)  # type: ignore[arg-type]


@router.post("/test", response_model=GuardrailTestResponse)
async def test_guardrails(
    payload: GuardrailTestRequest,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    audit_service: Annotated[GuardrailAuditService, Depends(get_guardrail_audit_service)],
    engine: Annotated[GuardrailEngine, Depends(get_guardrail_engine)],
) -> GuardrailTestResponse:
    policy = await audit_service.get_effective_policy(session, auth.team.id)
    result = engine.test_sample(payload.text, policy)
    return GuardrailTestResponse(**result)  # type: ignore[arg-type]
