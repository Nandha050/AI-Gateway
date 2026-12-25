from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from app.schemas.chat import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
)


def parse_retry_after(value: str | None) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) into delay seconds."""
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        seconds = float(cleaned)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(cleaned)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        delta = (target - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class ProviderMetadata:
    """Static descriptor for an LLM provider adapter."""

    name: str
    default_model: str


class BaseLLMProvider(ABC):
    """Common async contract implemented by every LLM provider adapter.

    All provider-specific request conversion, response parsing, usage metadata
    extraction, tool calling, streaming framing, and error normalization live
    inside adapters.
    """

    @property
    @abstractmethod
    def metadata(self) -> ProviderMetadata:
        """Return identifying metadata for this provider."""

    @abstractmethod
    def supports_model(self, model: str) -> bool:
        """Return True if this adapter can serve the given model identifier."""

    def is_configured(self) -> bool:
        """Return True if the adapter has the credentials required for live calls."""
        return True

    @abstractmethod
    async def chat_completion(
        self,
        request: ChatCompletionRequest,
    ) -> ChatCompletionResponse:
        """Execute a non-streaming chat completion request."""

    @abstractmethod
    async def stream_chat_completion(
        self,
        request: ChatCompletionRequest,
    ) -> AsyncIterator[ChatCompletionChunk]:
        """Open an upstream SSE stream and return an unbuffered chunk iterator.

        Must validate the HTTP response status before returning the iterator so
        pre-stream errors surface as proper HTTP error responses rather than
        failing after SSE headers are already sent.
        """

    @abstractmethod
    async def close(self) -> None:
        """Release underlying HTTP resources."""
