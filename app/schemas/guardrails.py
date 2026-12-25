from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class GuardrailPolicyResponse(BaseModel):
    team_id: uuid.UUID
    pii_detection_enabled: bool
    pii_action: Literal["redact", "block"]
    blocked_topics: list[str]
    topic_filter_action: Literal["block", "log_only"]
    input_validation_enabled: bool
    output_validation_enabled: bool
    json_repair_enabled: bool
    max_repair_attempts: int
    updated_at: datetime | None = None


class GuardrailPolicyUpdate(BaseModel):
    pii_detection_enabled: bool = True
    pii_action: Literal["redact", "block"] = "redact"
    blocked_topics: list[str] = Field(default_factory=list)
    topic_filter_action: Literal["block", "log_only"] = "block"
    input_validation_enabled: bool = True
    output_validation_enabled: bool = True
    json_repair_enabled: bool = True
    max_repair_attempts: int = Field(default=1, ge=0, le=1)


class GuardrailAuditItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    request_id: str
    team_id: uuid.UUID
    guardrail_type: str
    action: str
    rule_identifier: str
    detection_result: str
    created_at: datetime


class GuardrailAuditResponse(BaseModel):
    items: list[GuardrailAuditItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class GuardrailStatsResponse(BaseModel):
    total_events: int
    by_type: dict[str, int]
    by_action: dict[str, int]


class GuardrailTestRequest(BaseModel):
    text: str = Field(..., min_length=0, max_length=20_000)


class GuardrailTestResponse(BaseModel):
    pii_detected: bool
    pii_categories: list[str]
    redacted_text: str
    blocked_topic_matched: bool
    blocked_topic_rule: str | None = None
