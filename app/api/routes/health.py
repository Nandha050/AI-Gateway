from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.api.dependencies import (
    get_app_settings,
    get_circuit_breaker,
    get_db_manager,
    get_provider_registry,
    get_redis_manager,
)
from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.gateway.circuit_breaker import CircuitBreaker
from app.providers.registry import ProviderRegistry
from app.schemas.health import DependencyStatus, HealthResponse, ReadinessResponse
from app.schemas.routing import ProviderHealthItem, ProviderHealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HealthResponse:
    """Liveness check confirming the FastAPI service is running."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
)
async def readiness_check(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
    redis_manager: Annotated[RedisManager, Depends(get_redis_manager)],
) -> JSONResponse:
    """Readiness check verifying PostgreSQL and Redis connectivity."""
    db_ok, db_err = await db_manager.check_connectivity()
    redis_ok, redis_err = await redis_manager.check_connectivity()

    checks = {
        "database": DependencyStatus(
            status="ok" if db_ok else "error",
            detail=db_err,
        ),
        "redis": DependencyStatus(
            status="ok" if redis_ok else "error",
            detail=redis_err,
        ),
    }
    all_ready = db_ok and redis_ok
    payload = ReadinessResponse(
        status="ready" if all_ready else "not_ready",
        checks=checks,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK if all_ready else status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload.model_dump(),
    )


@router.get("/health/providers", response_model=ProviderHealthResponse)
async def providers_health(
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    circuit_breaker: Annotated[CircuitBreaker, Depends(get_circuit_breaker)],
) -> ProviderHealthResponse:
    """Safe provider availability and circuit-breaker status (no credentials exposed)."""
    items: list[ProviderHealthItem] = []
    for name in registry.list_providers():
        provider = registry.get_by_name(name)
        configured = bool(provider is not None and provider.is_configured())
        snap = await circuit_breaker.get_status(name)
        available = configured and await circuit_breaker.is_available(name)
        items.append(
            ProviderHealthItem(
                name=name,
                configured=configured,
                registered=True,
                available=available,
                circuit_state=snap.state.value,
                default_model=(
                    provider.metadata.default_model
                    if provider is not None and provider.metadata.default_model
                    else None
                ),
            )
        )
    return ProviderHealthResponse(providers=items)
