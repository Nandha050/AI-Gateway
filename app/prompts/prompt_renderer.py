from __future__ import annotations

import json
import re
from typing import Any

from app.core.errors import PromptValidationError
from app.schemas.chat import ChatMessage
from app.schemas.prompts import PromptMessageTemplate, PromptVariableDef

# Strict safe placeholder: {{ variable_name }} only. No eval, no attribute traversal, no filters.
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_FORBIDDEN_SYNTAX_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\{%[\s\S]*?%\}"), "Block tags '{% ... %}' are not allowed in prompt templates."),
    (re.compile(r"\{#[\s\S]*?#\}"), "Template comments '{# ... #}' are not allowed."),
    (re.compile(r"\$\{[^}]*\}"), "Shell/expression syntax '${...}' is not allowed in prompt templates."),
)


def validate_template_syntax(template: str) -> set[str]:
    """Validate template uses only safe {{ var_name }} placeholders and return variable names."""
    for pattern, reason in _FORBIDDEN_SYNTAX_PATTERNS:
        if pattern.search(template):
            raise PromptValidationError(reason, code="unsupported_template_syntax", param="messages")

    # Reject any {{ ... }} that does not match a plain identifier placeholder.
    stripped = _PLACEHOLDER_RE.sub("", template)
    if "{{" in stripped or "}}" in stripped:
        raise PromptValidationError(
            "Unsupported or malformed template expression. Only {{variable_name}} placeholders are allowed.",
            code="unsupported_template_syntax",
            param="messages",
        )

    return {m.group(1) for m in _PLACEHOLDER_RE.finditer(template)}


def _validate_value_type(name: str, value: Any, expected_type: str) -> None:
    if expected_type == "string":
        if not isinstance(value, str):
            raise PromptValidationError(
                f"Variable '{name}' must be a string.",
                code="invalid_variable_type",
                param=f"variables.{name}",
            )
    elif expected_type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise PromptValidationError(
                f"Variable '{name}' must be an integer.",
                code="invalid_variable_type",
                param=f"variables.{name}",
            )
    elif expected_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PromptValidationError(
                f"Variable '{name}' must be a number.",
                code="invalid_variable_type",
                param=f"variables.{name}",
            )
    elif expected_type == "boolean":
        if not isinstance(value, bool):
            raise PromptValidationError(
                f"Variable '{name}' must be a boolean.",
                code="invalid_variable_type",
                param=f"variables.{name}",
            )
    elif expected_type == "array":
        if not isinstance(value, list):
            raise PromptValidationError(
                f"Variable '{name}' must be an array.",
                code="invalid_variable_type",
                param=f"variables.{name}",
            )
    elif expected_type == "object":
        if not isinstance(value, dict):
            raise PromptValidationError(
                f"Variable '{name}' must be an object.",
                code="invalid_variable_type",
                param=f"variables.{name}",
            )


def _format_value(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def resolve_variables(
    *,
    referenced_names: set[str],
    variable_schema: list[PromptVariableDef],
    supplied_variables: dict[str, Any],
) -> dict[str, str]:
    """Validate required variables, apply defaults, type-check, and stringify safely."""
    schema_by_name = {v.name: v for v in variable_schema}
    all_names = referenced_names | set(schema_by_name.keys())
    resolved: dict[str, str] = {}

    for name in sorted(all_names):
        spec = schema_by_name.get(name)
        if name in supplied_variables and supplied_variables[name] is not None:
            val = supplied_variables[name]
        elif spec is not None and spec.default is not None:
            val = spec.default
        elif spec is not None and not spec.required:
            # Optional variable with no default: skip substitution error by leaving empty string
            resolved[name] = ""
            continue
        else:
            raise PromptValidationError(
                f"Missing required prompt variable: '{name}'.",
                code="missing_prompt_variable",
                param=f"variables.{name}",
            )

        if spec is not None:
            _validate_value_type(name, val, spec.type)
        resolved[name] = _format_value(val)

    return resolved


def render_prompt_messages(
    *,
    templates: list[PromptMessageTemplate],
    variable_schema: list[PromptVariableDef],
    variables: dict[str, Any],
) -> list[ChatMessage]:
    """Safely render templates into OpenAI-compatible ChatMessage instances.

    Values are substituted in a single regex pass so variable values containing
    '{{other_var}}' are treated strictly as literal data (never recursively expanded).
    """
    referenced: set[str] = set()
    for tpl in templates:
        referenced.update(validate_template_syntax(tpl.content))

    resolved = resolve_variables(
        referenced_names=referenced,
        variable_schema=variable_schema,
        supplied_variables=variables,
    )

    rendered: list[ChatMessage] = []
    for tpl in templates:
        text = _PLACEHOLDER_RE.sub(lambda m: resolved[m.group(1)], tpl.content)
        role = "system" if tpl.role == "developer" else tpl.role
        rendered.append(ChatMessage(role=role, content=text))
    return rendered
