from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.refund_agent.policy import calculate_refundable_amount, evaluate_refund_policy
from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.schemas import OrderIdInput

CALCULATE_REFUND_TOOL_DEFINITION: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "calculate_refund",
        "description": "Calculate the exact refundable amount for an eligible order using backend order data.",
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


async def calculate_refund_tool(
    session: AsyncSession,
    repository: OrderRepository,
    raw_args: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    """Calculate the exact refundable amount for an eligible order only."""
    parsed = OrderIdInput.model_validate(raw_args)
    order = await repository.get_by_order_id(session, parsed.order_id)
    if order is None:
        return False, {
            "error": "ORDER_NOT_FOUND",
            "order_id": parsed.order_id,
            "message": f"Order '{parsed.order_id}' was not found.",
        }

    decision = evaluate_refund_policy(order)
    if not decision.eligible:
        return False, {
            "error": decision.error_code or "NOT_ELIGIBLE",
            "order_id": order.order_id,
            "message": decision.reason,
        }

    refund_amount = calculate_refundable_amount(order)
    original_amount = float(refund_amount)
    display_amount: int | float = (
        int(refund_amount) if refund_amount == int(refund_amount) else original_amount
    )
    return True, {
        "order_id": order.order_id,
        "original_amount": display_amount,
        "refund_amount": display_amount,
        "currency": order.currency,
    }
