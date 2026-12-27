from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from fastapi.responses import StreamingResponse

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_gateway_service,
    get_rate_limit_service,
    get_trace_publisher,
)
from app.core.errors import RateLimitExceededError
from app.observability.trace_context import build_trace_event
from app.observability.trace_publisher import TracePublisher
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse
from app.services.gateway_service import GatewayService
from app.services.rate_limit_service import RateLimitService
from app.utils.ids import new_uuid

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
    rate_limit_service: Annotated[RateLimitService, Depends(get_rate_limit_service)],
    trace_publisher: Annotated[TracePublisher, Depends(get_trace_publisher)],
    x_tomato_strategy: Annotated[str | None, Header(alias="X-Tomato-Strategy")] = None,
    x_tomato_chaos: Annotated[str | None, Header(alias="X-Tomato-Chaos")] = None,
    x_tomato_ab_key: Annotated[str | None, Header(alias="X-Tomato-AB-Key")] = None,
) -> ChatCompletionResponse | StreamingResponse:
    """OpenAI-compatible chat completion endpoint with RPM, budget, routing, and accounting."""
    # Enforce per-API-key RPM ONCE per logical client request (before retries/fallback).
    started_at = datetime.now(timezone.utc)
    try:
        rl_result = await rate_limit_service.enforce(
            str(auth.api_key.id),
            key_override=auth.api_key.rpm_limit,
        )
    except RateLimitExceededError as exc:
        await trace_publisher.publish(
            build_trace_event(
                request_id=f"req_{new_uuid().hex[:20]}",
                team_id=auth.team.id,
                api_key_id=auth.api_key.id,
                request_type="chat_stream" if payload.stream else "chat_completion",
                requested_model=payload.model,
                started_at=started_at,
                status="rate_limited",
                http_status_code=429,
                error_code=exc.code,
            )
        )
        raise

    if payload.stream:
        event_stream, trace = await gateway_service.stream_sse(
            payload,
            team=auth.team,
            api_key_id=auth.api_key.id,
            requested_strategy=x_tomato_strategy,
            chaos_header=x_tomato_chaos,
            ab_key=x_tomato_ab_key,
        )
        headers = {
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            **rl_result.to_headers(),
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
        api_key_id=auth.api_key.id,
        requested_strategy=x_tomato_strategy,
        chaos_header=x_tomato_chaos,
        ab_key=x_tomato_ab_key,
    )
    for key, value in {**rl_result.to_headers(), **trace.to_headers()}.items():
        response.headers[key] = value
    return result
