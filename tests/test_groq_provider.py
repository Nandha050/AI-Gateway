"""Mocked unit tests for the Groq provider adapter, conditional registration,
and the development-only /internal/providers capability endpoint.
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import ProviderError
from app.core.logging import redact_secrets
from app.database.connection import DatabaseManager
from app.main import build_default_registry, create_app
from app.providers.groq_provider import GroqProvider
from app.providers.registry import ProviderRegistry
from app.schemas.chat import ChatCompletionRequest, ChatMessage
from tests.conftest import FakeRedisManager


class AsyncSSEStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def _groq_settings() -> Settings:
    return Settings(
        ENVIRONMENT="development",
        DEBUG=False,
        LOG_LEVEL="WARNING",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/0",
        OPENAI_API_KEY="sk-test-openai-secret",
        GEMINI_API_KEY="AIzaTestGeminiSecret123",
        GROQ_API_KEY="gsk_testGroqSecretKey123456",
        GROQ_MODEL="custom-groq-model-v1",
        GROQ_BASE_URL="https://api.groq.com/openai/v1",
        API_KEY_PEPPER="test-pepper",
    )


def _parse_sse_events(body: str) -> list[str]:
    return [line[5:].strip() for line in body.splitlines() if line.startswith("data:")]


def test_groq_secret_redaction() -> None:
    text = "Bearer gsk_supersecretgroqtoken98765"
    redacted = redact_secrets(text)
    assert "gsk_supersecretgroqtoken98765" not in redacted
    assert "[REDACTED]" in redacted


async def test_groq_excluded_from_registry_when_unconfigured() -> None:
    no_groq = Settings(GROQ_API_KEY="", GROQ_MODEL="")
    reg1 = build_default_registry(no_groq)
    try:
        assert "groq" not in reg1.list_providers()
        assert reg1.list_providers() == ["openai", "gemini"]
    finally:
        await reg1.close_all()

    key_only = Settings(GROQ_API_KEY="gsk_onlykey12345678", GROQ_MODEL="")
    reg2 = build_default_registry(key_only)
    try:
        assert "groq" not in reg2.list_providers()
    finally:
        await reg2.close_all()

    model_only = Settings(GROQ_API_KEY="", GROQ_MODEL="some-groq-model")
    reg3 = build_default_registry(model_only)
    try:
        assert "groq" not in reg3.list_providers()
    finally:
        await reg3.close_all()


async def test_groq_registered_when_fully_configured() -> None:
    settings = _groq_settings()
    reg = build_default_registry(settings)
    try:
        assert "groq" in reg.list_providers()
        resolved = reg.resolve_for_model("custom-groq-model-v1")
        assert resolved.metadata.name == "groq"
    finally:
        await reg.close_all()


async def test_groq_mocked_gateway_non_streaming(
    async_client: httpx.AsyncClient,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    settings = _groq_settings()
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-groq-001",
                "object": "chat.completion",
                "created": 1700000300,
                "model": "custom-groq-model-v1",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Hello from Groq!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 9,
                    "completion_tokens": 4,
                    "total_tokens": 13,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider_registry.register(GroqProvider(settings, http_client=client))
    _team, api_key = team_and_key

    try:
        resp = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "custom-groq-model-v1",
                "messages": [{"role": "user", "content": "Say hello"}],
                "temperature": 0.4,
                "max_tokens": 64,
            },
        )
    finally:
        await client.aclose()

    assert resp.status_code == 200
    body = resp.json()
    assert body["object"] == "chat.completion"
    assert body["model"] == "custom-groq-model-v1"
    assert body["choices"][0]["message"]["content"] == "Hello from Groq!"
    assert body["usage"] == {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["auth"] == "Bearer gsk_testGroqSecretKey123456"


async def test_groq_mocked_streaming_and_x_groq_usage(
    async_client: httpx.AsyncClient,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    settings = _groq_settings()
    sse_bytes = [
        b'data: {"id":"chatcmpl-gs1","created":1700000400,"model":"custom-groq-model-v1","choices":[{"index":0,"delta":{"role":"assistant","content":"Fast "},"finish_reason":null}]}\n\n',
        b'data: {"id":"chatcmpl-gs1","created":1700000400,"model":"custom-groq-model-v1","choices":[{"index":0,"delta":{"content":"Groq!"},"finish_reason":"stop"}],"x_groq":{"usage":{"prompt_tokens":6,"completion_tokens":2,"total_tokens":8}}}\n\n',
        b"data: [DONE]\n\n",
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=AsyncSSEStream(sse_bytes),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider_registry.register(GroqProvider(settings, http_client=client))
    _team, api_key = team_and_key

    try:
        resp = await async_client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key['api_key']}"},
            json={
                "model": "custom-groq-model-v1",
                "messages": [{"role": "user", "content": "Go fast"}],
                "stream": True,
            },
        )
    finally:
        await client.aclose()

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse_events(resp.text)
    assert events[-1] == "[DONE]"
    chunks = [json.loads(item) for item in events[:-1]]
    assert len(chunks) == 2
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks) == "Fast Groq!"
    assert chunks[1]["usage"] == {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8}


async def test_groq_mocked_error_normalization() -> None:
    settings = _groq_settings()
    req = ChatCompletionRequest(
        model="custom-groq-model-v1",
        messages=[ChatMessage(role="user", content="Hi")],
    )

    for http_status, expected_status, expected_code in (
        (401, 502, "provider_auth_failed"),
        (429, 429, "provider_rate_limit"),
        (500, 502, "groq_error"),
    ):
        def _make_handler(code: int):
            def _handler(_request: httpx.Request) -> httpx.Response:
                return httpx.Response(code, json={"error": {"message": f"err {code}"}})
            return _handler

        client = httpx.AsyncClient(transport=httpx.MockTransport(_make_handler(http_status)))
        provider = GroqProvider(settings, http_client=client)
        try:
            with pytest.raises(ProviderError) as exc_info:
                await provider.chat_completion(req)
        finally:
            await client.aclose()

        assert exc_info.value.provider == "groq"
        assert exc_info.value.status_code == expected_status
        assert exc_info.value.code == expected_code

    def _timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    to_client = httpx.AsyncClient(transport=httpx.MockTransport(_timeout))
    to_provider = GroqProvider(settings, http_client=to_client)
    try:
        with pytest.raises(ProviderError) as exc_info:
            await to_provider.chat_completion(req)
    finally:
        await to_client.aclose()

    assert exc_info.value.status_code == 504
    assert exc_info.value.code == "provider_timeout"


async def test_internal_providers_endpoint_hides_secrets(
    db_manager: DatabaseManager,
) -> None:
    settings = _groq_settings()
    registry = build_default_registry(settings)
    app = create_app(
        settings=settings,
        db_manager=db_manager,
        redis_manager=FakeRedisManager(healthy=True),
        provider_registry=registry,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/internal/providers")
    await registry.close_all()

    assert resp.status_code == 200
    raw_text = resp.text
    assert "sk-test-openai-secret" not in raw_text
    assert "AIzaTestGeminiSecret123" not in raw_text
    assert "gsk_testGroqSecretKey123456" not in raw_text

    body = resp.json()
    assert body["registered_providers"] == ["openai", "gemini", "groq"]
    by_name = {item["name"]: item for item in body["providers"]}
    assert by_name["openai"]["configured"] is True
    assert by_name["gemini"]["configured"] is True
    assert by_name["groq"]["configured"] is True
    assert by_name["groq"]["default_model"] == "custom-groq-model-v1"
    assert by_name["groq"]["streaming_supported"] is True


async def test_internal_providers_endpoint_available_in_production_without_secrets(
    db_manager: DatabaseManager,
) -> None:
    prod_settings = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/0",
        API_KEY_PEPPER="strong-prod-pepper",
        GROQ_API_KEY="gsk_superSecretDoNotExpose12345",
        GROQ_MODEL="openai/gpt-oss-120b",
    )
    app = create_app(
        settings=prod_settings,
        db_manager=db_manager,
        redis_manager=FakeRedisManager(healthy=True),
        provider_registry=ProviderRegistry(),
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/internal/providers")
    assert resp.status_code == 200
    assert "gsk_superSecretDoNotExpose12345" not in resp.text
