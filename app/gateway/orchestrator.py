from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from decimal import Decimal

from app.cache.semantic_cache import CacheLookupOutcome, SemanticCacheService
from app.core.config import Settings
from app.core.errors import (
    BudgetExceededError,
    ChaosFailureError,
    CircuitOpenError,
    GatewayError,
    GuardrailViolationError,
    NoEligibleProviderError,
    ProviderError,
    ToolValidationError,
)
from app.observability.trace_context import build_trace_event
from app.observability.trace_event import TraceStatus
from app.observability.trace_publisher import TracePublisher
from app.database.connection import DatabaseManager
from app.database.models import Team
from app.gateway.chaos import ChaosDirective, parse_chaos_header
from app.gateway.circuit_breaker import CircuitBreaker
from app.gateway.fallback import AttemptRecord, ExecutionTrace
from app.gateway.model_catalog import ModelCatalog, ModelSpec
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.routing.ab_router import ABAssignment, ABRoutingService, choose_ab_variant
from app.guardrails.guardrail_engine import (
    AuditEventDraft,
    EffectiveGuardrailPolicy,
    GuardrailEngine,
    _GuardrailBlockedInternal,
)
from app.guardrails.json_repair import build_json_repair_request
from app.providers.registry import ProviderRegistry
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionChunkChoice,
    ChatCompletionDelta,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    UsageInfo,
)
from app.services.budget_service import BudgetService, ReservationHandle
from app.services.cost_calculation_service import CostBreakdown, CostCalculationService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.token_usage_service import NormalizedUsage, TokenUsageService
from app.services.tool_call_service import ToolCallService

logger = logging.getLogger(__name__)


def _new_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:20]}"


class GatewayOrchestrator:
    """Central gateway: guardrails, semantic cache, routing, retries, fallback, CB, budgets, accounting."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry,
        catalog: ModelCatalog,
        router: GatewayRouter,
        retry_policy: RetryPolicy,
        circuit_breaker: CircuitBreaker,
        tool_call_service: ToolCallService,
        settings: Settings,
        db_manager: DatabaseManager | None = None,
        cost_service: CostCalculationService | None = None,
        budget_service: BudgetService | None = None,
        token_usage_service: TokenUsageService | None = None,
        semantic_cache: SemanticCacheService | None = None,
        guardrail_engine: GuardrailEngine | None = None,
        guardrail_audit_service: GuardrailAuditService | None = None,
        trace_publisher: TracePublisher | None = None,
    ) -> None:
        self._registry = registry
        self._catalog = catalog
        self._router = router
        self._retry_policy = retry_policy
        self._circuit_breaker = circuit_breaker
        self._tool_call_service = tool_call_service
        self._settings = settings
        self._db_manager = db_manager
        self._cost_service = cost_service
        self._budget_service = budget_service
        self._token_usage_service = token_usage_service
        self._semantic_cache = semantic_cache
        self._guardrail_engine = guardrail_engine
        self._guardrail_audit_service = guardrail_audit_service
        self._trace_publisher = trace_publisher
        self._ab_routing_service = ABRoutingService()

    async def _resolve_ab_assignment(
        self,
        team_id: uuid.UUID,
        ab_key: str | None,
    ) -> ABAssignment | None:
        if self._db_manager is None:
            return None
        try:
            async with self._db_manager.session_factory() as session:
                exp = await self._ab_routing_service.get_active_experiment(session, team_id)
                if exp is None:
                    return None
                return choose_ab_variant(exp, sticky_key=ab_key)
        except Exception as exc:
            logger.warning("A/B experiment lookup failed (continuing normally): %s", exc)
            return None

    def _apply_ab_priority(
        self,
        candidates: list[ModelSpec],
        assignment: ABAssignment | None,
    ) -> list[ModelSpec]:
        if assignment is None:
            return candidates
        matched = [
            c
            for c in candidates
            if c.provider == assignment.provider and c.model == assignment.model
        ]
        if matched:
            rest = [c for c in candidates if c is not matched[0]]
            return [matched[0], *rest]
        provider = self._registry.get_by_name(assignment.provider)
        if provider is None or not provider.is_configured():
            return candidates
        spec = self._catalog.get_model(assignment.provider, assignment.model) or ModelSpec(
            provider=assignment.provider,
            model=assignment.model,
            input_price_per_1m=0.0,
            output_price_per_1m=0.0,
            estimated_latency_ms=500.0,
            quality_score=80.0,
            max_context_tokens=128_000,
            supports_streaming=True,
            supports_tools=True,
        )
        return [spec, *candidates]

    async def _record_ab_result(
        self,
        *,
        assignment: ABAssignment | None,
        request_id: str,
        provider: str,
        model: str,
        latency_ms: float,
        ttft_ms: float | None = None,
        usage: UsageInfo | None = None,
        cost_inr: Decimal = Decimal("0"),
        succeeded: bool = True,
        error_code: str | None = None,
    ) -> None:
        if assignment is None or self._db_manager is None:
            return
        try:
            async with self._db_manager.session_factory() as session:
                await self._ab_routing_service.record_result(
                    session,
                    experiment_id=assignment.experiment_id,
                    request_id=request_id,
                    variant=assignment.variant,
                    provider=provider,
                    model=model,
                    latency_ms=latency_ms,
                    ttft_ms=ttft_ms,
                    input_tokens=usage.prompt_tokens if usage else 0,
                    output_tokens=usage.completion_tokens if usage else 0,
                    total_tokens=usage.total_tokens if usage else 0,
                    cost_inr=cost_inr,
                    succeeded=succeeded,
                    error_code=error_code,
                )
        except Exception as exc:
            logger.warning("Failed to record A/B routing metric: %s", exc)

    async def _emit_trace(
        self,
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
        guardrail_events: list[AuditEventDraft] | None = None,
        error_code: str | None = None,
        prompt_id: uuid.UUID | None = None,
        prompt_version_id: uuid.UUID | None = None,
        evaluation_run_id: str | None = None,
    ) -> None:
        if self._trace_publisher is None:
            return
        event = build_trace_event(
            request_id=request_id,
            team_id=team_id,
            api_key_id=api_key_id,
            request_type=request_type,
            requested_model=requested_model,
            started_at=started_at,
            status=status,
            http_status_code=http_status_code,
            execution_trace=execution_trace,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost_inr=cost_inr,
            usage_is_estimated=usage_is_estimated,
            time_to_first_token_ms=time_to_first_token_ms,
            guardrail_events=guardrail_events,
            error_code=error_code,
            prompt_id=prompt_id,
            prompt_version_id=prompt_version_id,
            evaluation_run_id=evaluation_run_id,
        )
        await self._trace_publisher.publish(event)

    @property
    def _accounting_enabled(self) -> bool:
        return all(
            (
                self._db_manager is not None,
                self._cost_service is not None,
                self._budget_service is not None,
                self._token_usage_service is not None,
            )
        )

    def _parse_chaos(self, chaos_header: str | None) -> ChaosDirective:
        return parse_chaos_header(
            chaos_header,
            chaos_enabled=self._settings.tomato_chaos_enabled,
        )

    async def _load_guardrail_policy(self, team_id: uuid.UUID) -> EffectiveGuardrailPolicy:
        if self._db_manager is None or self._guardrail_audit_service is None:
            return EffectiveGuardrailPolicy()
        try:
            async with self._db_manager.session_factory() as session:
                return await self._guardrail_audit_service.get_effective_policy(session, team_id)
        except Exception as exc:
            logger.warning("Failed to load team guardrail policy: %s", exc)
            if self._settings.guardrail_fail_closed:
                return EffectiveGuardrailPolicy()
            return EffectiveGuardrailPolicy(
                pii_detection_enabled=False,
                input_validation_enabled=False,
                output_validation_enabled=False,
            )

    async def _record_audit_events(
        self,
        *,
        team_id: uuid.UUID,
        request_id: str,
        events: list[AuditEventDraft],
    ) -> None:
        if not events or self._db_manager is None or self._guardrail_audit_service is None:
            return
        try:
            async with self._db_manager.session_factory() as session:
                await self._guardrail_audit_service.record_events(
                    session,
                    team_id=team_id,
                    request_id=request_id,
                    events=events,
                )
        except Exception as exc:
            logger.warning("Failed to persist guardrail audit events: %s", exc)

    async def _estimate_and_reserve(
        self,
        *,
        team_id: uuid.UUID,
        request_id: str,
        provider: str,
        model: str,
        estimated_input_tokens: int,
        request: ChatCompletionRequest,
    ) -> ReservationHandle | None:
        if not self._accounting_enabled:
            return None
        assert self._db_manager and self._cost_service and self._budget_service

        out_est = (
            request.max_tokens
            if request.max_tokens is not None
            else self._settings.budget_default_output_estimate_tokens
        )
        async with self._db_manager.session_factory() as session:
            rate = await self._cost_service.resolve_rate(session, provider, model)
            est_cost = self._cost_service.calculate(
                rate=rate,
                input_tokens=estimated_input_tokens,
                output_tokens=out_est,
                is_estimated=True,
            )
            return await self._budget_service.reserve(
                session,
                team_id=team_id,
                request_id=request_id,
                estimated_cost_inr=est_cost.cost_inr,
            )

    async def _finalize_accounting(
        self,
        *,
        request_id: str,
        team_id: uuid.UUID,
        api_key_id: uuid.UUID | None,
        request: ChatCompletionRequest,
        trace: ExecutionTrace,
        reservation: ReservationHandle | None,
        request_status: str,
        is_streaming: bool,
        actual_usage: UsageInfo | None,
        output_text: str,
        extra_usage: NormalizedUsage | None = None,
        extra_cost_inr: Decimal = Decimal("0"),
        usage_source: str = "production",
        evaluation_run_id: str | None = None,
        prompt_version_id: uuid.UUID | None = None,
    ) -> CostBreakdown | None:
        if not self._accounting_enabled:
            return None
        assert (
            self._db_manager
            and self._cost_service
            and self._budget_service
            and self._token_usage_service
        )

        provider = trace.selected_provider or (
            trace.attempts[-1].provider if trace.attempts else "unknown"
        )
        model = trace.selected_model or (
            trace.attempts[-1].model if trace.attempts else request.model
        )

        try:
            async with self._db_manager.session_factory() as session:
                if request_status == "cache_hit":
                    usage = NormalizedUsage(0, 0, 0, is_estimated=False)
                    rate = await self._cost_service.resolve_rate(session, "cache", model)
                    cost = self._cost_service.calculate(
                        rate=rate, input_tokens=0, output_tokens=0, is_estimated=False
                    )
                elif request_status == "error" and not trace.selected_provider:
                    await self._budget_service.release(session, reservation)
                    usage = NormalizedUsage(0, 0, 0, is_estimated=False)
                    rate = await self._cost_service.resolve_rate(session, provider, model)
                    cost = self._cost_service.calculate(
                        rate=rate, input_tokens=0, output_tokens=0, is_estimated=False
                    )
                else:
                    usage = self._token_usage_service.resolve_usage(
                        actual_usage=actual_usage,
                        request=request,
                        output_text=output_text,
                    )
                    rate = await self._cost_service.resolve_rate(session, provider, model)
                    cost = self._cost_service.calculate(
                        rate=rate,
                        input_tokens=usage.input_tokens,
                        output_tokens=usage.output_tokens,
                        is_estimated=usage.is_estimated,
                    )
                    await self._budget_service.reconcile(
                        session,
                        reservation,
                        actual_cost_inr=cost.cost_inr,
                    )

                final_usage = usage
                final_cost = cost
                if extra_usage is not None:
                    final_usage = NormalizedUsage(
                        input_tokens=usage.input_tokens + extra_usage.input_tokens,
                        output_tokens=usage.output_tokens + extra_usage.output_tokens,
                        total_tokens=usage.total_tokens + extra_usage.total_tokens,
                        is_estimated=usage.is_estimated or extra_usage.is_estimated,
                    )
                    final_cost = CostBreakdown(
                        input_cost=cost.input_cost,
                        output_cost=cost.output_cost,
                        total_cost=cost.total_cost,
                        currency=cost.currency,
                        cost_inr=cost.cost_inr + extra_cost_inr,
                        exchange_rate=cost.exchange_rate,
                        pricing_version=cost.pricing_version,
                        is_estimated=cost.is_estimated or extra_usage.is_estimated,
                    )

                await self._token_usage_service.persist_usage(
                    session,
                    request_id=request_id,
                    team_id=team_id,
                    api_key_id=api_key_id,
                    provider=provider,
                    model=model,
                    usage=final_usage,
                    cost=final_cost,
                    request_status=request_status,
                    is_streaming=is_streaming,
                    provider_attempts=sum(a.attempts for a in trace.attempts),
                    fallback_used=trace.fallback_used,
                    usage_source=usage_source,
                    evaluation_run_id=evaluation_run_id,
                    prompt_version_id=prompt_version_id,
                )
                for idx, attempt in enumerate(trace.attempts, start=1):
                    attempt_usage = usage if attempt.succeeded else None
                    attempt_cost = cost.cost_inr if attempt.succeeded else Decimal("0")
                    await self._token_usage_service.persist_provider_attempt(
                        session,
                        request_id=request_id,
                        team_id=team_id,
                        provider=attempt.provider,
                        model=attempt.model,
                        attempt_number=idx,
                        succeeded=attempt.succeeded,
                        error_code=attempt.error_code,
                        chaos_triggered=attempt.chaos_triggered,
                        usage=attempt_usage,
                        cost_inr=attempt_cost,
                    )
                await session.commit()
                return final_cost
        except Exception:
            logger.exception(
                "Failed to finalize cost accounting",
                extra={"request_id": request_id, "team_id": str(team_id)},
            )
            return None

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
        api_key_id: uuid.UUID | None = None,
        requested_strategy: str | None = None,
        chaos_header: str | None = None,
        bypass_cache: bool = False,
        usage_source: str = "production",
        evaluation_run_id: str | None = None,
        prompt_id: uuid.UUID | None = None,
        prompt_version_id: uuid.UUID | None = None,
        ab_key: str | None = None,
    ) -> tuple[ChatCompletionResponse, ExecutionTrace]:
        request_id = _new_request_id()
        started_at = datetime.now(timezone.utc)
        req_type = (
            "evaluation"
            if usage_source in {"evaluation", "evaluation_judge"}
            else ("prompt_execute" if usage_source == "prompt_execute" else "chat_completion")
        )
        policy = await self._load_guardrail_policy(team.id)
        audit_events: list[AuditEventDraft] = []
        had_pii = False
        pii_redacted = False
        working_request = request

        # 1. Input validation, PII redaction/block, and blocked-topic checks.
        if self._guardrail_engine is not None:
            try:
                guard_in = self._guardrail_engine.apply_input(request, policy)
            except _GuardrailBlockedInternal as blocked:
                await self._record_audit_events(
                    team_id=team.id,
                    request_id=request_id,
                    events=blocked.audit_events,
                )
                await self._emit_trace(
                    request_id=request_id,
                    team_id=team.id,
                    api_key_id=api_key_id,
                    request_type=req_type,
                    requested_model=request.model,
                    started_at=started_at,
                    status="blocked",
                    http_status_code=blocked.error.status_code,
                    guardrail_events=blocked.audit_events,
                    error_code=blocked.error.code,
                    prompt_id=prompt_id,
                    prompt_version_id=prompt_version_id,
                    evaluation_run_id=evaluation_run_id,
                )
                raise blocked.error
            working_request = guard_in.sanitized_request
            had_pii = guard_in.had_pii
            pii_redacted = guard_in.pii_redacted
            audit_events.extend(guard_in.audit_events)
        else:
            self._tool_call_service.validate_tool_definitions(working_request.tools)

        # 2. Semantic cache lookup (ALWAYS after input guardrails; NEVER bypasses protections!).
        lookup_outcome = CacheLookupOutcome(status="bypass")
        if not bypass_cache and self._semantic_cache is not None and self._db_manager is not None:
            async with self._db_manager.session_factory() as session:
                lookup_outcome = await self._semantic_cache.lookup(
                    session,
                    team_id=team.id,
                    request_id=request_id,
                    request=working_request,
                    had_pii=had_pii,
                    blocked=False,
                )

        if lookup_outcome.status == "hit" and lookup_outcome.match is not None:
            match = lookup_outcome.match
            cached_resp = ChatCompletionResponse.model_validate(match.response_data)
            trace = ExecutionTrace(
                strategy="cache",
                is_auto=False,
                request_id=request_id,
                selected_provider="cache",
                selected_model=match.model,
                cache_status="HIT",
                cache_similarity=match.similarity,
                pii_redacted=pii_redacted,
                actual_cost_inr=Decimal("0"),
                prompt_version_id=str(prompt_version_id) if prompt_version_id else None,
                evaluation_run_id=evaluation_run_id,
            )
            await self._record_audit_events(
                team_id=team.id, request_id=request_id, events=audit_events
            )
            # Zero provider usage/cost for cache hits; no budget reservation taken.
            await self._finalize_accounting(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request=working_request,
                trace=trace,
                reservation=None,
                request_status="cache_hit",
                is_streaming=False,
                actual_usage=None,
                output_text="",
                usage_source=usage_source,
                evaluation_run_id=evaluation_run_id,
                prompt_version_id=prompt_version_id,
            )
            await self._emit_trace(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request_type=req_type,
                requested_model=request.model,
                started_at=started_at,
                status="success",
                http_status_code=200,
                execution_trace=trace,
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                cost_inr=Decimal("0"),
                guardrail_events=audit_events,
                prompt_id=prompt_id,
                prompt_version_id=prompt_version_id,
                evaluation_run_id=evaluation_run_id,
            )
            return cached_resp, trace

        # 3. Routing + optional A/B experiment + Atomic budget reservation + Provider execution.
        chaos = self._parse_chaos(chaos_header)
        ab_assignment = await self._resolve_ab_assignment(team.id, ab_key)
        plan = await self._router.build_plan(
            working_request,
            requested_strategy=requested_strategy,
            team_policy=getattr(team, "routing_policy", None),
        )
        ordered_candidates = self._apply_ab_priority(plan.candidates, ab_assignment)
        plan = type(plan)(
            strategy_used=plan.strategy_used,
            candidates=ordered_candidates,
            estimated_input_tokens=plan.estimated_input_tokens,
            estimated_output_tokens=plan.estimated_output_tokens,
            is_auto=plan.is_auto,
        )
        trace = ExecutionTrace(
            strategy=plan.strategy_used,
            is_auto=plan.is_auto,
            request_id=request_id,
            cache_status=lookup_outcome.status.upper(),
            pii_redacted=pii_redacted,
            prompt_version_id=str(prompt_version_id) if prompt_version_id else None,
            evaluation_run_id=evaluation_run_id,
            ab_experiment_id=str(ab_assignment.experiment_id) if ab_assignment else None,
            ab_variant=ab_assignment.variant if ab_assignment else None,
        )

        primary_spec = plan.candidates[0]
        try:
            reservation = await self._estimate_and_reserve(
                team_id=team.id,
                request_id=request_id,
                provider=primary_spec.provider,
                model=primary_spec.model,
                estimated_input_tokens=plan.estimated_input_tokens,
                request=working_request,
            )
        except BudgetExceededError as exc:
            await self._emit_trace(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request_type=req_type,
                requested_model=request.model,
                started_at=started_at,
                status="budget_exceeded",
                http_status_code=exc.status_code,
                execution_trace=trace,
                guardrail_events=audit_events,
                error_code=exc.code,
                prompt_id=prompt_id,
                prompt_version_id=prompt_version_id,
                evaluation_run_id=evaluation_run_id,
            )
            raise

        failed_providers: set[str] = set()
        last_error: GatewayError | None = None

        for spec in plan.candidates:
            if spec.provider in failed_providers:
                continue

            provider = self._registry.get_by_name(spec.provider)
            if provider is None:
                continue

            allowed, is_probe = await self._circuit_breaker.allow_request(spec.provider)
            if not allowed:
                err = CircuitOpenError(spec.provider)
                trace.attempts.append(
                    AttemptRecord(
                        provider=spec.provider,
                        model=spec.model,
                        attempts=1,
                        succeeded=False,
                        error_code=err.code,
                    )
                )
                failed_providers.add(spec.provider)
                last_error = err
                continue

            candidate_request = working_request.model_copy(update={"model": spec.model})
            started = time.monotonic()
            attempt_counter = 0

            async def _invoke() -> ChatCompletionResponse:
                nonlocal attempt_counter
                attempt_counter += 1
                if chaos.should_fail(spec.provider):
                    raise ChaosFailureError(spec.provider)
                return await provider.chat_completion(candidate_request)

            try:
                response, attempts_used = await self._retry_policy.execute(
                    _invoke,
                    provider_name=spec.provider,
                    model=spec.model,
                )
            except ToolValidationError:
                if is_probe:
                    await self._circuit_breaker.release_half_open_probe(spec.provider)
                await self._record_audit_events(
                    team_id=team.id, request_id=request_id, events=audit_events
                )
                await self._finalize_accounting(
                    request_id=request_id,
                    team_id=team.id,
                    api_key_id=api_key_id,
                    request=working_request,
                    trace=trace,
                    reservation=reservation,
                    request_status="error",
                    is_streaming=False,
                    actual_usage=None,
                    output_text="",
                )
                raise
            except GatewayError as exc:
                is_chaos = isinstance(exc, ChaosFailureError) or getattr(exc, "is_chaos", False)
                if is_chaos:
                    trace.chaos_triggered = True
                    if is_probe:
                        await self._circuit_breaker.release_half_open_probe(spec.provider)
                else:
                    await self._circuit_breaker.record_failure(spec.provider, exc)
                failed_providers.add(spec.provider)
                last_error = exc
                trace.attempts.append(
                    AttemptRecord(
                        provider=spec.provider,
                        model=spec.model,
                        attempts=max(1, attempt_counter),
                        succeeded=False,
                        error_code=exc.code,
                        chaos_triggered=is_chaos,
                    )
                )
                logger.warning(
                    "Provider attempt failed; evaluating fallback",
                    extra={
                        "team_id": str(team.id),
                        "provider": spec.provider,
                        "model": spec.model,
                        "code": exc.code,
                        "chaos": is_chaos,
                    },
                )
                continue

            # Preserve Phase 2 tool validation on response.
            self._tool_call_service.validate_response(candidate_request, response)

            latency_ms = (time.monotonic() - started) * 1000.0
            self._catalog.record_latency(spec.provider, spec.model, latency_ms)
            await self._circuit_breaker.record_success(spec.provider)

            trace.selected_provider = spec.provider
            trace.selected_model = spec.model
            trace.fallback_used = len(failed_providers) > 0
            trace.attempts.append(
                AttemptRecord(
                    provider=spec.provider,
                    model=spec.model,
                    attempts=attempts_used,
                    succeeded=True,
                )
            )

            # 4. Output validation + at most ONE JSON repair attempt (budget-accounted).
            extra_usage: NormalizedUsage | None = None
            extra_cost_inr = Decimal("0")
            output_valid = True

            if self._guardrail_engine is not None:
                out_check = self._guardrail_engine.check_output(
                    candidate_request, response, policy
                )
                if not out_check.valid:
                    output_valid = False
                    if (
                        out_check.needs_json_repair
                        and policy.json_repair_enabled
                        and policy.max_repair_attempts >= 1
                    ):
                        audit_events.append(
                            AuditEventDraft(
                                guardrail_type="json_repair",
                                action="repair_attempted",
                                rule_identifier=out_check.rule_identifier or "output_invalid_json",
                                detection_result=out_check.reason or "Attempting JSON repair.",
                            )
                        )
                        repair_req = build_json_repair_request(
                            candidate_request,
                            invalid_output=(response.choices[0].message.content or ""),
                            validation_error=out_check.reason or "invalid JSON",
                        )
                        repair_req_id = f"{request_id}_repair"
                        repair_res_handle = await self._estimate_and_reserve(
                            team_id=team.id,
                            request_id=repair_req_id,
                            provider=spec.provider,
                            model=spec.model,
                            estimated_input_tokens=max(
                                1,
                                sum(len(m.content or "") for m in repair_req.messages) // 4,
                            ),
                            request=repair_req,
                        )
                        try:
                            repaired_resp = await provider.chat_completion(repair_req)
                        except Exception as repair_exc:
                            if self._db_manager and self._budget_service:
                                async with self._db_manager.session_factory() as rs:
                                    await self._budget_service.release(rs, repair_res_handle)
                            audit_events.append(
                                AuditEventDraft(
                                    guardrail_type="json_repair",
                                    action="repair_failed",
                                    rule_identifier="json_repair_error",
                                    detection_result=str(repair_exc)[:200],
                                )
                            )
                            await self._record_audit_events(
                                team_id=team.id, request_id=request_id, events=audit_events
                            )
                            output_text = "".join(
                                (c.message.content or "") for c in response.choices
                            )
                            await self._finalize_accounting(
                                request_id=request_id,
                                team_id=team.id,
                                api_key_id=api_key_id,
                                request=working_request,
                                trace=trace,
                                reservation=reservation,
                                request_status="error",
                                is_streaming=False,
                                actual_usage=response.usage,
                                output_text=output_text,
                            )
                            raise GuardrailViolationError(
                                "JSON repair attempt failed due to provider error.",
                                code="json_repair_failed",
                                rule="json_repair",
                                status_code=502,
                            ) from repair_exc

                        repair_text = "".join(
                            (c.message.content or "") for c in repaired_resp.choices
                        )
                        if self._accounting_enabled:
                            assert (
                                self._db_manager
                                and self._token_usage_service
                                and self._cost_service
                                and self._budget_service
                            )
                            extra_usage = self._token_usage_service.resolve_usage(
                                actual_usage=repaired_resp.usage,
                                request=repair_req,
                                output_text=repair_text,
                            )
                            async with self._db_manager.session_factory() as rs:
                                r_rate = await self._cost_service.resolve_rate(
                                    rs, spec.provider, spec.model
                                )
                                r_cost = self._cost_service.calculate(
                                    rate=r_rate,
                                    input_tokens=extra_usage.input_tokens,
                                    output_tokens=extra_usage.output_tokens,
                                    is_estimated=extra_usage.is_estimated,
                                )
                                extra_cost_inr = r_cost.cost_inr
                                await self._budget_service.reconcile(
                                    rs, repair_res_handle, actual_cost_inr=extra_cost_inr
                                )
                                await self._token_usage_service.persist_provider_attempt(
                                    rs,
                                    request_id=request_id,
                                    team_id=team.id,
                                    provider=spec.provider,
                                    model=spec.model,
                                    attempt_number=len(trace.attempts) + 1,
                                    succeeded=True,
                                    error_code="json_repair",
                                    usage=extra_usage,
                                    cost_inr=extra_cost_inr,
                                )
                                await rs.commit()

                        recheck = self._guardrail_engine.check_output(
                            candidate_request, repaired_resp, policy
                        )
                        if recheck.valid:
                            response = repaired_resp
                            output_valid = True
                            trace.json_repaired = True
                            audit_events.append(
                                AuditEventDraft(
                                    guardrail_type="json_repair",
                                    action="repair_succeeded",
                                    rule_identifier=out_check.rule_identifier or "json_repair",
                                    detection_result="JSON output repaired and passed schema validation.",
                                )
                            )
                        else:
                            audit_events.append(
                                AuditEventDraft(
                                    guardrail_type="json_repair",
                                    action="repair_failed",
                                    rule_identifier=recheck.rule_identifier or "output_invalid_json",
                                    detection_result=recheck.reason or "Repaired JSON still invalid.",
                                )
                            )
                    else:
                        audit_events.append(
                            AuditEventDraft(
                                guardrail_type="output_validation",
                                action="block",
                                rule_identifier=out_check.rule_identifier or "output_validation",
                                detection_result=out_check.reason or "Output failed validation.",
                            )
                        )

            await self._record_audit_events(
                team_id=team.id, request_id=request_id, events=audit_events
            )

            output_text = "".join(
                (choice.message.content or "") for choice in response.choices
            )
            primary_cost = await self._finalize_accounting(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request=working_request,
                trace=trace,
                reservation=reservation,
                request_status="success" if output_valid else "error",
                is_streaming=False,
                actual_usage=response.usage,
                output_text=output_text,
                extra_usage=extra_usage,
                extra_cost_inr=extra_cost_inr,
                usage_source=usage_source,
                evaluation_run_id=evaluation_run_id,
                prompt_version_id=prompt_version_id,
            )
            if primary_cost is not None:
                trace.actual_cost_inr = primary_cost.cost_inr

            if not output_valid:
                # Never cache invalid/unrepaired output!
                raise GuardrailViolationError(
                    "Provider output failed validation and could not be repaired.",
                    code="output_validation_failed",
                    rule="output_validation",
                    status_code=502,
                )

            # 5. Store eligible validated response in semantic cache.
            if (
                self._semantic_cache is not None
                and self._db_manager is not None
                and lookup_outcome.status == "miss"
            ):
                orig_cost = primary_cost.cost_inr if primary_cost is not None else Decimal("0")
                async with self._db_manager.session_factory() as session:
                    await self._semantic_cache.store_response(
                        session,
                        team_id=team.id,
                        request_id=request_id,
                        request=working_request,
                        response=response,
                        provider=spec.provider,
                        model=spec.model,
                        original_cost_inr=orig_cost,
                        lookup_outcome=lookup_outcome,
                    )

            logger.info(
                "Chat completion succeeded",
                extra={
                    "request_id": request_id,
                    "team_id": str(team.id),
                    "provider": spec.provider,
                    "model": spec.model,
                    "strategy": plan.strategy_used,
                    "fallback": trace.fallback_used,
                    "chaos": trace.chaos_triggered,
                    "cache": trace.cache_status,
                    "pii_redacted": trace.pii_redacted,
                    "json_repaired": trace.json_repaired,
                    "latency_ms": round(latency_ms, 1),
                },
            )
            await self._record_ab_result(
                assignment=ab_assignment,
                request_id=request_id,
                provider=spec.provider,
                model=spec.model,
                latency_ms=latency_ms,
                usage=response.usage,
                cost_inr=primary_cost.cost_inr if primary_cost is not None else Decimal("0"),
                succeeded=True,
            )
            await self._emit_trace(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request_type=req_type,
                requested_model=request.model,
                started_at=started_at,
                status="success",
                http_status_code=200,
                execution_trace=trace,
                input_tokens=response.usage.prompt_tokens if response.usage else None,
                output_tokens=response.usage.completion_tokens if response.usage else None,
                total_tokens=response.usage.total_tokens if response.usage else None,
                cost_inr=primary_cost.cost_inr if primary_cost is not None else None,
                usage_is_estimated=primary_cost.is_estimated if primary_cost is not None else False,
                guardrail_events=audit_events,
                prompt_id=prompt_id,
                prompt_version_id=prompt_version_id,
                evaluation_run_id=evaluation_run_id,
            )
            return response, trace

        await self._record_audit_events(
            team_id=team.id, request_id=request_id, events=audit_events
        )
        await self._finalize_accounting(
            request_id=request_id,
            team_id=team.id,
            api_key_id=api_key_id,
            request=working_request,
            trace=trace,
            reservation=reservation,
            request_status="error",
            is_streaming=False,
            actual_usage=None,
            output_text="",
        )
        fail_status_code = last_error.status_code if last_error is not None else 503
        fail_code = last_error.code if last_error is not None else "no_eligible_provider"
        fail_status: TraceStatus = "timeout" if fail_status_code == 504 else "error"
        await self._emit_trace(
            request_id=request_id,
            team_id=team.id,
            api_key_id=api_key_id,
            request_type=req_type,
            requested_model=request.model,
            started_at=started_at,
            status=fail_status,
            http_status_code=fail_status_code,
            execution_trace=trace,
            guardrail_events=audit_events,
            error_code=fail_code,
            prompt_id=prompt_id,
            prompt_version_id=prompt_version_id,
            evaluation_run_id=evaluation_run_id,
        )

        if last_error is not None:
            providers_list = ", ".join(trace.attempted_providers())
            if isinstance(last_error, ProviderError):
                raise ProviderError(
                    f"All eligible providers failed ({providers_list}). Last error: {last_error.message}",
                    provider=last_error.provider,
                    status_code=last_error.status_code,
                    error_type=last_error.error_type,
                    code=last_error.code,
                    is_chaos=last_error.is_chaos,
                )
            raise last_error
        raise NoEligibleProviderError()

    async def open_stream(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
        api_key_id: uuid.UUID | None = None,
        requested_strategy: str | None = None,
        chaos_header: str | None = None,
        usage_source: str = "production",
        evaluation_run_id: str | None = None,
        prompt_id: uuid.UUID | None = None,
        prompt_version_id: uuid.UUID | None = None,
        ab_key: str | None = None,
    ) -> tuple[AsyncIterator[str], ExecutionTrace]:
        """Open a streaming response with guardrails, pre-first-chunk fallback, and full accounting."""
        request_id = _new_request_id()
        started_at = datetime.now(timezone.utc)
        policy = await self._load_guardrail_policy(team.id)
        audit_events: list[AuditEventDraft] = []
        had_pii = False
        pii_redacted = False
        working_request = request

        # Streaming ALWAYS runs input validation, PII redaction/block, and topic filtering.
        if self._guardrail_engine is not None:
            try:
                guard_in = self._guardrail_engine.apply_input(request, policy)
            except _GuardrailBlockedInternal as blocked:
                await self._record_audit_events(
                    team_id=team.id,
                    request_id=request_id,
                    events=blocked.audit_events,
                )
                raise blocked.error
            working_request = guard_in.sanitized_request
            had_pii = guard_in.had_pii
            pii_redacted = guard_in.pii_redacted
            audit_events.extend(guard_in.audit_events)
            await self._record_audit_events(
                team_id=team.id, request_id=request_id, events=audit_events
            )
        else:
            self._tool_call_service.validate_tool_definitions(working_request.tools)

        # Semantic cache lookup for streaming requests (after input guardrails; preserves team isolation & safety rules).
        lookup_outcome = CacheLookupOutcome(status="bypass")
        if self._semantic_cache is not None and self._db_manager is not None:
            async with self._db_manager.session_factory() as session:
                lookup_outcome = await self._semantic_cache.lookup(
                    session,
                    team_id=team.id,
                    request_id=request_id,
                    request=working_request,
                    had_pii=had_pii,
                    blocked=False,
                )

        if lookup_outcome.status == "hit" and lookup_outcome.match is not None:
            match = lookup_outcome.match
            cached_resp = ChatCompletionResponse.model_validate(match.response_data)
            cached_text = (
                (cached_resp.choices[0].message.content or "")
                if cached_resp.choices
                else ""
            )
            trace = ExecutionTrace(
                strategy="cache",
                is_auto=False,
                request_id=request_id,
                selected_provider="cache",
                selected_model=match.model,
                cache_status="HIT",
                cache_similarity=match.similarity,
                pii_redacted=pii_redacted,
                actual_cost_inr=Decimal("0"),
                prompt_version_id=str(prompt_version_id) if prompt_version_id else None,
                evaluation_run_id=evaluation_run_id,
            )
            await self._finalize_accounting(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request=working_request,
                trace=trace,
                reservation=None,
                request_status="cache_hit",
                is_streaming=True,
                actual_usage=None,
                output_text="",
                usage_source=usage_source,
                evaluation_run_id=evaluation_run_id,
                prompt_version_id=prompt_version_id,
            )
            await self._emit_trace(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request_type="chat_stream",
                requested_model=request.model,
                started_at=started_at,
                status="success",
                http_status_code=200,
                execution_trace=trace,
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                cost_inr=Decimal("0"),
                guardrail_events=audit_events,
                prompt_id=prompt_id,
                prompt_version_id=prompt_version_id,
                evaluation_run_id=evaluation_run_id,
            )

            async def _cached_sse_events() -> AsyncIterator[str]:
                created_ts = int(time.time())
                content_chunk = ChatCompletionChunk(
                    id=cached_resp.id,
                    created=created_ts,
                    model=match.model,
                    choices=[
                        ChatCompletionChunkChoice(
                            index=0,
                            delta=ChatCompletionDelta(
                                role="assistant",
                                content=cached_text,
                            ),
                            finish_reason=None,
                        )
                    ],
                )
                yield f"data: {content_chunk.model_dump_json(exclude_none=True)}\n\n"
                stop_chunk = ChatCompletionChunk(
                    id=cached_resp.id,
                    created=created_ts,
                    model=match.model,
                    choices=[
                        ChatCompletionChunkChoice(
                            index=0,
                            delta=ChatCompletionDelta(),
                            finish_reason="stop",
                        )
                    ],
                    usage=UsageInfo(prompt_tokens=0, completion_tokens=0, total_tokens=0),
                )
                yield f"data: {stop_chunk.model_dump_json(exclude_none=True)}\n\n"
                yield "data: [DONE]\n\n"

            return _cached_sse_events(), trace

        chaos = self._parse_chaos(chaos_header)
        ab_assignment = await self._resolve_ab_assignment(team.id, ab_key)
        plan = await self._router.build_plan(
            working_request,
            requested_strategy=requested_strategy,
            team_policy=getattr(team, "routing_policy", None),
        )
        ordered_candidates = self._apply_ab_priority(plan.candidates, ab_assignment)
        plan = type(plan)(
            strategy_used=plan.strategy_used,
            candidates=ordered_candidates,
            estimated_input_tokens=plan.estimated_input_tokens,
            estimated_output_tokens=plan.estimated_output_tokens,
            is_auto=plan.is_auto,
        )
        trace = ExecutionTrace(
            strategy=plan.strategy_used,
            is_auto=plan.is_auto,
            request_id=request_id,
            cache_status=lookup_outcome.status.upper(),
            pii_redacted=pii_redacted,
            prompt_version_id=str(prompt_version_id) if prompt_version_id else None,
            evaluation_run_id=evaluation_run_id,
            ab_experiment_id=str(ab_assignment.experiment_id) if ab_assignment else None,
            ab_variant=ab_assignment.variant if ab_assignment else None,
        )

        primary_spec = plan.candidates[0]
        try:
            reservation = await self._estimate_and_reserve(
                team_id=team.id,
                request_id=request_id,
                provider=primary_spec.provider,
                model=primary_spec.model,
                estimated_input_tokens=plan.estimated_input_tokens,
                request=working_request,
            )
        except BudgetExceededError as exc:
            await self._emit_trace(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request_type="chat_stream",
                requested_model=request.model,
                started_at=started_at,
                status="budget_exceeded",
                http_status_code=exc.status_code,
                execution_trace=trace,
                guardrail_events=audit_events,
                error_code=exc.code,
                prompt_id=prompt_id,
                prompt_version_id=prompt_version_id,
                evaluation_run_id=evaluation_run_id,
            )
            raise

        failed_providers: set[str] = set()
        last_error: GatewayError | None = None

        for spec in plan.candidates:
            if spec.provider in failed_providers:
                continue

            provider = self._registry.get_by_name(spec.provider)
            if provider is None:
                continue

            allowed, is_probe = await self._circuit_breaker.allow_request(spec.provider)
            if not allowed:
                err = CircuitOpenError(spec.provider)
                trace.attempts.append(
                    AttemptRecord(
                        provider=spec.provider,
                        model=spec.model,
                        attempts=1,
                        succeeded=False,
                        error_code=err.code,
                    )
                )
                failed_providers.add(spec.provider)
                last_error = err
                continue

            candidate_request = working_request.model_copy(update={"model": spec.model})
            started = time.monotonic()
            attempt_counter = 0

            async def _open_and_peek() -> tuple[AsyncIterator[ChatCompletionChunk], ChatCompletionChunk | None]:
                nonlocal attempt_counter
                attempt_counter += 1
                if chaos.should_fail(spec.provider):
                    raise ChaosFailureError(spec.provider)
                raw_iter = await provider.stream_chat_completion(candidate_request)
                try:
                    first = await anext(raw_iter)
                except StopAsyncIteration:
                    return raw_iter, None
                except Exception:
                    await _safe_aclose(raw_iter)
                    raise
                return raw_iter, first

            try:
                (chunk_iter, first_chunk), attempts_used = await self._retry_policy.execute(
                    _open_and_peek,
                    provider_name=spec.provider,
                    model=spec.model,
                )
            except GatewayError as exc:
                is_chaos = isinstance(exc, ChaosFailureError) or getattr(exc, "is_chaos", False)
                if is_chaos:
                    trace.chaos_triggered = True
                    if is_probe:
                        await self._circuit_breaker.release_half_open_probe(spec.provider)
                else:
                    await self._circuit_breaker.record_failure(spec.provider, exc)
                failed_providers.add(spec.provider)
                last_error = exc
                trace.attempts.append(
                    AttemptRecord(
                        provider=spec.provider,
                        model=spec.model,
                        attempts=max(1, attempt_counter),
                        succeeded=False,
                        error_code=exc.code,
                        chaos_triggered=is_chaos,
                    )
                )
                continue

            trace.selected_provider = spec.provider
            trace.selected_model = spec.model
            trace.fallback_used = len(failed_providers) > 0
            trace.attempts.append(
                AttemptRecord(
                    provider=spec.provider,
                    model=spec.model,
                    attempts=attempts_used,
                    succeeded=True,
                )
            )

            async def _sse_events(
                _iter: AsyncIterator[ChatCompletionChunk] = chunk_iter,
                _first: ChatCompletionChunk | None = first_chunk,
                _spec_provider: str = spec.provider,
                _spec_model: str = spec.model,
                _started: float = started,
                _trace: ExecutionTrace = trace,
                _reservation: ReservationHandle | None = reservation,
                _req: ChatCompletionRequest = working_request,
            ) -> AsyncIterator[str]:
                completed_cleanly = False
                final_status = "error"
                output_parts: list[str] = []
                saw_tool_calls = False
                last_usage: UsageInfo | None = None
                ttft_ms: float | None = None
                stream_error_code: str | None = None

                def _capture(chunk: ChatCompletionChunk) -> None:
                    nonlocal last_usage, ttft_ms, saw_tool_calls
                    if ttft_ms is None:
                        ttft_ms = round((time.monotonic() - _started) * 1000.0, 2)
                    for choice in chunk.choices:
                        if choice.delta.content:
                            output_parts.append(choice.delta.content)
                        if choice.delta.tool_calls:
                            saw_tool_calls = True
                    if chunk.usage is not None and (
                        chunk.usage.prompt_tokens > 0
                        or chunk.usage.completion_tokens > 0
                        or chunk.usage.total_tokens > 0
                    ):
                        last_usage = chunk.usage

                try:
                    if _first is not None:
                        _capture(_first)
                        yield f"data: {_first.model_dump_json(exclude_none=True)}\n\n"
                    async for chunk in _iter:
                        _capture(chunk)
                        yield f"data: {chunk.model_dump_json(exclude_none=True)}\n\n"
                    completed_cleanly = True
                    final_status = "success"
                    latency_ms = (time.monotonic() - _started) * 1000.0
                    self._catalog.record_latency(_spec_provider, _spec_model, latency_ms)
                    await self._circuit_breaker.record_success(_spec_provider)
                    yield "data: [DONE]\n\n"
                except (asyncio.CancelledError, GeneratorExit):
                    final_status = "disconnected"
                    logger.info(
                        "Client disconnected during stream",
                        extra={
                            "request_id": request_id,
                            "provider": _spec_provider,
                            "model": _spec_model,
                        },
                    )
                    if is_probe:
                        await self._circuit_breaker.release_half_open_probe(_spec_provider)
                    raise
                except GatewayError as exc:
                    final_status = "error"
                    await self._circuit_breaker.record_failure(_spec_provider, exc)
                    yield f"data: {json.dumps(exc.to_payload())}\n\n"
                    yield "data: [DONE]\n\n"
                except Exception:
                    final_status = "error"
                    err = ProviderError(
                        "Unexpected error while streaming response.",
                        provider=_spec_provider,
                        code="stream_internal_error",
                    )
                    await self._circuit_breaker.record_failure(_spec_provider, err)
                    logger.exception(
                        "Unexpected streaming error",
                        extra={
                            "request_id": request_id,
                            "provider": _spec_provider,
                            "model": _spec_model,
                        },
                    )
                    yield f"data: {json.dumps(err.to_payload())}\n\n"
                    yield "data: [DONE]\n\n"
                finally:
                    await _safe_aclose(_iter)
                    if not completed_cleanly and is_probe:
                        await self._circuit_breaker.release_half_open_probe(_spec_provider)
                    stream_text = "".join(output_parts)
                    stream_cost = await self._finalize_accounting(
                        request_id=request_id,
                        team_id=team.id,
                        api_key_id=api_key_id,
                        request=_req,
                        trace=_trace,
                        reservation=_reservation,
                        request_status=final_status,
                        is_streaming=True,
                        actual_usage=last_usage,
                        output_text=stream_text,
                        usage_source=usage_source,
                        evaluation_run_id=evaluation_run_id,
                        prompt_version_id=prompt_version_id,
                    )
                    if (
                        completed_cleanly
                        and not saw_tool_calls
                        and stream_text
                        and lookup_outcome.status == "miss"
                        and self._semantic_cache is not None
                        and self._db_manager is not None
                    ):
                        cached_response_obj = ChatCompletionResponse(
                            id=f"chatcmpl-{request_id[4:]}",
                            created=int(time.time()),
                            model=_spec_model,
                            choices=[
                                ChatCompletionChoice(
                                    index=0,
                                    message=ChatCompletionResponseMessage(
                                        role="assistant",
                                        content=stream_text,
                                    ),
                                    finish_reason="stop",
                                )
                            ],
                            usage=last_usage or UsageInfo(prompt_tokens=0, completion_tokens=0, total_tokens=0),
                        )
                        async with self._db_manager.session_factory() as cache_session:
                            await self._semantic_cache.store_response(
                                cache_session,
                                team_id=team.id,
                                request_id=request_id,
                                request=_req,
                                response=cached_response_obj,
                                provider=_spec_provider,
                                model=_spec_model,
                                original_cost_inr=(
                                    stream_cost.cost_inr if stream_cost is not None else Decimal("0")
                                ),
                                lookup_outcome=lookup_outcome,
                            )
                    await self._record_ab_result(
                        assignment=ab_assignment,
                        request_id=request_id,
                        provider=_spec_provider,
                        model=_spec_model,
                        latency_ms=(time.monotonic() - _started) * 1000.0,
                        ttft_ms=ttft_ms,
                        usage=last_usage,
                        cost_inr=stream_cost.cost_inr if stream_cost is not None else Decimal("0"),
                        succeeded=completed_cleanly,
                        error_code=stream_error_code,
                    )
                    trace_st: TraceStatus = (
                        "success"
                        if final_status == "success"
                        else ("cancelled" if final_status == "cancelled" else "error")
                    )
                    await self._emit_trace(
                        request_id=request_id,
                        team_id=team.id,
                        api_key_id=api_key_id,
                        request_type="chat_stream",
                        requested_model=request.model,
                        started_at=started_at,
                        status=trace_st,
                        http_status_code=200 if trace_st == "success" else 502,
                        execution_trace=_trace,
                        input_tokens=last_usage.prompt_tokens if last_usage else None,
                        output_tokens=last_usage.completion_tokens if last_usage else None,
                        total_tokens=last_usage.total_tokens if last_usage else None,
                        cost_inr=stream_cost.cost_inr if stream_cost is not None else None,
                        usage_is_estimated=stream_cost.is_estimated if stream_cost is not None else False,
                        time_to_first_token_ms=ttft_ms,
                        guardrail_events=audit_events,
                        error_code=stream_error_code,
                        prompt_id=prompt_id,
                        prompt_version_id=prompt_version_id,
                        evaluation_run_id=evaluation_run_id,
                    )

            return _sse_events(), trace

        await self._finalize_accounting(
            request_id=request_id,
            team_id=team.id,
            api_key_id=api_key_id,
            request=working_request,
            trace=trace,
            reservation=reservation,
            request_status="error",
            is_streaming=True,
            actual_usage=None,
            output_text="",
        )

        if last_error is not None:
            providers_list = ", ".join(trace.attempted_providers())
            if isinstance(last_error, ProviderError):
                raise ProviderError(
                    f"All eligible providers failed ({providers_list}). Last error: {last_error.message}",
                    provider=last_error.provider,
                    status_code=last_error.status_code,
                    error_type=last_error.error_type,
                    code=last_error.code,
                    is_chaos=last_error.is_chaos,
                )
            raise last_error
        raise NoEligibleProviderError()


async def _safe_aclose(iterator: AsyncIterator[ChatCompletionChunk]) -> None:
    aclose = getattr(iterator, "aclose", None)
    if callable(aclose):
        try:
            await aclose()
        except Exception:
            pass
