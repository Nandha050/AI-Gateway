from __future__ import annotations

from pydantic import BaseModel

from app.core.config import RoutingStrategyName


class RoutingStrategyInfo(BaseModel):
    name: RoutingStrategyName | str
    description: str
    is_default: bool = False


class RoutingStrategiesResponse(BaseModel):
    default_strategy: str
    strategies: list[RoutingStrategyInfo]


class RoutedModelInfo(BaseModel):
    provider: str
    model: str
    configured: bool
    available: bool
    circuit_state: str
    input_price_per_1m: float
    output_price_per_1m: float
    estimated_latency_ms: float
    measured_latency_ms: float | None = None
    quality_score: float
    max_context_tokens: int
    supports_streaming: bool
    supports_tools: bool


class RoutingProvidersResponse(BaseModel):
    providers: list[str]
    models: list[RoutedModelInfo]


class CircuitBreakerStatusResponse(BaseModel):
    provider: str
    state: str
    consecutive_failures: int
    opened_at: float | None = None
    half_open_inflight: int
    recovery_remaining_seconds: float


class CircuitBreakersResponse(BaseModel):
    circuit_breakers: list[CircuitBreakerStatusResponse]


class ProviderHealthItem(BaseModel):
    name: str
    configured: bool
    registered: bool
    available: bool
    circuit_state: str
    default_model: str | None = None


class ProviderHealthResponse(BaseModel):
    providers: list[ProviderHealthItem]


class TeamRoutingPolicyUpdate(BaseModel):
    routing_policy: RoutingStrategyName | None = None
