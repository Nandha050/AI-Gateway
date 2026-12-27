from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from app.core.config import Settings
from app.providers.gemini_provider import GeminiProvider
from app.providers.openai_provider import OpenAIProvider
from app.providers.registry import ProviderRegistry


class AsyncSSEStream(httpx.AsyncByteStream):
    """Helper byte stream yielding SSE chunks incrementally."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def _parse_sse_events(body: str) -> list[str]:
    events: list[str] = []
    for line in body.splitlines():
        if line.startswith("data:"):
            events.append(line[5:].strip())
    return events


async def test_openai_non_streaming_chat_completion(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-openai-123",
                "object": "chat.completion",
                "created": 1700000001,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "AI stands for Artificial Intelligence.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 7,
                    "total_tokens": 19,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(test_settings, http_client=client)
    provider_registry.register(provider)
    _team, api_key = team_and_key

    try:
        response = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": "Be concise."},
                    {"role": "user", "content": "What is AI?"},
                ],
                "temperature": 0.5,
                "max_tokens": 100,
                "stream": False,
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "chatcmpl-openai-123"
    assert body["object"] == "chat.completion"
    assert body["model"] == "gpt-4o-mini"
    assert body["choices"][0]["message"]["content"] == "AI stands for Artificial Intelligence."
    assert body["usage"] == {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19}
    assert captured["auth"] == "Bearer sk-test-openai-key"
    assert captured["body"]["temperature"] == 0.5
    assert captured["body"]["max_tokens"] == 100


async def test_gemini_non_streaming_chat_completion_converts_messages(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key_header"] = request.headers.get("x-goog-api-key")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "index": 0,
                        "content": {
                            "role": "model",
                            "parts": [{"text": "Hello from Gemini!"}],
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 10,
                    "candidatesTokenCount": 4,
                    "totalTokenCount": 14,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(test_settings, http_client=client)
    provider_registry.register(provider)
    _team, api_key = team_and_key

    try:
        response = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "gemini-2.5-flash",
                "messages": [
                    {"role": "system", "content": "You are helpful."},
                    {"role": "user", "content": "Hi"},
                    {"role": "assistant", "content": "Hello!"},
                    {"role": "user", "content": "Say hi back."},
                ],
                "temperature": 0.2,
                "max_tokens": 50,
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["model"] == "gemini-2.5-flash"
    assert body["choices"][0]["message"]["content"] == "Hello from Gemini!"
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}
    assert captured["api_key_header"] == "AIzaTestGeminiKey123456"
    assert "key=" not in str(captured["url"])
    sent_body = captured["body"]
    assert sent_body["systemInstruction"]["parts"][0]["text"] == "You are helpful."
    assert sent_body["contents"][1]["role"] == "model"
    assert sent_body["generationConfig"] == {"temperature": 0.2, "maxOutputTokens": 50}


async def test_openai_streaming_returns_valid_sse_chunks(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    sse_bytes = [
        b'data: {"id":"chatcmpl-s1","created":1700000002,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"role":"assistant","content":"Hello "},"finish_reason":null}]}\n\n',
        b'data: {"id":"chatcmpl-s1","created":1700000002,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"world!"},"finish_reason":"stop"}]}\n\n',
        b'data: {"id":"chatcmpl-s1","created":1700000002,"model":"gpt-4o-mini","choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n',
        b"data: [DONE]\n\n",
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=AsyncSSEStream(sse_bytes),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider_registry.register(OpenAIProvider(test_settings, http_client=client))
    _team, api_key = team_and_key

    try:
        response = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "Say hello world"}],
                "stream": True,
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse_events(response.text)
    assert events[-1] == "[DONE]"
    chunks = [json.loads(item) for item in events[:-1]]
    assert len(chunks) == 3
    assert chunks[0]["object"] == "chat.completion.chunk"
    combined = "".join(
        c["choices"][0]["delta"].get("content", "")
        for c in chunks
        if c["choices"]
    )
    assert combined == "Hello world!"
    assert chunks[-1]["usage"]["total_tokens"] == 7


async def test_gemini_streaming_returns_valid_sse_chunks(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    sse_bytes = [
        b'data: {"candidates":[{"index":0,"content":{"role":"model","parts":[{"text":"Tomato "}]}}]}\n\n',
        b'data: {"candidates":[{"index":0,"content":{"role":"model","parts":[{"text":"AI"}]},"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":4,"candidatesTokenCount":2,"totalTokenCount":6}}\n\n',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("alt") == "sse"
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=AsyncSSEStream(sse_bytes),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider_registry.register(GeminiProvider(test_settings, http_client=client))
    _team, api_key = team_and_key

    try:
        response = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "gemini-2.5-flash",
                "messages": [{"role": "user", "content": "Name yourself"}],
                "stream": True,
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse_events(response.text)
    assert events[-1] == "[DONE]"
    chunks = [json.loads(item) for item in events[:-1]]
    assert len(chunks) == 2
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    assert "role" not in chunks[1]["choices"][0]["delta"]
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
    assert text == "Tomato AI"
    assert chunks[1]["choices"][0]["finish_reason"] == "stop"
    assert chunks[1]["usage"]["total_tokens"] == 6


async def test_unknown_model_routes_by_team_policy(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    def openai_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-fallback",
                "object": "chat.completion",
                "created": 1730000000,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "routed by policy"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9},
            },
        )

    provider_registry.register(
        OpenAIProvider(
            test_settings,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(openai_handler)),
        )
    )
    provider_registry.register(GeminiProvider(test_settings))
    _team, api_key = team_and_key

    response = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key['api_key']}"},
        json={
            "model": "unknown-model-xyz",
            "messages": [{"role": "user", "content": "Hi"}],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["choices"][0]["message"]["content"] == "routed by policy"


async def test_provider_rate_limit_and_timeout_errors(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    def rate_limit_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": {"message": "Rate limit exceeded", "type": "tokens"}},
        )

    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    _team, api_key = team_and_key

    rl_client = httpx.AsyncClient(transport=httpx.MockTransport(rate_limit_handler))
    provider_registry.register(OpenAIProvider(test_settings, http_client=rl_client))
    try:
        rl_resp = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
        )
    finally:
        await rl_client.aclose()

    assert rl_resp.status_code == 429
    assert rl_resp.json()["error"]["code"] == "provider_rate_limit"

    to_client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
    provider_registry.register(GeminiProvider(test_settings, http_client=to_client))
    # Replace closed OpenAI mock client so fallback doesn't hit a closed httpx client.
    fresh_rl_client = httpx.AsyncClient(transport=httpx.MockTransport(rate_limit_handler))
    provider_registry.register(OpenAIProvider(test_settings, http_client=fresh_rl_client))
    try:
        to_resp = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={"model": "gemini-2.5-flash", "messages": [{"role": "user", "content": "Hi"}]},
        )
    finally:
        await to_client.aclose()
        await fresh_rl_client.aclose()

    # With Phase 2 fallback enabled, Gemini timeout falls back to OpenAI (429).
    # Verify Gemini was attempted first and the fallback error surfaces cleanly.
    assert to_resp.status_code == 429
    assert "gemini" in to_resp.json()["error"]["message"].lower()
    assert to_resp.json()["error"]["code"] == "provider_rate_limit"


async def test_stream_pre_flight_provider_error_returns_http_error(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    def auth_error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"message": "Incorrect API key provided"}},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(auth_error_handler))
    provider_registry.register(OpenAIProvider(test_settings, http_client=client))
    _team, api_key = team_and_key

    try:
        resp = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": "Hi"}],
                "stream": True,
            },
        )
    finally:
        await client.aclose()

    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "provider_auth_failed"


async def test_missing_provider_api_key_returns_503(
    async_client: httpx.AsyncClient,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    empty_settings = Settings(OPENAI_API_KEY="", GEMINI_API_KEY="")
    provider_registry.register(OpenAIProvider(empty_settings))
    _team, api_key = team_and_key

    resp = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key['api_key']}"},
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "provider_not_configured"
