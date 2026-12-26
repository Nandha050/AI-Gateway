# Metrics & Analytics Reference

All observability metrics are calculated from persisted database records — never mocked or computed from frontend sample data.

## Metric Sources

| Domain | Source Table | Notes |
| --- | --- | --- |
| Request volume, latency, errors, attempts, fallbacks | `request_traces` + `trace_provider_attempts` | Populated asynchronously via Redis Streams |
| Financial costs & tokens | `usage_records` (Phase 3) | Excluding `provider='cache'`; zero independent cost estimation in tracing |
| Cache hits, misses & estimated savings | `cache_analytics_events` (Phase 4) | Avoids double-counting with `request_traces` |
| Worker & queue health | Redis (`XLEN`, `XPENDING`, `XINFO GROUPS`, DLQ `XLEN`, heartbeats) | Live snapshot |

## Status & Error Rate Definitions

Valid trace statuses: `success`, `error`, `blocked`, `rate_limited`, `budget_exceeded`, `timeout`, `cancelled`.

- **Error rate**: `((count(status IN ('error', 'timeout')) / total_requests) * 100)`
  Guardrail blocks (`400`), RPM limits (`429`), budget limits (`429`), and client cancellations are tracked separately and not misclassified as provider failures.
- **Success rate**: `(count(status == 'success') / total_requests) * 100`
- **Cache hit rate**: `(cache_hits / (cache_hits + cache_misses)) * 100`

## Percentile Calculation (P50 / P95 / P99)

Computed with **linear interpolation (Hyndman-Fan type 7)** over actual latency observations in the selected UTC window (`app/observability/trace_metrics.py`):

- Empty dataset returns `null` (never fabricated `0`).
- `P50` is the median; `P95` is the latency at or below which 95% of observations fall (**not** the mean of the slowest 5%).
- Streaming `time_to_first_token_ms` uses the same method.

## Dashboard & Trace API Endpoints

All endpoints require `Authorization: Bearer <api_key>`. Team admins are strictly scoped to their own team; `platform_admin` keys may query cross-team metrics with `?team_id=`.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/observability/overview` | KPI overview (`from`, `to`, optional `team_id`) |
| `GET` | `/api/observability/metrics/requests` | Time-bucketed request volume (`interval=minute|hour|day`) |
| `GET` | `/api/observability/metrics/latency` | Avg/P50/P95/P99 latency + streaming TTFT |
| `GET` | `/api/observability/metrics/cost` | Actual INR spending (by provider, model, day, eval) + cache savings |
| `GET` | `/api/observability/metrics/tokens` | Input/output/total tokens by provider & model |
| `GET` | `/api/observability/providers` | Per-provider success/fail rate, P95, retries, fallbacks, cost |
| `GET` | `/api/observability/teams` | Per-team usage, error rate, cache hit rate, cost |
| `GET` | `/api/observability/cache` | Phase 4 cache hit/miss/bypass/savings summary |
| `GET` | `/api/observability/workers/health` | Redis stream length, pending, lag, DLQ, active workers |
| `POST` | `/api/observability/retention/cleanup` | Trigger batched trace cleanup (`admin` role) |
| `GET` | `/api/traces` | Search/filter/sort/paginate traces |
| `GET` | `/api/traces/{trace_id}` | Full trace details, attempts & real event timeline |

## Testing & Load Benchmark

```bash
pytest tests/test_trace_pipeline.py tests/test_trace_throughput.py -q
```
