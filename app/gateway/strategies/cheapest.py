from __future__ import annotations

from app.gateway.model_catalog import ModelSpec
from app.gateway.strategies.base import LatencyLookup, RoutingStrategyBase
from app.schemas.chat import ChatCompletionRequest


class CheapestStrategy(RoutingStrategyBase):
    """Ranks eligible models by lowest estimated total request cost."""

    @property
    def name(self) -> str:
        return "cheapest"

    @property
    def description(self) -> str:
        return "Selects the eligible model with the lowest estimated total token cost."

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
                spec.estimate_cost(estimated_input_tokens, estimated_output_tokens),
                latency_lookup(spec),
            ),
        )
