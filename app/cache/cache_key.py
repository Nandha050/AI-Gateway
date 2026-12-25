from __future__ import annotations

import hashlib
import json
import uuid

from app.schemas.chat import ChatCompletionRequest


def extract_query_text(request: ChatCompletionRequest) -> str:
    """Return canonical text to embed for semantic similarity matching.

    For multi-turn conversations, prior context is already hashed into the
    request fingerprint so semantically matching only occurs within matching
    conversation contexts.
    """
    user_messages = [
        (msg.content or "").strip()
        for msg in request.messages
        if msg.role == "user" and (msg.content or "").strip()
    ]
    if user_messages:
        return user_messages[-1]
    return "\n".join(
        (msg.content or "").strip()
        for msg in request.messages
        if (msg.content or "").strip()
    )


def compute_generation_config(request: ChatCompletionRequest) -> dict[str, object]:
    """Extract generation settings that affect output compatibility."""
    return {
        "model": request.model.strip().lower(),
        "temperature": request.temperature,
        "max_tokens": request.max_tokens,
        "stop": request.stop,
        "response_format": (
            request.response_format.model_dump(by_alias=True, exclude_none=True)
            if request.response_format is not None
            else None
        ),
        "tools": (
            [tool.model_dump(exclude_none=True) for tool in request.tools]
            if request.tools
            else None
        ),
        "tool_choice": (
            request.tool_choice
            if isinstance(request.tool_choice, str) or request.tool_choice is None
            else request.tool_choice.model_dump(exclude_none=True)
        ),
    }


def compute_request_fingerprint(
    *,
    team_id: uuid.UUID,
    request: ChatCompletionRequest,
    policy_version: str = "default",
) -> str:
    """Build deterministic SHA-256 compatibility fingerprint for safe cache lookups.

    Includes team ID, system messages, prior conversation messages (everything
    before the final user turn), generation parameters, response format, tools,
    and policy version so incompatible requests never collide.
    """
    last_user_idx = -1
    for idx, msg in enumerate(request.messages):
        if msg.role == "user":
            last_user_idx = idx

    system_messages = [
        msg.content or "" for msg in request.messages if msg.role == "system"
    ]
    prior_context = [
        msg.model_dump(exclude_none=True)
        for idx, msg in enumerate(request.messages)
        if idx != last_user_idx and msg.role != "system"
    ]

    envelope = {
        "team_id": str(team_id),
        "policy_version": policy_version,
        "system_messages": system_messages,
        "prior_context": prior_context,
        "generation": compute_generation_config(request),
    }
    serialized = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
