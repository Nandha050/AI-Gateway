from __future__ import annotations

import math
from decimal import Decimal, ROUND_HALF_UP

_PCT_QUANT = Decimal("0.01")
_COST_QUANT = Decimal("0.000001")

# Documented error-rate status set: provider/server errors and timeouts count as failures;
# client blocks (guardrails), rate limits (429), and cancellations are tracked separately.
ERROR_STATUSES: frozenset[str] = frozenset({"error", "timeout"})


def compute_percentile(values: list[float], pct: float) -> float | None:
    """Linearly interpolated percentile (Hyndman-Fan type 7).

    P50 is the median; P95 is the latency at or below which 95% of observations fall.
    Returns None when no observations exist (never fabricates 0).
    """
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(ordered[low], 2)
    frac = rank - low
    return round(ordered[low] + frac * (ordered[high] - ordered[low]), 2)


def compute_rate_percent(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return float(
        ((Decimal(numerator) / Decimal(denominator)) * Decimal("100")).quantize(
            _PCT_QUANT, rounding=ROUND_HALF_UP
        )
    )


def round_cost(value: Decimal) -> Decimal:
    return value.quantize(_COST_QUANT, rounding=ROUND_HALF_UP)
