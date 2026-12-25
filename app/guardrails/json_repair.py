from __future__ import annotations

import json

from app.schemas.chat import ChatCompletionRequest, ChatMessage


def build_json_repair_request(
    original_request: ChatCompletionRequest,
    *,
    invalid_output: str,
    validation_error: str,
) -> ChatCompletionRequest:
    """Construct a single internal JSON repair request without exposing repair prompts."""
    schema_hint = ""
    if (
        original_request.response_format is not None
        and original_request.response_format.type == "json_schema"
        and original_request.response_format.json_schema is not None
    ):
        schema_hint = (
            "\nRequired JSON Schema:\n"
            + json.dumps(original_request.response_format.json_schema.schema_def)
        )

    repair_messages = [
        ChatMessage(
            role="system",
            content=(
                "You are a strict JSON formatter. Return ONLY valid JSON matching the "
                "required schema, with no markdown fences or extra commentary."
            ),
        ),
        *original_request.messages,
        ChatMessage(role="assistant", content=invalid_output),
        ChatMessage(
            role="user",
            content=(
                f"The previous output was invalid ({validation_error}). "
                f"Fix it and return only valid JSON.{schema_hint}"
            ),
        ),
    ]

    return original_request.model_copy(
        update={
            "messages": repair_messages,
            "temperature": 0.0,
            "stream": False,
        }
    )
