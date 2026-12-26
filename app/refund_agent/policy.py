from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from app.database.models import Order, OrderStatus, RefundStatus

_MONEY_QUANT = Decimal("0.01")


def quantize_money(amount: Decimal) -> Decimal:
    return amount.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PolicyDecision:
    """Deterministic backend refund eligibility verdict."""

    eligible: bool
    order_id: str
    reason: str
    error_code: str | None = None


def evaluate_refund_policy(order: Order) -> PolicyDecision:
    """Evaluate deterministic refund policy rules against persisted order state.

    The LLM must never override these rules; they are enforced identically in
    check_refund_policy, calculate_refund, and process_refund.
    """
    oid = order.order_id

    if order.refund_status == RefundStatus.REFUNDED.value:
        return PolicyDecision(
            eligible=False,
            order_id=oid,
            reason="A refund has already been processed for this order.",
            error_code="ALREADY_REFUNDED",
        )

    if order.refund_status == RefundStatus.PROCESSING.value:
        return PolicyDecision(
            eligible=False,
            order_id=oid,
            reason="A refund is currently being processed for this order.",
            error_code="REFUND_IN_PROGRESS",
        )

    if order.status == OrderStatus.CANCELLED.value:
        return PolicyDecision(
            eligible=False,
            order_id=oid,
            reason="Cancelled orders are not eligible for a return refund.",
            error_code="ORDER_CANCELLED",
        )

    if order.status != OrderStatus.DELIVERED.value:
        return PolicyDecision(
            eligible=False,
            order_id=oid,
            reason=(
                f"Order has status '{order.status}' and has not been delivered yet. "
                "Only delivered orders are eligible for a return refund."
            ),
            error_code="ORDER_NOT_DELIVERED",
        )

    if not order.return_eligible:
        return PolicyDecision(
            eligible=False,
            order_id=oid,
            reason="Order is delivered but marked as not eligible for return.",
            error_code="NOT_RETURN_ELIGIBLE",
        )

    return PolicyDecision(
        eligible=True,
        order_id=oid,
        reason="Order is delivered and eligible for return.",
        error_code=None,
    )


def calculate_refundable_amount(order: Order) -> Decimal:
    """Return the full refundable amount for an eligible mock order."""
    return quantize_money(Decimal(str(order.amount)))
