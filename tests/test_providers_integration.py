"""Live provider integration tests.

These tests call real external provider APIs and are intentionally separated
from mocked unit tests (tests/test_openai_adapter.py, tests/test_groq_provider.py,
and tests/test_chat.py).

Usage:
    # Run configured live providers (Gemini, Groq):
    pytest -m integration

    # Opt in to live OpenAI once billing credits are available:
    RUN_LIVE_OPENAI=1 pytest -m live_openai
"""
from __future__ import annotations

import os

import pytest

from app.core.config import get_settings
from app.providers.gemini_provider import GeminiProvider
from app.providers.groq_provider import GroqProvider
from app.providers.openai_provider import OpenAIProvider
from app.schemas.chat import ChatCompletionRequest, ChatMessage

_SETTINGS = get_settings()
_RUN_LIVE_OPENAI = os.getenv("RUN_LIVE_OPENAI", "").strip() == "1"


@pytest.mark.integration
@pytest.mark.live_openai
@pytest.mark.skipif(
    not (_SETTINGS.openai_api_key.strip() and _RUN_LIVE_OPENAI),
    reason=(
        "Optional live OpenAI test skipped. Set OPENAI_API_KEY and "
        "RUN_LIVE_OPENAI=1 when OpenAI API credits are available."
    ),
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
@pytest.mark.live_gemini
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


@pytest.mark.integration
@pytest.mark.live_groq
@pytest.mark.skipif(
    not _SETTINGS.groq_configured,
    reason="GROQ_API_KEY and GROQ_MODEL must both be configured.",
)
async def test_live_groq_completion_and_stream() -> None:
    settings = get_settings()
    provider = GroqProvider(settings)
    try:
        req = ChatCompletionRequest(
            model=settings.groq_model,
            messages=[ChatMessage(role="user", content="Reply with the single word: pong")],
            max_tokens=256,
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
