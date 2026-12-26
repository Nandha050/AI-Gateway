from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.core.errors import PromptValidationError
from app.prompts.prompt_renderer import validate_template_syntax
from app.schemas.prompts import PromptMessageTemplate, PromptVariableDef

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_VAR_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def slugify_prompt(value: str) -> str:
    slug = _SLUG_CLEAN_RE.sub("-", value.strip().lower()).strip("-")
    if not slug:
        raise PromptValidationError(
            "Prompt slug could not be derived; provide alphanumeric characters.",
            param="slug",
        )
    return slug[:128]


def validate_slug(slug: str) -> str:
    cleaned = slug.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9\-_]{0,126}[a-z0-9]?", cleaned):
        raise PromptValidationError(
            "Prompt slug must contain only lowercase letters, numbers, hyphens, or underscores.",
            param="slug",
        )
    return cleaned


def validate_version_definition(
    messages: list[PromptMessageTemplate],
    variable_schema: list[PromptVariableDef],
    response_format: dict[str, Any] | None = None,
) -> list[str]:
    """Validate message templates, variable definitions, and response_format."""
    if not messages:
        raise PromptValidationError(
            "Prompt version must include at least one message template.",
            param="messages",
        )

    seen_vars: set[str] = set()
    for var in variable_schema:
        if not _VAR_NAME_RE.match(var.name):
            raise PromptValidationError(
                f"Invalid variable name '{var.name}'.",
                param="variable_schema",
            )
        if var.name in seen_vars:
            raise PromptValidationError(
                f"Duplicate variable name '{var.name}' in variable_schema.",
                param="variable_schema",
            )
        seen_vars.add(var.name)

    referenced: set[str] = set()
    for idx, msg in enumerate(messages):
        if not msg.content.strip():
            raise PromptValidationError(
                f"Message template at index {idx} must not be empty.",
                param="messages",
            )
        names = validate_template_syntax(msg.content)
        referenced.update(names)

    if response_format is not None:
        rf_type = response_format.get("type", "text")
        if rf_type not in {"text", "json_object", "json_schema"}:
            raise PromptValidationError(
                f"Unsupported response_format.type '{rf_type}'.",
                param="response_format",
            )
        if rf_type == "json_schema" and not response_format.get("json_schema"):
            raise PromptValidationError(
                "response_format.json_schema is required when type is 'json_schema'.",
                param="response_format",
            )

    return sorted(referenced)


def compute_content_hash(
    *,
    messages: list[dict[str, Any]],
    variable_schema: list[dict[str, Any]],
    model_preferences: dict[str, Any],
    generation_config: dict[str, Any],
    response_format: dict[str, Any] | None,
) -> str:
    payload = {
        "messages": messages,
        "variable_schema": variable_schema,
        "model_preferences": model_preferences,
        "generation_config": generation_config,
        "response_format": response_format,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
