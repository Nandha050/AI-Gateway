from __future__ import annotations

import json
import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.database.models import EvaluationResult

_COST_QUANT = Decimal("0.000001")
_PCT_QUANT = Decimal("0.01")


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank / linear interpolated percentile; returns None when empty."""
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


def _avg(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def compute_group_metrics(results: list[EvaluationResult]) -> dict[str, Any]:
    """Compute genuine quality, latency, reliability, token, and cost metrics from DB rows.

    Returns None (never fabricated 0) when a measurement is unavailable.
    """
    total_cases = len(results)
    success_rows = [r for r in results if r.status == "success"]
    failed_rows = [r for r in results if r.status != "success"]

    exact_scores: list[float] = []
    contains_scores: list[float] = []
    schema_scores: list[float] = []
    judge_scores: list[float] = []
    case_quality_scores: list[float] = []

    for r in success_rows:
        try:
            score_map = json.loads(r.scores or "{}")
        except ValueError:
            score_map = {}
        row_vals: list[float] = []
        for key, bucket in (
            ("exact_match", exact_scores),
            ("contains_match", contains_scores),
            ("json_schema", schema_scores),
            ("llm_judge", judge_scores),
        ):
            entry = score_map.get(key)
            if isinstance(entry, dict) and entry.get("score") is not None:
                val = float(entry["score"])
                bucket.append(val)
                row_vals.append(val)
        if row_vals:
            case_quality_scores.append(sum(row_vals) / len(row_vals))

    latencies = [float(r.latency_ms) for r in results if r.latency_ms is not None]

    in_tokens = [int(r.input_tokens) for r in results if r.input_tokens is not None]
    out_tokens = [int(r.output_tokens) for r in results if r.output_tokens is not None]
    tot_tokens = [int(r.total_tokens) for r in results if r.total_tokens is not None]
    # Include billable actual cost even on failed requests!
    costs = [Decimal(str(r.actual_cost_inr)) for r in results if r.actual_cost_inr is not None]
    total_cost = sum(costs, Decimal("0")).quantize(_COST_QUANT, rounding=ROUND_HALF_UP)

    avg_cost_per_case = (
        (total_cost / Decimal(len(costs))).quantize(_COST_QUANT, rounding=ROUND_HALF_UP)
        if costs
        else None
    )
    cost_per_success = (
        (total_cost / Decimal(len(success_rows))).quantize(_COST_QUANT, rounding=ROUND_HALF_UP)
        if success_rows and costs
        else None
    )
    failure_rate = (
        float(
            ((Decimal(len(failed_rows)) / Decimal(total_cases)) * Decimal("100")).quantize(
                _PCT_QUANT, rounding=ROUND_HALF_UP
            )
        )
        if total_cases > 0
        else None
    )

    return {
        "total_cases": total_cases,
        "successful_cases": len(success_rows),
        "failed_cases": len(failed_rows),
        "failure_rate_percent": failure_rate,
        "exact_match_accuracy": _avg(exact_scores),
        "contains_match_score": _avg(contains_scores),
        "json_schema_pass_rate": _avg(schema_scores),
        "llm_judge_score": _avg(judge_scores),
        "quality_score": _avg(case_quality_scores),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "p50_latency_ms": percentile(latencies, 50),
        "p95_latency_ms": percentile(latencies, 95),
        "total_input_tokens": sum(in_tokens) if in_tokens else None,
        "total_output_tokens": sum(out_tokens) if out_tokens else None,
        "total_tokens": sum(tot_tokens) if tot_tokens else None,
        "total_cost_inr": str(total_cost),
        "avg_cost_per_case_inr": str(avg_cost_per_case) if avg_cost_per_case is not None else None,
        "cost_per_successful_case_inr": (
            str(cost_per_success) if cost_per_success is not None else None
        ),
    }


def compute_configuration_breakdown(
    results: list[EvaluationResult],
    *,
    weights: dict[str, float] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Group results by (prompt_version, requested_model) and compute documented winners."""
    w = weights or {"quality": 0.6, "latency": 0.2, "cost": 0.2}
    w_q = float(w.get("quality", 0.6))
    w_l = float(w.get("latency", 0.2))
    w_c = float(w.get("cost", 0.2))
    w_sum = w_q + w_l + w_c
    if w_sum <= 0:
        w_q, w_l, w_c, w_sum = 0.6, 0.2, 0.2, 1.0

    groups: dict[tuple[str, str], list[EvaluationResult]] = {}
    for r in results:
        pv_label = (
            f"v{r.prompt_version_number}"
            if r.prompt_version_number is not None
            else (str(r.prompt_version_id)[:8] if r.prompt_version_id else "unknown")
        )
        key = (pv_label, r.requested_model)
        groups.setdefault(key, []).append(r)

    configs: list[dict[str, Any]] = []
    for (pv_label, model), rows in sorted(groups.items()):
        m = compute_group_metrics(rows)
        first = rows[0]
        configs.append(
            {
                "label": f"{pv_label} + {model}",
                "prompt_version_id": str(first.prompt_version_id) if first.prompt_version_id else None,
                "prompt_version": pv_label,
                "requested_model": model,
                "actual_providers": sorted({r.actual_provider for r in rows if r.actual_provider}),
                "actual_models": sorted({r.actual_model for r in rows if r.actual_model}),
                **m,
            }
        )

    # Compute normalized weighted overall_score across configurations.
    lat_vals = [c["avg_latency_ms"] for c in configs if c["avg_latency_ms"] is not None]
    cost_vals = [float(c["total_cost_inr"]) for c in configs]
    max_lat = max(lat_vals) if lat_vals else 0.0
    max_cost = max(cost_vals) if cost_vals else 0.0

    for c in configs:
        q = float(c["quality_score"]) if c["quality_score"] is not None else 0.0
        l_norm = (
            1.0 - (float(c["avg_latency_ms"]) / max_lat)
            if (c["avg_latency_ms"] is not None and max_lat > 0)
            else 1.0
        )
        c_norm = 1.0 - (float(c["total_cost_inr"]) / max_cost) if max_cost > 0 else 1.0
        c["overall_score"] = round(((w_q * q) + (w_l * l_norm) + (w_c * c_norm)) / w_sum, 4)

    with_quality = [c for c in configs if c["quality_score"] is not None]
    with_lat = [c for c in configs if c["avg_latency_ms"] is not None]
    with_cost = [c for c in configs if c["total_cases"] > 0]

    winners = {
        "highest_accuracy": (
            max(with_quality, key=lambda c: float(c["quality_score"]))["label"]
            if with_quality
            else None
        ),
        "lowest_latency": (
            min(with_lat, key=lambda c: float(c["avg_latency_ms"]))["label"]
            if with_lat
            else None
        ),
        "lowest_cost": (
            min(with_cost, key=lambda c: float(c["total_cost_inr"]))["label"]
            if with_cost
            else None
        ),
        "best_overall": (
            max(configs, key=lambda c: float(c["overall_score"]))["label"]
            if configs
            else None
        ),
        "criteria": (
            f"Normalized weighted score: quality={w_q}, latency={w_l} (lower is better), "
            f"cost={w_c} (lower is better)."
        ),
    }
    return configs, winners
