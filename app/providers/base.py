from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.schemas.chat import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
)


@dataclass(frozen=True)
class ProviderMetadata:
    """Static descriptor for an LLM provider adapter."""

    name: str
    default_model: str


class BaseLLMProvider(ABC):
    """Common async contract implemented by every LLM provider adapter.

    All provider-specific request conversion, response parsing, usage metadata
    extraction, streaming framing, and error normalization live inside adapters.
    """

    @property
    @abstractmethod
    def metadata(self) -> ProviderMetadata:
        """Return identifying metadata for this provider."""

    @abstractmethod
    def supports_model(self, model: str) -> bool:
        """Return True if this adapter can serve the given model identifier."""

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
