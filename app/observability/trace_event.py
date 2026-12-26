from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

TraceStatus = Literal[
    "success",
    "error",
    "blocked",
    "rate_limited",
    "budget_exceeded",
    "timeout",
    "cancelled",
]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ProviderAttemptEvent(BaseModel):
    """Per-attempt telemetry emitted inside a TraceEvent (no prompts or secrets)."""

    attempt_number: int = Field(..., ge=1)
    provider: str
    model: str
    routing_strategy: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_inr: Decimal | None = None
    status: str = "success"
    error_code: str | None = None
    fallback_triggered: bool = False
    retry_number: int = 0
    chaos_triggered: bool = False


class GuardrailActionEvent(BaseModel):
    """Safe guardrail summary (categories and outcomes only — never raw PII)."""

    guardrail_type: str
    action: str
    rule_identifier: str


class TraceEvent(BaseModel):
    """Validated Redis Streams trace event schema.

    Never carries API keys, bearer tokens, original PII, or prompt contents.
    """

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    request_id: str
    trace_id: str = Field(default_factory=lambda: f"tr_{uuid.uuid4().hex[:24]}")
    team_id: uuid.UUID
    api_key_id: uuid.UUID | None = None
    request_type: str = "chat_completion"
    requested_model: str
    actual_provider: str | None = None
    actual_model: str | None = None
    routing_strategy: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cost_inr: Decimal | None = None
    usage_is_estimated: bool = False
    latency_ms: float = 0.0
    time_to_first_token_ms: float | None = None
    cache_status: str = "BYPASS"
    cache_hit: bool = False
    cache_similarity: float | None = None
    fallback: bool = False
    retry_count: int = 0
    provider_attempt_count: int = 0
    guardrail_actions: list[GuardrailActionEvent] = Field(default_factory=list)
    status: TraceStatus = "success"
    http_status_code: int = 200
    error_code: str | None = None
    error_category: str | None = None
    prompt_id: uuid.UUID | None = None
    prompt_version_id: uuid.UUID | None = None
    evaluation_run_id: str | None = None
    attempts: list[ProviderAttemptEvent] = Field(default_factory=list)
    started_at: datetime = Field(default_factory=_utc_now)
    completed_at: datetime = Field(default_factory=_utc_now)

    def to_stream_payload(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_stream_payload(cls, raw: str | dict[str, Any]) -> "TraceEvent":
        if isinstance(raw, str):
            return cls.model_validate_json(raw)
        return cls.model_validate(raw)
