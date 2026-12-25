from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import status

from app.core.config import Settings
from app.core.errors import ProviderError
from app.providers.base import BaseLLMProvider, ProviderMetadata, parse_retry_after
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionChunkChoice,
    ChatCompletionDelta,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    ToolCall,
    ToolCallDelta,
    ToolCallFunction,
    ToolCallFunctionDelta,
    UsageInfo,
)
from app.utils.ids import new_completion_id

logger = logging.getLogger(__name__)


class GroqProvider(BaseLLMProvider):
    """Real async adapter for Groq's official OpenAI-compatible Chat Completions API.

    Both GROQ_API_KEY and GROQ_MODEL must be supplied via environment variables;
    no API keys or model identifiers are hardcoded here.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.groq_api_key.strip()
        self._default_model = settings.groq_model.strip()
        self._base_url = settings.groq_base_url.rstrip("/")
        self._timeout = httpx.Timeout(settings.request_timeout_seconds)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=self._timeout)

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name="groq", default_model=self._default_model)

    def supports_model(self, model: str) -> bool:
        if not self._default_model:
            return False
        return model.strip().lower() == self._default_model.lower()

    def is_configured(self) -> bool:
        return bool(self._api_key and self._default_model)

    def _ensure_configured(self) -> None:
        if not self._api_key or not self._default_model:
            raise ProviderError(
                "Groq provider is not configured (GROQ_API_KEY and GROQ_MODEL are required).",
                provider="groq",
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                error_type="configuration_error",
                code="provider_not_configured",
            )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    def _build_payload(
        self,
        request: ChatCompletionRequest,
        *,
        stream: bool,
    ) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            item: dict[str, Any] = {"role": message.role}
            if message.content is not None:
                item["content"] = message.content
            elif message.tool_calls:
                item["content"] = None
            else:
                item["content"] = ""
            if message.tool_calls:
                item["tool_calls"] = [tc.model_dump(exclude_none=True) for tc in message.tool_calls]
            if message.tool_call_id:
                item["tool_call_id"] = message.tool_call_id
            if message.name:
                item["name"] = message.name
            messages.append(item)

        payload: dict[str, Any] = {
            "model": request.model,
            "messages": messages,
            "stream": stream,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.stop is not None:
            payload["stop"] = request.stop
        if request.tools:
            payload["tools"] = [tool.model_dump(exclude_none=True) for tool in request.tools]
        if request.tool_choice is not None:
            payload["tool_choice"] = (
                request.tool_choice
                if isinstance(request.tool_choice, str)
                else request.tool_choice.model_dump(exclude_none=True)
            )
        if request.response_format is not None and request.response_format.type != "text":
            payload["response_format"] = request.response_format.model_dump(
                by_alias=True, exclude_none=True
            )
        if stream:
            payload["stream_options"] = {"include_usage": True}
        return payload

    def _normalize_http_error(self, response: httpx.Response, body: bytes) -> ProviderError:
        message = f"Groq API returned HTTP {response.status_code}."
        code = "groq_error"
        error_type = "provider_error"
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
            err = data.get("error")
            if isinstance(err, dict):
                message = str(err.get("message") or message)
                code = str(err.get("code") or code)
                error_type = str(err.get("type") or error_type)
        except (ValueError, TypeError):
            pass

        if response.status_code in (401, 403):
            mapped_status = status.HTTP_502_BAD_GATEWAY
            error_type = "provider_authentication_error"
            code = "provider_auth_failed"
        elif response.status_code == 429:
            mapped_status = status.HTTP_429_TOO_MANY_REQUESTS
            error_type = "rate_limit_error"
            code = "provider_rate_limit"
        elif response.status_code == 400:
            mapped_status = status.HTTP_400_BAD_REQUEST
            error_type = "invalid_request_error"
        elif response.status_code == 404:
            mapped_status = status.HTTP_404_NOT_FOUND
            error_type = "invalid_request_error"
        else:
            mapped_status = status.HTTP_502_BAD_GATEWAY

        return ProviderError(
            message,
            provider="groq",
            status_code=mapped_status,
            error_type=error_type,
            code=code,
            retry_after=parse_retry_after(response.headers.get("Retry-After")),
        )

    @staticmethod
    def _extract_usage(raw_usage: dict[str, Any] | None) -> UsageInfo:
        if not isinstance(raw_usage, dict):
            return UsageInfo()
        prompt_tokens = int(raw_usage.get("prompt_tokens") or 0)
        completion_tokens = int(raw_usage.get("completion_tokens") or 0)
        total_tokens = int(raw_usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        return UsageInfo(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )

    def _parse_completion(
        self,
        data: dict[str, Any],
        fallback_model: str,
    ) -> ChatCompletionResponse:
        choices: list[ChatCompletionChoice] = []
        for idx, item in enumerate(data.get("choices") or []):
            msg = item.get("message") or {}
            raw_tool_calls = msg.get("tool_calls") or []
            parsed_tool_calls = [
                ToolCall(
                    id=str(tc.get("id") or f"call_{idx}_{tc_idx}"),
                    type="function",
                    function=ToolCallFunction(
                        name=str((tc.get("function") or {}).get("name") or ""),
                        arguments=str((tc.get("function") or {}).get("arguments") or "{}"),
                    ),
                )
                for tc_idx, tc in enumerate(raw_tool_calls)
            ] or None
            content = msg.get("content")
            if content is None and not parsed_tool_calls:
                content = ""
            finish_reason = item.get("finish_reason") or (
                "tool_calls" if parsed_tool_calls else "stop"
            )
            choices.append(
                ChatCompletionChoice(
                    index=int(item.get("index", idx)),
                    message=ChatCompletionResponseMessage(
                        role="assistant",
                        content=content,
                        tool_calls=parsed_tool_calls,
                    ),
                    finish_reason=finish_reason,
                )
            )
        if not choices:
            choices.append(
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(role="assistant", content=""),
                    finish_reason="stop",
                )
            )
        return ChatCompletionResponse(
            id=str(data.get("id") or new_completion_id()),
            created=int(data.get("created") or time.time()),
            model=str(data.get("model") or fallback_model),
            choices=choices,
            usage=self._extract_usage(data.get("usage")),
        )

    def _parse_chunk(
        self,
        data: dict[str, Any],
        fallback_id: str,
        fallback_model: str,
    ) -> ChatCompletionChunk:
        choices: list[ChatCompletionChunkChoice] = []
        for idx, item in enumerate(data.get("choices") or []):
            raw_delta = item.get("delta") or {}
            delta_role = raw_delta.get("role")
            role = "assistant" if delta_role == "assistant" else None
            content = raw_delta.get("content")
            raw_tc_deltas = raw_delta.get("tool_calls") or []
            tc_deltas = [
                ToolCallDelta(
                    index=int(tc.get("index", tc_idx)),
                    id=tc.get("id"),
                    type="function" if tc.get("type") == "function" else None,
                    function=(
                        ToolCallFunctionDelta(
                            name=(tc.get("function") or {}).get("name"),
                            arguments=(tc.get("function") or {}).get("arguments"),
                        )
                        if isinstance(tc.get("function"), dict)
                        else None
                    ),
                )
                for tc_idx, tc in enumerate(raw_tc_deltas)
            ] or None
            choices.append(
                ChatCompletionChunkChoice(
                    index=int(item.get("index", idx)),
                    delta=ChatCompletionDelta(
                        role=role,
                        content=content,
                        tool_calls=tc_deltas,
                    ),
                    finish_reason=item.get("finish_reason"),
                )
            )
        raw_usage = data.get("usage")
        if not isinstance(raw_usage, dict):
            x_groq = data.get("x_groq")
            if isinstance(x_groq, dict) and isinstance(x_groq.get("usage"), dict):
                raw_usage = x_groq["usage"]
        usage = self._extract_usage(raw_usage) if isinstance(raw_usage, dict) else None
        return ChatCompletionChunk(
            id=str(data.get("id") or fallback_id),
            created=int(data.get("created") or time.time()),
            model=str(data.get("model") or fallback_model),
            choices=choices,
            usage=usage,
        )

    async def chat_completion(
        self,
        request: ChatCompletionRequest,
    ) -> ChatCompletionResponse:
        self._ensure_configured()
        url = f"{self._base_url}/chat/completions"
        payload = self._build_payload(request, stream=False)

        try:
            response = await self._client.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=self._timeout,
            )
        except httpx.TimeoutException as exc:
            logger.warning("Groq request timed out for model=%s", request.model)
            raise ProviderError(
                "Request to Groq timed out.",
                provider="groq",
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                error_type="timeout_error",
                code="provider_timeout",
            ) from exc
        except httpx.HTTPError as exc:
            logger.error("Groq network error: %s", exc)
            raise ProviderError(
                "Failed to connect to Groq API.",
                provider="groq",
                status_code=status.HTTP_502_BAD_GATEWAY,
                error_type="provider_connection_error",
                code="provider_unreachable",
            ) from exc

        if response.status_code >= 400:
            raise self._normalize_http_error(response, response.content)

        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError(
                "Groq API returned an invalid JSON response.",
                provider="groq",
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="invalid_provider_response",
            ) from exc

        return self._parse_completion(data, fallback_model=request.model)

    async def stream_chat_completion(
        self,
        request: ChatCompletionRequest,
    ) -> AsyncIterator[ChatCompletionChunk]:
        self._ensure_configured()
        url = f"{self._base_url}/chat/completions"
        payload = self._build_payload(request, stream=True)
        http_request = self._client.build_request(
            "POST",
            url,
            headers=self._headers(),
            json=payload,
            timeout=self._timeout,
        )

        try:
            response = await self._client.send(http_request, stream=True)
        except httpx.TimeoutException as exc:
            logger.warning("Groq stream timed out for model=%s", request.model)
            raise ProviderError(
                "Streaming request to Groq timed out.",
                provider="groq",
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                error_type="timeout_error",
                code="provider_timeout",
            ) from exc
        except httpx.HTTPError as exc:
            logger.error("Groq stream connection error: %s", exc)
            raise ProviderError(
                "Failed to connect to Groq streaming API.",
                provider="groq",
                status_code=status.HTTP_502_BAD_GATEWAY,
                error_type="provider_connection_error",
                code="provider_unreachable",
            ) from exc

        if response.status_code >= 400:
            body = await response.aread()
            await response.aclose()
            raise self._normalize_http_error(response, body)

        stream_id = new_completion_id()

        async def _iter_chunks() -> AsyncIterator[ChatCompletionChunk]:
            try:
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    if raw == "[DONE]":
                        break
                    try:
                        data = json.loads(raw)
                    except ValueError as exc:
                        raise ProviderError(
                            "Received malformed JSON chunk from Groq stream.",
                            provider="groq",
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            code="invalid_stream_chunk",
                        ) from exc
                    if isinstance(data, dict) and "error" in data:
                        err = data["error"]
                        msg = (
                            err.get("message", "Groq stream error.")
                            if isinstance(err, dict)
                            else str(err)
                        )
                        raise ProviderError(
                            msg,
                            provider="groq",
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            code="provider_stream_error",
                        )
                    yield self._parse_chunk(data, stream_id, request.model)
            except httpx.TimeoutException as exc:
                raise ProviderError(
                    "Groq stream timed out mid-response.",
                    provider="groq",
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    error_type="timeout_error",
                    code="provider_timeout",
                ) from exc
            except httpx.HTTPError as exc:
                raise ProviderError(
                    "Connection lost while streaming from Groq.",
                    provider="groq",
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="provider_stream_interrupted",
                ) from exc
            finally:
                await response.aclose()

        return _iter_chunks()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
