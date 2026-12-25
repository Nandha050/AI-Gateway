from __future__ import annotations

import httpx
import pytest

from app.core.errors import NoEligibleProviderError
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog, ModelSpec
from app.gateway.router import GatewayRouter
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    ChatMessage,
    FunctionDefinition,
    ToolDefinition,
    UsageInfo,
)


class StubProvider(BaseLLMProvider):
    def __init__(self, name: str, default_model: str, *, configured: bool = True) -> None:
        self._name = name
        self._default_model = default_model
        self._configured = configured

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._default_model)

    def supports_model(self, model: str) -> bool:
        return model == self._default_model

    def is_configured(self) -> bool:
        return self._configured

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        return ChatCompletionResponse(
            id="chatcmpl-stub",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content=f"from-{self._name}"),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=2, completion_tokens=2, total_tokens=4),
        )

    async def stream_chat_completion(self, request: ChatCompletionRequest):
        raise NotImplementedError

    async def close(self) -> None:
        return None


def _build_router() -> tuple[GatewayRouter, ModelCatalog, CircuitBreaker]:
    registry = ProviderRegistry(
        providers=[
            StubProvider("openai", "gpt-4o"),
            StubProvider("gemini", "gemini-cheap"),
            StubProvider("groq", "groq-fast"),
        ]
    )
    catalog = ModelCatalog(
        models=[
            ModelSpec(
                provider="openai",
                model="gpt-4o",
                input_price_per_1m=2.50,
                output_price_per_1m=10.00,
                estimated_latency_ms=800.0,
                quality_score=95.0,
                max_context_tokens=128_000,
                supports_streaming=True,
                supports_tools=True,
            ),
            ModelSpec(
                provider="gemini",
                model="gemini-cheap",
                input_price_per_1m=0.05,
                output_price_per_1m=0.10,
                estimated_latency_ms=600.0,
                quality_score=80.0,
                max_context_tokens=1_000_000,
                supports_streaming=True,
                supports_tools=True,
            ),
            ModelSpec(
                provider="groq",
                model="groq-fast",
                input_price_per_1m=0.20,
                output_price_per_1m=0.50,
                estimated_latency_ms=250.0,
                quality_score=85.0,
                max_context_tokens=64_000,
                supports_streaming=True,
                supports_tools=False,
            ),
        ]
    )
    cb = CircuitBreaker(backend=InMemoryCircuitBreakerBackend(), failure_threshold=1)
    router = GatewayRouter(registry=registry, catalog=catalog, circuit_breaker=cb)
    return router, catalog, cb


async def test_auto_routing_strategies_cheapest_fastest_best_quality() -> None:
    router, catalog, _cb = _build_router()
    req = ChatCompletionRequest(
        model="auto",
        messages=[ChatMessage(role="user", content="Hello world")],
    )

    cheap_plan = await router.build_plan(req, requested_strategy="cheapest")
    assert cheap_plan.candidates[0].provider == "gemini"
    assert cheap_plan.strategy_used == "cheapest"

    fast_plan = await router.build_plan(req, requested_strategy="fastest")
    assert fast_plan.candidates[0].provider == "groq"
    assert fast_plan.strategy_used == "fastest"

    # Measured EWMA latency overrides benchmark estimate
    catalog.record_latency("gemini", "gemini-cheap", 100.0)
    fast_plan_updated = await router.build_plan(req, requested_strategy="fastest")
    assert fast_plan_updated.candidates[0].provider == "gemini"

    quality_plan = await router.build_plan(req, requested_strategy="best_quality")
    assert quality_plan.candidates[0].provider == "openai"
    assert quality_plan.strategy_used == "best_quality"


async def test_auto_routing_filters_unsupported_capabilities() -> None:
    router, _catalog, _cb = _build_router()
    req = ChatCompletionRequest(
        model="auto",
        messages=[ChatMessage(role="user", content="Call tool")],
        tools=[ToolDefinition(function=FunctionDefinition(name="ping"))],
    )
    plan = await router.build_plan(req, requested_strategy="fastest")
    # groq-fast has supports_tools=False, so it must be excluded!
    assert all(spec.provider != "groq" for spec in plan.candidates)
    assert plan.candidates[0].provider == "gemini"


async def test_auto_routing_skips_open_circuit_and_raises_when_none_eligible() -> None:
    router, _catalog, cb = _build_router()
    from app.core.errors import ProviderError

    err = ProviderError("down", provider="gemini", status_code=503)
    await cb.record_failure("gemini", err)
    req = ChatCompletionRequest(model="auto", messages=[ChatMessage(role="user", content="Hi")])

    plan = await router.build_plan(req, requested_strategy="cheapest")
    assert all(spec.provider != "gemini" for spec in plan.candidates)

    await cb.record_failure("groq", ProviderError("down", provider="groq", status_code=503))
    await cb.record_failure("openai", ProviderError("down", provider="openai", status_code=503))

    with pytest.raises(NoEligibleProviderError):
        await router.build_plan(req, requested_strategy="cheapest")


async def test_routing_endpoints_and_provider_health(
    async_client: httpx.AsyncClient,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    _team, api_key = team_and_key
    headers = {"Authorization": f"Bearer {api_key['api_key']}"}

    health_resp = await async_client.get("/health/providers")
    assert health_resp.status_code == 200
    assert "providers" in health_resp.json()

    strat_resp = await async_client.get("/api/routing/strategies", headers=headers)
    assert strat_resp.status_code == 200
    names = [s["name"] for s in strat_resp.json()["strategies"]]
    assert names == ["cheapest", "fastest", "best_quality"]

    prov_resp = await async_client.get("/api/routing/providers", headers=headers)
    assert prov_resp.status_code == 200
    assert "sk-test" not in prov_resp.text
    assert "AIzaTest" not in prov_resp.text

    cb_resp = await async_client.get("/api/routing/circuit-breakers", headers=headers)
    assert cb_resp.status_code == 200
    assert "circuit_breakers" in cb_resp.json()


async def test_team_routing_policy_patch_persists(
    async_client: httpx.AsyncClient,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    team, _api_key = team_and_key
    resp = await async_client.patch(
        f"/internal/teams/{team['id']}/routing-policy",
        json={"routing_policy": "best_quality"},
    )
    assert resp.status_code == 200
    assert resp.json()["routing_policy"] == "best_quality"
