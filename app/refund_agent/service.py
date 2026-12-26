from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import GatewayError, NotFoundError
from app.refund_agent.agent import RefundResolutionAgent
from app.refund_agent.gateway_client import RefundGatewayError, TomatoGatewayClient
from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.schemas import (
    OrderListResponse,
    OrderPublicDetails,
    RefundAgentChatRequest,
    RefundAgentChatResponse,
    RefundAgentHealthResponse,
)


class RefundAgentService:
    """Application service coordinating the Refund Resolution Agent and order queries."""

    def __init__(
        self,
        *,
        settings: Settings,
        gateway_client: TomatoGatewayClient,
        repository: OrderRepository | None = None,
    ) -> None:
        self._settings = settings
        self._gateway = gateway_client
        self._repository = repository or OrderRepository()
        self._agent = RefundResolutionAgent(
            gateway_client=gateway_client,
            repository=self._repository,
            max_iterations=settings.refund_agent_max_iterations,
        )

    async def chat(
        self,
        session: AsyncSession,
        payload: RefundAgentChatRequest,
        *,
        caller_api_key: str | None = None,
    ) -> RefundAgentChatResponse:
        if not self._settings.refund_agent_enabled:
            raise GatewayError(
                "Refund Resolution Agent is currently disabled.",
                status_code=503,
                error_type="service_unavailable",
                code="refund_agent_disabled",
            )

        # Always authenticate to Tomato Gateway using the caller's verified team key
        # (preserving team isolation, budgets, RPM, guardrails, and traces) or the
        # explicitly configured REFUND_AGENT_API_KEY when invoked internally.
        effective_key = (caller_api_key or self._settings.refund_agent_api_key).strip()
        effective_model = (payload.model or self._settings.refund_agent_model or "auto").strip()

        try:
            return await self._agent.run(
                session=session,
                api_key=effective_key,
                user_message=payload.message,
                model=effective_model,
                strategy=payload.strategy,
                history=payload.history,
            )
        except RefundGatewayError as exc:
            raise GatewayError(
                exc.message,
                status_code=exc.status_code,
                error_type="gateway_error" if exc.status_code >= 500 else "invalid_request_error",
                code=exc.code,
            ) from exc

    async def get_order(
        self,
        session: AsyncSession,
        order_id: str,
    ) -> OrderPublicDetails:
        order = await self._repository.get_by_order_id(session, order_id)
        if order is None:
            raise NotFoundError(
                f"Order '{order_id.strip().upper()}' not found.",
                code="order_not_found",
            )
        return OrderPublicDetails.model_validate(order)

    async def list_orders(self, session: AsyncSession) -> OrderListResponse:
        orders = await self._repository.list_orders(session)
        return OrderListResponse(
            items=[OrderPublicDetails.model_validate(o) for o in orders],
            total=len(orders),
        )

    async def health(self) -> RefundAgentHealthResponse:
        reachable, gw_status = await self._gateway.check_health()
        return RefundAgentHealthResponse(
            enabled=self._settings.refund_agent_enabled,
            gateway_url=self._gateway.base_url,
            gateway_reachable=reachable,
            gateway_status=gw_status,
            model=self._settings.refund_agent_model,
            api_key_configured=bool(self._settings.refund_agent_api_key.strip()),
            max_iterations=self._settings.refund_agent_max_iterations,
        )

    async def close(self) -> None:
        await self._gateway.close()
