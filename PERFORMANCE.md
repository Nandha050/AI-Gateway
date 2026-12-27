# Performance & Benchmarking — Tomato AI Platform

## Targets
- **Concurrency:** 50 concurrent streaming requests
- **Gateway Overhead:** p95 < 50 ms (excluding external LLM provider response time)

## Status
- **Phase 8B (Configuration & Readiness):** Completed — pooling tuned for free tier (`DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=5`) and Upstash idle polling reduced 6× (`TRACE_WORKER_BLOCK_MS=30000`).
- **Phase 8C (Live Neon + Upstash verification):** **PASSED** — all 4 live infrastructure tests passed (`pytest -m live_infra -v`: **4 passed in 70.49s**). Upstash held `XREADGROUP BLOCK 30000` reliably without premature disconnect.
- **Phase 8G (Controlled mock-provider & live-provider benchmarks):** Pending deployment — **no latency/concurrency benchmark numbers recorded yet.**

## Redis Streams Idle Command Usage Estimate

| `TRACE_WORKER_BLOCK_MS` | Idle `XREADGROUP` calls/min | Est. idle commands/day | Est. idle commands/month | Upstash Free Tier (500K/mo) |
|---:|---:|---:|---:|---|
| `5000` (previous default) | 12 | ~17,280 | ~518,400 | Exceeds free tier |
| `30000` (Phase 8B default) | 2 | ~2,880 | ~86,400 | ~17% of free tier |

*Note: Estimates cover idle `XREADGROUP` calls only and exclude real traffic (`XADD`, `XACK`, `XAUTOCLAIM`, RPM rate limits, circuit breakers, health heartbeats).*
*Actual measured Upstash command consumption will be documented after Phase 8C.*
