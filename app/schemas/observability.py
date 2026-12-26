from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel


class TraceProviderAttemptItem(BaseModel):
    id: uuid.UUID
    attempt_number: int
    provider: str
    model: str
    routing_strategy: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_inr: Decimal | None = None
    status: str
    error_code: str | None = None
    fallback_triggered: bool
    retry_number: int
    chaos_triggered: bool


class TraceSummaryItem(BaseModel):
    id: uuid.UUID
    event_id: str
    request_id: str
    trace_id: str
    team_id: uuid.UUID
    api_key_id: uuid.UUID | None = None
    request_type: str
    requested_model: str
    actual_provider: str | None = None
    actual_model: str | None = None
    routing_strategy: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cost_inr: Decimal | None = None
    usage_is_estimated: bool
    latency_ms: float
    time_to_first_token_ms: float | None = None
    cache_status: str
    cache_hit: bool
    cache_similarity: float | None = None
    fallback: bool
    retry_count: int
    provider_attempt_count: int
    guardrail_actions: list[dict[str, Any]]
    status: str
    http_status_code: int
    error_code: str | None = None
    error_category: str | None = None
    prompt_id: uuid.UUID | None = None
    prompt_version_id: uuid.UUID | None = None
    evaluation_run_id: str | None = None
    started_at: datetime
    completed_at: datetime
    created_at: datetime


class TraceDetailResponse(TraceSummaryItem):
    attempts: list[TraceProviderAttemptItem]
    timeline: list[dict[str, Any]]


class TraceListResponse(BaseModel):
    items: list[TraceSummaryItem]
    total: int
    page: int
    page_size: int
    total_pages: int
