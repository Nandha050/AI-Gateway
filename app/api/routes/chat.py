from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_gateway_service,
)
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse
from app.services.gateway_service import GatewayService

router = APIRouter(prefix="/v1", tags=["Chat Completions"])


@router.post(
    "/chat/completions",
    response_model=ChatCompletionResponse,
)
async def create_chat_completion(
    payload: ChatCompletionRequest,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    gateway_service: Annotated[GatewayService, Depends(get_gateway_service)],
) -> ChatCompletionResponse | StreamingResponse:
    """OpenAI-compatible chat completion endpoint (non-streaming and SSE streaming)."""
    if payload.stream:
        event_stream = await gateway_service.stream_sse(payload, team=auth.team)
        return StreamingResponse(
            event_stream,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    return await gateway_service.complete(payload, team=auth.team)
