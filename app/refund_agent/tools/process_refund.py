from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.refund_agent.policy import (
    calculate_refundable_amount,
    evaluate_refund_policy,
    quantize_money,
)
from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.schemas import ProcessRefundInput

PROCESS_REFUND_TOOL_DEFINITION: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "process_refund",
        "description": (
            "Simulate processing an approved refund inside a protected database transaction. "
            "Must only be called after get_order, check_refund_policy (eligible=true), and calculate_refund."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {
                    "type": "string",
                    "description": "Unique order identifier, for example ORD101.",
                },
                "refund_amount": {
                    "type": "number",
                    "description": "Exact refundable amount returned by calculate_refund.",
                },
            },
            "required": ["order_id", "refund_amount"],
        },
    },
}


async def process_refund_tool(
    session: AsyncSession,
    repository: OrderRepository,
    raw_args: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    """Atomically verify eligibility, amount match, and mark order refunded."""
    parsed = ProcessRefundInput.model_validate(raw_args)
    requested_amount = quantize_money(parsed.refund_amount)

    # Acquire row lock where supported (PostgreSQL SELECT ... FOR UPDATE).
    order = await repository.get_by_order_id(session, parsed.order_id, for_update=True)
    if order is None:
        return False, {
            "success": False,
            "error": "ORDER_NOT_FOUND",
            "order_id": parsed.order_id,
            "message": f"Order '{parsed.order_id}' was not found.",
        }

    # Capture scalar attributes before any rollback expires the ORM object.
    oid = order.order_id
    current_refund_status = order.refund_status
    currency = order.currency

    decision = evaluate_refund_policy(order)
    if not decision.eligible:
        await session.rollback()
        return False, {
            "success": False,
            "error": decision.error_code or "NOT_ELIGIBLE",
            "order_id": oid,
            "refund_status": current_refund_status,
            "message": decision.reason,
        }

    expected_amount = calculate_refundable_amount(order)
    if requested_amount != expected_amount:
        await session.rollback()
        return False, {
            "success": False,
            "error": "AMOUNT_MISMATCH",
            "order_id": oid,
            "expected_amount": float(expected_amount),
            "requested_amount": float(requested_amount),
            "currency": currency,
            "message": (
                f"Requested refund amount {requested_amount} does not match "
                f"the calculated refundable amount {expected_amount} {currency}."
            ),
        }

    updated = await repository.mark_refunded_atomic(
        session,
        order_id=oid,
        refund_amount=expected_amount,
    )
    if updated is None:
        await session.rollback()
        return False, {
            "success": False,
            "error": "ALREADY_REFUNDED",
            "order_id": oid,
            "message": "Refund could not be processed because this order is no longer eligible or was already refunded.",
        }

    await session.commit()
    display_amount: int | float = (
        int(expected_amount) if expected_amount == int(expected_amount) else float(expected_amount)
    )
    return True, {
        "success": True,
        "order_id": updated.order_id,
        "refund_status": updated.refund_status,
        "refund_amount": display_amount,
        "currency": updated.currency,
        "message": "Refund processed successfully.",
    }
