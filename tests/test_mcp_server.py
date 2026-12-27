from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx

from app.database.connection import DatabaseManager
from app.database.models import GuardrailAuditLog, RequestTrace, Team, UsageRecord


async def test_mcp_server_discovery_protocol_and_top_spending_team_yesterday(
    async_client: httpx.AsyncClient,
    db_manager: DatabaseManager,
) -> None:
    now = datetime.now(timezone.utc)
    yesterday_mid = now.replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)
    today_now = now

    async with db_manager.session_factory() as s:
        team_alpha = Team(name="Alpha Spend", slug="alpha-spend", status="active")
        team_beta = Team(name="Beta Spend", slug="beta-spend", status="active")
        s.add_all([team_alpha, team_beta])
        await s.commit()
        await s.refresh(team_alpha)
        await s.refresh(team_beta)

        # Yesterday: Beta spent MORE than Alpha (42.50 vs 12.25)
        s.add_all(
            [
                UsageRecord(
                    request_id="req_y_alpha",
                    team_id=team_alpha.id,
                    provider="gemini",
                    model="gemini-3.5-flash-lite",
                    input_tokens=100,
                    output_tokens=200,
                    total_tokens=300,
                    cost_inr=Decimal("12.250000"),
                    request_status="success",
                    created_at=yesterday_mid,
                ),
                UsageRecord(
                    request_id="req_y_beta",
                    team_id=team_beta.id,
                    provider="groq",
                    model="openai/gpt-oss-120b",
                    input_tokens=500,
                    output_tokens=800,
                    total_tokens=1300,
                    cost_inr=Decimal("42.500000"),
                    request_status="success",
                    created_at=yesterday_mid,
                ),
                # Today: Alpha spent 999.00 — must NOT pollute "yesterday"!
                UsageRecord(
                    request_id="req_t_alpha",
                    team_id=team_alpha.id,
                    provider="gemini",
                    model="gemini-3.5-flash-lite",
                    input_tokens=1000,
                    output_tokens=2000,
                    total_tokens=3000,
                    cost_inr=Decimal("999.000000"),
                    request_status="success",
                    created_at=today_now,
                ),
                RequestTrace(
                    event_id="evt_mcp_1",
                    request_id="req_mcp_1",
                    trace_id="tr_mcp_1",
                    team_id=team_beta.id,
                    request_type="chat_completion",
                    requested_model="auto",
                    actual_provider="groq",
                    actual_model="openai/gpt-oss-120b",
                    routing_strategy="cheapest",
                    latency_ms=145.5,
                    time_to_first_token_ms=42.0,
                    total_tokens=1300,
                    cost_inr=Decimal("42.500000"),
                    cache_status="MISS",
                    cache_hit=False,
                    status="success",
                    http_status_code=200,
                    started_at=now - timedelta(seconds=1),
                    completed_at=now,
                ),
                GuardrailAuditLog(
                    team_id=team_beta.id,
                    request_id="req_mcp_1",
                    guardrail_type="pii_redaction",
                    action="redact",
                    rule_identifier="pii:AADHAAR",
                    detection_result='{"categories":["AADHAAR"]}',
                ),
            ]
        )
        await s.commit()

    # 1. Discovery GET /mcp
    disc = await async_client.get("/mcp")
    assert disc.status_code == 200
    assert "top_spending_team" in disc.json()["tools"]

    # 2. JSON-RPC initialize
    init = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "tomato-ai-platform-mcp"

    # 3. Notification returns 202 with no body
    notif = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif.status_code == 202

    # 4. tools/list
    listed = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    names = {t["name"] for t in listed.json()["result"]["tools"]}
    assert {
        "top_spending_team",
        "get_team_usage",
        "get_provider_health",
        "get_latency_metrics",
        "get_guardrail_summary",
        "list_recent_traces",
    }.issubset(names)

    # 5. "Which team spent the most yesterday?" -> MUST return Beta Spend (42.50), ignoring today's 999.00!
    top = await async_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "top_spending_team", "arguments": {"period": "yesterday"}},
        },
    )
    data = top.json()["result"]["structuredContent"]
    assert top.json()["result"]["isError"] is False
    assert data["top_team"]["team_name"] == "Beta Spend"
    assert Decimal(data["top_team"]["total_spend_inr"]) == Decimal("42.500000")
    assert "Beta Spend" in data["summary"]

    # 6. get_team_usage, get_provider_health, get_latency_metrics, get_guardrail_summary, list_recent_traces
    usage = await async_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "get_team_usage", "arguments": {"team": "alpha-spend", "period": "today"}},
        },
    )
    assert Decimal(usage.json()["result"]["structuredContent"]["total_spend_inr"]) == Decimal("999.000000")

    health = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_provider_health"}},
    )
    assert health.status_code == 200
    assert "providers" in health.json()["result"]["structuredContent"]

    lat = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "get_latency_metrics"}},
    )
    assert lat.json()["result"]["structuredContent"]["p50_latency_ms"] == 145.5

    guard = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "get_guardrail_summary"}},
    )
    assert guard.json()["result"]["structuredContent"]["total_events"] == 1

    traces = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "list_recent_traces"}},
    )
    trace_payload = traces.json()["result"]["structuredContent"]
    assert trace_payload["count"] == 1
    assert "key_hash" not in traces.text
    assert "tai_" not in traces.text

    # 7. Unknown method & unknown tool handled cleanly
    bad_method = await async_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 9, "method": "nope/missing"},
    )
    assert bad_method.json()["error"]["code"] == -32601

    bad_tool = await async_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "does_not_exist"},
        },
    )
    assert bad_tool.json()["result"]["isError"] is True
