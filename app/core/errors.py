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
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.param = param

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": {
                "message": self.message,
                "type": self.error_type,
                "param": self.param,
                "code": self.code,
            }
        }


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
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_type=error_type,
            code=code,
        )
        self.provider = provider
