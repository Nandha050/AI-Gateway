from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import (
    CacheAnalyticsEvent,
    RequestTrace,
    Team,
    TraceProviderAttempt,
    UsageRecord,
)
from app.observability.trace_metrics import (
    ERROR_STATUSES,
    compute_percentile,
    compute_rate_percent,
    round_cost,
)


def resolve_time_window(
    time_from: datetime | None,
    time_to: datetime | None,
) -> tuple[datetime, datetime]:
    """Normalize UTC time window; defaults to the last 24 hours."""
    end = time_to.astimezone(timezone.utc) if time_to else datetime.now(timezone.utc)
    start = time_from.astimezone(timezone.utc) if time_from else (end - timedelta(hours=24))
    return start, end


class TraceAnalyticsService:
    """Computes genuine observability metrics from persisted RequestTrace and Phase 3/4 tables."""

    def _base_filters(
        self,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> list[Any]:
        filters: list[Any] = [
            RequestTrace.created_at >= start,
            RequestTrace.created_at <= end,
        ]
        if team_id is not None:
            filters.append(RequestTrace.team_id == team_id)
        if provider:
            filters.append(RequestTrace.actual_provider == provider.strip().lower())
        if model:
            filters.append(RequestTrace.actual_model == model.strip())
        return filters

    async def get_overview(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        filters = self._base_filters(start=start, end=end, team_id=team_id)

        # Single aggregated query for counts, tokens, and actual cost (no cache-hit double spend).
        rows = (
            await session.execute(
                select(
                    RequestTrace.status,
                    func.count(RequestTrace.id),
                    func.sum(RequestTrace.input_tokens),
                    func.sum(RequestTrace.output_tokens),
                    func.sum(RequestTrace.total_tokens),
                    func.sum(RequestTrace.cost_inr),
                    func.avg(RequestTrace.latency_ms),
                )
                .where(*filters)
                .group_by(RequestTrace.status)
            )
        ).all()

        total_requests = 0
        status_counts: dict[str, int] = {}
        in_tok_total = 0
        out_tok_total = 0
        tot_tok_total = 0
        has_token_data = False
        cost_total = Decimal("0")
        has_cost_data = False
        weighted_lat_sum = 0.0
        weighted_lat_count = 0

        for status_val, cnt, in_tok, out_tok, tot_tok, cost_sum, avg_lat in rows:
            c = int(cnt or 0)
            total_requests += c
            status_counts[str(status_val)] = c
            if in_tok is not None:
                in_tok_total += int(in_tok)
                has_token_data = True
            if out_tok is not None:
                out_tok_total += int(out_tok)
                has_token_data = True
            if tot_tok is not None:
                tot_tok_total += int(tot_tok)
                has_token_data = True
            if cost_sum is not None:
                cost_total += Decimal(str(cost_sum))
                has_cost_data = True
            if avg_lat is not None and c > 0:
                weighted_lat_sum += float(avg_lat) * c
                weighted_lat_count += c

        successful = status_counts.get("success", 0)
        failed = sum(status_counts.get(s, 0) for s in ERROR_STATUSES)
        blocked = status_counts.get("blocked", 0)
        rate_limited = status_counts.get("rate_limited", 0)
        budget_exceeded = status_counts.get("budget_exceeded", 0)

        lat_rows = (
            await session.execute(select(RequestTrace.latency_ms).where(*filters))
        ).scalars().all()
        latencies = [float(v) for v in lat_rows if v is not None]

        cache_metrics = await self.get_cache_metrics(session, start=start, end=end, team_id=team_id)

        return {
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "total_requests": total_requests,
            "successful_requests": successful,
            "failed_requests": failed,
            "blocked_requests": blocked,
            "rate_limited_requests": rate_limited,
            "budget_exceeded_requests": budget_exceeded,
            "success_rate_percent": compute_rate_percent(successful, total_requests),
            "error_rate_percent": compute_rate_percent(failed, total_requests),
            "avg_latency_ms": (
                round(weighted_lat_sum / weighted_lat_count, 2) if weighted_lat_count > 0 else None
            ),
            "p50_latency_ms": compute_percentile(latencies, 50),
            "p95_latency_ms": compute_percentile(latencies, 95),
            "p99_latency_ms": compute_percentile(latencies, 99),
            "total_input_tokens": in_tok_total if has_token_data else None,
            "total_output_tokens": out_tok_total if has_token_data else None,
            "total_tokens": tot_tok_total if has_token_data else None,
            "total_cost_inr": str(round_cost(cost_total)) if has_cost_data else "0.000000",
            "cache_hit_rate_percent": cache_metrics["hit_rate_percent"],
            "estimated_cache_savings_inr": cache_metrics["estimated_cost_avoided_inr"],
            "error_rate_definition": "Percentage of requests with status in ('error', 'timeout').",
        }

    async def get_request_timeseries(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        interval: str = "hour",
        team_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        filters = self._base_filters(start=start, end=end, team_id=team_id)
        rows = (
            await session.execute(
                select(RequestTrace.created_at, RequestTrace.status).where(*filters)
            )
        ).all()

        buckets: dict[str, dict[str, Any]] = {}
        for ts, status_val in rows:
            dt = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
            if interval == "minute":
                key = dt.strftime("%Y-%m-%dT%H:%M:00Z")
            elif interval == "day":
                key = dt.strftime("%Y-%m-%dT00:00:00Z")
            else:
                key = dt.strftime("%Y-%m-%dT%H:00:00Z")
            bucket = buckets.setdefault(
                key, {"bucket": key, "total": 0, "success": 0, "failed": 0, "blocked": 0, "rate_limited": 0}
            )
            bucket["total"] += 1
            if status_val == "success":
                bucket["success"] += 1
            elif status_val in ERROR_STATUSES:
                bucket["failed"] += 1
            elif status_val == "blocked":
                bucket["blocked"] += 1
            elif status_val == "rate_limited":
                bucket["rate_limited"] += 1

        span_minutes = max(1.0, (end - start).total_seconds() / 60.0)
        total = len(rows)
        return {
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "interval": interval,
            "total_requests": total,
            "requests_per_minute": round(total / span_minutes, 3),
            "requests_per_hour": round(total / (span_minutes / 60.0), 2),
            "series": [buckets[k] for k in sorted(buckets.keys())],
        }

    async def get_latency_metrics(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        filters = self._base_filters(
            start=start, end=end, team_id=team_id, provider=provider, model=model
        )
        rows = (
            await session.execute(
                select(
                    RequestTrace.actual_provider,
                    RequestTrace.latency_ms,
                    RequestTrace.time_to_first_token_ms,
                ).where(*filters)
            )
        ).all()

        all_lat = [float(lat) for _, lat, _ in rows if lat is not None]
        all_ttft = [float(t) for _, _, t in rows if t is not None]

        by_provider: dict[str, list[float]] = {}
        for prov, lat, _ in rows:
            if prov and lat is not None:
                by_provider.setdefault(str(prov), []).append(float(lat))

        return {
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "observation_count": len(all_lat),
            "avg_latency_ms": round(sum(all_lat) / len(all_lat), 2) if all_lat else None,
            "p50_latency_ms": compute_percentile(all_lat, 50),
            "p95_latency_ms": compute_percentile(all_lat, 95),
            "p99_latency_ms": compute_percentile(all_lat, 99),
            "avg_ttft_ms": round(sum(all_ttft) / len(all_ttft), 2) if all_ttft else None,
            "p95_ttft_ms": compute_percentile(all_ttft, 95),
            "percentile_method": "Linear interpolation (Hyndman-Fan type 7).",
            "by_provider": [
                {
                    "provider": prov,
                    "count": len(vals),
                    "avg_latency_ms": round(sum(vals) / len(vals), 2),
                    "p50_latency_ms": compute_percentile(vals, 50),
                    "p95_latency_ms": compute_percentile(vals, 95),
                    "p99_latency_ms": compute_percentile(vals, 99),
                }
                for prov, vals in sorted(by_provider.items())
            ],
        }

    async def get_cost_metrics(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        # Financial cost source of truth is ALWAYS Phase 3 `usage_records`!
        u_filters: list[Any] = [
            UsageRecord.created_at >= start,
            UsageRecord.created_at <= end,
            UsageRecord.provider != "cache",
        ]
        if team_id is not None:
            u_filters.append(UsageRecord.team_id == team_id)

        rows = (
            await session.execute(
                select(
                    UsageRecord.provider,
                    UsageRecord.model,
                    UsageRecord.usage_source,
                    UsageRecord.request_status,
                    UsageRecord.cost_inr,
                    UsageRecord.created_at,
                ).where(*u_filters)
            )
        ).all()

        total_cost = Decimal("0")
        eval_cost = Decimal("0")
        success_count = 0
        by_provider: dict[str, Decimal] = {}
        by_model: dict[str, Decimal] = {}
        by_day: dict[str, Decimal] = {}

        for prov, model, source, req_status, cost_inr, ts in rows:
            c = Decimal(str(cost_inr or 0))
            total_cost += c
            if source in {"evaluation", "evaluation_judge"}:
                eval_cost += c
            if req_status == "success":
                success_count += 1
            by_provider[str(prov)] = by_provider.get(str(prov), Decimal("0")) + c
            by_model[str(model)] = by_model.get(str(model), Decimal("0")) + c
            dt = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
            day_key = dt.strftime("%Y-%m-%d")
            by_day[day_key] = by_day.get(day_key, Decimal("0")) + c

        cache_metrics = await self.get_cache_metrics(session, start=start, end=end, team_id=team_id)

        return {
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "currency": "INR",
            "total_cost_inr": str(round_cost(total_cost)),
            "evaluation_cost_inr": str(round_cost(eval_cost)),
            "avg_cost_per_request_inr": (
                str(round_cost(total_cost / Decimal(len(rows)))) if rows else None
            ),
            "cost_per_successful_request_inr": (
                str(round_cost(total_cost / Decimal(success_count))) if success_count > 0 else None
            ),
            "estimated_cache_savings_inr": cache_metrics["estimated_cost_avoided_inr"],
            "by_provider": {k: str(round_cost(v)) for k, v in sorted(by_provider.items())},
            "by_model": {k: str(round_cost(v)) for k, v in sorted(by_model.items())},
            "by_day": [
                {"day": k, "cost_inr": str(round_cost(v))} for k, v in sorted(by_day.items())
            ],
            "source": "Phase 3 usage_records (excluding cache hits); cache savings estimated from cache_analytics_events.",
        }

    async def get_token_metrics(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        u_filters: list[Any] = [
            UsageRecord.created_at >= start,
            UsageRecord.created_at <= end,
            UsageRecord.provider != "cache",
        ]
        if team_id is not None:
            u_filters.append(UsageRecord.team_id == team_id)

        rows = (
            await session.execute(
                select(
                    UsageRecord.provider,
                    UsageRecord.model,
                    UsageRecord.input_tokens,
                    UsageRecord.output_tokens,
                    UsageRecord.total_tokens,
                ).where(*u_filters)
            )
        ).all()

        in_tot = 0
        out_tot = 0
        all_tot = 0
        by_provider: dict[str, int] = {}
        by_model: dict[str, int] = {}
        for prov, model, it, ot, tt in rows:
            in_tot += int(it or 0)
            out_tot += int(ot or 0)
            all_tot += int(tt or 0)
            by_provider[str(prov)] = by_provider.get(str(prov), 0) + int(tt or 0)
            by_model[str(model)] = by_model.get(str(model), 0) + int(tt or 0)

        return {
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "request_count": len(rows),
            "total_input_tokens": in_tot if rows else None,
            "total_output_tokens": out_tot if rows else None,
            "total_tokens": all_tot if rows else None,
            "avg_tokens_per_request": round(all_tot / len(rows), 2) if rows else None,
            "by_provider": by_provider,
            "by_model": by_model,
        }

    async def get_provider_metrics(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
    ) -> list[dict[str, Any]]:
        filters = self._base_filters(start=start, end=end, team_id=team_id)
        filters.append(RequestTrace.actual_provider.is_not(None))
        rows = (
            await session.execute(
                select(
                    RequestTrace.actual_provider,
                    RequestTrace.status,
                    RequestTrace.latency_ms,
                    RequestTrace.total_tokens,
                    RequestTrace.cost_inr,
                    RequestTrace.retry_count,
                    RequestTrace.fallback,
                ).where(*filters)
            )
        ).all()

        grouped: dict[str, dict[str, Any]] = {}
        for prov, status_val, lat, tok, cost, retries, fb in rows:
            key = str(prov)
            g = grouped.setdefault(
                key,
                {
                    "provider": key,
                    "requests": 0,
                    "success": 0,
                    "failed": 0,
                    "latencies": [],
                    "tokens": 0,
                    "has_tokens": False,
                    "cost": Decimal("0"),
                    "retries": 0,
                    "fallbacks": 0,
                },
            )
            g["requests"] += 1
            if status_val == "success":
                g["success"] += 1
            elif status_val in ERROR_STATUSES:
                g["failed"] += 1
            if lat is not None:
                g["latencies"].append(float(lat))
            if tok is not None:
                g["tokens"] += int(tok)
                g["has_tokens"] = True
            if cost is not None:
                g["cost"] += Decimal(str(cost))
            g["retries"] += int(retries or 0)
            if fb:
                g["fallbacks"] += 1

        output: list[dict[str, Any]] = []
        for g in grouped.values():
            lats = g["latencies"]
            output.append(
                {
                    "provider": g["provider"],
                    "requests": g["requests"],
                    "success_rate_percent": compute_rate_percent(g["success"], g["requests"]),
                    "failure_rate_percent": compute_rate_percent(g["failed"], g["requests"]),
                    "avg_latency_ms": round(sum(lats) / len(lats), 2) if lats else None,
                    "p95_latency_ms": compute_percentile(lats, 95),
                    "total_tokens": g["tokens"] if g["has_tokens"] else None,
                    "total_cost_inr": str(round_cost(g["cost"])),
                    "retry_count": g["retries"],
                    "fallback_count": g["fallbacks"],
                }
            )
        return sorted(output, key=lambda x: -x["requests"])

    async def get_team_metrics(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
    ) -> list[dict[str, Any]]:
        filters = self._base_filters(start=start, end=end, team_id=team_id)
        rows = (
            await session.execute(
                select(
                    RequestTrace.team_id,
                    Team.name,
                    RequestTrace.status,
                    RequestTrace.latency_ms,
                    RequestTrace.total_tokens,
                    RequestTrace.cost_inr,
                    RequestTrace.cache_hit,
                )
                .join(Team, Team.id == RequestTrace.team_id)
                .where(*filters)
            )
        ).all()

        grouped: dict[uuid.UUID, dict[str, Any]] = {}
        for tid, tname, status_val, lat, tok, cost, chit in rows:
            g = grouped.setdefault(
                tid,
                {
                    "team_id": str(tid),
                    "team_name": tname,
                    "requests": 0,
                    "failed": 0,
                    "cache_hits": 0,
                    "latencies": [],
                    "tokens": 0,
                    "cost": Decimal("0"),
                },
            )
            g["requests"] += 1
            if status_val in ERROR_STATUSES:
                g["failed"] += 1
            if chit:
                g["cache_hits"] += 1
            if lat is not None:
                g["latencies"].append(float(lat))
            if tok is not None:
                g["tokens"] += int(tok)
            if cost is not None:
                g["cost"] += Decimal(str(cost))

        return [
            {
                "team_id": g["team_id"],
                "team_name": g["team_name"],
                "requests": g["requests"],
                "error_rate_percent": compute_rate_percent(g["failed"], g["requests"]),
                "cache_hit_rate_percent": compute_rate_percent(g["cache_hits"], g["requests"]),
                "p95_latency_ms": compute_percentile(g["latencies"], 95),
                "total_tokens": g["tokens"],
                "total_cost_inr": str(round_cost(g["cost"])),
            }
            for g in sorted(grouped.values(), key=lambda x: -x["requests"])
        ]

    async def get_cache_metrics(
        self,
        session: AsyncSession,
        *,
        start: datetime,
        end: datetime,
        team_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Reads Phase 4 cache_analytics_events directly (no double-counting with traces)."""
        c_filters: list[Any] = [
            CacheAnalyticsEvent.created_at >= start,
            CacheAnalyticsEvent.created_at <= end,
        ]
        if team_id is not None:
            c_filters.append(CacheAnalyticsEvent.team_id == team_id)

        hits = int(
            (
                await session.execute(
                    select(func.count(CacheAnalyticsEvent.id)).where(
                        *c_filters, CacheAnalyticsEvent.event_type == "hit"
                    )
                )
            ).scalar_one()
            or 0
        )
        misses = int(
            (
                await session.execute(
                    select(func.count(CacheAnalyticsEvent.id)).where(
                        *c_filters, CacheAnalyticsEvent.event_type == "miss"
                    )
                )
            ).scalar_one()
            or 0
        )
        avoided = Decimal(
            str(
                (
                    await session.execute(
                        select(
                            func.coalesce(
                                func.sum(CacheAnalyticsEvent.estimated_cost_avoided_inr), 0
                            )
                        ).where(*c_filters, CacheAnalyticsEvent.event_type == "hit")
                    )
                ).scalar_one()
                or 0
            )
        )
        bypasses = int(
            (
                await session.execute(
                    select(func.count(RequestTrace.id)).where(
                        *self._base_filters(start=start, end=end, team_id=team_id),
                        RequestTrace.cache_status == "BYPASS",
                    )
                )
            ).scalar_one()
            or 0
        )
        lookups = hits + misses
        return {
            "total_lookups": lookups,
            "cache_hits": hits,
            "cache_misses": misses,
            "cache_bypasses": bypasses,
            "hit_rate_percent": compute_rate_percent(hits, lookups),
            "estimated_cost_avoided_inr": str(round_cost(avoided)),
        }
