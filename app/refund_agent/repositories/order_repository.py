from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Order, OrderStatus, RefundStatus


class OrderRepository:
    """Async repository encapsulating all PostgreSQL/SQLite order queries."""

    async def get_by_order_id(
        self,
        session: AsyncSession,
        order_id: str,
        *,
        for_update: bool = False,
    ) -> Order | None:
        normalized = order_id.strip().upper()
        stmt = select(Order).where(Order.order_id == normalized)
        if for_update:
            stmt = stmt.with_for_update()
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_orders(self, session: AsyncSession) -> list[Order]:
        result = await session.execute(select(Order).order_by(Order.order_id.asc()))
        return list(result.scalars().all())

    async def mark_refunded_atomic(
        self,
        session: AsyncSession,
        *,
        order_id: str,
        refund_amount: Decimal,
    ) -> Order | None:
        """Atomically transition an eligible un-refunded order to refunded.

        Uses a conditional UPDATE predicate in addition to row locking so that
        simultaneous duplicate refund requests can never double-refund even on
        engines without SELECT ... FOR UPDATE (such as SQLite in unit tests).
        """
        normalized = order_id.strip().upper()
        stmt = (
            update(Order)
            .where(
                Order.order_id == normalized,
                Order.status == OrderStatus.DELIVERED.value,
                Order.return_eligible.is_(True),
                Order.refund_status == RefundStatus.NONE.value,
            )
            .values(
                refund_status=RefundStatus.REFUNDED.value,
                refund_amount=refund_amount,
            )
        )
        result = await session.execute(stmt)
        if (result.rowcount or 0) != 1:
            return None
        return await self.get_by_order_id(session, normalized)
