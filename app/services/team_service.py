from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.database.models import Team, TeamStatus
from app.schemas.team import TeamCreate


def slugify(value: str) -> str:
    """Convert a team name into a URL-safe lowercase slug."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "team"


class TeamService:
    """Service layer managing tenant teams."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_team(self, payload: TeamCreate) -> Team:
        slug = payload.slug or slugify(payload.name)

        existing = await self.get_team_by_slug(slug)
        if existing is not None:
            raise ConflictError(
                f"A team with slug '{slug}' already exists.",
                code="team_slug_exists",
            )

        team = Team(
            name=payload.name,
            slug=slug,
            status=TeamStatus.ACTIVE.value,
            routing_policy=payload.routing_policy,
        )
        self._session.add(team)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                f"A team with slug '{slug}' already exists.",
                code="team_slug_exists",
            ) from exc

        await self._session.refresh(team)
        return team

    async def get_team_by_id(self, team_id: uuid.UUID) -> Team | None:
        result = await self._session.execute(
            select(Team).where(Team.id == team_id)
        )
        return result.scalar_one_or_none()

    async def get_team_by_slug(self, slug: str) -> Team | None:
        result = await self._session.execute(
            select(Team).where(Team.slug == slug)
        )
        return result.scalar_one_or_none()

    async def require_team(self, team_id: uuid.UUID) -> Team:
        team = await self.get_team_by_id(team_id)
        if team is None:
            raise NotFoundError(f"Team '{team_id}' not found.", code="team_not_found")
        return team

    async def set_team_status(self, team_id: uuid.UUID, status: TeamStatus) -> Team:
        team = await self.require_team(team_id)
        team.status = status.value
        await self._session.commit()
        await self._session.refresh(team)
        return team

    async def set_routing_policy(
        self,
        team_id: uuid.UUID,
        routing_policy: str | None,
    ) -> Team:
        team = await self.require_team(team_id)
        team.routing_policy = routing_policy
        await self._session.commit()
        await self._session.refresh(team)
        return team
