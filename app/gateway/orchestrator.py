from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

from app.core.config import Settings
from app.core.errors import (
    ChaosFailureError,
    CircuitOpenError,
    GatewayError,
    NoEligibleProviderError,
    ProviderError,
    ToolValidationError,
)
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
)
from app.services.tool_call_service import ToolCallService

logger = logging.getLogger(__name__)


class GatewayOrchestrator:
    """Central Phase 2 gateway executing routing, retries, fallback, CB, chaos, and tools."""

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
    ) -> None:
        self._registry = registry
        self._catalog = catalog
        self._router = router
        self._retry_policy = retry_policy
        self._circuit_breaker = circuit_breaker
        self._tool_call_service = tool_call_service
        self._settings = settings

    def _parse_chaos(self, chaos_header: str | None) -> ChaosDirective:
        return parse_chaos_header(
            chaos_header,
            chaos_enabled=self._settings.tomato_chaos_enabled,
        )

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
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
        trace = ExecutionTrace(strategy=plan.strategy_used, is_auto=plan.is_auto)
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

            # Validate any tool calls returned by the provider (never execute them!).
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
            logger.info(
                "Chat completion succeeded",
                extra={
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
        requested_strategy: str | None = None,
        chaos_header: str | None = None,
    ) -> tuple[AsyncIterator[str], ExecutionTrace]:
        """Open a streaming response with pre-first-chunk retry & fallback.

        Once the first chunk is received and yielded to the client, the gateway
        never switches providers mid-stream.
        """
        self._tool_call_service.validate_tool_definitions(request.tools)
        chaos = self._parse_chaos(chaos_header)
        plan = await self._router.build_plan(
            request,
            requested_strategy=requested_strategy,
            team_policy=getattr(team, "routing_policy", None),
        )
        trace = ExecutionTrace(strategy=plan.strategy_used, is_auto=plan.is_auto)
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
            ) -> AsyncIterator[str]:
                completed_cleanly = False
                try:
                    if _first is not None:
                        yield f"data: {_first.model_dump_json(exclude_none=True)}\n\n"
                    async for chunk in _iter:
                        yield f"data: {chunk.model_dump_json(exclude_none=True)}\n\n"
                    completed_cleanly = True
                    latency_ms = (time.monotonic() - _started) * 1000.0
                    self._catalog.record_latency(_spec_provider, _spec_model, latency_ms)
                    await self._circuit_breaker.record_success(_spec_provider)
                    yield "data: [DONE]\n\n"
                except (asyncio.CancelledError, GeneratorExit):
                    logger.info(
                        "Client disconnected during stream",
                        extra={"provider": _spec_provider, "model": _spec_model},
                    )
                    if is_probe:
                        await self._circuit_breaker.release_half_open_probe(_spec_provider)
                    raise
                except GatewayError as exc:
                    await self._circuit_breaker.record_failure(_spec_provider, exc)
                    logger.warning(
                        "Streaming error mid-response",
                        extra={
                            "provider": _spec_provider,
                            "model": _spec_model,
                            "code": exc.code,
                        },
                    )
                    yield f"data: {json.dumps(exc.to_payload())}\n\n"
                    yield "data: [DONE]\n\n"
                except Exception:
                    err = ProviderError(
                        "Unexpected error while streaming response.",
                        provider=_spec_provider,
                        code="stream_internal_error",
                    )
                    await self._circuit_breaker.record_failure(_spec_provider, err)
                    logger.exception(
                        "Unexpected streaming error",
                        extra={"provider": _spec_provider, "model": _spec_model},
                    )
                    yield f"data: {json.dumps(err.to_payload())}\n\n"
                    yield "data: [DONE]\n\n"
                finally:
                    await _safe_aclose(_iter)
                    if not completed_cleanly and is_probe:
                        await self._circuit_breaker.release_half_open_probe(_spec_provider)

            return _sse_events(), trace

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
