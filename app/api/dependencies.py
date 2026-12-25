from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthenticationError
from app.core.redis import RedisManager
from app.core.security import extract_bearer_token
from app.database.connection import DatabaseManager
from app.database.models import ApiKey, Team
from app.providers.registry import ProviderRegistry
from app.services.api_key_service import ApiKeyService
from app.services.gateway_service import GatewayService
from app.services.team_service import TeamService


@dataclass(frozen=True)
class AuthenticatedContext:
    """Identity resolved from a verified Bearer API key."""

    team: Team
    api_key: ApiKey


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db_manager


def get_redis_manager(request: Request) -> RedisManager:
    return request.app.state.redis_manager


def get_provider_registry(request: Request) -> ProviderRegistry:
    return request.app.state.provider_registry


async def get_db_session(
    db_manager: Annotated[DatabaseManager, Depends(get_db_manager)],
) -> AsyncGenerator[AsyncSession, None]:
    async for session in db_manager.session():
        yield session


def get_team_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamService:
    return TeamService(session)


def get_api_key_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ApiKeyService:
    return ApiKeyService(session, pepper=settings.api_key_pepper)


def get_gateway_service(
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
) -> GatewayService:
    return GatewayService(registry)


async def get_authenticated_context(
    api_key_service: Annotated[ApiKeyService, Depends(get_api_key_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> AuthenticatedContext:
    token = extract_bearer_token(authorization)
    if not token:
        raise AuthenticationError(
            "Missing or malformed Authorization header. Expected: Bearer <api_key>.",
            code="missing_api_key",
        )
    api_key, team = await api_key_service.authenticate(token)
    return AuthenticatedContext(team=team, api_key=api_key)
