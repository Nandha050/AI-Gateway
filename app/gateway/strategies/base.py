from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable

from app.gateway.model_catalog import ModelSpec
from app.schemas.chat import ChatCompletionRequest

LatencyLookup = Callable[[ModelSpec], float]


class RoutingStrategyBase(ABC):
    """Base contract for routing strategies returning ranked eligible models."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Canonical strategy identifier."""

    @property
    @abstractmethod
    def description(self) -> str:
        """Human-readable summary exposed by routing info endpoints."""

    @abstractmethod
    def rank(
        self,
        candidates: list[ModelSpec],
        request: ChatCompletionRequest,
        *,
        estimated_input_tokens: int,
        estimated_output_tokens: int,
        latency_lookup: LatencyLookup,
    ) -> list[ModelSpec]:
        """Return candidates ordered from best to worst according to this strategy."""
