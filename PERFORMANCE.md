# Performance & Benchmarking — Tomato AI Platform

## Targets
- **Concurrency:** 50 concurrent streaming requests
- **Gateway Overhead:** p95 < 50 ms (excluding external LLM provider response time)

## Status
- **Phase 8B (Configuration & Readiness):** Completed — pooling tuned for free tier (`DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`) and Upstash idle polling reduced 6× (`TRACE_WORKER_BLOCK_MS=30000`).
- **Phase 8C (Live Neon + Upstash verification):** **PASSED** — all 4 live infrastructure tests passed (`pytest -m live_infra -v`: **4 passed in 70.49s**). Upstash held `XREADGROUP BLOCK 30000` reliably without premature disconnect.
- **SSE `QueuePool` Deadlock Fix:** Resolved — `get_authenticated_context` in `app/api/dependencies.py` previously held a `Depends(get_db_session)` connection open across the entire `StreamingResponse`, causing 50 concurrent streams to deadlock on `_estimate_and_reserve`. Switched to a short-lived session released immediately after key verification.
- **Controlled Mock-Provider Streaming Benchmark:** **Executed** via `scripts/benchmark_streaming.py` inside Docker against real PostgreSQL 16 (`pgvector`) + Redis 7 (`provider_delay_ms=0.0`, `SEMANTIC_CACHE_ENABLED=false`, `TRACE_STREAM_ENABLED=true`).

## Controlled Streaming Benchmark Results

### Before vs. After SSE Connection-Pool Fix (`concurrency=50`)

| Run | Pool (`size/overflow`) | Success / Failed | Completion Rate | Wall Time | Throughput | p50 | p95 | p99 | Peak Python Heap |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Before fix** *(held session across SSE)* | `20/30` | `40 / 10` | `80.0%` | `66,476.27 ms` | `0.75 rps` | `65,945.50 ms` | `66,446.44 ms` | `66,451.84 ms` | `17.66 MB` |
| **After fix** *(Render free-tier pool)* | `5/5` | **`50 / 0`** | **`100.0%`** | **`3,456.55 ms`** | **`14.47 rps`** | **`3,111.66 ms`** | **`3,406.99 ms`** | **`3,444.28 ms`** | **`11.89 MB`** |
| **After fix** *(larger pool)* | `20/30` | **`50 / 0`** | **`100.0%`** | `6,645.22 ms` | `7.52 rps` | `6,015.70 ms` | `6,563.14 ms` | `6,573.34 ms` | `13.26 MB` |

### Concurrency Scaling (`pool 5/5`, after fix)

| Concurrency | Success / Failed | Completion Rate | Wall Time | Throughput | p50 | p95 | p99 | Peak Python Heap |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `1` | `1 / 0` | `100.0%` | `109.60 ms` | `9.12 rps` | `109.09 ms` | `109.09 ms` | `109.09 ms` | `8.02 MB` |
| `10` | `10 / 0` | `100.0%` | `1,567.14 ms` | `6.38 rps` | `1,473.37 ms` | `1,552.87 ms` | `1,552.87 ms` | `9.03 MB` |
| `50` | `50 / 0` | `100.0%` | `3,456.55 ms` | `14.47 rps` | `3,111.66 ms` | `3,406.99 ms` | `3,444.28 ms` | `11.89 MB` |

### Honest Gap Analysis vs. `< 50 ms` p95 Overhead Target
- **50/50 concurrent streams now complete cleanly (`100.0%`, `0` errors)** even on Render's lean `5/5` pool — a **19.5× p95 improvement** over the pre-fix deadlock.
- **Why p95 gateway overhead is still above `50 ms`:** Each request synchronously executes PostgreSQL reads/writes (`api_key` lookup + `last_used_at` commit, `guardrail_policy` lookup, `model_pricing` lookup, budget reservation commit, and post-stream usage settlement commit) inside a single-process event loop (plus `tracemalloc` instrumentation overhead inside the benchmark script).
- **Recommended next optimizations (not yet implemented):**
  1. TTL-cache `model_pricing` and `guardrail_policies` in memory / Redis.
  2. Debounce `api_keys.last_used_at` updates (or move to async trace worker).
  3. Move non-critical usage record inserts off the hot path via the existing Redis Streams `trace-worker`.

### Reproducing the Benchmark
```bash
docker compose run --rm --no-deps -T \
  -v "$PWD/app:/app/app:ro" -v "$PWD/scripts:/app/scripts:ro" \
  api python -m scripts.benchmark_streaming \
  --concurrency 50 --provider-delay-ms 0 --pool-size 5 --max-overflow 5
```

## Redis Streams Idle Command Usage Estimate

| `TRACE_WORKER_BLOCK_MS` | Idle `XREADGROUP` calls/min | Est. idle commands/day | Est. idle commands/month | Upstash Free Tier (500K/mo) |
|---:|---:|---:|---:|---|
| `5000` (previous default) | 12 | ~17,280 | ~518,400 | Exceeds free tier |
| `30000` (Phase 8B default) | 2 | ~2,880 | ~86,400 | ~17% of free tier |

*Verified live in Phase 8C: Upstash held `XREADGROUP BLOCK 30000` reliably without premature disconnect.*
