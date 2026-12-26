"""Idempotent seed script for Phase 7 mock orders.

Usage:
    python -m scripts.seed_orders
    python -m scripts.seed_orders --reset
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.database.connection import DatabaseManager
from app.database.models import Order, OrderStatus, RefundStatus

MOCK_ORDERS: tuple[dict[str, Any], ...] = (
    {
        "order_id": "ORD101",
        "customer_name": "Aarav Sharma",
        "customer_email": "aarav.sharma@example.com",
        "product_name": "Wireless Noise-Cancelling Headphones",
        "amount": Decimal("1500.00"),
        "currency": "INR",
        "status": OrderStatus.DELIVERED.value,
        "return_eligible": True,
        "purchase_date": datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc),
        "delivery_date": datetime(2026, 12, 14, 14, 15, tzinfo=timezone.utc),
        "refund_status": RefundStatus.NONE.value,
        "refund_amount": None,
    },
    {
        "order_id": "ORD102",
        "customer_name": "Priya Nair",
        "customer_email": "priya.nair@example.com",
        "product_name": "Custom Engraved Mechanical Keyboard",
        "amount": Decimal("2500.00"),
        "currency": "INR",
        "status": OrderStatus.DELIVERED.value,
        "return_eligible": False,
        "purchase_date": datetime(2026, 11, 20, 11, 0, tzinfo=timezone.utc),
        "delivery_date": datetime(2026, 11, 24, 16, 45, tzinfo=timezone.utc),
        "refund_status": RefundStatus.NONE.value,
        "refund_amount": None,
    },
    {
        "order_id": "ORD103",
        "customer_name": "Rohan Verma",
        "customer_email": "rohan.verma@example.com",
        "product_name": "USB-C Multiport Hub",
        "amount": Decimal("999.00"),
        "currency": "INR",
        "status": OrderStatus.SHIPPED.value,
        "return_eligible": False,
        "purchase_date": datetime(2026, 12, 23, 8, 10, tzinfo=timezone.utc),
        "delivery_date": None,
        "refund_status": RefundStatus.NONE.value,
        "refund_amount": None,
    },
    {
        "order_id": "ORD104",
        "customer_name": "Meera Iyer",
        "customer_email": "meera.iyer@example.com",
        "product_name": "Ergonomic Laptop Stand",
        "amount": Decimal("3000.00"),
        "currency": "INR",
        "status": OrderStatus.DELIVERED.value,
        "return_eligible": True,
        "purchase_date": datetime(2026, 12, 15, 13, 20, tzinfo=timezone.utc),
        "delivery_date": datetime(2026, 12, 18, 10, 5, tzinfo=timezone.utc),
        "refund_status": RefundStatus.NONE.value,
        "refund_amount": None,
    },
    {
        "order_id": "ORD105",
        "customer_name": "Vikram Patel",
        "customer_email": "vikram.patel@example.com",
        "product_name": "Braided Charging Cable Pack",
        "amount": Decimal("750.00"),
        "currency": "INR",
        "status": OrderStatus.CANCELLED.value,
        "return_eligible": False,
        "purchase_date": datetime(2026, 12, 19, 17, 40, tzinfo=timezone.utc),
        "delivery_date": None,
        "refund_status": RefundStatus.NONE.value,
        "refund_amount": None,
    },
)


async def seed_orders(
    session: AsyncSession,
    *,
    reset: bool = False,
) -> tuple[int, int, int]:
    """Insert deterministic mock orders idempotently.

    Returns (inserted_count, reset_count, skipped_count).
    """
    inserted = 0
    reset_count = 0
    skipped = 0

    for record in MOCK_ORDERS:
        existing = (
            await session.execute(
                select(Order).where(Order.order_id == record["order_id"])
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(Order(**record))
            inserted += 1
        elif reset:
            for field, value in record.items():
                setattr(existing, field, value)
            reset_count += 1
        else:
            skipped += 1

    await session.commit()
    return inserted, reset_count, skipped


async def _run(reset: bool) -> None:
    settings = get_settings()
    db_manager = DatabaseManager(settings)
    try:
        async with db_manager.session_factory() as session:
            inserted, reset_count, skipped = await seed_orders(session, reset=reset)
            print("=" * 64)
            print("Tomato AI Platform - Mock Orders Seed Complete")
            print("=" * 64)
            print(f"Inserted : {inserted}")
            print(f"Reset    : {reset_count}")
            print(f"Skipped  : {skipped}")
            print(f"Total    : {len(MOCK_ORDERS)} deterministic orders")
            print("=" * 64)
    finally:
        await db_manager.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Idempotently seed mock orders for the Refund Resolution Agent."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reset existing mock orders back to their initial state (for re-testing).",
    )
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    try:
        asyncio.run(_run(args.reset))
    except Exception as exc:
        print(f"Order seed failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
