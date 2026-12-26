from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.refund_agent.policy import evaluate_refund_policy
from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.schemas import OrderIdInput

CHECK_REFUND_POLICY_TOOL_DEFINITION: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "check_refund_policy",
        "description": "Deterministically evaluate whether an order is eligible for a refund.",
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {
                    "type": "string",
                    "description": "Unique order identifier, for example ORD101.",
                }
            },
            "required": ["order_id"],
        },
    },
}


async def check_refund_policy_tool(
    session: AsyncSession,
    repository: OrderRepository,
    raw_args: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    """Run deterministic refund policy checks against the order record."""
    parsed = OrderIdInput.model_validate(raw_args)
    order = await repository.get_by_order_id(session, parsed.order_id)
    if order is None:
        return False, {
            "eligible": False,
            "error": "ORDER_NOT_FOUND",
            "order_id": parsed.order_id,
            "reason": f"Order '{parsed.order_id}' was not found.",
        }

    decision = evaluate_refund_policy(order)
    payload: dict[str, Any] = {
        "eligible": decision.eligible,
        "reason": decision.reason,
        "order_id": decision.order_id,
    }
    if decision.error_code is not None:
        payload["error"] = decision.error_code
    return True, payload
