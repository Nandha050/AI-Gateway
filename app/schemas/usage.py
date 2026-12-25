from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class UsageSummaryResponse(BaseModel):
    team_id: uuid.UUID
    total_requests: int
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    total_spent_inr: Decimal
    reserved_inr: Decimal
    currency: str = "INR"
    budget_amount: Decimal | None = None
    remaining_budget_inr: Decimal | None = None
    budget_consumption_percent: Decimal | None = None
    budget_period: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None


class UsageRecordItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_id: str
    api_key_id: uuid.UUID | None = None
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    input_cost: Decimal
    output_cost: Decimal
    total_cost: Decimal
    currency: str
    cost_inr: Decimal
    exchange_rate: Decimal
    pricing_version: str
    usage_is_estimated: bool
    cost_is_estimated: bool
    request_status: str
    is_streaming: bool
    provider_attempts: int
    fallback_used: bool
    created_at: datetime


class UsageHistoryResponse(BaseModel):
    items: list[UsageRecordItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class ModelPricingItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: str
    model: str
    input_price_per_1m: Decimal
    output_price_per_1m: Decimal
    currency: str
    pricing_version: str
    effective_from: datetime
    is_active: bool


class ModelPricingListResponse(BaseModel):
    exchange_rate_usd_to_inr: Decimal
    models: list[ModelPricingItem]
