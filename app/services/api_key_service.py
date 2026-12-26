from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.errors import AuthenticationError, NotFoundError
from app.core.security import generate_api_key, hash_api_key, verify_api_key_hash
from app.database.models import ApiKey, ApiKeyStatus, Team, TeamStatus
from app.schemas.team import ApiKeyCreate


class ApiKeyService:
    """Service layer for API key issuance, authentication, and revocation."""

    def __init__(self, session: AsyncSession, pepper: str = "") -> None:
        self._session = session
        self._pepper = pepper

    async def create_api_key(
        self,
        team_id: uuid.UUID,
        payload: ApiKeyCreate,
    ) -> tuple[ApiKey, str]:
        """Create and persist a hashed API key. Returns (ApiKey, raw_key)."""
        team_result = await self._session.execute(
            select(Team).where(Team.id == team_id)
        )
        team = team_result.scalar_one_or_none()
        if team is None:
            raise NotFoundError(f"Team '{team_id}' not found.", code="team_not_found")

        generated = generate_api_key(pepper=self._pepper)
        record = ApiKey(
            team_id=team.id,
            key_hash=generated.key_hash,
            key_prefix=generated.key_prefix,
            name=payload.name,
            role=payload.role,
            status=ApiKeyStatus.ACTIVE.value,
        )
        self._session.add(record)
        await self._session.commit()
        await self._session.refresh(record)
        return record, generated.raw_key

    async def authenticate(self, raw_key: str) -> tuple[ApiKey, Team]:
        """Validate a bearer API key and return the associated (ApiKey, Team)."""
        if not raw_key:
            raise AuthenticationError("Missing API key.")

        candidate_hash = hash_api_key(raw_key, pepper=self._pepper)
        result = await self._session.execute(
            select(ApiKey)
            .options(joinedload(ApiKey.team))
            .where(ApiKey.key_hash == candidate_hash)
        )
        api_key = result.scalar_one_or_none()

        if api_key is None or not verify_api_key_hash(
            raw_key, api_key.key_hash, pepper=self._pepper
        ):
            raise AuthenticationError("Invalid API key.")

        if api_key.status != ApiKeyStatus.ACTIVE.value:
            raise AuthenticationError("API key has been revoked.", code="revoked_api_key")

        team = api_key.team
        if team is None or team.status != TeamStatus.ACTIVE.value:
            raise AuthenticationError("Team is inactive.", code="team_inactive")

        api_key.last_used_at = datetime.now(timezone.utc)
        await self._session.commit()
        await self._session.refresh(api_key)
        return api_key, team

    async def revoke_api_key(self, key_id: uuid.UUID) -> ApiKey:
        """Revoke an existing API key."""
        result = await self._session.execute(
            select(ApiKey).where(ApiKey.id == key_id)
        )
        api_key = result.scalar_one_or_none()
        if api_key is None:
            raise NotFoundError(f"API key '{key_id}' not found.", code="api_key_not_found")

        api_key.status = ApiKeyStatus.REVOKED.value
        await self._session.commit()
        await self._session.refresh(api_key)
        return api_key
