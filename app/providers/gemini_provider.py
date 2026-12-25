from __future__ import annotations

import json
import logging
import time
import uuid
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

_FINISH_REASON_MAP = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "BLOCKLIST": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "SPII": "content_filter",
}


class GeminiProvider(BaseLLMProvider):
    """Real async adapter for Google Gemini's Generative Language REST API."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.gemini_api_key.strip()
        self._default_model = settings.gemini_model.strip()
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._timeout = httpx.Timeout(settings.request_timeout_seconds)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=self._timeout)

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name="gemini", default_model=self._default_model)

    def supports_model(self, model: str) -> bool:
        normalized = model.strip().lower()
        return normalized == self._default_model.lower() or normalized.startswith(
            "gemini-"
        )

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def _ensure_configured(self) -> None:
        if not self._api_key:
            raise ProviderError(
                "Gemini provider is not configured (GEMINI_API_KEY is missing).",
                provider="gemini",
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                error_type="configuration_error",
                code="provider_not_configured",
            )

    def _headers(self) -> dict[str, str]:
        return {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
        }

    @classmethod
    def _sanitize_schema(cls, schema: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(schema, dict):
            return None
        unsupported = {"$schema", "additionalProperties", "$id", "title"}
        cleaned: dict[str, Any] = {}
        for key, value in schema.items():
            if key in unsupported:
                continue
            if key == "properties" and isinstance(value, dict):
                cleaned[key] = {
                    prop_name: cls._sanitize_schema(prop_schema) or prop_schema
                    for prop_name, prop_schema in value.items()
                }
            elif key == "items" and isinstance(value, dict):
                cleaned[key] = cls._sanitize_schema(value) or value
            else:
                cleaned[key] = value
        return cleaned

    def _build_payload(self, request: ChatCompletionRequest) -> dict[str, Any]:
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        call_id_to_name: dict[str, str] = {}

        for message in request.messages:
            if message.role == "system":
                if message.content:
                    system_parts.append(message.content)
            elif message.role == "assistant":
                parts: list[dict[str, Any]] = []
                if message.content:
                    parts.append({"text": message.content})
                for tc in message.tool_calls or []:
                    call_id_to_name[tc.id] = tc.function.name
                    try:
                        parsed_args = json.loads(tc.function.arguments or "{}")
                    except ValueError:
                        parsed_args = {}
                    parts.append(
                        {
                            "functionCall": {
                                "name": tc.function.name,
                                "args": parsed_args if isinstance(parsed_args, dict) else {},
                            }
                        }
                    )
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif message.role == "tool":
                fn_name = (
                    message.name
                    or (call_id_to_name.get(message.tool_call_id) if message.tool_call_id else None)
                    or "tool_response"
                )
                raw_content = message.content or ""
                try:
                    parsed_result = json.loads(raw_content)
                    response_obj = (
                        parsed_result
                        if isinstance(parsed_result, dict)
                        else {"result": parsed_result}
                    )
                except ValueError:
                    response_obj = {"result": raw_content}
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": fn_name,
                                    "response": response_obj,
                                }
                            }
                        ],
                    }
                )
            else:
                contents.append(
                    {"role": "user", "parts": [{"text": message.content or ""}]}
                )

        if not contents:
            contents.append({"role": "user", "parts": [{"text": ""}]})

        payload: dict[str, Any] = {"contents": contents}
        if system_parts:
            payload["systemInstruction"] = {
                "parts": [{"text": "\n\n".join(system_parts)}]
            }

        if request.tools:
            declarations: list[dict[str, Any]] = []
            for tool in request.tools:
                decl: dict[str, Any] = {"name": tool.function.name}
                if tool.function.description:
                    decl["description"] = tool.function.description
                sanitized_params = self._sanitize_schema(tool.function.parameters)
                if sanitized_params:
                    decl["parameters"] = sanitized_params
                declarations.append(decl)
            payload["tools"] = [{"functionDeclarations": declarations}]

        if request.tool_choice is not None:
            if request.tool_choice == "none":
                payload["toolConfig"] = {"functionCallingConfig": {"mode": "NONE"}}
            elif request.tool_choice == "required":
                payload["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
            elif request.tool_choice == "auto":
                payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
            else:
                payload["toolConfig"] = {
                    "functionCallingConfig": {
                        "mode": "ANY",
                        "allowedFunctionNames": [request.tool_choice.function.name],
                    }
                }

        generation_config: dict[str, Any] = {}
        if request.temperature is not None:
            generation_config["temperature"] = request.temperature
        if request.max_tokens is not None:
            generation_config["maxOutputTokens"] = request.max_tokens
        if request.stop is not None:
            generation_config["stopSequences"] = (
                [request.stop] if isinstance(request.stop, str) else list(request.stop)
            )
        if request.response_format is not None and request.response_format.type in (
            "json_object",
            "json_schema",
        ):
            generation_config["responseMimeType"] = "application/json"
        if generation_config:
            payload["generationConfig"] = generation_config

        return payload

    def _normalize_http_error(self, response: httpx.Response, body: bytes) -> ProviderError:
        message = f"Gemini API returned HTTP {response.status_code}."
        code = "gemini_error"
        error_type = "provider_error"
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
            err = data.get("error")
            if isinstance(err, dict):
                message = str(err.get("message") or message)
                code = str(err.get("status") or err.get("code") or code)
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
            provider="gemini",
            status_code=mapped_status,
            error_type=error_type,
            code=code,
            retry_after=parse_retry_after(response.headers.get("Retry-After")),
        )

    @staticmethod
    def _extract_text(candidate: dict[str, Any]) -> str:
        content = candidate.get("content") or {}
        parts = content.get("parts") or []
        return "".join(
            str(part.get("text"))
            for part in parts
            if isinstance(part, dict) and part.get("text") is not None
        )

    @staticmethod
    def _extract_tool_calls(candidate: dict[str, Any]) -> list[ToolCall] | None:
        content = candidate.get("content") or {}
        parts = content.get("parts") or []
        calls: list[ToolCall] = []
        for part in parts:
            if not isinstance(part, dict):
                continue
            fn_call = part.get("functionCall")
            if not isinstance(fn_call, dict):
                continue
            fn_name = str(fn_call.get("name") or "")
            raw_args = fn_call.get("args")
            args_json = json.dumps(raw_args if isinstance(raw_args, dict) else {})
            calls.append(
                ToolCall(
                    id=f"call_{uuid.uuid4().hex[:16]}",
                    type="function",
                    function=ToolCallFunction(name=fn_name, arguments=args_json),
                )
            )
        return calls or None

    @staticmethod
    def _map_finish_reason(raw_reason: str | None) -> str | None:
        if raw_reason is None:
            return None
        return _FINISH_REASON_MAP.get(raw_reason.upper(), "stop")

    @staticmethod
    def _extract_usage(raw_usage: dict[str, Any] | None) -> UsageInfo:
        if not isinstance(raw_usage, dict):
            return UsageInfo()
        prompt_tokens = int(raw_usage.get("promptTokenCount") or 0)
        completion_tokens = int(raw_usage.get("candidatesTokenCount") or 0)
        total_tokens = int(
            raw_usage.get("totalTokenCount") or (prompt_tokens + completion_tokens)
        )
        return UsageInfo(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )

    def _parse_completion(
        self,
        data: dict[str, Any],
        model: str,
    ) -> ChatCompletionResponse:
        choices: list[ChatCompletionChoice] = []
        for idx, candidate in enumerate(data.get("candidates") or []):
            text = self._extract_text(candidate)
            tool_calls = self._extract_tool_calls(candidate)
            finish_reason = (
                "tool_calls"
                if tool_calls
                else (self._map_finish_reason(candidate.get("finishReason")) or "stop")
            )
            content: str | None = text if text else (None if tool_calls else "")
            choices.append(
                ChatCompletionChoice(
                    index=int(candidate.get("index", idx)),
                    message=ChatCompletionResponseMessage(
                        role="assistant",
                        content=content,
                        tool_calls=tool_calls,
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
            id=new_completion_id(),
            created=int(time.time()),
            model=model,
            choices=choices,
            usage=self._extract_usage(data.get("usageMetadata")),
        )

    def _parse_stream_event(
        self,
        data: dict[str, Any],
        stream_id: str,
        model: str,
        created: int,
        sent_role: bool,
        tool_call_index_offset: int = 0,
    ) -> tuple[ChatCompletionChunk, bool, int]:
        choices: list[ChatCompletionChunkChoice] = []
        next_tc_index = tool_call_index_offset
        for idx, candidate in enumerate(data.get("candidates") or []):
            text = self._extract_text(candidate)
            tool_calls = self._extract_tool_calls(candidate)
            tc_deltas: list[ToolCallDelta] | None = None
            if tool_calls:
                tc_deltas = []
                for tc in tool_calls:
                    tc_deltas.append(
                        ToolCallDelta(
                            index=next_tc_index,
                            id=tc.id,
                            type="function",
                            function=ToolCallFunctionDelta(
                                name=tc.function.name,
                                arguments=tc.function.arguments,
                            ),
                        )
                    )
                    next_tc_index += 1
            finish_reason = (
                "tool_calls"
                if tool_calls
                else self._map_finish_reason(candidate.get("finishReason"))
            )
            delta_role = "assistant" if not sent_role else None
            if delta_role is not None:
                sent_role = True
            choices.append(
                ChatCompletionChunkChoice(
                    index=int(candidate.get("index", idx)),
                    delta=ChatCompletionDelta(
                        role=delta_role,  # type: ignore[arg-type]
                        content=text if text else None,
                        tool_calls=tc_deltas,
                    ),
                    finish_reason=finish_reason,
                )
            )
        raw_usage = data.get("usageMetadata")
        usage = self._extract_usage(raw_usage) if isinstance(raw_usage, dict) else None
        chunk = ChatCompletionChunk(
            id=stream_id,
            created=created,
            model=model,
            choices=choices,
            usage=usage,
        )
        return chunk, sent_role, next_tc_index

    async def chat_completion(
        self,
        request: ChatCompletionRequest,
    ) -> ChatCompletionResponse:
        self._ensure_configured()
        url = f"{self._base_url}/models/{request.model}:generateContent"
        payload = self._build_payload(request)

        try:
            response = await self._client.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=self._timeout,
            )
        except httpx.TimeoutException as exc:
            logger.warning("Gemini request timed out for model=%s", request.model)
            raise ProviderError(
                "Request to Gemini timed out.",
                provider="gemini",
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                error_type="timeout_error",
                code="provider_timeout",
            ) from exc
        except httpx.HTTPError as exc:
            logger.error("Gemini network error: %s", exc)
            raise ProviderError(
                "Failed to connect to Gemini API.",
                provider="gemini",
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
                "Gemini API returned an invalid JSON response.",
                provider="gemini",
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="invalid_provider_response",
            ) from exc

        return self._parse_completion(data, model=request.model)

    async def stream_chat_completion(
        self,
        request: ChatCompletionRequest,
    ) -> AsyncIterator[ChatCompletionChunk]:
        self._ensure_configured()
        url = f"{self._base_url}/models/{request.model}:streamGenerateContent"
        payload = self._build_payload(request)
        http_request = self._client.build_request(
            "POST",
            url,
            params={"alt": "sse"},
            headers=self._headers(),
            json=payload,
            timeout=self._timeout,
        )

        try:
            response = await self._client.send(http_request, stream=True)
        except httpx.TimeoutException as exc:
            logger.warning("Gemini stream timed out for model=%s", request.model)
            raise ProviderError(
                "Streaming request to Gemini timed out.",
                provider="gemini",
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                error_type="timeout_error",
                code="provider_timeout",
            ) from exc
        except httpx.HTTPError as exc:
            logger.error("Gemini stream connection error: %s", exc)
            raise ProviderError(
                "Failed to connect to Gemini streaming API.",
                provider="gemini",
                status_code=status.HTTP_502_BAD_GATEWAY,
                error_type="provider_connection_error",
                code="provider_unreachable",
            ) from exc

        if response.status_code >= 400:
            body = await response.aread()
            await response.aclose()
            raise self._normalize_http_error(response, body)

        stream_id = new_completion_id()
        created = int(time.time())

        async def _iter_chunks() -> AsyncIterator[ChatCompletionChunk]:
            sent_role = False
            tc_index_offset = 0
            try:
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        data = json.loads(raw)
                    except ValueError as exc:
                        raise ProviderError(
                            "Received malformed JSON chunk from Gemini stream.",
                            provider="gemini",
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            code="invalid_stream_chunk",
                        ) from exc
                    if isinstance(data, dict) and "error" in data:
                        err = data["error"]
                        msg = (
                            err.get("message", "Gemini stream error.")
                            if isinstance(err, dict)
                            else str(err)
                        )
                        raise ProviderError(
                            msg,
                            provider="gemini",
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            code="provider_stream_error",
                        )
                    chunk, sent_role, tc_index_offset = self._parse_stream_event(
                        data=data,
                        stream_id=stream_id,
                        model=request.model,
                        created=created,
                        sent_role=sent_role,
                        tool_call_index_offset=tc_index_offset,
                    )
                    if chunk.choices or chunk.usage is not None:
                        yield chunk
            except httpx.TimeoutException as exc:
                raise ProviderError(
                    "Gemini stream timed out mid-response.",
                    provider="gemini",
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    error_type="timeout_error",
                    code="provider_timeout",
                ) from exc
            except httpx.HTTPError as exc:
                raise ProviderError(
                    "Connection lost while streaming from Gemini.",
                    provider="gemini",
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="provider_stream_interrupted",
                ) from exc
            finally:
                await response.aclose()

        return _iter_chunks()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
