from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import RequestTrace, TraceProviderAttempt
from app.observability.trace_event import TraceEvent


class TraceRepository:
    """Idempotent persistence layer for RequestTrace and TraceProviderAttempt rows."""

    async def persist_event(
        self,
        session: AsyncSession,
        event: TraceEvent,
    ) -> tuple[RequestTrace | None, bool]:
        """Persist a TraceEvent idempotently inside the caller's transaction.

        Returns `(trace_row, inserted)`. If `event_id` already exists, returns
        `(None, False)` without creating duplicates or raising.
        """
        existing_id = (
            await session.execute(
                select(RequestTrace.id).where(RequestTrace.event_id == event.event_id)
            )
        ).scalar_one_or_none()
        if existing_id is not None:
            return None, False

        trace_row = RequestTrace(
            event_id=event.event_id,
            request_id=event.request_id,
            trace_id=event.trace_id,
            team_id=event.team_id,
            api_key_id=event.api_key_id,
            request_type=event.request_type,
            requested_model=event.requested_model,
            actual_provider=event.actual_provider,
            actual_model=event.actual_model,
            routing_strategy=event.routing_strategy,
            input_tokens=event.input_tokens,
            output_tokens=event.output_tokens,
            total_tokens=event.total_tokens,
            cost_inr=event.cost_inr,
            usage_is_estimated=event.usage_is_estimated,
            latency_ms=event.latency_ms,
            time_to_first_token_ms=event.time_to_first_token_ms,
            cache_status=event.cache_status,
            cache_hit=event.cache_hit,
            cache_similarity=event.cache_similarity,
            fallback=event.fallback,
            retry_count=event.retry_count,
            provider_attempt_count=event.provider_attempt_count,
            guardrail_actions=json.dumps([g.model_dump() for g in event.guardrail_actions]),
            status=event.status,
            http_status_code=event.http_status_code,
            error_code=event.error_code,
            error_category=event.error_category,
            prompt_id=event.prompt_id,
            prompt_version_id=event.prompt_version_id,
            evaluation_run_id=event.evaluation_run_id,
            started_at=event.started_at,
            completed_at=event.completed_at,
        )

        try:
            async with session.begin_nested():
                session.add(trace_row)
                await session.flush()
                for att in event.attempts:
                    session.add(
                        TraceProviderAttempt(
                            trace_row_id=trace_row.id,
                            request_id=event.request_id,
                            team_id=event.team_id,
                            attempt_number=att.attempt_number,
                            provider=att.provider,
                            model=att.model,
                            routing_strategy=att.routing_strategy,
                            started_at=att.started_at,
                            completed_at=att.completed_at,
                            latency_ms=att.latency_ms,
                            input_tokens=att.input_tokens,
                            output_tokens=att.output_tokens,
                            cost_inr=att.cost_inr,
                            status=att.status,
                            error_code=att.error_code,
                            fallback_triggered=att.fallback_triggered,
                            retry_number=att.retry_number,
                            chaos_triggered=att.chaos_triggered,
                        )
                    )
                await session.flush()
            return trace_row, True
        except IntegrityError:
            # Concurrent worker inserted the same event_id first — idempotent no-op.
            return None, False

    async def get_trace_with_attempts(
        self,
        session: AsyncSession,
        *,
        trace_id: str,
        team_id: uuid.UUID | None = None,
    ) -> tuple[RequestTrace | None, list[TraceProviderAttempt]]:
        filters: list[Any] = [
            (RequestTrace.trace_id == trace_id) | (RequestTrace.request_id == trace_id)
        ]
        if team_id is not None:
            filters.append(RequestTrace.team_id == team_id)

        row = (
            await session.execute(
                select(RequestTrace).where(*filters).order_by(RequestTrace.created_at.desc()).limit(1)
            )
        ).scalar_one_or_none()
        if row is None:
            return None, []

        attempts = (
            await session.execute(
                select(TraceProviderAttempt)
                .where(TraceProviderAttempt.trace_row_id == row.id)
                .order_by(TraceProviderAttempt.attempt_number.asc())
            )
        ).scalars().all()
        return row, list(attempts)
