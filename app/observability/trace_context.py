from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.gateway.fallback import ExecutionTrace
from app.observability.trace_event import (
    GuardrailActionEvent,
    ProviderAttemptEvent,
    TraceEvent,
    TraceStatus,
)


def classify_error_category(error_code: str | None, status_code: int) -> str | None:
    if not error_code and status_code < 400:
        return None
    if status_code == 429:
        return "quota_or_rate_limit"
    if status_code == 504 or (error_code and "timeout" in error_code):
        return "timeout"
    if error_code and ("pii" in error_code or "blocked" in error_code or "guardrail" in error_code):
        return "guardrail"
    if status_code == 400 or status_code == 422:
        return "client_error"
    if status_code >= 500:
        return "provider_or_server_error"
    return "other"


def build_trace_event(
    *,
    request_id: str,
    team_id: uuid.UUID,
    api_key_id: uuid.UUID | None,
    request_type: str,
    requested_model: str,
    started_at: datetime,
    status: TraceStatus,
    http_status_code: int,
    execution_trace: ExecutionTrace | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    total_tokens: int | None = None,
    cost_inr: Decimal | None = None,
    usage_is_estimated: bool = False,
    time_to_first_token_ms: float | None = None,
    guardrail_events: list[Any] | None = None,
    error_code: str | None = None,
    prompt_id: uuid.UUID | None = None,
    prompt_version_id: uuid.UUID | None = None,
    evaluation_run_id: str | None = None,
    trace_id: str | None = None,
) -> TraceEvent:
    """Assemble a validated, secret-free TraceEvent from gateway execution metadata."""
    completed_at = datetime.now(timezone.utc)
    latency_ms = max(0.0, round((completed_at - started_at).total_seconds() * 1000.0, 2))

    attempts: list[ProviderAttemptEvent] = []
    retry_count = 0
    attempt_count = 0
    actual_provider: str | None = None
    actual_model: str | None = None
    routing_strategy: str | None = None
    cache_status = "BYPASS"
    cache_hit = False
    cache_similarity: float | None = None
    fallback = False

    if execution_trace is not None:
        actual_provider = execution_trace.selected_provider or None
        actual_model = execution_trace.selected_model or None
        routing_strategy = execution_trace.strategy or None
        cache_status = execution_trace.cache_status or "BYPASS"
        cache_hit = cache_status.upper() == "HIT"
        cache_similarity = execution_trace.cache_similarity
        fallback = execution_trace.fallback_used

        for idx, rec in enumerate(execution_trace.attempts, start=1):
            attempt_count += 1
            retries_here = max(0, rec.attempts - 1)
            retry_count += retries_here
            is_success = rec.succeeded
            attempts.append(
                ProviderAttemptEvent(
                    attempt_number=idx,
                    provider=rec.provider,
                    model=rec.model,
                    routing_strategy=routing_strategy,
                    input_tokens=input_tokens if is_success else 0,
                    output_tokens=output_tokens if is_success else 0,
                    cost_inr=cost_inr if is_success else Decimal("0"),
                    status="success" if is_success else "failed",
                    error_code=rec.error_code,
                    fallback_triggered=idx > 1,
                    retry_number=retries_here,
                    chaos_triggered=rec.chaos_triggered,
                )
            )
        if not actual_provider and attempts:
            actual_provider = attempts[-1].provider
            actual_model = attempts[-1].model

    g_actions = [
        GuardrailActionEvent(
            guardrail_type=str(getattr(ev, "guardrail_type", "guardrail")),
            action=str(getattr(ev, "action", "unknown")),
            rule_identifier=str(getattr(ev, "rule_identifier", ""))[:128],
        )
        for ev in (guardrail_events or [])
    ]

    return TraceEvent(
        request_id=request_id,
        trace_id=trace_id or f"tr_{request_id.removeprefix('req_')}",
        team_id=team_id,
        api_key_id=api_key_id,
        request_type=request_type,
        requested_model=requested_model,
        actual_provider=actual_provider,
        actual_model=actual_model,
        routing_strategy=routing_strategy,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cost_inr=cost_inr,
        usage_is_estimated=usage_is_estimated,
        latency_ms=latency_ms,
        time_to_first_token_ms=time_to_first_token_ms,
        cache_status=cache_status,
        cache_hit=cache_hit,
        cache_similarity=cache_similarity,
        fallback=fallback,
        retry_count=retry_count,
        provider_attempt_count=attempt_count,
        guardrail_actions=g_actions,
        status=status,
        http_status_code=http_status_code,
        error_code=error_code,
        error_category=classify_error_category(error_code, http_status_code),
        prompt_id=prompt_id,
        prompt_version_id=prompt_version_id,
        evaluation_run_id=evaluation_run_id,
        attempts=attempts,
        started_at=started_at,
        completed_at=completed_at,
    )
