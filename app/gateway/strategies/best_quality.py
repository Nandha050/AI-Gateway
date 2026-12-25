from __future__ import annotations

from app.gateway.model_catalog import ModelSpec
from app.gateway.strategies.base import LatencyLookup, RoutingStrategyBase
from app.schemas.chat import ChatCompletionRequest


class BestQualityStrategy(RoutingStrategyBase):
    """Ranks eligible models by highest configured quality score."""

    @property
    def name(self) -> str:
        return "best_quality"

    @property
    def description(self) -> str:
        return "Selects the eligible model with the highest configured quality score."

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
                -spec.quality_score,
                spec.estimate_cost(estimated_input_tokens, estimated_output_tokens),
            ),
        )
