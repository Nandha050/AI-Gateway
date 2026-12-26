from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class RefundGatewayError(Exception):
    """Normalized error raised when Tomato Gateway returns an error or is unreachable."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        code: str = "gateway_error",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


@dataclass(frozen=True)
class GatewayCompletionResult:
    """Normalized payload and routing headers returned by Tomato Gateway."""

    body: dict[str, Any]
    request_id: str | None = None
    provider: str | None = None
    model: str | None = None
    strategy: str | None = None


class TomatoGatewayClient:
    """HTTP client communicating EXCLUSIVELY with Tomato AI Gateway.

    Never imports or calls OpenAI, Gemini, Groq, Claude, or any other provider SDK
    or endpoint directly. Every LLM round trip passes through POST /v1/chat/completions.
    """

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 60.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._timeout = httpx.Timeout(timeout_seconds)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=self._timeout)

    @property
    def base_url(self) -> str:
        return self._base_url

    async def chat_completion(
        self,
        *,
        api_key: str,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        strategy: str | None = None,
    ) -> GatewayCompletionResult:
        """Send an OpenAI-compatible request solely to Tomato Gateway."""
        if not api_key or not api_key.strip():
            raise RefundGatewayError(
                "No authorized Tomato Gateway API key is configured for the Refund Agent.",
                status_code=503,
                code="refund_agent_api_key_missing",
            )

        url = f"{self._base_url}/v1/chat/completions"
        headers: dict[str, str] = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json",
        }
        if strategy:
            headers["X-Tomato-Strategy"] = strategy

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"

        try:
            response = await self._client.post(
                url,
                headers=headers,
                json=payload,
                timeout=self._timeout,
            )
        except httpx.TimeoutException as exc:
            logger.warning("Refund agent call to Tomato Gateway timed out.")
            raise RefundGatewayError(
                "Tomato Gateway request timed out while processing the refund request.",
                status_code=504,
                code="gateway_timeout",
            ) from exc
        except httpx.HTTPError as exc:
            logger.error("Refund agent failed to reach Tomato Gateway: %s", type(exc).__name__)
            raise RefundGatewayError(
                "Tomato Gateway is currently unreachable.",
                status_code=502,
                code="gateway_unreachable",
            ) from exc

        if response.status_code >= 400:
            error_message = f"Tomato Gateway returned HTTP {response.status_code}."
            error_code = "gateway_error"
            try:
                err_payload = response.json()
                err = err_payload.get("error") if isinstance(err_payload, dict) else None
                if isinstance(err, dict):
                    error_message = str(err.get("message") or error_message)
                    error_code = str(err.get("code") or error_code)
            except ValueError:
                pass
            raise RefundGatewayError(
                error_message,
                status_code=response.status_code,
                code=error_code,
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise RefundGatewayError(
                "Tomato Gateway returned an invalid JSON response.",
                status_code=502,
                code="invalid_gateway_response",
            ) from exc

        return GatewayCompletionResult(
            body=body,
            request_id=response.headers.get("X-Tomato-Request-Id"),
            provider=response.headers.get("X-Tomato-Provider"),
            model=response.headers.get("X-Tomato-Model") or body.get("model"),
            strategy=response.headers.get("X-Tomato-Strategy"),
        )

    async def check_health(self) -> tuple[bool, str | None]:
        """Check whether Tomato Gateway /health is reachable without sending credentials."""
        try:
            response = await self._client.get(
                f"{self._base_url}/health",
                timeout=httpx.Timeout(3.0),
            )
            if response.status_code == 200:
                data = response.json()
                return True, str(data.get("status", "ok"))
            return False, f"http_{response.status_code}"
        except Exception:
            return False, "unreachable"

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
