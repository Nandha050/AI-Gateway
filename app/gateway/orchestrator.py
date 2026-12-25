from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

from app.core.config import Settings
from app.core.errors import (
    ChaosFailureError,
    CircuitOpenError,
    GatewayError,
    NoEligibleProviderError,
    ProviderError,
    ToolValidationError,
)
from app.database.connection import DatabaseManager
from app.database.models import Team
from app.gateway.chaos import ChaosDirective, parse_chaos_header
from app.gateway.circuit_breaker import CircuitBreaker
from app.gateway.fallback import AttemptRecord, ExecutionTrace
from app.gateway.model_catalog import ModelCatalog
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.providers.registry import ProviderRegistry
from app.schemas.chat import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    UsageInfo,
)
from app.services.budget_service import BudgetService, ReservationHandle
from app.services.cost_calculation_service import CostCalculationService
from app.services.token_usage_service import NormalizedUsage, TokenUsageService
from app.services.tool_call_service import ToolCallService

logger = logging.getLogger(__name__)


def _new_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:20]}"


class GatewayOrchestrator:
    """Central gateway executing routing, retries, fallback, CB, chaos, tools, and Phase 3 accounting."""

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
    ) -> None:
        if not self._accounting_enabled:
            return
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
                if request_status == "error" and not trace.selected_provider:
                    await self._budget_service.release(session, reservation)
                    usage = NormalizedUsage(0, 0, 0, is_estimated=False)
                    rate = await self._cost_service.resolve_rate(session, provider, model)
                    cost = self._cost_service.calculate(
                        rate=rate,
                        input_tokens=0,
                        output_tokens=0,
                        is_estimated=False,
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

                await self._token_usage_service.persist_usage(
                    session,
                    request_id=request_id,
                    team_id=team_id,
                    api_key_id=api_key_id,
                    provider=provider,
                    model=model,
                    usage=usage,
                    cost=cost,
                    request_status=request_status,
                    is_streaming=is_streaming,
                    provider_attempts=sum(a.attempts for a in trace.attempts) or 1,
                    fallback_used=trace.fallback_used,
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
        except Exception:
            logger.exception(
                "Failed to finalize cost accounting",
                extra={"request_id": request_id, "team_id": str(team_id)},
            )

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
        api_key_id: uuid.UUID | None = None,
        requested_strategy: str | None = None,
        chaos_header: str | None = None,
    ) -> tuple[ChatCompletionResponse, ExecutionTrace]:
        self._tool_call_service.validate_tool_definitions(request.tools)
        chaos = self._parse_chaos(chaos_header)
        plan = await self._router.build_plan(
            request,
            requested_strategy=requested_strategy,
            team_policy=getattr(team, "routing_policy", None),
        )
        request_id = _new_request_id()
        trace = ExecutionTrace(
            strategy=plan.strategy_used,
            is_auto=plan.is_auto,
            request_id=request_id,
        )

        primary_spec = plan.candidates[0]
        reservation = await self._estimate_and_reserve(
            team_id=team.id,
            request_id=request_id,
            provider=primary_spec.provider,
            model=primary_spec.model,
            estimated_input_tokens=plan.estimated_input_tokens,
            request=request,
        )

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

            candidate_request = request.model_copy(update={"model": spec.model})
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
                await self._finalize_accounting(
                    request_id=request_id,
                    team_id=team.id,
                    api_key_id=api_key_id,
                    request=request,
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

            output_text = "".join(
                (choice.message.content or "") for choice in response.choices
            )
            await self._finalize_accounting(
                request_id=request_id,
                team_id=team.id,
                api_key_id=api_key_id,
                request=request,
                trace=trace,
                reservation=reservation,
                request_status="success",
                is_streaming=False,
                actual_usage=response.usage,
                output_text=output_text,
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
                    "latency_ms": round(latency_ms, 1),
                },
            )
            return response, trace

        await self._finalize_accounting(
            request_id=request_id,
            team_id=team.id,
            api_key_id=api_key_id,
            request=request,
            trace=trace,
            reservation=reservation,
            request_status="error",
            is_streaming=False,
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

    async def open_stream(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
        api_key_id: uuid.UUID | None = None,
        requested_strategy: str | None = None,
        chaos_header: str | None = None,
    ) -> tuple[AsyncIterator[str], ExecutionTrace]:
        """Open a streaming response with pre-first-chunk retry/fallback and full accounting."""
        self._tool_call_service.validate_tool_definitions(request.tools)
        chaos = self._parse_chaos(chaos_header)
        plan = await self._router.build_plan(
            request,
            requested_strategy=requested_strategy,
            team_policy=getattr(team, "routing_policy", None),
        )
        request_id = _new_request_id()
        trace = ExecutionTrace(
            strategy=plan.strategy_used,
            is_auto=plan.is_auto,
            request_id=request_id,
        )

        primary_spec = plan.candidates[0]
        reservation = await self._estimate_and_reserve(
            team_id=team.id,
            request_id=request_id,
            provider=primary_spec.provider,
            model=primary_spec.model,
            estimated_input_tokens=plan.estimated_input_tokens,
            request=request,
        )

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

            candidate_request = request.model_copy(update={"model": spec.model})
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
            ) -> AsyncIterator[str]:
                completed_cleanly = False
                final_status = "error"
                output_parts: list[str] = []
                last_usage: UsageInfo | None = None

                def _capture(chunk: ChatCompletionChunk) -> None:
                    nonlocal last_usage
                    for choice in chunk.choices:
                        if choice.delta.content:
                            output_parts.append(choice.delta.content)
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
                    logger.warning(
                        "Streaming error mid-response",
                        extra={
                            "request_id": request_id,
                            "provider": _spec_provider,
                            "model": _spec_model,
                            "code": exc.code,
                        },
                    )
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
                    await self._finalize_accounting(
                        request_id=request_id,
                        team_id=team.id,
                        api_key_id=api_key_id,
                        request=request,
                        trace=_trace,
                        reservation=_reservation,
                        request_status=final_status,
                        is_streaming=True,
                        actual_usage=last_usage,
                        output_text="".join(output_parts),
                    )

            return _sse_events(), trace

        await self._finalize_accounting(
            request_id=request_id,
            team_id=team.id,
            api_key_id=api_key_id,
            request=request,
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
