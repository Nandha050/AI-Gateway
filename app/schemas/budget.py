from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

BudgetPeriodLiteral = Literal["daily", "monthly", "custom"]


class TeamBudgetUpsert(BaseModel):
    budget_amount: Decimal = Field(..., ge=Decimal("0"))
    currency: str = Field(default="INR", min_length=3, max_length=10)
    budget_period: BudgetPeriodLiteral = "monthly"
    period_start: datetime | None = None
    period_end: datetime | None = None
    alert_thresholds: list[int] = Field(default_factory=lambda: [50, 80, 90, 100])
    hard_limit_enabled: bool = True

    @field_validator("alert_thresholds")
    @classmethod
    def validate_thresholds(cls, value: list[int]) -> list[int]:
        cleaned = sorted({int(v) for v in value if 1 <= int(v) <= 100})
        if not cleaned:
            raise ValueError("alert_thresholds must contain at least one percentage between 1 and 100.")
        return cleaned

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.strip().upper()


class BudgetAlertItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    threshold_percent: int
    consumed_percent: Decimal
    spent_inr: Decimal
    budget_amount: Decimal
    created_at: datetime


class TeamBudgetResponse(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    budget_amount: Decimal
    currency: str
    budget_period: str
    period_start: datetime
    period_end: datetime
    spent_amount: Decimal
    reserved_amount: Decimal
    remaining_amount: Decimal
    consumption_percent: Decimal
    alert_thresholds: list[int]
    hard_limit_enabled: bool
    is_active: bool
    alerts: list[BudgetAlertItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
