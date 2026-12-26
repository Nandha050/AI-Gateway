from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_refund_agent_service,
)
from app.core.security import extract_bearer_token
from app.refund_agent.schemas import (
    OrderListResponse,
    OrderPublicDetails,
    RefundAgentChatRequest,
    RefundAgentChatResponse,
    RefundAgentHealthResponse,
)
from app.refund_agent.service import RefundAgentService

router = APIRouter(prefix="/api/refund-agent", tags=["Refund Agent"])


@router.get("/health", response_model=RefundAgentHealthResponse)
async def refund_agent_health(
    service: Annotated[RefundAgentService, Depends(get_refund_agent_service)],
) -> RefundAgentHealthResponse:
    """Check whether the Refund Agent is enabled and Tomato Gateway is reachable."""
    return await service.health()


@router.get("/orders", response_model=OrderListResponse)
async def list_mock_orders(
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[RefundAgentService, Depends(get_refund_agent_service)],
) -> OrderListResponse:
    """List mock orders without exposing private customer email addresses."""
    return await service.list_orders(session)


@router.get("/orders/{order_id}", response_model=OrderPublicDetails)
async def get_mock_order(
    order_id: str,
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[RefundAgentService, Depends(get_refund_agent_service)],
) -> OrderPublicDetails:
    """Retrieve a single mock order without exposing private customer email."""
    return await service.get_order(session, order_id)


@router.post("/chat", response_model=RefundAgentChatResponse)
async def refund_agent_chat(
    payload: RefundAgentChatRequest,
    _auth: Annotated[AuthenticatedContext, Depends(get_authenticated_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[RefundAgentService, Depends(get_refund_agent_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> RefundAgentChatResponse:
    """Run the tool-calling Refund Resolution Agent via Tomato Gateway only."""
    caller_token = extract_bearer_token(authorization)
    return await service.chat(
        session,
        payload,
        caller_api_key=caller_token,
    )
