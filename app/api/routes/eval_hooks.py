from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    get_api_key_service,
    get_app_settings,
    get_budget_service,
    get_db_session,
    get_guardrail_audit_service,
    get_provider_registry,
    get_team_service,
)
from app.core.config import Settings
from app.providers.registry import ProviderRegistry
from app.schemas.budget import TeamBudgetUpsert
from app.schemas.team import ApiKeyCreate, TeamCreate
from app.services.api_key_service import ApiKeyService
from app.services.budget_service import BudgetService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.team_service import TeamService

router = APIRouter(prefix="/api/eval", tags=["Evaluator Hooks"])


class EvalTeamCreateRequest(BaseModel):
    """Exact evaluator contract for POST /api/eval/team (all fields optional)."""

    rpm: int | None = Field(default=None, ge=1, le=100_000)
    budget_inr: Decimal | None = Field(default=None, gt=Decimal("0"))
    blocked_topics: list[str] | None = None


class EvalTeamCreateResponse(BaseModel):
    """Exact evaluator response for POST /api/eval/team."""

    api_key: str


class EvalProvidersResponse(BaseModel):
    """Exact evaluator response for GET /api/eval/providers."""

    providers: list[str]


@router.post("/team", response_model=EvalTeamCreateResponse)
async def create_eval_team(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    team_service: Annotated[TeamService, Depends(get_team_service)],
    api_key_service: Annotated[ApiKeyService, Depends(get_api_key_service)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
    guardrail_service: Annotated[GuardrailAuditService, Depends(get_guardrail_audit_service)],
    payload: Annotated[EvalTeamCreateRequest | None, Body()] = None,
) -> EvalTeamCreateResponse:
    """Create a real team and hashed API key with optional RPM, budget, and blocked topics.

    Mounted only when EVAL_API_ENABLED=true.
    """
    body = payload or EvalTeamCreateRequest()
    suffix = uuid.uuid4().hex[:10]
    team = await team_service.create_team(
        TeamCreate(
            name=f"Eval Team {suffix}",
            slug=f"eval-{suffix}",
        )
    )
    key_record, raw_key = await api_key_service.create_api_key(
        team.id,
        ApiKeyCreate(name=f"eval-key-{suffix}"),
    )

    effective_rpm = body.rpm if body.rpm is not None else settings.default_api_key_rpm_limit
    key_record.rpm_limit = effective_rpm
    await session.commit()

    if body.budget_inr is not None:
        await budget_service.upsert_budget(
            session,
            team.id,
            TeamBudgetUpsert(
                budget_amount=body.budget_inr,
                currency="INR",
                budget_period="monthly",
                hard_limit_enabled=True,
            ),
        )

    if body.blocked_topics is not None:
        cleaned_topics = [topic.strip() for topic in body.blocked_topics if topic.strip()]
        current = await guardrail_service.get_effective_policy(session, team.id)
        await guardrail_service.upsert_policy(
            session,
            team.id,
            pii_detection_enabled=current.pii_detection_enabled,
            pii_action=current.pii_action,
            blocked_topics=cleaned_topics,
            topic_filter_action="block",
            input_validation_enabled=current.input_validation_enabled,
            output_validation_enabled=current.output_validation_enabled,
            json_repair_enabled=current.json_repair_enabled,
            max_repair_attempts=current.max_repair_attempts,
        )

    return EvalTeamCreateResponse(api_key=raw_key)


@router.get("/providers", response_model=EvalProvidersResponse)
async def list_eval_providers(
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
) -> EvalProvidersResponse:
    """Return configured provider names matching X-Tomato-Chaos (sorted, deterministic).

    Mounted only when EVAL_API_ENABLED=true.
    """
    configured = sorted(
        name
        for name in registry.list_providers()
        if (provider := registry.get_by_name(name)) is not None and provider.is_configured()
    )
    return EvalProvidersResponse(providers=configured)
