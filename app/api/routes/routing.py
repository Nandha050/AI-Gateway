from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import (
    AuthenticatedContext,
    get_app_settings,
    get_authenticated_context,
    get_circuit_breaker,
    get_gateway_router,
    get_model_catalog,
    get_provider_registry,
)
from app.core.config import Settings
from app.gateway.circuit_breaker import CircuitBreaker
from app.gateway.model_catalog import ModelCatalog
from app.gateway.router import GatewayRouter
from app.providers.registry import ProviderRegistry
from app.schemas.routing import (
    CircuitBreakersResponse,
    CircuitBreakerStatusResponse,
    RoutedModelInfo,
    RoutingProvidersResponse,
    RoutingStrategiesResponse,
    RoutingStrategyInfo,
)

router = APIRouter(prefix="/api/routing", tags=["Routing"])


@router.get("/strategies", response_model=RoutingStrategiesResponse)
async def list_routing_strategies(
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    gateway_router: Annotated[GatewayRouter, Depends(get_gateway_router)],
) -> RoutingStrategiesResponse:
    """List supported model: auto routing strategies."""
    default_name = settings.gateway_default_routing_strategy
    items = [
        RoutingStrategyInfo(
            name=strategy.name,
            description=strategy.description,
            is_default=strategy.name == default_name,
        )
        for strategy in gateway_router.list_strategies()
    ]
    return RoutingStrategiesResponse(default_strategy=default_name, strategies=items)


@router.get("/providers", response_model=RoutingProvidersResponse)
async def list_routing_providers(
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    catalog: Annotated[ModelCatalog, Depends(get_model_catalog)],
    circuit_breaker: Annotated[CircuitBreaker, Depends(get_circuit_breaker)],
) -> RoutingProvidersResponse:
    """Return routing catalog entries, availability, latency, and circuit state (no secrets)."""
    models: list[RoutedModelInfo] = []
    for spec in catalog.list_models():
        provider = registry.get_by_name(spec.provider)
        configured = bool(provider is not None and provider.is_configured())
        snap = await circuit_breaker.get_status(spec.provider)
        available = configured and await circuit_breaker.is_available(spec.provider)
        models.append(
            RoutedModelInfo(
                provider=spec.provider,
                model=spec.model,
                configured=configured,
                available=available,
                circuit_state=snap.state.value,
                input_price_per_1m=spec.input_price_per_1m,
                output_price_per_1m=spec.output_price_per_1m,
                estimated_latency_ms=spec.estimated_latency_ms,
                measured_latency_ms=(
                    round(m, 2)
                    if (m := catalog.get_measured_latency_ms(spec)) is not None
                    else None
                ),
                quality_score=spec.quality_score,
                max_context_tokens=spec.max_context_tokens,
                supports_streaming=spec.supports_streaming,
                supports_tools=spec.supports_tools,
            )
        )
    return RoutingProvidersResponse(
        providers=registry.list_providers(),
        models=models,
    )


@router.get("/circuit-breakers", response_model=CircuitBreakersResponse)
async def list_circuit_breakers(
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    circuit_breaker: Annotated[CircuitBreaker, Depends(get_circuit_breaker)],
) -> CircuitBreakersResponse:
    """Expose shared provider-level circuit breaker states."""
    items: list[CircuitBreakerStatusResponse] = []
    for name in registry.list_providers():
        snap = await circuit_breaker.get_status(name)
        items.append(
            CircuitBreakerStatusResponse(
                provider=snap.provider,
                state=snap.state.value,
                consecutive_failures=snap.consecutive_failures,
                opened_at=snap.opened_at,
                half_open_inflight=snap.half_open_inflight,
                recovery_remaining_seconds=snap.recovery_remaining_seconds,
            )
        )
    return CircuitBreakersResponse(circuit_breakers=items)
