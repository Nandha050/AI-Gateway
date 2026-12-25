from __future__ import annotations

import math
import uuid
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_budget_service,
    get_db_session,
)
from app.database.models import UsageRecord
from app.schemas.usage import (
    UsageHistoryResponse,
    UsageRecordItem,
    UsageSummaryResponse,
)
from app.services.budget_service import BudgetService

router = APIRouter(prefix="/api/usage", tags=["Usage"])

_PCT_QUANT = Decimal("0.01")


@router.get("/team", response_model=UsageSummaryResponse)
async def get_team_usage(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    budget_service: Annotated[BudgetService, Depends(get_budget_service)],
) -> UsageSummaryResponse:
    """Return token and spending summary for the authenticated team."""
    await budget_service.recover_expired_reservations(session, team_id=auth.team.id)
    budget = await budget_service.get_active_budget(session, auth.team.id)

    agg_stmt = select(
        func.count(UsageRecord.id),
        func.coalesce(func.sum(UsageRecord.input_tokens), 0),
        func.coalesce(func.sum(UsageRecord.output_tokens), 0),
        func.coalesce(func.sum(UsageRecord.total_tokens), 0),
        func.coalesce(func.sum(UsageRecord.cost_inr), 0),
    ).where(UsageRecord.team_id == auth.team.id)

    if budget is not None:
        agg_stmt = agg_stmt.where(
            UsageRecord.created_at >= budget.period_start,
            UsageRecord.created_at <= budget.period_end,
        )

    count_val, in_tok, out_tok, tot_tok, spent_raw = (
        await session.execute(agg_stmt)
    ).one()

    total_spent = Decimal(str(spent_raw))
    reserved_inr = Decimal(str(budget.reserved_amount)) if budget is not None else Decimal("0")
    budget_amount: Decimal | None = None
    remaining: Decimal | None = None
    consumption_pct: Decimal | None = None

    if budget is not None:
        budget_amount = Decimal(str(budget.budget_amount))
        budget_spent = Decimal(str(budget.spent_amount))
        total_spent = max(total_spent, budget_spent)
        remaining = max(Decimal("0"), budget_amount - budget_spent - reserved_inr)
        if budget_amount > Decimal("0"):
            consumption_pct = (
                (budget_spent / budget_amount) * Decimal("100")
            ).quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)
        else:
            consumption_pct = Decimal("100.00") if budget_spent > Decimal("0") else Decimal("0.00")

    return UsageSummaryResponse(
        team_id=auth.team.id,
        total_requests=int(count_val or 0),
        total_input_tokens=int(in_tok or 0),
        total_output_tokens=int(out_tok or 0),
        total_tokens=int(tot_tok or 0),
        total_spent_inr=total_spent,
        reserved_inr=reserved_inr,
        currency=budget.currency if budget is not None else "INR",
        budget_amount=budget_amount,
        remaining_budget_inr=remaining,
        budget_consumption_percent=consumption_pct,
        budget_period=budget.budget_period if budget is not None else None,
        period_start=budget.period_start if budget is not None else None,
        period_end=budget.period_end if budget is not None else None,
    )


@router.get("/history", response_model=UsageHistoryResponse)
async def get_usage_history(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    provider: str | None = None,
    model: str | None = None,
    api_key_id: uuid.UUID | None = None,
    request_status: str | None = None,
) -> UsageHistoryResponse:
    """Paginated, filtered usage history scoped strictly to the authenticated team."""
    filters = [UsageRecord.team_id == auth.team.id]
    if start_date is not None:
        filters.append(UsageRecord.created_at >= start_date)
    if end_date is not None:
        filters.append(UsageRecord.created_at <= end_date)
    if provider:
        filters.append(UsageRecord.provider == provider.strip().lower())
    if model:
        filters.append(UsageRecord.model == model.strip())
    if api_key_id is not None:
        filters.append(UsageRecord.api_key_id == api_key_id)
    if request_status:
        filters.append(UsageRecord.request_status == request_status.strip().lower())

    total = int(
        (
            await session.execute(
                select(func.count(UsageRecord.id)).where(*filters)
            )
        ).scalar_one()
        or 0
    )
    rows = (
        await session.execute(
            select(UsageRecord)
            .where(*filters)
            .order_by(UsageRecord.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return UsageHistoryResponse(
        items=[UsageRecordItem.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
