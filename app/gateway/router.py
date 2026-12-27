from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import NoEligibleProviderError, UnsupportedModelError
from app.gateway.circuit_breaker import CircuitBreaker
from app.gateway.model_catalog import (
    ModelCatalog,
    ModelSpec,
    estimate_input_tokens,
    estimate_output_tokens,
)
from app.gateway.strategies.base import RoutingStrategyBase
from app.gateway.strategies.best_quality import BestQualityStrategy
from app.gateway.strategies.cheapest import CheapestStrategy
from app.gateway.strategies.fastest import FastestStrategy
from app.providers.registry import ProviderRegistry
from app.schemas.chat import ChatCompletionRequest

AUTO_MODEL_NAME = "auto"


def build_default_strategies() -> dict[str, RoutingStrategyBase]:
    strategies: list[RoutingStrategyBase] = [
        CheapestStrategy(),
        FastestStrategy(),
        BestQualityStrategy(),
    ]
    return {s.name: s for s in strategies}


@dataclass(frozen=True)
class RoutingPlan:
    """Ordered candidate plan generated for a single gateway request."""

    strategy_used: str
    candidates: list[ModelSpec]
    estimated_input_tokens: int
    estimated_output_tokens: int
    is_auto: bool


class GatewayRouter:
    """Selects and ranks eligible provider/model candidates."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry,
        catalog: ModelCatalog,
        circuit_breaker: CircuitBreaker,
        default_strategy: str = "cheapest",
        strategies: dict[str, RoutingStrategyBase] | None = None,
    ) -> None:
        self._registry = registry
        self._catalog = catalog
        self._circuit_breaker = circuit_breaker
        self._strategies = strategies or build_default_strategies()
        self._default_strategy = (
            default_strategy if default_strategy in self._strategies else "cheapest"
        )

    def list_strategies(self) -> list[RoutingStrategyBase]:
        return list(self._strategies.values())

    def resolve_strategy_name(
        self,
        requested_strategy: str | None = None,
        team_policy: str | None = None,
    ) -> str:
        for candidate in (requested_strategy, team_policy, self._default_strategy):
            if candidate and candidate.strip().lower() in self._strategies:
                return candidate.strip().lower()
        return self._default_strategy

    def _matches_capabilities(
        self,
        spec: ModelSpec,
        request: ChatCompletionRequest,
        input_tokens: int,
    ) -> bool:
        if request.stream and not spec.supports_streaming:
            return False
        if request.tools and not spec.supports_tools:
            return False
        if input_tokens > spec.max_context_tokens:
            return False
        return True

    async def _is_provider_eligible(self, provider_name: str) -> bool:
        provider = self._registry.get_by_name(provider_name)
        if provider is None or not provider.is_configured():
            return False
        return await self._circuit_breaker.is_available(provider_name)

    async def _build_auto_plan(
        self,
        request: ChatCompletionRequest,
        *,
        strategy: RoutingStrategyBase,
        in_tokens: int,
        out_tokens: int,
    ) -> RoutingPlan:
        eligible: list[ModelSpec] = []
        for spec in self._catalog.list_models():
            if not self._matches_capabilities(spec, request, in_tokens):
                continue
            if not await self._is_provider_eligible(spec.provider):
                continue
            eligible.append(spec)

        if not eligible:
            raise NoEligibleProviderError(
                "No configured, healthy provider supports the requested model capabilities."
            )

        ranked = strategy.rank(
            eligible,
            request,
            estimated_input_tokens=in_tokens,
            estimated_output_tokens=out_tokens,
            latency_lookup=self._catalog.get_effective_latency_ms,
        )
        return RoutingPlan(
            strategy_used=strategy.name,
            candidates=ranked,
            estimated_input_tokens=in_tokens,
            estimated_output_tokens=out_tokens,
            is_auto=True,
        )

    async def build_plan(
        self,
        request: ChatCompletionRequest,
        *,
        requested_strategy: str | None = None,
        team_policy: str | None = None,
    ) -> RoutingPlan:
        in_tokens = estimate_input_tokens(request)
        out_tokens = estimate_output_tokens(request)
        strategy_name = self.resolve_strategy_name(requested_strategy, team_policy)
        strategy = self._strategies[strategy_name]

        if request.model.strip().lower() == AUTO_MODEL_NAME:
            return await self._build_auto_plan(
                request,
                strategy=strategy,
                in_tokens=in_tokens,
                out_tokens=out_tokens,
            )

        # Explicit model requested; unknown model names fall back to team policy routing.
        try:
            primary_provider = self._registry.resolve_for_model(request.model)
        except UnsupportedModelError:
            return await self._build_auto_plan(
                request,
                strategy=strategy,
                in_tokens=in_tokens,
                out_tokens=out_tokens,
            )
        primary_spec = self._catalog.get_model(
            primary_provider.metadata.name,
            request.model,
        ) or ModelSpec(
            provider=primary_provider.metadata.name,
            model=request.model,
            input_price_per_1m=0.0,
            output_price_per_1m=0.0,
            estimated_latency_ms=500.0,
            quality_score=80.0,
            max_context_tokens=128_000,
            supports_streaming=True,
            supports_tools=True,
        )

        # Append eligible fallback models from OTHER providers ranked by strategy.
        alternatives: list[ModelSpec] = []
        for spec in self._catalog.list_models():
            if spec.provider == primary_spec.provider:
                continue
            if not self._matches_capabilities(spec, request, in_tokens):
                continue
            if not await self._is_provider_eligible(spec.provider):
                continue
            alternatives.append(spec)

        ranked_alts = strategy.rank(
            alternatives,
            request,
            estimated_input_tokens=in_tokens,
            estimated_output_tokens=out_tokens,
            latency_lookup=self._catalog.get_effective_latency_ms,
        )
        return RoutingPlan(
            strategy_used="explicit",
            candidates=[primary_spec, *ranked_alts],
            estimated_input_tokens=in_tokens,
            estimated_output_tokens=out_tokens,
            is_auto=False,
        )
