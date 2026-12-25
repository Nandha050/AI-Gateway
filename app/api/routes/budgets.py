from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_budget_service,
    get_db_session,
)
from app.core.errors import NotFoundError
from app.database.models import TeamBudget
from app.schemas.budget import BudgetAlertItem, TeamBudgetResponse, TeamBudgetUpsert
from app.services.budget_service import BudgetService, parse_thresholds

router = APIRouter(prefix="/api/budgets", tags=["Budgets"])

_PCT_QUANT = Decimal("0.01")


async def _to_response(
    session: AsyncSession,
    budget_service: BudgetService,
    budget: TeamBudget,
) -> TeamBudgetResponse:
    alerts = await budget_service.get_alerts(session, budget.id)
    limit = Decimal(str(budget.budget_amount))
    spent = Decimal(str(budget.spent_amount))
    reserved = Decimal(str(budget.reserved_amount))
    remaining = max(Decimal("0"), limit - spent - reserved)
    pct = (
        ((spent / limit) * Decimal("100")).quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)
        if limit > Decimal("0")
        else Decimal("0.00")
    )
    return TeamBudgetResponse(
        id=budget.id,
        team_id=budget.team_id,
        budget_amount=limit,
        currency=budget.currency,
        budget_period=budget.budget_period,
        period_start=budget.period_start,
        period_end=budget.period_end,
        spent_amount=spent,
        reserved_amount=reserved,
        remaining_amount=remaining,
        consumption_percent=pct,
        alert_thresholds=parse_thresholds(budget.alert_threshold),
        hard_limit_enabled=budget.hard_limit_enabled,
        is_active=budget.is_active,
        alerts=[BudgetAlertItem.model_validate(a) for a in alerts],
        created_at=budget.created_at,
        updated_at=budget.updated_at,
    )


@router.get("/team", response_model=TeamBudgetResponse)
async def get_team_budget(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> TeamBudgetResponse:
    """Return the authenticated team's active budget and triggered alerts."""
    await budget_service.recover_expired_reservations(session, team_id=auth.team.id)
    budget = await budget_service.get_active_budget(session, auth.team.id)
    if budget is None:
        raise NotFoundError(
            "No active budget is configured for this team.",
            code="budget_not_found",
        )
    return await _to_response(session, budget_service, budget)


@router.post(
    "/team",
    response_model=TeamBudgetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_team_budget(
    payload: TeamBudgetUpsert,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> TeamBudgetResponse:
    """Create (or update without duplicating) the authenticated team's active budget."""
    budget = await budget_service.upsert_budget(session, auth.team.id, payload)
    return await _to_response(session, budget_service, budget)


@router.put("/team", response_model=TeamBudgetResponse)
async def update_team_budget(
    payload: TeamBudgetUpsert,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> TeamBudgetResponse:
    """Update the authenticated team's active budget configuration."""
    budget = await budget_service.upsert_budget(session, auth.team.id, payload)
    return await _to_response(session, budget_service, budget)
