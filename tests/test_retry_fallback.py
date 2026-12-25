from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from app.core.config import Settings
from app.core.errors import ProviderError
from app.database.models import Team
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog, ModelSpec
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionChunkChoice,
    ChatCompletionDelta,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    ChatMessage,
    UsageInfo,
)
from app.services.tool_call_service import ToolCallService


async def _noop_sleep(_delay: float) -> None:
    return None


def _zero_jitter(_low: float, _high: float) -> float:
    return 0.0


class ScriptedProvider(BaseLLMProvider):
    def __init__(self, name: str, model: str, effects: list[object]) -> None:
        self._name = name
        self._model = model
        self._effects = list(effects)
        self.calls = 0
        self.stream_closed = False

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._model)

    def supports_model(self, model: str) -> bool:
        return model == self._model

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.calls += 1
        effect = self._effects.pop(0) if self._effects else "ok"
        if isinstance(effect, Exception):
            raise effect
        return ChatCompletionResponse(
            id=f"chatcmpl-{self._name}",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content=str(effect)),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=3, completion_tokens=2, total_tokens=5),
        )

    async def stream_chat_completion(
        self, request: ChatCompletionRequest
    ) -> AsyncIterator[ChatCompletionChunk]:
        self.calls += 1
        effect = self._effects.pop(0) if self._effects else ["chunk-1 ", "chunk-2"]
        if isinstance(effect, Exception):
            raise effect

        provider_ref = self

        async def _gen() -> AsyncIterator[ChatCompletionChunk]:
            try:
                for idx, item in enumerate(effect):
                    if isinstance(item, Exception):
                        raise item
                    yield ChatCompletionChunk(
                        id=f"chatcmpl-s-{provider_ref._name}",
                        created=1700000000,
                        model=request.model,
                        choices=[
                            ChatCompletionChunkChoice(
                                index=0,
                                delta=ChatCompletionDelta(
                                    role="assistant" if idx == 0 else None,
                                    content=str(item),
                                ),
                            )
                        ],
                    )
            finally:
                provider_ref.stream_closed = True

        return _gen()

    async def close(self) -> None:
        return None


async def test_retry_policy_behaviors() -> None:
    recorded_delays: list[float] = []

    async def record_sleep(delay: float) -> None:
        recorded_delays.append(delay)

    policy = RetryPolicy(
        max_retries=2,
        base_delay=0.5,
        max_delay=5.0,
        sleep_fn=record_sleep,
        jitter_fn=_zero_jitter,
    )

    # First attempt success
    res, attempts = await policy.execute(
        lambda: asyncio.sleep(0, result="ok"),
        provider_name="gemini",
        model="gemini-3.5-flash-lite",
    )
    assert res == "ok" and attempts == 1

    # Retry after 429 honoring Retry-After
    state = {"n": 0}

    async def op_429():
        state["n"] += 1
        if state["n"] == 1:
            raise ProviderError("rate limited", provider="gemini", status_code=429, retry_after=1.5)
        return "recovered"

    res, attempts = await policy.execute(op_429, provider_name="gemini", model="m")
    assert res == "recovered" and attempts == 2
    assert recorded_delays[-1] == 1.5

    # Retry after 503 and timeout
    for err in (
        ProviderError("unavailable", provider="gemini", status_code=503),
        ProviderError("timeout", provider="gemini", status_code=504, code="provider_timeout"),
    ):
        attempts_box = {"n": 0}

        async def _flaky(e=err, b=attempts_box):
            b["n"] += 1
            if b["n"] == 1:
                raise e
            return "ok"

        res, used = await policy.execute(_flaky, provider_name="gemini", model="m")
        assert res == "ok" and used == 2

    # Permanent error must NOT retry
    perm_calls = {"n": 0}

    async def op_401():
        perm_calls["n"] += 1
        raise ProviderError(
            "bad key",
            provider="openai",
            status_code=502,
            code="provider_auth_failed",
        )

    with pytest.raises(ProviderError):
        await policy.execute(op_401, provider_name="openai", model="gpt-4o-mini")
    assert perm_calls["n"] == 1

    # Exhaust retry limit
    exhaust_calls = {"n": 0}

    async def op_always_503():
        exhaust_calls["n"] += 1
        raise ProviderError("still down", provider="groq", status_code=503)

    with pytest.raises(ProviderError):
        await policy.execute(op_always_503, provider_name="groq", model="m")
    assert exhaust_calls["n"] == 3


def _build_orchestrator(
    p1: ScriptedProvider,
    p2: ScriptedProvider,
    *,
    max_retries: int = 1,
    chaos_enabled: bool = False,
) -> tuple[GatewayOrchestrator, CircuitBreaker]:
    settings = Settings(TOMATO_CHAOS_ENABLED=chaos_enabled, GATEWAY_MAX_RETRIES=max_retries)
    registry = ProviderRegistry(providers=[p1, p2])
    catalog = ModelCatalog(
        models=[
            ModelSpec(
                provider=p1.metadata.name,
                model=p1.metadata.default_model,
                input_price_per_1m=0.10,
                output_price_per_1m=0.20,
                estimated_latency_ms=400.0,
                quality_score=80.0,
                max_context_tokens=100_000,
            ),
            ModelSpec(
                provider=p2.metadata.name,
                model=p2.metadata.default_model,
                input_price_per_1m=0.30,
                output_price_per_1m=0.50,
                estimated_latency_ms=500.0,
                quality_score=85.0,
                max_context_tokens=100_000,
            ),
        ]
    )
    cb = CircuitBreaker(backend=InMemoryCircuitBreakerBackend(), failure_threshold=2)
    router = GatewayRouter(registry=registry, catalog=catalog, circuit_breaker=cb)
    retry = RetryPolicy(max_retries=max_retries, base_delay=0.0, max_delay=0.0, sleep_fn=_noop_sleep)
    orch = GatewayOrchestrator(
        registry=registry,
        catalog=catalog,
        router=router,
        retry_policy=retry,
        circuit_breaker=cb,
        tool_call_service=ToolCallService(),
        settings=settings,
    )
    return orch, cb


async def test_fallback_switches_provider_and_never_retries_same_provider() -> None:
    p1 = ScriptedProvider(
        "gemini",
        "gemini-3.5-flash-lite",
        [
            ProviderError("down 1", provider="gemini", status_code=503),
            ProviderError("down 2", provider="gemini", status_code=503),
        ],
    )
    p2 = ScriptedProvider("groq", "groq-model", ["hello from groq"])
    orch, _cb = _build_orchestrator(p1, p2, max_retries=1)
    team = Team(name="T", slug="t", status="active")
    req = ChatCompletionRequest(model="auto", messages=[ChatMessage(role="user", content="Hi")])

    response, trace = await orch.complete(req, team=team)
    assert response.choices[0].message.content == "hello from groq"
    assert trace.selected_provider == "groq"
    assert trace.fallback_used is True
    assert trace.attempted_providers() == ["gemini", "groq"]
    assert p1.calls == 2
    assert p2.calls == 1


async def test_fallback_all_providers_fail_raises_error() -> None:
    p1 = ScriptedProvider("gemini", "gemini-3.5-flash-lite", [ProviderError("g down", provider="gemini", status_code=503)])
    p2 = ScriptedProvider("groq", "groq-model", [ProviderError("q down", provider="groq", status_code=502)])
    orch, _cb = _build_orchestrator(p1, p2, max_retries=0)
    team = Team(name="T", slug="t", status="active")
    req = ChatCompletionRequest(model="auto", messages=[ChatMessage(role="user", content="Hi")])

    with pytest.raises(ProviderError) as exc_info:
        await orch.complete(req, team=team)
    assert "gemini" in exc_info.value.message
    assert "groq" in exc_info.value.message


async def test_streaming_pre_first_chunk_fallback_and_disconnect_cleanup() -> None:
    p1 = ScriptedProvider("gemini", "gemini-3.5-flash-lite", [ProviderError("fail early", provider="gemini", status_code=503)])
    p2 = ScriptedProvider("groq", "groq-model", [["one ", "two ", "three"]])
    orch, _cb = _build_orchestrator(p1, p2, max_retries=0)
    team = Team(name="T", slug="t", status="active")
    req = ChatCompletionRequest(
        model="auto",
        messages=[ChatMessage(role="user", content="count")],
        stream=True,
    )

    sse_iter, trace = await orch.open_stream(req, team=team)
    assert trace.selected_provider == "groq"
    assert trace.fallback_used is True

    # Simulate client disconnect after reading only the first chunk.
    first_event = await anext(sse_iter)
    assert "one " in first_event
    await sse_iter.aclose()
    assert p2.stream_closed is True


async def test_streaming_mid_stream_error_does_not_switch_providers() -> None:
    p1 = ScriptedProvider(
        "gemini",
        "gemini-3.5-flash-lite",
        [["start ", ProviderError("dropped mid-stream", provider="gemini", status_code=502)]],
    )
    p2 = ScriptedProvider("groq", "groq-model", [["should never run"]])
    orch, _cb = _build_orchestrator(p1, p2, max_retries=0)
    team = Team(name="T", slug="t", status="active")
    req = ChatCompletionRequest(
        model="auto",
        messages=[ChatMessage(role="user", content="hi")],
        stream=True,
    )

    sse_iter, trace = await orch.open_stream(req, team=team)
    events = [ev async for ev in sse_iter]
    assert trace.selected_provider == "gemini"
    assert p2.calls == 0
    assert any("dropped mid-stream" in ev for ev in events)
    assert events[-1].strip() == "data: [DONE]"
