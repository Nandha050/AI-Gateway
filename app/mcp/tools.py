from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import GuardrailAuditLog, RequestTrace, Team, UsageRecord
from app.gateway.circuit_breaker import CircuitBreaker
from app.providers.registry import ProviderRegistry

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "top_spending_team",
        "description": "Return which team spent the most INR on the Tomato AI Platform in a given period (e.g., 'yesterday', 'today', 'last_7d', 'last_30d').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "period": {
                    "type": "string",
                    "enum": ["today", "yesterday", "last_7d", "last_30d"],
                    "default": "yesterday",
                    "description": "UTC time window to aggregate team spend.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 5,
                },
            },
        },
    },
    {
        "name": "get_team_usage",
        "description": "Return request count, input/output/total tokens, INR spend, and cache hits for a specific team slug or name.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "team": {
                    "type": "string",
                    "description": "Team slug or exact team name.",
                },
                "period": {
                    "type": "string",
                    "enum": ["today", "yesterday", "last_7d", "last_30d", "all"],
                    "default": "last_7d",
                },
            },
            "required": ["team"],
        },
    },
    {
        "name": "get_provider_health",
        "description": "Return configured LLM providers and live circuit-breaker states without exposing any credentials.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_latency_metrics",
        "description": "Return avg, p50, p95, and p99 latency and TTFT (ms) from persisted request traces.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "minimum": 1, "maximum": 720, "default": 24},
            },
        },
    },
    {
        "name": "get_guardrail_summary",
        "description": "Return PII-free guardrail audit counts grouped by guardrail type and action.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "minimum": 1, "maximum": 720, "default": 24},
            },
        },
    },
    {
        "name": "list_recent_traces",
        "description": "Return recent gateway request traces (no API keys or PII), optionally filtered by provider or status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "status": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
        },
    },
]


def _resolve_period(period: str) -> tuple[datetime | None, datetime]:
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    normalized = (period or "yesterday").strip().lower()
    if normalized == "today":
        return today_start, now
    if normalized == "yesterday":
        return today_start - timedelta(days=1), today_start
    if normalized == "last_7d":
        return now - timedelta(days=7), now
    if normalized == "last_30d":
        return now - timedelta(days=30), now
    if normalized == "all":
        return None, now
    raise ValueError(f"Unsupported period '{period}'. Expected today, yesterday, last_7d, last_30d, or all.")


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


async def execute_mcp_tool(
    name: str,
    arguments: dict[str, Any] | None,
    *,
    session: AsyncSession,
    registry: ProviderRegistry,
    circuit_breaker: CircuitBreaker,
) -> dict[str, Any]:
    """Execute one read-only Tomato AI Platform MCP tool against live DB/Redis state."""
    args = arguments or {}

    if name == "top_spending_team":
        period = str(args.get("period", "yesterday"))
        limit = max(1, min(50, int(args.get("limit", 5))))
        start, end = _resolve_period(period)
        filters = [UsageRecord.created_at < end]
        if start is not None:
            filters.append(UsageRecord.created_at >= start)

        rows = (
            await session.execute(
                select(
                    Team.id,
                    Team.name,
                    Team.slug,
                    func.count(UsageRecord.id).label("requests"),
                    func.coalesce(func.sum(UsageRecord.total_tokens), 0).label("total_tokens"),
                    func.coalesce(func.sum(UsageRecord.cost_inr), 0).label("cost_inr"),
                )
                .join(Team, Team.id == UsageRecord.team_id)
                .where(*filters)
                .group_by(Team.id, Team.name, Team.slug)
                .order_by(func.coalesce(func.sum(UsageRecord.cost_inr), 0).desc())
                .limit(limit)
            )
        ).all()

        leaderboard = [
            {
                "rank": idx + 1,
                "team_id": str(r.id),
                "team_name": r.name,
                "team_slug": r.slug,
                "requests": int(r.requests or 0),
                "total_tokens": int(r.total_tokens or 0),
                "total_spend_inr": str(Decimal(str(r.cost_inr or 0))),
            }
            for idx, r in enumerate(rows)
        ]
        winner = leaderboard[0] if leaderboard else None
        return {
            "period": period,
            "window_start": start.isoformat() if start else None,
            "window_end": end.isoformat(),
            "top_team": winner,
            "leaderboard": leaderboard,
            "summary": (
                f"{winner['team_name']} spent the most during {period}: ₹{winner['total_spend_inr']} across {winner['requests']} request(s)."
                if winner
                else f"No usage recorded during {period}."
            ),
        }

    if name == "get_team_usage":
        team_query = str(args.get("team", "")).strip()
        if not team_query:
            raise ValueError("'team' argument is required.")
        period = str(args.get("period", "last_7d"))
        start, end = _resolve_period(period)

        team = (
            await session.execute(
                select(Team).where(
                    (func.lower(Team.slug) == team_query.lower())
                    | (func.lower(Team.name) == team_query.lower())
                )
            )
        ).scalar_one_or_none()
        if team is None:
            raise ValueError(f"Team '{team_query}' not found.")

        filters = [UsageRecord.team_id == team.id, UsageRecord.created_at < end]
        if start is not None:
            filters.append(UsageRecord.created_at >= start)

        reqs, in_tok, out_tok, tot_tok, cost, hits = (
            await session.execute(
                select(
                    func.count(UsageRecord.id),
                    func.coalesce(func.sum(UsageRecord.input_tokens), 0),
                    func.coalesce(func.sum(UsageRecord.output_tokens), 0),
                    func.coalesce(func.sum(UsageRecord.total_tokens), 0),
                    func.coalesce(func.sum(UsageRecord.cost_inr), 0),
                    func.count(UsageRecord.id).filter(UsageRecord.request_status == "cache_hit"),
                ).where(*filters)
            )
        ).one()
        return {
            "team_id": str(team.id),
            "team_name": team.name,
            "team_slug": team.slug,
            "period": period,
            "requests": int(reqs or 0),
            "cache_hits": int(hits or 0),
            "input_tokens": int(in_tok or 0),
            "output_tokens": int(out_tok or 0),
            "total_tokens": int(tot_tok or 0),
            "total_spend_inr": str(Decimal(str(cost or 0))),
        }

    if name == "get_provider_health":
        items: list[dict[str, Any]] = []
        for pname in registry.list_providers():
            provider = registry.get_by_name(pname)
            configured = bool(provider is not None and provider.is_configured())
            snap = await circuit_breaker.get_status(pname)
            items.append(
                {
                    "provider": pname,
                    "configured": configured,
                    "available": configured and await circuit_breaker.is_available(pname),
                    "circuit_state": snap.state.value,
                    "consecutive_failures": snap.consecutive_failures,
                    "default_model": provider.metadata.default_model if provider else None,
                }
            )
        return {"providers": items}

    if name == "get_latency_metrics":
        hours = max(1, min(720, int(args.get("hours", 24))))
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        rows = (
            await session.execute(
                select(
                    RequestTrace.actual_provider,
                    RequestTrace.latency_ms,
                    RequestTrace.time_to_first_token_ms,
                ).where(RequestTrace.created_at >= since)
            )
        ).all()
        all_lat = [float(r.latency_ms) for r in rows if r.latency_ms is not None]
        all_ttft = [float(r.time_to_first_token_ms) for r in rows if r.time_to_first_token_ms is not None]
        by_provider: dict[str, list[float]] = {}
        for r in rows:
            if r.actual_provider and r.latency_ms is not None:
                by_provider.setdefault(r.actual_provider, []).append(float(r.latency_ms))
        return {
            "window_hours": hours,
            "trace_count": len(rows),
            "avg_latency_ms": round(sum(all_lat) / len(all_lat), 2) if all_lat else None,
            "p50_latency_ms": _percentile(all_lat, 50),
            "p95_latency_ms": _percentile(all_lat, 95),
            "p99_latency_ms": _percentile(all_lat, 99),
            "p95_ttft_ms": _percentile(all_ttft, 95),
            "by_provider": {
                prov: {
                    "count": len(vals),
                    "p50_latency_ms": _percentile(vals, 50),
                    "p95_latency_ms": _percentile(vals, 95),
                }
                for prov, vals in sorted(by_provider.items())
            },
        }

    if name == "get_guardrail_summary":
        hours = max(1, min(720, int(args.get("hours", 24))))
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        rows = (
            await session.execute(
                select(
                    GuardrailAuditLog.guardrail_type,
                    GuardrailAuditLog.action,
                    func.count(GuardrailAuditLog.id).label("count"),
                )
                .where(GuardrailAuditLog.created_at >= since)
                .group_by(GuardrailAuditLog.guardrail_type, GuardrailAuditLog.action)
                .order_by(func.count(GuardrailAuditLog.id).desc())
            )
        ).all()
        return {
            "window_hours": hours,
            "total_events": sum(int(r.count) for r in rows),
            "breakdown": [
                {"guardrail_type": r.guardrail_type, "action": r.action, "count": int(r.count)}
                for r in rows
            ],
        }

    if name == "list_recent_traces":
        limit = max(1, min(50, int(args.get("limit", 10))))
        filters = []
        if args.get("provider"):
            filters.append(RequestTrace.actual_provider == str(args["provider"]).strip().lower())
        if args.get("status"):
            filters.append(RequestTrace.status == str(args["status"]).strip().lower())

        rows = (
            await session.execute(
                select(RequestTrace, Team.name)
                .join(Team, Team.id == RequestTrace.team_id)
                .where(*filters)
                .order_by(RequestTrace.created_at.desc())
                .limit(limit)
            )
        ).all()
        return {
            "count": len(rows),
            "traces": [
                {
                    "request_id": tr.request_id,
                    "team_name": team_name,
                    "requested_model": tr.requested_model,
                    "actual_provider": tr.actual_provider,
                    "actual_model": tr.actual_model,
                    "latency_ms": tr.latency_ms,
                    "total_tokens": tr.total_tokens,
                    "cost_inr": str(tr.cost_inr) if tr.cost_inr is not None else None,
                    "cache_status": tr.cache_status,
                    "fallback": tr.fallback,
                    "status": tr.status,
                    "created_at": tr.created_at.isoformat(),
                }
                for tr, team_name in rows
            ],
        }

    raise ValueError(f"Unknown MCP tool: '{name}'.")
