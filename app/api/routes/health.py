from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.api.dependencies import get_app_settings, get_db_manager, get_redis_manager
from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.schemas.health import DependencyStatus, HealthResponse, ReadinessResponse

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
