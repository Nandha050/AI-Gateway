from __future__ import annotations

import math
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import ProviderAttemptRecord, UsageRecord
from app.gateway.model_catalog import estimate_input_tokens
from app.schemas.chat import ChatCompletionRequest, UsageInfo
from app.services.cost_calculation_service import CostBreakdown


@dataclass(frozen=True)
class NormalizedUsage:
    input_tokens: int
    output_tokens: int
    total_tokens: int
    is_estimated: bool


class TokenUsageService:
    """Normalizes actual vs estimated token counts and persists usage records."""

    @staticmethod
    def resolve_usage(
        *,
        actual_usage: UsageInfo | None,
        request: ChatCompletionRequest,
        output_text: str,
    ) -> NormalizedUsage:
        """Prefer actual upstream provider usage; clearly flag fallback estimates."""
        if actual_usage is not None and (
            actual_usage.prompt_tokens > 0
            or actual_usage.completion_tokens > 0
            or actual_usage.total_tokens > 0
        ):
            in_tok = max(0, int(actual_usage.prompt_tokens))
            out_tok = max(0, int(actual_usage.completion_tokens))
            tot_tok = max(in_tok + out_tok, int(actual_usage.total_tokens))
            return NormalizedUsage(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
                is_estimated=False,
            )

        in_est = estimate_input_tokens(request)
        out_est = max(0, math.ceil(len(output_text) / 4)) if output_text else 0
        return NormalizedUsage(
            input_tokens=in_est,
            output_tokens=out_est,
            total_tokens=in_est + out_est,
            is_estimated=True,
        )

    async def persist_usage(
        self,
        session: AsyncSession,
        *,
        request_id: str,
        team_id: uuid.UUID,
        api_key_id: uuid.UUID | None,
        provider: str,
        model: str,
        usage: NormalizedUsage,
        cost: CostBreakdown,
        request_status: str,
        is_streaming: bool,
        provider_attempts: int,
        fallback_used: bool,
        usage_source: str = "production",
        evaluation_run_id: str | None = None,
        prompt_version_id: uuid.UUID | None = None,
    ) -> UsageRecord:
        record = UsageRecord(
            request_id=request_id,
            team_id=team_id,
            api_key_id=api_key_id,
            provider=provider,
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            input_cost=cost.input_cost,
            output_cost=cost.output_cost,
            total_cost=cost.total_cost,
            currency=cost.currency,
            cost_inr=cost.cost_inr,
            exchange_rate=cost.exchange_rate,
            pricing_version=cost.pricing_version,
            usage_is_estimated=usage.is_estimated,
            cost_is_estimated=cost.is_estimated,
            request_status=request_status,
            is_streaming=is_streaming,
            provider_attempts=provider_attempts,
            fallback_used=fallback_used,
            usage_source=usage_source,
            evaluation_run_id=evaluation_run_id,
            prompt_version_id=prompt_version_id,
        )
        session.add(record)
        await session.flush()
        return record

    async def persist_provider_attempt(
        self,
        session: AsyncSession,
        *,
        request_id: str,
        team_id: uuid.UUID,
        provider: str,
        model: str,
        attempt_number: int,
        succeeded: bool,
        error_code: str | None = None,
        chaos_triggered: bool = False,
        usage: NormalizedUsage | None = None,
        cost_inr=None,
    ) -> ProviderAttemptRecord:
        record = ProviderAttemptRecord(
            request_id=request_id,
            team_id=team_id,
            provider=provider,
            model=model,
            attempt_number=attempt_number,
            succeeded=succeeded,
            error_code=error_code,
            chaos_triggered=chaos_triggered,
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            total_tokens=usage.total_tokens if usage else 0,
            cost_inr=cost_inr if cost_inr is not None else 0,
            usage_is_estimated=usage.is_estimated if usage else False,
        )
        session.add(record)
        await session.flush()
        return record
