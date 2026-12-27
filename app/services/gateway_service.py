from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from app.database.models import Team
from app.gateway.fallback import ExecutionTrace
from app.gateway.orchestrator import GatewayOrchestrator
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse


class GatewayService:
    """Thin service facade delegating chat completions to GatewayOrchestrator."""

    def __init__(self, orchestrator: GatewayOrchestrator) -> None:
        self._orchestrator = orchestrator

    async def complete(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
        api_key_id: uuid.UUID | None = None,
        requested_strategy: str | None = None,
        chaos_header: str | None = None,
        ab_key: str | None = None,
    ) -> tuple[ChatCompletionResponse, ExecutionTrace]:
        return await self._orchestrator.complete(
            request,
            team=team,
            api_key_id=api_key_id,
            requested_strategy=requested_strategy,
            chaos_header=chaos_header,
            ab_key=ab_key,
        )

    async def stream_sse(
        self,
        request: ChatCompletionRequest,
        *,
        team: Team,
        api_key_id: uuid.UUID | None = None,
        requested_strategy: str | None = None,
        chaos_header: str | None = None,
        ab_key: str | None = None,
    ) -> tuple[AsyncIterator[str], ExecutionTrace]:
        return await self._orchestrator.open_stream(
            request,
            team=team,
            api_key_id=api_key_id,
            requested_strategy=requested_strategy,
            chaos_header=chaos_header,
            ab_key=ab_key,
        )
