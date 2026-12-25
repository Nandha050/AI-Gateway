from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

from app.core.errors import GatewayError, ProviderError
from app.database.models import Team
from app.providers.registry import ProviderRegistry
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse

logger = logging.getLogger(__name__)


class GatewayService:
    """Orchestrates chat completion requests across registered LLM providers."""

    def __init__(self, registry: ProviderRegistry) -> None:
        self._registry = registry

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
    ) -> ChatCompletionResponse:
        provider = self._registry.resolve_for_model(request.model)
        logger.info(
            "Handling chat completion",
            extra={
                "team_id": str(team.id),
                "provider": provider.metadata.name,
                "model": request.model,
                "stream": False,
            },
        )
        return await provider.chat_completion(request)

    async def stream_sse(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
    ) -> AsyncIterator[str]:
        """Open upstream stream immediately and return an SSE event generator.

        Pre-stream errors (unsupported model, missing provider key, HTTP 401/429/5xx)
        raise before returning the generator so the route returns a proper HTTP error.
        Mid-stream errors are emitted as an SSE error event.
        """
        provider = self._registry.resolve_for_model(request.model)
        logger.info(
            "Handling streaming chat completion",
            extra={
                "team_id": str(team.id),
                "provider": provider.metadata.name,
                "model": request.model,
                "stream": True,
            },
        )
        chunk_iterator = await provider.stream_chat_completion(request)

        async def _sse_events() -> AsyncIterator[str]:
            try:
                async for chunk in chunk_iterator:
                    payload = chunk.model_dump_json(exclude_none=True)
                    yield f"data: {payload}\n\n"
                yield "data: [DONE]\n\n"
            except GatewayError as exc:
                logger.warning(
                    "Streaming error mid-response",
                    extra={
                        "team_id": str(team.id),
                        "provider": provider.metadata.name,
                        "model": request.model,
                        "code": exc.code,
                    },
                )
                yield f"data: {json.dumps(exc.to_payload())}\n\n"
                yield "data: [DONE]\n\n"
            except Exception as exc:
                logger.exception(
                    "Unexpected streaming error",
                    extra={
                        "team_id": str(team.id),
                        "provider": provider.metadata.name,
                        "model": request.model,
                    },
                )
                err = ProviderError(
                    "Unexpected error while streaming response.",
                    provider=provider.metadata.name,
                    code="stream_internal_error",
                )
                yield f"data: {json.dumps(err.to_payload())}\n\n"
                yield "data: [DONE]\n\n"

        return _sse_events()
