from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select

from app.database.connection import DatabaseManager
from app.database.models import Order, RefundStatus
from app.refund_agent.repositories.order_repository import OrderRepository
from app.refund_agent.tools.calculate_refund import calculate_refund_tool
from app.refund_agent.tools.check_refund_policy import check_refund_policy_tool
from app.refund_agent.tools.get_order import get_order_tool
from app.refund_agent.tools.process_refund import process_refund_tool
from scripts.seed_orders import MOCK_ORDERS, seed_orders


@pytest.mark.asyncio
async def test_seed_orders_is_idempotent(db_manager: DatabaseManager) -> None:
    async with db_manager.session_factory() as session:
        inserted1, reset1, skipped1 = await seed_orders(session)
        assert inserted1 == len(MOCK_ORDERS)
        assert reset1 == 0
        assert skipped1 == 0

        inserted2, reset2, skipped2 = await seed_orders(session)
        assert inserted2 == 0
        assert reset2 == 0
        assert skipped2 == len(MOCK_ORDERS)

        total = (await session.execute(select(func.count(Order.id)))).scalar_one()
        assert total == len(MOCK_ORDERS)


@pytest.mark.asyncio
async def test_get_order_existing_and_unknown(db_manager: DatabaseManager) -> None:
    repo = OrderRepository()
    async with db_manager.session_factory() as session:
        await seed_orders(session)

        ok, found = await get_order_tool(session, repo, {"order_id": "ord101"})
        assert ok is True
        assert found["order_id"] == "ORD101"
        assert found["amount"] == 1500.0
        assert found["status"] == "delivered"
        assert found["return_eligible"] is True
        assert "customer_email" not in found

        ok_missing, missing = await get_order_tool(session, repo, {"order_id": "ORD999"})
        assert ok_missing is False
        assert missing["error"] == "ORDER_NOT_FOUND"


@pytest.mark.asyncio
async def test_check_refund_policy_all_scenarios(db_manager: DatabaseManager) -> None:
    repo = OrderRepository()
    async with db_manager.session_factory() as session:
        await seed_orders(session)

        ok, r101 = await check_refund_policy_tool(session, repo, {"order_id": "ORD101"})
        assert ok is True and r101["eligible"] is True

        ok, r102 = await check_refund_policy_tool(session, repo, {"order_id": "ORD102"})
        assert ok is True and r102["eligible"] is False
        assert r102["error"] == "NOT_RETURN_ELIGIBLE"

        ok, r103 = await check_refund_policy_tool(session, repo, {"order_id": "ORD103"})
        assert ok is True and r103["eligible"] is False
        assert r103["error"] == "ORDER_NOT_DELIVERED"

        ok, r105 = await check_refund_policy_tool(session, repo, {"order_id": "ORD105"})
        assert ok is True and r105["eligible"] is False
        assert r105["error"] == "ORDER_CANCELLED"

        ok, r999 = await check_refund_policy_tool(session, repo, {"order_id": "ORD999"})
        assert ok is False and r999["eligible"] is False
        assert r999["error"] == "ORDER_NOT_FOUND"

        # Mark ORD104 processing and verify rejection
        ord104 = await repo.get_by_order_id(session, "ORD104")
        assert ord104 is not None
        ord104.refund_status = RefundStatus.PROCESSING.value
        await session.commit()

        ok, r104 = await check_refund_policy_tool(session, repo, {"order_id": "ORD104"})
        assert ok is True and r104["eligible"] is False
        assert r104["error"] == "REFUND_IN_PROGRESS"


@pytest.mark.asyncio
async def test_calculate_refund_eligible_and_ineligible(db_manager: DatabaseManager) -> None:
    repo = OrderRepository()
    async with db_manager.session_factory() as session:
        await seed_orders(session)

        ok, calc = await calculate_refund_tool(session, repo, {"order_id": "ORD101"})
        assert ok is True
        assert calc["original_amount"] == 1500
        assert calc["refund_amount"] == 1500
        assert calc["currency"] == "INR"

        ok_inelig, inelig = await calculate_refund_tool(session, repo, {"order_id": "ORD102"})
        assert ok_inelig is False
        assert inelig["error"] == "NOT_RETURN_ELIGIBLE"

        ok_ship, ship = await calculate_refund_tool(session, repo, {"order_id": "ORD103"})
        assert ok_ship is False
        assert ship["error"] == "ORDER_NOT_DELIVERED"


@pytest.mark.asyncio
async def test_process_refund_amount_mismatch_and_duplicate_prevention(
    db_manager: DatabaseManager,
) -> None:
    repo = OrderRepository()
    async with db_manager.session_factory() as session:
        await seed_orders(session)

        ok_bad, bad = await process_refund_tool(
            session, repo, {"order_id": "ORD101", "refund_amount": 999}
        )
        assert ok_bad is False
        assert bad["error"] == "AMOUNT_MISMATCH"

        ok_inelig, inelig = await process_refund_tool(
            session, repo, {"order_id": "ORD102", "refund_amount": 2500}
        )
        assert ok_inelig is False
        assert inelig["error"] == "NOT_RETURN_ELIGIBLE"

        ok_first, first = await process_refund_tool(
            session, repo, {"order_id": "ORD101", "refund_amount": 1500}
        )
        assert ok_first is True
        assert first["success"] is True
        assert first["refund_status"] == "refunded"
        assert first["refund_amount"] == 1500

        # Duplicate refund attempt must fail cleanly
        ok_dup, dup = await process_refund_tool(
            session, repo, {"order_id": "ORD101", "refund_amount": 1500}
        )
        assert ok_dup is False
        assert dup["error"] == "ALREADY_REFUNDED"


@pytest.mark.asyncio
async def test_process_refund_concurrent_requests_only_one_succeeds(
    db_manager: DatabaseManager,
) -> None:
    repo = OrderRepository()
    async with db_manager.session_factory() as session:
        await seed_orders(session)

    async def attempt() -> tuple[bool, dict[str, object]]:
        async with db_manager.session_factory() as s:
            return await process_refund_tool(
                s, repo, {"order_id": "ORD104", "refund_amount": 3000}
            )

    results = await asyncio.gather(attempt(), attempt(), attempt())
    succeeded = [r for r in results if r[0] is True]
    failed = [r for r in results if r[0] is False]
    assert len(succeeded) == 1
    assert len(failed) == 2
    for _, payload in failed:
        assert payload["error"] == "ALREADY_REFUNDED"
