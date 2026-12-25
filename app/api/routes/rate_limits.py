from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_rate_limit_service,
)
from app.core.errors import NotFoundError
from app.database.models import ApiKey
from app.schemas.rate_limit import (
    ApiKeyRateLimitItem,
    ApiKeyRateLimitListResponse,
    ApiKeyRateLimitUpdate,
)
from app.services.rate_limit_service import RateLimitService

router = APIRouter(prefix="/api/rate-limits", tags=["Rate Limits"])


async def _build_item(
    key: ApiKey,
    rate_limit_service: RateLimitService,
) -> ApiKeyRateLimitItem:
    peek = await rate_limit_service.peek(str(key.id), key_override=key.rpm_limit)
    return ApiKeyRateLimitItem(
        key_id=key.id,
        team_id=key.team_id,
        name=key.name,
        key_prefix=key.key_prefix,
        status=key.status,
        rpm_limit_override=key.rpm_limit,
        effective_rpm_limit=peek.limit,
        current_window_requests=peek.current,
        remaining_requests=peek.remaining,
        reset_timestamp=peek.reset_timestamp,
        last_used_at=key.last_used_at,
    )


@router.get("/keys", response_model=ApiKeyRateLimitListResponse)
async def list_key_rate_limits(
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    rate_limit_service: Annotated[RateLimitService, Depends(get_rate_limit_service)],
) -> ApiKeyRateLimitListResponse:
    """List masked API keys and RPM limits for the authenticated team."""
    keys = (
        await session.execute(
            select(ApiKey)
            .where(ApiKey.team_id == auth.team.id)
            .order_by(ApiKey.created_at.desc())
        )
    ).scalars().all()
    items = [await _build_item(k, rate_limit_service) for k in keys]
    return ApiKeyRateLimitListResponse(
        default_rpm_limit=rate_limit_service.default_rpm_limit,
        keys=items,
    )


@router.get("/keys/{key_id}", response_model=ApiKeyRateLimitItem)
async def get_key_rate_limit(
    key_id: uuid.UUID,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    rate_limit_service: Annotated[RateLimitService, Depends(get_rate_limit_service)],
) -> ApiKeyRateLimitItem:
    """Fetch RPM limit and current window usage for a team-owned API key."""
    key = (
        await session.execute(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.team_id == auth.team.id)
        )
    ).scalar_one_or_none()
    if key is None:
        raise NotFoundError(f"API key '{key_id}' not found.", code="api_key_not_found")
    return await _build_item(key, rate_limit_service)


@router.put("/keys/{key_id}", response_model=ApiKeyRateLimitItem)
async def update_key_rate_limit(
    key_id: uuid.UUID,
    payload: ApiKeyRateLimitUpdate,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    rate_limit_service: Annotated[RateLimitService, Depends(get_rate_limit_service)],
) -> ApiKeyRateLimitItem:
    """Update or clear a per-API-key RPM override (team-scoped)."""
    key = (
        await session.execute(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.team_id == auth.team.id)
        )
    ).scalar_one_or_none()
    if key is None:
        raise NotFoundError(f"API key '{key_id}' not found.", code="api_key_not_found")
    key.rpm_limit = payload.rpm_limit
    await session.commit()
    await session.refresh(key)
    return await _build_item(key, rate_limit_service)
