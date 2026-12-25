from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.database.models import ModelPricing
from app.gateway.model_catalog import ModelCatalog

_MILLION = Decimal("1000000")
_USD_QUANT = Decimal("0.00000001")
_INR_QUANT = Decimal("0.000001")
_DEFAULT_PRICING_VERSION = "2026-01-default"


@dataclass(frozen=True)
class PricingRate:
    provider: str
    model: str
    input_price_per_1m: Decimal
    output_price_per_1m: Decimal
    currency: str
    pricing_version: str


@dataclass(frozen=True)
class CostBreakdown:
    input_cost: Decimal
    output_cost: Decimal
    total_cost: Decimal
    currency: str
    cost_inr: Decimal
    exchange_rate: Decimal
    pricing_version: str
    is_estimated: bool


class CostCalculationService:
    """Centralized Decimal-based cost calculator backed by versioned ModelPricing."""

    def __init__(
        self,
        *,
        catalog: ModelCatalog,
        usd_to_inr_rate: Decimal,
    ) -> None:
        self._catalog = catalog
        self._usd_to_inr_rate = usd_to_inr_rate

    @classmethod
    def from_settings(cls, settings: Settings, catalog: ModelCatalog) -> "CostCalculationService":
        return cls(catalog=catalog, usd_to_inr_rate=settings.usd_to_inr_rate)

    @property
    def usd_to_inr_rate(self) -> Decimal:
        return self._usd_to_inr_rate

    async def ensure_default_pricing_seeded(self, session: AsyncSession) -> None:
        """Seed active model_pricing rows from ModelCatalog if not yet present."""
        for spec in self._catalog.list_models():
            existing = (
                await session.execute(
                    select(ModelPricing).where(
                        ModelPricing.provider == spec.provider,
                        ModelPricing.model == spec.model,
                        ModelPricing.pricing_version == _DEFAULT_PRICING_VERSION,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    ModelPricing(
                        provider=spec.provider,
                        model=spec.model,
                        input_price_per_1m=Decimal(str(spec.input_price_per_1m)),
                        output_price_per_1m=Decimal(str(spec.output_price_per_1m)),
                        currency="USD",
                        pricing_version=_DEFAULT_PRICING_VERSION,
                        is_active=True,
                    )
                )
        await session.commit()

    async def resolve_rate(
        self,
        session: AsyncSession | None,
        provider: str,
        model: str,
    ) -> PricingRate:
        """Look up active DB pricing, falling back to ModelCatalog benchmark rates."""
        if session is not None:
            record = (
                await session.execute(
                    select(ModelPricing)
                    .where(
                        ModelPricing.provider == provider,
                        ModelPricing.model == model,
                        ModelPricing.is_active.is_(True),
                    )
                    .order_by(ModelPricing.effective_from.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if record is not None:
                return PricingRate(
                    provider=record.provider,
                    model=record.model,
                    input_price_per_1m=Decimal(str(record.input_price_per_1m)),
                    output_price_per_1m=Decimal(str(record.output_price_per_1m)),
                    currency=record.currency,
                    pricing_version=record.pricing_version,
                )

        spec = self._catalog.get_model(provider, model)
        if spec is not None:
            return PricingRate(
                provider=spec.provider,
                model=spec.model,
                input_price_per_1m=Decimal(str(spec.input_price_per_1m)),
                output_price_per_1m=Decimal(str(spec.output_price_per_1m)),
                currency="USD",
                pricing_version=_DEFAULT_PRICING_VERSION,
            )

        return PricingRate(
            provider=provider,
            model=model,
            input_price_per_1m=Decimal("0"),
            output_price_per_1m=Decimal("0"),
            currency="USD",
            pricing_version="unpriced",
        )

    def calculate(
        self,
        *,
        rate: PricingRate,
        input_tokens: int,
        output_tokens: int,
        is_estimated: bool = False,
    ) -> CostBreakdown:
        """Compute exact Decimal input, output, total cost, and INR conversion."""
        in_tok = Decimal(max(0, int(input_tokens)))
        out_tok = Decimal(max(0, int(output_tokens)))

        input_cost = ((in_tok / _MILLION) * rate.input_price_per_1m).quantize(
            _USD_QUANT, rounding=ROUND_HALF_UP
        )
        output_cost = ((out_tok / _MILLION) * rate.output_price_per_1m).quantize(
            _USD_QUANT, rounding=ROUND_HALF_UP
        )
        total_cost = (input_cost + output_cost).quantize(_USD_QUANT, rounding=ROUND_HALF_UP)

        exchange_rate = Decimal("1") if rate.currency.upper() == "INR" else self._usd_to_inr_rate
        cost_inr = (total_cost * exchange_rate).quantize(_INR_QUANT, rounding=ROUND_HALF_UP)

        return CostBreakdown(
            input_cost=input_cost,
            output_cost=output_cost,
            total_cost=total_cost,
            currency=rate.currency.upper(),
            cost_inr=cost_inr,
            exchange_rate=exchange_rate,
            pricing_version=rate.pricing_version,
            is_estimated=is_estimated,
        )

    async def list_active_pricing(self, session: AsyncSession) -> list[ModelPricing]:
        rows = (
            await session.execute(
                select(ModelPricing)
                .where(ModelPricing.is_active.is_(True))
                .order_by(ModelPricing.provider.asc(), ModelPricing.model.asc())
            )
        ).scalars().all()
        return list(rows)
