from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from app.core.errors import ToolValidationError
from app.schemas.chat import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ToolCall,
    ToolDefinition,
)


class ToolCallService:
    """Validates tool definitions and provider-returned tool call arguments.

    The gateway never executes tools/functions on the server; it strictly
    validates schemas and returns normalized tool calls to the client.
    """

    def validate_tool_definitions(self, tools: list[ToolDefinition] | None) -> None:
        """Ensure declared tool names are unique and JSON schemas are valid."""
        if not tools:
            return
        seen: set[str] = set()
        for tool in tools:
            name = tool.function.name.strip()
            if name in seen:
                raise ToolValidationError(
                    f"Duplicate tool function name '{name}'.",
                    param="tools",
                )
            seen.add(name)
            params = tool.function.parameters
            if params is not None:
                if not isinstance(params, dict):
                    raise ToolValidationError(
                        f"Parameters for tool '{name}' must be a JSON Schema object.",
                        param="tools",
                    )
                try:
                    Draft202012Validator.check_schema(params)
                except SchemaError as exc:
                    raise ToolValidationError(
                        f"Invalid JSON Schema for tool '{name}': {exc.message}",
                        param="tools",
                    ) from exc

    def validate_tool_calls(
        self,
        tool_calls: list[ToolCall],
        tools: list[ToolDefinition] | None,
    ) -> None:
        """Validate tool call function names and JSON arguments against schemas."""
        if not tool_calls:
            return

        by_name: dict[str, dict[str, Any] | None] = {
            tool.function.name: tool.function.parameters for tool in (tools or [])
        }

        for call in tool_calls:
            fn_name = call.function.name
            if by_name and fn_name not in by_name:
                raise ToolValidationError(
                    f"Model returned unknown tool function '{fn_name}'.",
                    param="tool_calls",
                )

            try:
                parsed_args = json.loads(call.function.arguments or "{}")
            except ValueError as exc:
                raise ToolValidationError(
                    f"Invalid JSON arguments for tool '{fn_name}': {exc}",
                    param="tool_calls",
                ) from exc

            schema = by_name.get(fn_name)
            if schema is not None:
                validator = Draft202012Validator(schema)
                try:
                    validator.validate(parsed_args)
                except ValidationError as exc:
                    raise ToolValidationError(
                        f"Arguments for tool '{fn_name}' failed schema validation: {exc.message}",
                        param="tool_calls",
                    ) from exc

    def validate_response(
        self,
        request: ChatCompletionRequest,
        response: ChatCompletionResponse,
    ) -> None:
        """Validate all tool calls contained in a non-streaming response."""
        if not request.tools:
            return
        for choice in response.choices:
            if choice.message.tool_calls:
                self.validate_tool_calls(choice.message.tool_calls, request.tools)
