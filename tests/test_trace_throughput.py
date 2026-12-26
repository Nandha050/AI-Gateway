from __future__ import annotations

import asyncio
import time
import uuid

from app.observability.trace_event import TraceEvent
from app.observability.trace_metrics import compute_percentile
from app.observability.trace_publisher import NoOpTracePublisher, TracePublisher
from app.core.redis import RedisManager


async def test_trace_publish_overhead_under_50ms_p95() -> None:
    """Measure in-process trace event creation + non-blocking publish overhead."""
    publisher = NoOpTracePublisher()
    team_id = uuid.uuid4()
    latencies_ms: list[float] = []

    async def _emit(i: int) -> None:
        t0 = time.perf_counter()
        ev = TraceEvent(
            request_id=f"req_load_{i}",
            team_id=team_id,
            requested_model="gemini-3.5-flash-lite",
            actual_provider="gemini",
            actual_model="gemini-3.5-flash-lite",
            input_tokens=50,
            output_tokens=25,
            total_tokens=75,
            latency_ms=250.0,
            status="success",
            http_status_code=200,
        )
        await publisher.publish(ev)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    await asyncio.gather(*(_emit(i) for i in range(500)))
    p95 = compute_percentile(latencies_ms, 95)
    assert publisher.metrics.published_count == 500
    assert p95 is not None and p95 < 50.0
