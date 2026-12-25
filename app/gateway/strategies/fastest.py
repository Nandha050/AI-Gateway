from __future__ import annotations

from app.gateway.model_catalog import ModelSpec
from app.gateway.strategies.base import LatencyLookup, RoutingStrategyBase
from app.schemas.chat import ChatCompletionRequest


class FastestStrategy(RoutingStrategyBase):
    """Ranks eligible models by lowest historical latency (or benchmark estimate)."""

    @property
    def name(self) -> str:
        return "fastest"

    @property
    def description(self) -> str:
        return "Selects the eligible model with the lowest measured or benchmark latency."

    def rank(
        self,
        candidates: list[ModelSpec],
        request: ChatCompletionRequest,
        *,
        estimated_input_tokens: int,
        estimated_output_tokens: int,
        latency_lookup: LatencyLookup,
    ) -> list[ModelSpec]:
        return sorted(
            candidates,
            key=lambda spec: (
                latency_lookup(spec),
                spec.estimate_cost(estimated_input_tokens, estimated_output_tokens),
            ),
        )
