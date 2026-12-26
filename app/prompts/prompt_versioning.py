from __future__ import annotations

import difflib
import json
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PromptValidationError
from app.database.models import PromptVersion, PromptVersionStatus


async def next_version_number(session: AsyncSession, prompt_id: uuid.UUID) -> int:
    """Return the next sequential version number for a prompt."""
    current_max = (
        await session.execute(
            select(func.max(PromptVersion.version_number)).where(
                PromptVersion.prompt_id == prompt_id
            )
        )
    ).scalar_one_or_none()
    return int(current_max or 0) + 1


def ensure_draft_mutable(version: PromptVersion) -> None:
    """Enforce strict immutability of published and archived versions."""
    if version.status != PromptVersionStatus.DRAFT.value:
        raise PromptValidationError(
            f"Prompt version v{version.version_number} is '{version.status}' and cannot be modified. Create a new version instead.",
            code="immutable_prompt_version",
            status_code=409,
        )


def _format_messages_for_diff(messages_json: str) -> list[str]:
    try:
        items = json.loads(messages_json)
    except ValueError:
        return [messages_json]
    lines: list[str] = []
    for item in items:
        role = item.get("role", "user")
        content = str(item.get("content", ""))
        lines.append(f"[{role}]")
        lines.extend(content.splitlines())
        lines.append("")
    return lines


def compare_versions(v_from: PromptVersion, v_to: PromptVersion) -> dict[str, Any]:
    """Compute a unified message diff and metadata delta between two prompt versions."""
    diff_lines = list(
        difflib.unified_diff(
            _format_messages_for_diff(v_from.messages),
            _format_messages_for_diff(v_to.messages),
            fromfile=f"v{v_from.version_number}",
            tofile=f"v{v_to.version_number}",
            lineterm="",
        )
    )
    metadata_changes: dict[str, dict[str, Any]] = {}
    for field in ("variable_schema", "model_preferences", "generation_config", "response_format"):
        old_raw = getattr(v_from, field)
        new_raw = getattr(v_to, field)
        if old_raw != new_raw:
            metadata_changes[field] = {
                "from": json.loads(old_raw) if old_raw is not None else None,
                "to": json.loads(new_raw) if new_raw is not None else None,
            }

    return {
        "prompt_id": v_from.prompt_id,
        "from_version_id": v_from.id,
        "from_version_number": v_from.version_number,
        "to_version_id": v_to.id,
        "to_version_number": v_to.version_number,
        "content_changed": v_from.content_hash != v_to.content_hash,
        "unified_diff": "\n".join(diff_lines),
        "metadata_changes": metadata_changes,
    }
