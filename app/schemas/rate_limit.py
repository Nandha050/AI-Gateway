from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class ApiKeyRateLimitUpdate(BaseModel):
    rpm_limit: int | None = Field(
        default=None,
        ge=1,
        le=100_000,
        description="Per-key requests-per-minute override. Pass null to revert to team/global default.",
    )


class ApiKeyRateLimitItem(BaseModel):
    key_id: uuid.UUID
    team_id: uuid.UUID
    name: str
    key_prefix: str
    status: str
    rpm_limit_override: int | None = None
    effective_rpm_limit: int
    current_window_requests: int
    remaining_requests: int
    reset_timestamp: int | None = None
    last_used_at: datetime | None = None


class ApiKeyRateLimitListResponse(BaseModel):
    default_rpm_limit: int
    keys: list[ApiKeyRateLimitItem]
