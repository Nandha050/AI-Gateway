from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import RoutingStrategyName
from app.database.models import ApiKeyStatus, TeamStatus


class TeamCreate(BaseModel):
    """Request schema to create a new team."""

    name: str = Field(..., min_length=2, max_length=255)
    slug: str | None = Field(
        default=None,
        min_length=2,
        max_length=128,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )
    routing_policy: RoutingStrategyName | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Team name must contain at least 2 non-space characters.")
        return cleaned


class TeamResponse(BaseModel):
    """Public representation of a team."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    status: TeamStatus
    routing_policy: RoutingStrategyName | None = None
    created_at: datetime
    updated_at: datetime


class ApiKeyCreate(BaseModel):
    """Request schema to create a team API key."""

    name: str = Field(..., min_length=1, max_length=255)
    role: str = Field(default="admin", pattern=r"^(platform_admin|admin|member|reader)$")

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("API key name must not be empty.")
        return cleaned


class ApiKeyResponse(BaseModel):
    """Stored API key metadata (never includes the raw key)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    team_id: uuid.UUID
    key_prefix: str
    name: str
    status: ApiKeyStatus
    role: str = "admin"
    created_at: datetime
    last_used_at: datetime | None = None


class ApiKeyCreatedResponse(ApiKeyResponse):
    """Returned once upon creation; contains the plaintext API key."""

    api_key: str = Field(
        ...,
        description="Raw API key. Shown only once — store it securely.",
    )
