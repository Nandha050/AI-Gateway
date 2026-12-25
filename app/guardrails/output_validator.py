from __future__ import annotations

import json
from dataclasses import dataclass

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse
from app.services.tool_call_service import ToolCallService


@dataclass(frozen=True)
class OutputCheckResult:
    valid: bool
    needs_json_repair: bool = False
    rule_identifier: str | None = None
    reason: str | None = None


class OutputValidator:
    """Validates provider responses: non-empty check, JSON/Schema, and tool-call args."""

    def __init__(self, tool_call_service: ToolCallService | None = None) -> None:
        self._tool_call_service = tool_call_service or ToolCallService()

    def validate(
        self,
        request: ChatCompletionRequest,
        response: ChatCompletionResponse,
    ) -> OutputCheckResult:
        if not response.choices:
            return OutputCheckResult(
                valid=False,
                rule_identifier="output_empty_choices",
                reason="Provider returned no completion choices.",
            )

        choice = response.choices[0]
        msg = choice.message

        # Preserve Phase 2 tool-call validation (never execute tools server-side).
        if msg.tool_calls:
            if request.tools:
                self._tool_call_service.validate_tool_calls(msg.tool_calls, request.tools)
            return OutputCheckResult(valid=True)

        content = (msg.content or "").strip()
        if not content:
            return OutputCheckResult(
                valid=False,
                rule_identifier="output_empty_content",
                reason="Provider returned an empty response.",
            )

        rf = request.response_format
        if rf is None or rf.type == "text":
            return OutputCheckResult(valid=True)

        try:
            parsed = json.loads(content)
        except ValueError as exc:
            return OutputCheckResult(
                valid=False,
                needs_json_repair=True,
                rule_identifier="output_invalid_json",
                reason=f"Response is not valid JSON: {exc}",
            )

        if rf.type == "json_schema" and rf.json_schema is not None:
            validator = Draft202012Validator(rf.json_schema.schema_def)
            try:
                validator.validate(parsed)
            except ValidationError as exc:
                return OutputCheckResult(
                    valid=False,
                    needs_json_repair=True,
                    rule_identifier="output_schema_mismatch",
                    reason=f"JSON output failed schema validation: {exc.message}",
                )

        return OutputCheckResult(valid=True)
