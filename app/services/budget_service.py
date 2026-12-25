from __future__ import annotations

import asyncio
import calendar
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BudgetExceededError
from app.database.models import (
    BudgetAlert,
    BudgetReservation,
    ReservationStatus,
    TeamBudget,
)
from app.schemas.budget import TeamBudgetUpsert

logger = logging.getLogger(__name__)

_PCT_QUANT = Decimal("0.01")
_INR_QUANT = Decimal("0.000001")

# Process-local per-team lock ensures strict serialization on SQLite tests
# alongside PostgreSQL's atomic conditional UPDATE row-level lock.
_TEAM_LOCKS: dict[uuid.UUID, asyncio.Lock] = {}


def _get_team_lock(team_id: uuid.UUID) -> asyncio.Lock:
    lock = _TEAM_LOCKS.get(team_id)
    if lock is None:
        lock = asyncio.Lock()
        _TEAM_LOCKS[team_id] = lock
    return lock


def compute_period_bounds(
    period: str,
    *,
    now: datetime | None = None,
    custom_start: datetime | None = None,
    custom_end: datetime | None = None,
) -> tuple[datetime, datetime]:
    ref = now or datetime.now(timezone.utc)
    if period == "daily":
        start = ref.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=1)
    if period == "custom" and custom_start is not None and custom_end is not None:
        return custom_start, custom_end
    start = ref.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_day = calendar.monthrange(ref.year, ref.month)[1]
    end = start.replace(day=last_day, hour=23, minute=59, second=59, microsecond=999999)
    return start, end


def parse_thresholds(raw: str) -> list[int]:
    values: list[int] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            num = int(cleaned)
            if 1 <= num <= 100:
                values.append(num)
        except ValueError:
            continue
    return sorted(set(values)) or [50, 80, 90, 100]


@dataclass(frozen=True)
class ReservationHandle:
    budget_id: uuid.UUID
    reservation_id: uuid.UUID
    request_id: str
    reserved_inr: Decimal


class BudgetService:
    """Concurrency-safe team budget management, atomic reservation, and reconciliation."""

    def __init__(self, *, reservation_ttl_seconds: int = 300) -> None:
        self._reservation_ttl_seconds = reservation_ttl_seconds

    async def get_active_budget(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
    ) -> TeamBudget | None:
        result = await session.execute(
            select(TeamBudget)
            .where(TeamBudget.team_id == team_id, TeamBudget.is_active.is_(True))
            .order_by(TeamBudget.updated_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_alerts(
        self,
        session: AsyncSession,
        budget_id: uuid.UUID,
    ) -> list[BudgetAlert]:
        result = await session.execute(
            select(BudgetAlert)
            .where(BudgetAlert.budget_id == budget_id)
            .order_by(BudgetAlert.threshold_percent.asc())
        )
        return list(result.scalars().all())

    async def upsert_budget(
        self,
        session: AsyncSession,
        team_id: uuid.UUID,
        payload: TeamBudgetUpsert,
    ) -> TeamBudget:
        """Create or update a team's single active budget without duplicating rows."""
        start, end = compute_period_bounds(
            payload.budget_period,
            custom_start=payload.period_start,
            custom_end=payload.period_end,
        )
        thresholds_str = ",".join(str(v) for v in payload.alert_thresholds)

        existing = await self.get_active_budget(session, team_id)
        if existing is not None:
            existing.budget_amount = payload.budget_amount
            existing.currency = payload.currency
            existing.budget_period = payload.budget_period
            existing.period_start = start
            existing.period_end = end
            existing.alert_threshold = thresholds_str
            existing.hard_limit_enabled = payload.hard_limit_enabled
            await session.commit()
            await session.refresh(existing)
            return existing

        budget = TeamBudget(
            team_id=team_id,
            budget_amount=payload.budget_amount,
            currency=payload.currency,
            budget_period=payload.budget_period,
            period_start=start,
            period_end=end,
            spent_amount=Decimal("0"),
            reserved_amount=Decimal("0"),
            alert_threshold=thresholds_str,
            hard_limit_enabled=payload.hard_limit_enabled,
            is_active=True,
        )
        session.add(budget)
        await session.commit()
        await session.refresh(budget)
        return budget

    async def recover_expired_reservations(
        self,
        session: AsyncSession,
        team_id: uuid.UUID | None = None,
    ) -> int:
        """Release expired in-flight reservations left behind by crashes."""
        now = datetime.now(timezone.utc)
        stmt = select(BudgetReservation).where(
            BudgetReservation.status == ReservationStatus.RESERVED.value,
            BudgetReservation.expires_at <= now,
        )
        if team_id is not None:
            stmt = stmt.where(BudgetReservation.team_id == team_id)

        expired_rows = (await session.execute(stmt)).scalars().all()
        recovered = 0
        for res in expired_rows:
            updated = await session.execute(
                update(BudgetReservation)
                .where(
                    BudgetReservation.id == res.id,
                    BudgetReservation.status == ReservationStatus.RESERVED.value,
                )
                .values(status=ReservationStatus.EXPIRED.value)
            )
            if updated.rowcount == 1:
                budget = (
                    await session.execute(
                        select(TeamBudget).where(TeamBudget.id == res.budget_id)
                    )
                ).scalar_one_or_none()
                if budget is not None:
                    current_reserved = Decimal(str(budget.reserved_amount))
                    budget.reserved_amount = max(
                        Decimal("0"), current_reserved - Decimal(str(res.reserved_inr))
                    )
                recovered += 1

        if recovered > 0:
            await session.commit()
            logger.warning("Recovered %d expired budget reservations.", recovered)
        return recovered

    async def reserve(
        self,
        session: AsyncSession,
        *,
        team_id: uuid.UUID,
        request_id: str,
        estimated_cost_inr: Decimal,
    ) -> ReservationHandle | None:
        """Atomically reserve estimated cost before calling an LLM provider.

        Returns None when the team has no active budget configured.
        Raises BudgetExceededError (HTTP 429) if hard limit prevents reservation.
        """
        est = max(Decimal("0"), estimated_cost_inr).quantize(_INR_QUANT, rounding=ROUND_HALF_UP)
        async with _get_team_lock(team_id):
            await self.recover_expired_reservations(session, team_id=team_id)

            budget = await self.get_active_budget(session, team_id)
            if budget is None:
                return None

            # Atomic conditional UPDATE guarantees two concurrent requests cannot
            # both reserve beyond budget_amount.
            stmt = (
                update(TeamBudget)
                .where(
                    TeamBudget.id == budget.id,
                    TeamBudget.is_active.is_(True),
                    (
                        (TeamBudget.hard_limit_enabled.is_(False))
                        | (
                            (TeamBudget.spent_amount + TeamBudget.reserved_amount + est)
                            <= TeamBudget.budget_amount
                        )
                    ),
                )
                .values(reserved_amount=TeamBudget.reserved_amount + est)
            )
            result = await session.execute(stmt)
            if result.rowcount != 1:
                await session.rollback()
                await session.refresh(budget)
                spent = Decimal(str(budget.spent_amount))
                reserved = Decimal(str(budget.reserved_amount))
                limit = Decimal(str(budget.budget_amount))
                remaining = max(Decimal("0"), limit - spent - reserved)
                exhausted = (spent + reserved) >= limit
                code = "team_budget_exceeded" if exhausted else "budget_reservation_exceeded"
                msg = (
                    "Your team's monthly budget has been exhausted."
                    if exhausted
                    else (
                        f"Estimated request cost ({est} {budget.currency}) exceeds "
                        f"remaining available budget ({remaining} {budget.currency})."
                    )
                )
                raise BudgetExceededError(
                    msg,
                    code=code,
                    budget_info={
                        "currency": budget.currency,
                        "budget_amount": str(limit),
                        "spent_amount": str(spent),
                        "reserved_amount": str(reserved),
                        "remaining_amount": str(remaining),
                    },
                )

            expires_at = datetime.now(timezone.utc) + timedelta(
                seconds=self._reservation_ttl_seconds
            )
            reservation = BudgetReservation(
                team_id=team_id,
                budget_id=budget.id,
                request_id=request_id,
                reserved_inr=est,
                status=ReservationStatus.RESERVED.value,
                expires_at=expires_at,
            )
            session.add(reservation)
            await session.commit()
            await session.refresh(reservation)

            return ReservationHandle(
                budget_id=budget.id,
                reservation_id=reservation.id,
                request_id=request_id,
                reserved_inr=est,
            )

    async def reconcile(
        self,
        session: AsyncSession,
        handle: ReservationHandle | None,
        *,
        actual_cost_inr: Decimal,
    ) -> list[int]:
        """Idempotently settle reservation against actual cost and record threshold alerts."""
        if handle is None:
            return []

        actual = max(Decimal("0"), actual_cost_inr).quantize(_INR_QUANT, rounding=ROUND_HALF_UP)
        triggered_thresholds: list[int] = []

        async with _get_team_lock(
            (
                await session.execute(
                    select(TeamBudget.team_id).where(TeamBudget.id == handle.budget_id)
                )
            ).scalar_one()
        ):
            updated = await session.execute(
                update(BudgetReservation)
                .where(
                    BudgetReservation.id == handle.reservation_id,
                    BudgetReservation.status == ReservationStatus.RESERVED.value,
                )
                .values(
                    status=ReservationStatus.RECONCILED.value,
                    actual_inr=actual,
                )
            )
            if updated.rowcount != 1:
                await session.rollback()
                return []

            budget = (
                await session.execute(
                    select(TeamBudget).where(TeamBudget.id == handle.budget_id)
                )
            ).scalar_one()
            budget.reserved_amount = max(
                Decimal("0"),
                Decimal(str(budget.reserved_amount)) - handle.reserved_inr,
            )
            budget.spent_amount = Decimal(str(budget.spent_amount)) + actual

            budget_amount = Decimal(str(budget.budget_amount))
            if budget_amount > Decimal("0"):
                consumed_pct = (
                    (budget.spent_amount / budget_amount) * Decimal("100")
                ).quantize(_PCT_QUANT, rounding=ROUND_HALF_UP)
                existing_thresholds = {
                    row.threshold_percent
                    for row in await self.get_alerts(session, budget.id)
                }
                for threshold in parse_thresholds(budget.alert_threshold):
                    if consumed_pct >= Decimal(threshold) and threshold not in existing_thresholds:
                        session.add(
                            BudgetAlert(
                                team_id=budget.team_id,
                                budget_id=budget.id,
                                threshold_percent=threshold,
                                consumed_percent=consumed_pct,
                                spent_inr=budget.spent_amount,
                                budget_amount=budget_amount,
                            )
                        )
                        triggered_thresholds.append(threshold)
                        logger.warning(
                            "Budget threshold crossed",
                            extra={
                                "team_id": str(budget.team_id),
                                "threshold_pct": threshold,
                                "consumed_pct": str(consumed_pct),
                            },
                        )

            await session.commit()
        return triggered_thresholds

    async def release(
        self,
        session: AsyncSession,
        handle: ReservationHandle | None,
    ) -> None:
        """Idempotently release a reservation when a provider request fails without cost."""
        if handle is None:
            return

        team_id_res = await session.execute(
            select(TeamBudget.team_id).where(TeamBudget.id == handle.budget_id)
        )
        team_id = team_id_res.scalar_one_or_none()
        if team_id is None:
            return

        async with _get_team_lock(team_id):
            updated = await session.execute(
                update(BudgetReservation)
                .where(
                    BudgetReservation.id == handle.reservation_id,
                    BudgetReservation.status == ReservationStatus.RESERVED.value,
                )
                .values(status=ReservationStatus.RELEASED.value)
            )
            if updated.rowcount != 1:
                await session.rollback()
                return

            budget = (
                await session.execute(
                    select(TeamBudget).where(TeamBudget.id == handle.budget_id)
                )
            ).scalar_one_or_none()
            if budget is not None:
                budget.reserved_amount = max(
                    Decimal("0"),
                    Decimal(str(budget.reserved_amount)) - handle.reserved_inr,
                )
            await session.commit()
