from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PromptValidationError
from app.database.models import Prompt, PromptAuditLog, PromptVersion, PromptVersionStatus


async def publish_version(
    session: AsyncSession,
    *,
    prompt: Prompt,
    version: PromptVersion,
    actor_id: str,
    archive_previous: bool = False,
    reason: str = "",
) -> tuple[Prompt, PromptVersion]:
    """Promote a draft (or re-promote an immutable version) as the active published version."""
    previous_active_id = prompt.active_version_id

    if previous_active_id and previous_active_id != version.id and archive_previous:
        prev = await session.get(PromptVersion, previous_active_id)
        if prev is not None and prev.prompt_id == prompt.id:
            prev.status = PromptVersionStatus.ARCHIVED.value

    if version.status != PromptVersionStatus.PUBLISHED.value:
        version.status = PromptVersionStatus.PUBLISHED.value
        version.published_at = datetime.now(timezone.utc)

    prompt.active_version_id = version.id
    prompt.updated_at = datetime.now(timezone.utc)

    import json

    session.add(
        PromptAuditLog(
            prompt_id=prompt.id,
            version_id=version.id,
            team_id=prompt.team_id,
            actor_id=actor_id,
            action="publish",
            details=json.dumps(
                {
                    "version_number": version.version_number,
                    "previous_active_version_id": str(previous_active_id) if previous_active_id else None,
                    "archive_previous": archive_previous,
                    "reason": reason,
                }
            ),
        )
    )
    await session.flush()
    return prompt, version


async def rollback_to_version(
    session: AsyncSession,
    *,
    prompt: Prompt,
    target_version: PromptVersion,
    actor_id: str,
    reason: str,
) -> tuple[Prompt, PromptVersion]:
    """Switch active_version_id pointer to a prior version without deleting newer history."""
    if target_version.status == PromptVersionStatus.DRAFT.value:
        raise PromptValidationError(
            "Cannot roll back to an unpublished draft version. Publish it instead.",
            code="cannot_rollback_to_draft",
        )

    previous_active_id = prompt.active_version_id
    if target_version.status == PromptVersionStatus.ARCHIVED.value:
        target_version.status = PromptVersionStatus.PUBLISHED.value

    prompt.active_version_id = target_version.id
    prompt.updated_at = datetime.now(timezone.utc)

    import json

    session.add(
        PromptAuditLog(
            prompt_id=prompt.id,
            version_id=target_version.id,
            team_id=prompt.team_id,
            actor_id=actor_id,
            action="rollback",
            details=json.dumps(
                {
                    "target_version_number": target_version.version_number,
                    "previous_active_version_id": str(previous_active_id) if previous_active_id else None,
                    "reason": reason,
                }
            ),
        )
    )
    await session.flush()
    return prompt, target_version
