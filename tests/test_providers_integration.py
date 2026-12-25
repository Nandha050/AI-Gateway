"""Live provider integration tests.

Run manually when real credentials are configured in the environment:
    pytest -m integration
"""
from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.providers.gemini_provider import GeminiProvider
from app.providers.openai_provider import OpenAIProvider
from app.schemas.chat import ChatCompletionRequest, ChatMessage

_SETTINGS = get_settings()


@pytest.mark.integration
@pytest.mark.skipif(
    not _SETTINGS.openai_api_key.strip(),
    reason="OPENAI_API_KEY is not configured.",
)
async def test_live_openai_completion_and_stream() -> None:
    settings = get_settings()
    provider = OpenAIProvider(settings)
    try:
        req = ChatCompletionRequest(
            model=settings.openai_model,
            messages=[ChatMessage(role="user", content="Reply with the single word: pong")],
            max_tokens=16,
            temperature=0.0,
        )
        res = await provider.chat_completion(req)
        assert res.choices[0].message.content
        assert res.usage.total_tokens > 0

        stream_req = req.model_copy(update={"stream": True})
        chunk_iter = await provider.stream_chat_completion(stream_req)
        chunks = [chunk async for chunk in chunk_iter]
        assert len(chunks) >= 1
    finally:
        await provider.close()


@pytest.mark.integration
@pytest.mark.skipif(
    not _SETTINGS.gemini_api_key.strip(),
    reason="GEMINI_API_KEY is not configured.",
)
async def test_live_gemini_completion_and_stream() -> None:
    settings = get_settings()
    provider = GeminiProvider(settings)
    try:
        req = ChatCompletionRequest(
            model=settings.gemini_model,
            messages=[ChatMessage(role="user", content="Reply with the single word: pong")],
            max_tokens=16,
            temperature=0.0,
        )
        res = await provider.chat_completion(req)
        assert res.choices[0].message.content
        assert res.usage.total_tokens > 0

        stream_req = req.model_copy(update={"stream": True})
        chunk_iter = await provider.stream_chat_completion(stream_req)
        chunks = [chunk async for chunk in chunk_iter]
        assert len(chunks) >= 1
    finally:
        await provider.close()
