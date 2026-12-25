from __future__ import annotations

import uuid


def new_uuid() -> uuid.UUID:
    """Generate a random UUID4."""
    return uuid.uuid4()


def new_completion_id() -> str:
    """Generate an OpenAI-compatible chat completion identifier."""
    return f"chatcmpl-{uuid.uuid4().hex[:24]}"
