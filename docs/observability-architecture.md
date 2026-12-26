# Observability Architecture (Phase 6)

Tomato AI Platform separates **request serving** from **trace persistence** using **Redis Streams** and an independent asynchronous worker process backed by PostgreSQL.

## High-Level Data Flow

```mermaid
flowchart LR
    Client["Client"] --> GW["FastAPI Gateway<br/>(GatewayOrchestrator)"]
    GW -->|"Sync LLM Call"| Providers["OpenAI / Gemini / Groq"]
    GW -->|"Response Returned Immediately"| Client
    GW -.->|"Non-blocking XADD<br/>(timeout: 100ms)"| Stream[("Redis Stream<br/>tomato:trace:events")]
    Stream -->|"XREADGROUP / XCLAIM"| Worker["Trace Worker(s)<br/>workers/run_trace_worker.py"]
    Worker -->|"Idempotent INSERT<br/>(ON CONFLICT / event_id UNIQUE)"| PG[("PostgreSQL<br/>request_traces<br/>trace_provider_attempts")]
    Worker -.->|"Malformed / Max Retries"| DLQ[("Redis DLQ<br/>tomato:trace:dlq")]
    Dashboard["Observability Dashboard<br/>(frontend/)"] --> API["/api/observability/*<br/>/api/traces/*"]
    API --> PG
    API --> Stream
```

## Storage Tables (Migration `0006_observability_traces`)

- `request_traces`: one row per gateway request (`event_id` UNIQUE for strict idempotency), storing metadata, routing strategy, tokens, Phase 3 `cost_inr`, latency, streaming `time_to_first_token_ms`, cache status, fallback/retry counts, safe `guardrail_actions`, error classification, prompt/eval IDs, and timestamps. Never stores raw API keys, auth tokens, original PII, or prompt contents.
- `trace_provider_attempts`: per-attempt timeline rows (`UNIQUE (trace_row_id, attempt_number)`) capturing every retry and fallback attempt.

## Retention Separation

- `app/observability/trace_retention.py` deletes expired `request_traces` (and cascading `trace_provider_attempts`) in bounded batches (`batch_size=500`, default `TRACE_RETENTION_DAYS=30`).
- **Financial accounting separation**: Phase 3 `usage_records` are **never** deleted by trace retention cleanup.
- Cleanup is run on demand via `POST /api/observability/retention/cleanup` (or external cron), never blocking app startup.

## Known Limitations

- Best-effort publishing drops trace events if Redis is unreachable or exceeds `TRACE_PUBLISH_TIMEOUT_MS` (counted in `publisher.dropped_count` / `error_count`). A durable outbox would be needed for strict zero-loss guarantees during prolonged Redis outages.
- PostgreSQL serves trace storage and aggregation directly; very high multi-million/day trace volumes would warrant ClickHouse or materialized rollups in a later phase.
