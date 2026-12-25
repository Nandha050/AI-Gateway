from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_cost_service,
    get_db_session,
)
from app.schemas.usage import ModelPricingItem, ModelPricingListResponse
from app.services.cost_calculation_service import CostCalculationService

router = APIRouter(prefix="/api/pricing", tags=["Pricing"])


@router.get("/models", response_model=ModelPricingListResponse)
async def list_model_pricing(
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    cost_service: Annotated[CostCalculationService, Depends(get_cost_service)],
) -> ModelPricingListResponse:
    """List active provider-specific model pricing and USD->INR conversion rate."""
    rows = await cost_service.list_active_pricing(session)
    return ModelPricingListResponse(
        exchange_rate_usd_to_inr=cost_service.usd_to_inr_rate,
        models=[ModelPricingItem.model_validate(row) for row in rows],
    )
