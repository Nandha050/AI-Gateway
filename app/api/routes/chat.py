from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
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
    response: Response,
    auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    gateway_service: Annotated[GatewayService, Depends(get_gateway_service)],
    x_tomato_strategy: Annotated[str | None, Header(alias="X-Tomato-Strategy")] = None,
    x_tomato_chaos: Annotated[str | None, Header(alias="X-Tomato-Chaos")] = None,
) -> ChatCompletionResponse | StreamingResponse:
    """OpenAI-compatible chat completion endpoint (streaming, tool calling, auto routing)."""
    if payload.stream:
        event_stream, trace = await gateway_service.stream_sse(
            payload,
            team=auth.team,
            requested_strategy=x_tomato_strategy,
            chaos_header=x_tomato_chaos,
        )
        headers = {
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            **trace.to_headers(),
        }
        return StreamingResponse(
            event_stream,
            media_type="text/event-stream",
            headers=headers,
        )

    result, trace = await gateway_service.complete(
        payload,
        team=auth.team,
        requested_strategy=x_tomato_strategy,
        chaos_header=x_tomato_chaos,
    )
    for key, value in trace.to_headers().items():
        response.headers[key] = value
    return result
