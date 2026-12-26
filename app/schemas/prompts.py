from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

PromptRole = Literal["system", "developer", "user", "assistant"]
VariableType = Literal["string", "number", "integer", "boolean", "array", "object"]
PromptVersionStatusLiteral = Literal["draft", "published", "archived"]


class PromptMessageTemplate(BaseModel):
    role: PromptRole
    content: str = Field(..., min_length=1, max_length=100_000)


class PromptVariableDef(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    type: VariableType = "string"
    required: bool = True
    default: Any = None
    description: str = ""


class PromptModelPreferences(BaseModel):
    default_model: str = "auto"
    routing_strategy: Literal["cheapest", "fastest", "best_quality"] | None = None
    allowed_models: list[str] = Field(default_factory=list)


class PromptGenerationConfig(BaseModel):
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0, le=128_000)
    stop: str | list[str] | None = None


class PromptCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    slug: str | None = Field(default=None, max_length=128)
    description: str = ""
    category: str = Field(default="custom", min_length=1, max_length=64)
    tags: list[str] = Field(default_factory=list)
    # Optional initial draft version created atomically with the prompt.
    messages: list[PromptMessageTemplate] | None = None
    variable_schema: list[PromptVariableDef] = Field(default_factory=list)
    model_preferences: PromptModelPreferences = Field(default_factory=PromptModelPreferences)
    generation_config: PromptGenerationConfig = Field(default_factory=PromptGenerationConfig)
    response_format: dict[str, Any] | None = None
    change_notes: str = "Initial draft"


class PromptUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    category: str | None = Field(default=None, min_length=1, max_length=64)
    tags: list[str] | None = None


class PromptVersionCreate(BaseModel):
    messages: list[PromptMessageTemplate] = Field(..., min_length=1)
    variable_schema: list[PromptVariableDef] = Field(default_factory=list)
    model_preferences: PromptModelPreferences = Field(default_factory=PromptModelPreferences)
    generation_config: PromptGenerationConfig = Field(default_factory=PromptGenerationConfig)
    response_format: dict[str, Any] | None = None
    change_notes: str = ""
    base_version_id: uuid.UUID | None = None


class PromptVersionUpdateDraft(BaseModel):
    messages: list[PromptMessageTemplate] | None = None
    variable_schema: list[PromptVariableDef] | None = None
    model_preferences: PromptModelPreferences | None = None
    generation_config: PromptGenerationConfig | None = None
    response_format: dict[str, Any] | None = None
    change_notes: str | None = None


class PromptPublishRequest(BaseModel):
    archive_previous: bool = False
    reason: str = ""


class PromptRollbackRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class PromptExecuteRequest(BaseModel):
    variables: dict[str, Any] = Field(default_factory=dict)
    version_id: uuid.UUID | None = None
    model: str | None = None
    strategy: Literal["cheapest", "fastest", "best_quality"] | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0, le=128_000)
    stream: bool = False


class PromptPreviewRequest(BaseModel):
    version_id: uuid.UUID | None = None
    variables: dict[str, Any] = Field(default_factory=dict)


class PromptVersionResponse(BaseModel):
    id: uuid.UUID
    prompt_id: uuid.UUID
    version_number: int
    status: PromptVersionStatusLiteral
    messages: list[PromptMessageTemplate]
    variable_schema: list[PromptVariableDef]
    model_preferences: PromptModelPreferences
    generation_config: PromptGenerationConfig
    response_format: dict[str, Any] | None = None
    content_hash: str
    change_notes: str
    created_by: str
    created_at: datetime
    published_at: datetime | None = None


class PromptResponse(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    name: str
    slug: str
    description: str
    category: str
    tags: list[str]
    active_version_id: uuid.UUID | None = None
    active_version_number: int | None = None
    latest_version_number: int | None = None
    latest_draft_version_number: int | None = None
    created_by: str
    created_at: datetime
    updated_at: datetime


class PromptListResponse(BaseModel):
    items: list[PromptResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class PromptVersionCompareResponse(BaseModel):
    prompt_id: uuid.UUID
    from_version_id: uuid.UUID
    from_version_number: int
    to_version_id: uuid.UUID
    to_version_number: int
    content_changed: bool
    unified_diff: str
    metadata_changes: dict[str, dict[str, Any]]


class PromptAuditLogItem(BaseModel):
    id: uuid.UUID
    prompt_id: uuid.UUID
    version_id: uuid.UUID | None = None
    team_id: uuid.UUID
    actor_id: str
    action: str
    details: dict[str, Any]
    created_at: datetime


class PromptAuditLogResponse(BaseModel):
    items: list[PromptAuditLogItem]
    total: int
    page: int
    page_size: int
    total_pages: int
