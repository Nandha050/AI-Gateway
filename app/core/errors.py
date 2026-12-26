from __future__ import annotations

from typing import Any

from fastapi import status


class GatewayError(Exception):
    """Base application error rendered as an OpenAI-compatible error payload."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_type: str = "server_error",
        code: str | None = None,
        param: str | None = None,
        headers: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.param = param
        self.headers = headers or {}
        self.extra = extra or {}

    def to_payload(self) -> dict[str, Any]:
        error_body: dict[str, Any] = {
            "message": self.message,
            "type": self.error_type,
            "param": self.param,
            "code": self.code,
        }
        if self.extra:
            error_body.update(self.extra)
        return {"error": error_body}


class AuthenticationError(GatewayError):
    def __init__(
        self,
        message: str = "Invalid or missing API key.",
        *,
        code: str = "invalid_api_key",
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code=code,
        )


class ConflictError(GatewayError):
    def __init__(self, message: str, *, code: str = "conflict") -> None:
        super().__init__(
            message,
            status_code=status.HTTP_409_CONFLICT,
            error_type="invalid_request_error",
            code=code,
        )


class NotFoundError(GatewayError):
    def __init__(self, message: str, *, code: str = "not_found") -> None:
        super().__init__(
            message,
            status_code=status.HTTP_404_NOT_FOUND,
            error_type="invalid_request_error",
            code=code,
        )


class UnsupportedModelError(GatewayError):
    def __init__(self, model: str) -> None:
        super().__init__(
            f"The model '{model}' is not supported by this gateway.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_type="invalid_request_error",
            code="model_not_found",
            param="model",
        )


class ProviderError(GatewayError):
    """Normalized error raised by LLM provider adapters."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int = status.HTTP_502_BAD_GATEWAY,
        error_type: str = "provider_error",
        code: str | None = "provider_error",
        retry_after: float | None = None,
        is_chaos: bool = False,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_type=error_type,
            code=code,
        )
        self.provider = provider
        self.retry_after = retry_after
        self.is_chaos = is_chaos


class ChaosFailureError(ProviderError):
    """Simulated provider failure triggered by X-Tomato-Chaos header."""

    def __init__(self, provider: str) -> None:
        super().__init__(
            f"Simulated chaos failure for provider '{provider}'.",
            provider=provider,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_type="chaos_error",
            code="chaos_forced_failure",
            is_chaos=True,
        )


class CircuitOpenError(ProviderError):
    """Raised when a provider's circuit breaker is open."""

    def __init__(self, provider: str) -> None:
        super().__init__(
            f"Circuit breaker is open for provider '{provider}'.",
            provider=provider,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_type="service_unavailable",
            code="circuit_open",
        )


class NoEligibleProviderError(GatewayError):
    """Raised when routing finds no healthy, capable provider for a request."""

    def __init__(self, message: str = "No eligible provider is currently available.") -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_type="service_unavailable",
            code="no_eligible_provider",
        )


class ToolValidationError(GatewayError):
    """Raised when tool definitions or provider-returned tool arguments are invalid."""

    def __init__(self, message: str, *, param: str | None = "tools") -> None:
        super().__init__(
            message,
            status_code=status.HTTP_400_BAD_REQUEST,
            error_type="invalid_request_error",
            code="invalid_tool_arguments",
            param=param,
        )


class RateLimitExceededError(GatewayError):
    """HTTP 429 returned when an API key exceeds its per-minute request limit."""

    def __init__(
        self,
        *,
        limit: int,
        retry_after: int,
        reset_timestamp: int,
    ) -> None:
        super().__init__(
            f"Rate limit exceeded. Your API key allows {limit} requests per minute.",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_type="rate_limit_error",
            code="rate_limit_exceeded",
            headers={
                "Retry-After": str(max(1, retry_after)),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_timestamp),
            },
        )


class BudgetExceededError(GatewayError):
    """HTTP 429 returned when a team's budget is exhausted or cannot cover reservation."""

    def __init__(
        self,
        message: str = "Your team's monthly budget has been exhausted.",
        *,
        code: str = "team_budget_exceeded",
        budget_info: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_type="budget_exceeded",
            code=code,
            extra={"budget": budget_info} if budget_info else None,
        )


class GuardrailViolationError(GatewayError):
    """Raised when input or output guardrails block a request or response."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "guardrail_violation",
        rule: str | None = None,
        status_code: int = status.HTTP_400_BAD_REQUEST,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_type="guardrail_violation",
            code=code,
            extra={"rule": rule} if rule else None,
        )


class ForbiddenError(GatewayError):
    """HTTP 403 raised when an API key lacks role permission for an action."""

    def __init__(
        self,
        message: str = "You do not have permission to perform this action.",
        *,
        code: str = "forbidden",
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_403_FORBIDDEN,
            error_type="permission_error",
            code=code,
        )


class PromptValidationError(GatewayError):
    """HTTP 400 raised for invalid prompt templates, variables, or immutable edits."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "prompt_validation_error",
        param: str | None = None,
        status_code: int = status.HTTP_400_BAD_REQUEST,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_type="invalid_request_error",
            code=code,
            param=param,
        )


class EvaluationValidationError(GatewayError):
    """HTTP 400 raised for invalid dataset imports, evaluation configs, or scorer options."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "evaluation_validation_error",
        param: str | None = None,
        status_code: int = status.HTTP_400_BAD_REQUEST,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_type="invalid_request_error",
            code=code,
            param=param,
        )
