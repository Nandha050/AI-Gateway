# Asynchronous Tracing Pipeline (Redis Streams)

## Stream & Consumer Group Configuration

- **Main stream**: `tomato:trace:events` (`TRACE_STREAM_NAME`)
- **Dead-letter stream**: `tomato:trace:dlq` (`TRACE_DLQ_STREAM_NAME`)
- **Consumer group**: `tomato-trace-workers` (`TRACE_CONSUMER_GROUP`)
- **Retry hash**: `tomato:trace:events:retries` (24h expiry)
- **Worker heartbeats**: `tomato:trace:worker:<worker_id>` (30s TTL)

## Publishing (Gateway Side)

- Reuses the existing `RedisManager` async connection pool (`app/observability/trace_publisher.py`).
- Guarded by `asyncio.wait_for(..., timeout=TRACE_PUBLISH_TIMEOUT_MS / 1000.0)` (default `100 ms`).
- **Never waits for PostgreSQL** and **never fails an AI response** if Redis is down or slow.

## Worker Processing Lifecycle

Run independently via Docker Compose (`trace-worker` service) or locally:

```bash
python -m workers.run_trace_worker
```

Each worker cycle:
1. Ensures consumer group exists (`XGROUP CREATE ... MKSTREAM`, ignores `BUSYGROUP`).
2. Periodically recovers idle unacknowledged messages from crashed workers (`XPENDING` + `XCLAIM` after `TRACE_WORKER_CLAIM_IDLE_MS=30000`).
3. Reads new batch via `XREADGROUP` (bounded by `TRACE_WORKER_BATCH_SIZE=100`, `TRACE_WORKER_BLOCK_MS=5000`).
4. Validates payload against Pydantic `TraceEvent`.
   - **Malformed** → writes safe failure record to `tomato:trace:dlq`, then `XACK`.
5. Persists `RequestTrace` + `TraceProviderAttempt` rows idempotently using `event_id` uniqueness.
   - **Success or duplicate** → `XACK` **strictly after PostgreSQL commit**.
   - **Transient DB error** → increments retry hash counter, leaves message pending; moves to DLQ + `XACK` after `TRACE_WORKER_MAX_RETRIES=5`.
6. Updates Redis heartbeat (`GET /api/observability/workers/health`).

## Scaling Multiple Workers

Multiple `trace-worker` replicas share the same `tomato-trace-workers` consumer group safely:
- Each worker registers a unique consumer name (`<hostname>-<pid>-<rand>`).
- Redis distributes messages across active consumers.
- `event_id` uniqueness prevents duplicate rows on redelivery/reclaim.

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `TRACE_STREAM_ENABLED` | `true` | Toggle non-blocking trace publishing |
| `TRACE_STREAM_NAME` | `tomato:trace:events` | Primary Redis Stream |
| `TRACE_DLQ_STREAM_NAME` | `tomato:trace:dlq` | Dead-letter stream |
| `TRACE_CONSUMER_GROUP` | `tomato-trace-workers` | Consumer group name |
| `TRACE_WORKER_BATCH_SIZE` | `100` | Max messages read per batch |
| `TRACE_WORKER_BLOCK_MS` | `5000` | Blocking read timeout (ms) |
| `TRACE_WORKER_MAX_RETRIES` | `5` | Max retries before moving to DLQ |
| `TRACE_WORKER_CLAIM_IDLE_MS` | `30000` | Idle age before reclaiming pending messages |
| `TRACE_PUBLISH_TIMEOUT_MS` | `100` | Strict gateway publish timeout (ms) |
| `TRACE_RETENTION_DAYS` | `30` | Retention period for `request_traces` |
