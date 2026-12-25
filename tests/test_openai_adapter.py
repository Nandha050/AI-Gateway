"""Comprehensive mocked unit tests for the OpenAI provider adapter.

These tests use httpx.MockTransport and never call the live OpenAI API.
For optional live OpenAI verification, see tests/test_providers_integration.py.
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import ProviderError
from app.providers.openai_provider import OpenAIProvider
from app.schemas.chat import ChatCompletionRequest, ChatMessage


class AsyncSSEStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def _sample_request(*, stream: bool = False) -> ChatCompletionRequest:
    return ChatCompletionRequest(
        model="gpt-4o-mini",
        messages=[
            ChatMessage(role="system", content="Be concise."),
            ChatMessage(role="user", content="Say pong."),
        ],
        temperature=0.3,
        max_tokens=32,
        stream=stream,
    )


async def test_openai_mocked_successful_completion(test_settings: Settings) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-mock-001",
                "object": "chat.completion",
                "created": 1700000100,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "pong"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 11,
                    "completion_tokens": 1,
                    "total_tokens": 12,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    try:
        result = await provider.chat_completion(_sample_request())
    finally:
        await client.aclose()

    assert captured["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-test-openai-key"
    assert captured["body"]["model"] == "gpt-4o-mini"
    assert captured["body"]["stream"] is False
    assert result.id == "chatcmpl-mock-001"
    assert result.object == "chat.completion"
    assert result.choices[0].message.role == "assistant"
    assert result.choices[0].message.content == "pong"
    assert result.choices[0].finish_reason == "stop"


async def test_openai_mocked_authentication_failure(test_settings: Settings) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "error": {
                    "message": "Incorrect API key provided.",
                    "type": "invalid_request_error",
                    "code": "invalid_api_key",
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    try:
        with pytest.raises(ProviderError) as exc_info:
            await provider.chat_completion(_sample_request())
    finally:
        await client.aclose()

    err = exc_info.value
    assert err.provider == "openai"
    assert err.status_code == 502
    assert err.error_type == "provider_authentication_error"
    assert err.code == "provider_auth_failed"


async def test_openai_mocked_rate_limit_response(test_settings: Settings) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "error": {
                    "message": "Rate limit reached for requests.",
                    "type": "requests",
                    "code": "rate_limit_exceeded",
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    try:
        with pytest.raises(ProviderError) as exc_info:
            await provider.chat_completion(_sample_request())
    finally:
        await client.aclose()

    err = exc_info.value
    assert err.provider == "openai"
    assert err.status_code == 429
    assert err.error_type == "rate_limit_error"
    assert err.code == "provider_rate_limit"


@pytest.mark.parametrize("status_code", [500, 502, 503])
async def test_openai_mocked_server_error(
    test_settings: Settings,
    status_code: int,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            json={
                "error": {
                    "message": "The server had an error while processing your request.",
                    "type": "server_error",
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    try:
        with pytest.raises(ProviderError) as exc_info:
            await provider.chat_completion(_sample_request())
    finally:
        await client.aclose()

    err = exc_info.value
    assert err.provider == "openai"
    assert err.status_code == 502
    assert "server had an error" in err.message.lower()


async def test_openai_mocked_timeout(test_settings: Settings) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("upstream read timed out")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    try:
        with pytest.raises(ProviderError) as exc_info:
            await provider.chat_completion(_sample_request())
    finally:
        await client.aclose()

    err = exc_info.value
    assert err.provider == "openai"
    assert err.status_code == 504
    assert err.error_type == "timeout_error"
    assert err.code == "provider_timeout"


async def test_openai_mocked_token_usage_extraction(test_settings: Settings) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-usage-1",
                "model": "gpt-4o-mini",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}}],
                "usage": {"prompt_tokens": 14, "completion_tokens": 6},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    try:
        res = await provider.chat_completion(_sample_request())
    finally:
        await client.aclose()

    assert res.usage.prompt_tokens == 14
    assert res.usage.completion_tokens == 6
    assert res.usage.total_tokens == 20


async def test_openai_mocked_streaming_response_conversion(
    test_settings: Settings,
) -> None:
    sse_payload = [
        b'data: {"id":"chatcmpl-st1","created":1700000200,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"role":"assistant","content":"Tom"},"finish_reason":null}]}\n\n',
        b'data: {"id":"chatcmpl-st1","created":1700000200,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"ato"},"finish_reason":"stop"}]}\n\n',
        b'data: {"id":"chatcmpl-st1","created":1700000200,"model":"gpt-4o-mini","choices":[],"usage":{"prompt_tokens":9,"completion_tokens":2,"total_tokens":11}}\n\n',
        b"data: [DONE]\n\n",
    ]
    captured_body: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_body.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=AsyncSSEStream(sse_payload),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    try:
        chunk_iter = await provider.stream_chat_completion(_sample_request(stream=True))
        chunks = [chunk async for chunk in chunk_iter]
    finally:
        await client.aclose()

    assert captured_body["stream"] is True
    assert captured_body["stream_options"] == {"include_usage": True}
    assert len(chunks) == 3
    assert chunks[0].object == "chat.completion.chunk"
    assert chunks[0].choices[0].delta.role == "assistant"
    assert chunks[0].choices[0].delta.content == "Tom"
    assert chunks[1].choices[0].delta.content == "ato"
    assert chunks[1].choices[0].finish_reason == "stop"
    assert chunks[2].usage is not None
    assert chunks[2].usage.total_tokens == 11
