from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.dependencies import get_api_key_service, get_team_service
from app.schemas.routing import TeamRoutingPolicyUpdate
from app.schemas.team import (
    ApiKeyCreate,
    ApiKeyCreatedResponse,
    ApiKeyResponse,
    TeamCreate,
    TeamResponse,
)
from app.services.api_key_service import ApiKeyService
from app.services.team_service import TeamService

router = APIRouter(prefix="/internal", tags=["Internal (Development Only)"])


@router.post(
    "/teams",
    response_model=TeamResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_team(
    payload: TeamCreate,
    team_service: Annotated[TeamService, Depends(get_team_service)],
) -> TeamResponse:
    """Create a new team. Mounted only when ENVIRONMENT=development."""
    team = await team_service.create_team(payload)
    return TeamResponse.model_validate(team)


@router.post(
    "/teams/{team_id}/api-keys",
    response_model=ApiKeyCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_api_key(
    team_id: uuid.UUID,
    payload: ApiKeyCreate,
    api_key_service: Annotated[ApiKeyService, Depends(get_api_key_service)],
) -> ApiKeyCreatedResponse:
    """Generate a new API key for a team. Raw key is returned only once."""
    record, raw_key = await api_key_service.create_api_key(team_id, payload)
    return ApiKeyCreatedResponse(
        id=record.id,
        team_id=record.team_id,
        key_prefix=record.key_prefix,
        name=record.name,
        status=record.status,  # type: ignore[arg-type]
        created_at=record.created_at,
        last_used_at=record.last_used_at,
        api_key=raw_key,
    )


@router.post(
    "/api-keys/{key_id}/revoke",
    response_model=ApiKeyResponse,
)
async def revoke_api_key(
    key_id: uuid.UUID,
    api_key_service: Annotated[ApiKeyService, Depends(get_api_key_service)],
) -> ApiKeyResponse:
    """Revoke an existing API key."""
    record = await api_key_service.revoke_api_key(key_id)
    return ApiKeyResponse.model_validate(record)


@router.patch(
    "/teams/{team_id}/routing-policy",
    response_model=TeamResponse,
)
async def update_team_routing_policy(
    team_id: uuid.UUID,
    payload: TeamRoutingPolicyUpdate,
    team_service: Annotated[TeamService, Depends(get_team_service)],
) -> TeamResponse:
    """Set or clear a team's default model: auto routing policy."""
    team = await team_service.set_routing_policy(team_id, payload.routing_policy)
    return TeamResponse.model_validate(team)
