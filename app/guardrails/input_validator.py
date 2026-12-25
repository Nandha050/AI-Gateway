from __future__ import annotations

from app.core.errors import GuardrailViolationError
from app.schemas.chat import ChatCompletionRequest
from app.services.tool_call_service import ToolCallService


class InputValidator:
    """Validates message structure, input size limits, and tool schemas before provider calls."""

    def __init__(
        self,
        *,
        max_input_chars: int = 100_000,
        tool_call_service: ToolCallService | None = None,
    ) -> None:
        self._max_input_chars = max_input_chars
        self._tool_call_service = tool_call_service or ToolCallService()

    def validate(self, request: ChatCompletionRequest) -> None:
        if not request.messages:
            raise GuardrailViolationError(
                "Request must contain at least one message.",
                code="invalid_input",
                rule="input_messages_nonempty",
            )

        total_chars = 0
        for idx, msg in enumerate(request.messages):
            if msg.content is not None and not isinstance(msg.content, str):
                raise GuardrailViolationError(
                    f"Message at index {idx} must have string or null content.",
                    code="invalid_input",
                    rule="input_content_type",
                )
            if msg.content:
                total_chars += len(msg.content)

            if msg.role == "tool" and not msg.tool_call_id:
                raise GuardrailViolationError(
                    "Messages with role 'tool' must include tool_call_id.",
                    code="invalid_input",
                    rule="tool_message_call_id",
                )

        if total_chars > self._max_input_chars:
            raise GuardrailViolationError(
                f"Input exceeds maximum allowed length of {self._max_input_chars} characters.",
                code="input_too_large",
                rule="input_max_chars",
            )

        if request.tools:
            self._tool_call_service.validate_tool_definitions(request.tools)

        if (
            request.response_format is not None
            and request.response_format.type == "json_schema"
            and request.response_format.json_schema is None
        ):
            raise GuardrailViolationError(
                "response_format.json_schema is required when type is 'json_schema'.",
                code="invalid_response_format",
                rule="response_format_schema_required",
            )
