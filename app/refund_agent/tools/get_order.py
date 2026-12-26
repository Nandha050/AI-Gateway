from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.schemas import OrderIdInput

GET_ORDER_TOOL_DEFINITION: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "get_order",
        "description": "Retrieve an order from the orders database by its order_id.",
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


async def get_order_tool(
    session: AsyncSession,
    repository: OrderRepository,
    raw_args: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    """Retrieve structured order metadata without exposing private email."""
    parsed = OrderIdInput.model_validate(raw_args)
    order = await repository.get_by_order_id(session, parsed.order_id)
    if order is None:
        return False, {
            "error": "ORDER_NOT_FOUND",
            "order_id": parsed.order_id,
            "message": f"Order '{parsed.order_id}' was not found.",
        }

    return True, {
        "order_id": order.order_id,
        "customer_name": order.customer_name,
        "product_name": order.product_name,
        "amount": float(order.amount),
        "currency": order.currency,
        "status": order.status,
        "return_eligible": order.return_eligible,
        "purchase_date": order.purchase_date.isoformat(),
        "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
        "refund_status": order.refund_status,
        "refund_amount": float(order.refund_amount) if order.refund_amount is not None else None,
    }
