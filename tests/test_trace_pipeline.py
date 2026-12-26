from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.database.models import RequestTrace, Team, TraceProviderAttempt, UsageRecord
from app.observability.trace_analytics import TraceAnalyticsService
from app.observability.trace_event import ProviderAttemptEvent, TraceEvent
from app.observability.trace_metrics import compute_percentile, compute_rate_percent
from app.observability.trace_processor import TraceProcessor
from app.observability.trace_publisher import NoOpTracePublisher, TracePublisher
from app.observability.trace_repository import TraceRepository
from app.observability.trace_retention import cleanup_expired_traces
from app.workers.trace_worker import TraceWorker


class FakeRedisStreamsClient:
    """In-memory Redis Streams test double supporting XADD/XREADGROUP/XACK/DLQ."""

    def __init__(self, *, slow_xadd: float = 0.0, fail_xadd: bool = False) -> None:
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.acked: set[str] = set()
        self.retries: dict[str, int] = {}
        self.groups: set[tuple[str, str]] = set()
        self.kv: dict[str, str] = {}
        self._seq = 0
        self._slow_xadd = slow_xadd
        self._fail_xadd = fail_xadd

    async def xadd(self, name: str, fields: dict[str, str]) -> str:
        if self._slow_xadd > 0:
            await asyncio.sleep(self._slow_xadd)
        if self._fail_xadd:
            raise ConnectionError("Redis unavailable")
        self._seq += 1
        msg_id = f"{self._seq}-0"
        self.streams.setdefault(name, []).append((msg_id, dict(fields)))
        return msg_id

    async def xgroup_create(self, name: str, groupname: str, id: str = "0", mkstream: bool = False) -> bool:
        self.groups.add((name, groupname))
        if mkstream:
            self.streams.setdefault(name, [])
        return True

    async def xack(self, name: str, groupname: str, msg_id: str) -> int:
        self.acked.add(msg_id)
        return 1

    async def hincrby(self, name: str, key: str, amount: int = 1) -> int:
        self.retries[key] = self.retries.get(key, 0) + amount
        return self.retries[key]

    async def hdel(self, name: str, key: str) -> int:
        return 1 if self.retries.pop(key, None) is not None else 0

    async def expire(self, name: str, seconds: int) -> bool:
        return True

    async def xlen(self, name: str) -> int:
        return len(self.streams.get(name, []))

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.kv[key] = value
        return True

    async def delete(self, key: str) -> int:
        return 1 if self.kv.pop(key, None) is not None else 0


class StubRedisManager(RedisManager):
    def __init__(self, fake_client: FakeRedisStreamsClient) -> None:
        self._client = fake_client  # type: ignore[assignment]
        self._url = "redis://stub"


def test_percentile_and_rate_calculations() -> None:
    assert compute_percentile([], 95) is None
    assert compute_percentile([42.5], 99) == 42.5
    # Verify exact Hyndman-Fan type 7 linear interpolation (NOT avg of top 5%)
    sample = [float(i) for i in range(1, 101)]  # 1..100
    assert compute_percentile(sample, 50) == 50.5
    assert compute_percentile(sample, 95) == 95.05
    assert compute_percentile(sample, 99) == 99.01
    assert compute_rate_percent(3, 10) == 30.0
    assert compute_rate_percent(0, 0) is None


async def test_publisher_timeout_and_fail_open() -> None:
    team_id = uuid.uuid4()
    ev = TraceEvent(
        request_id="req_test_1",
        team_id=team_id,
        requested_model="gemini-3.5-flash-lite",
        status="success",
        http_status_code=200,
    )

    # Redis down -> returns False, never raises, increments dropped/error counters
    down_pub = TracePublisher(
        redis_manager=StubRedisManager(FakeRedisStreamsClient(fail_xadd=True)),
        timeout_ms=50,
    )
    assert await down_pub.publish(ev) is False
    assert down_pub.metrics.dropped_count == 1
    assert down_pub.metrics.error_count == 1

    # Redis slow -> enforces strict timeout
    slow_pub = TracePublisher(
        redis_manager=StubRedisManager(FakeRedisStreamsClient(slow_xadd=0.3)),
        timeout_ms=30,
    )
    assert await slow_pub.publish(ev) is False
    assert slow_pub.metrics.dropped_count == 1


async def test_processor_idempotency_worker_dlq_and_retention(
    db_manager: DatabaseManager,
) -> None:
    async with db_manager.session_factory() as s:
        team = Team(name="Trace Team", slug="trace-team", status="active")
        s.add(team)
        await s.commit()
        await s.refresh(team)
        team_id = team.id

    ev = TraceEvent(
        event_id="evt_fixed_123",
        request_id="req_trace_1",
        trace_id="tr_trace_1",
        team_id=team_id,
        requested_model="auto",
        actual_provider="groq",
        actual_model="openai/gpt-oss-120b",
        routing_strategy="cheapest",
        input_tokens=40,
        output_tokens=20,
        total_tokens=60,
        cost_inr=Decimal("0.004200"),
        latency_ms=420.5,
        fallback=True,
        retry_count=1,
        provider_attempt_count=2,
        status="success",
        http_status_code=200,
        attempts=[
            ProviderAttemptEvent(
                attempt_number=1,
                provider="gemini",
                model="gemini-3.5-flash-lite",
                status="failed",
                error_code="chaos_forced_failure",
                chaos_triggered=True,
            ),
            ProviderAttemptEvent(
                attempt_number=2,
                provider="groq",
                model="openai/gpt-oss-120b",
                status="success",
                fallback_triggered=True,
                retry_number=1,
                input_tokens=40,
                output_tokens=20,
                cost_inr=Decimal("0.004200"),
            ),
        ],
    )

    fake_redis = FakeRedisStreamsClient()
    worker = TraceWorker(
        settings=Settings(
            TRACE_STREAM_NAME="tomato:trace:test",
            TRACE_DLQ_STREAM_NAME="tomato:trace:dlq:test",
            TRACE_WORKER_MAX_RETRIES=2,
        ),
        db_manager=db_manager,
        redis_manager=StubRedisManager(fake_redis),
        worker_id="w-test-1",
    )

    # 1. Valid event persisted and acked
    res1 = await worker.process_message("1-0", {"payload": ev.to_stream_payload()})
    assert res1 == "acked"
    assert "1-0" in fake_redis.acked

    # 2. Duplicate event_id -> acked idempotently, zero duplicate rows!
    res2 = await worker.process_message("2-0", {"payload": ev.to_stream_payload()})
    assert res2 == "duplicate"
    async with db_manager.session_factory() as s:
        assert (await s.execute(select(func.count(RequestTrace.id)))).scalar_one() == 1
        assert (await s.execute(select(func.count(TraceProviderAttempt.id)))).scalar_one() == 2

    # 3. Malformed payload -> moved to DLQ and acked
    res3 = await worker.process_message("3-0", {"payload": "{not-valid-json"})
    assert res3 == "dlq"
    assert len(fake_redis.streams.get("tomato:trace:dlq:test", [])) == 1

    # 4. Retention deletes ONLY old request_traces, NEVER Phase 3 usage_records!
    old_ts = datetime.now(timezone.utc) - timedelta(days=45)
    async with db_manager.session_factory() as s:
        s.add(
            RequestTrace(
                event_id="evt_old_1",
                request_id="req_old_1",
                trace_id="tr_old_1",
                team_id=team_id,
                requested_model="gemini-3.5-flash-lite",
                status="success",
                http_status_code=200,
                latency_ms=100.0,
                started_at=old_ts,
                completed_at=old_ts,
                created_at=old_ts,
            )
        )
        s.add(
            UsageRecord(
                request_id="req_old_1",
                team_id=team_id,
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_tokens=10,
                output_tokens=10,
                total_tokens=20,
                cost_inr=Decimal("0.001000"),
                request_status="success",
                created_at=old_ts,
            )
        )
        await s.commit()

    async with db_manager.session_factory() as s:
        deleted = await cleanup_expired_traces(s, retention_days=30, batch_size=100)
        assert deleted == 1
        assert (await s.execute(select(func.count(RequestTrace.id)))).scalar_one() == 1
        assert (await s.execute(select(func.count(UsageRecord.id)))).scalar_one() == 1


async def test_observability_apis_and_team_isolation(
    async_client: httpx.AsyncClient,
    team_and_key: tuple[dict[str, object], dict[str, object]],
    db_manager: DatabaseManager,
) -> None:
    team_a, key_a = team_and_key
    team_b = (await async_client.post("/internal/teams", json={"name": "Obs Team B"})).json()
    key_b = (await async_client.post(f"/internal/teams/{team_b['id']}/api-keys", json={"name": "kb"})).json()
    headers_a = {"Authorization": f"Bearer {key_a['api_key']}"}
    headers_b = {"Authorization": f"Bearer {key_b['api_key']}"}

    now = datetime.now(timezone.utc)
    async with db_manager.session_factory() as s:
        for idx, (lat, st, prov, model) in enumerate(
            [
                (100.0, "success", "gemini", "gemini-2.5-flash"),
                (200.0, "success", "gemini", "gemini-2.5-flash"),
                (500.0, "error", "groq", "openai/gpt-oss-120b"),
                (50.0, "blocked", None, "gemini-2.5-flash"),
            ],
            start=1,
        ):
            s.add(
                RequestTrace(
                    event_id=f"evt_api_{idx}",
                    request_id=f"req_api_{idx}",
                    trace_id=f"tr_api_{idx}",
                    team_id=uuid.UUID(str(team_a["id"])),
                    requested_model=model,
                    actual_provider=prov,
                    actual_model=model if prov else None,
                    total_tokens=100 if st == "success" else None,
                    cost_inr=Decimal("0.010000") if st == "success" else None,
                    latency_ms=lat,
                    status=st,
                    http_status_code=200 if st == "success" else 400,
                    started_at=now,
                    completed_at=now,
                )
            )
        await s.commit()

    ov = (await async_client.get("/api/observability/overview", headers=headers_a)).json()
    assert ov["total_requests"] == 4
    assert ov["successful_requests"] == 2
    assert ov["failed_requests"] == 1
    assert ov["blocked_requests"] == 1
    assert ov["error_rate_percent"] == 25.0  # 1 error / 4 total (blocked excluded)

    # Team B cannot read Team A's traces or pass ?team_id=<Team A>
    assert (await async_client.get("/api/traces/tr_api_1", headers=headers_b)).status_code == 404
    assert (
        await async_client.get(
            f"/api/observability/overview?team_id={team_a['id']}", headers=headers_b
        )
    ).status_code == 403

    # Detail timeline includes only real events
    detail = (await async_client.get("/api/traces/tr_api_1", headers=headers_a)).json()
    assert detail["request_id"] == "req_api_1"
    assert any(s["stage"] == "trace_persisted" for s in detail["timeline"])

    # Search filter works
    filtered = (await async_client.get("/api/traces?status=error", headers=headers_a)).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["request_id"] == "req_api_3"
