# Architecture — Tomato AI Platform

Enterprise-grade, OpenAI-compatible LLM Gateway with a unified Admin Control Plane, multi-team isolation, semantic caching, AI guardrails, prompt registry & evaluations, Redis Streams distributed tracing, and a gateway-only Refund Resolution Agent.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & Consumers"]
        Admin["Platform Administrator / Judge"]
        TeamA["Team A App\n(Bearer tai_...)"]
        TeamB["Team B App\n(Bearer tai_...)"]
        Eval["Automated Evaluator\n(/api/eval/*)"]
        UI["React Admin & Tester UI\n(Vercel)"]
    end

    subgraph Backend["FastAPI Gateway & Control Plane (Render Docker)"]
        Auth["API Key Auth\nSHA-256 + Pepper"]
        CP["Admin Control Plane\n/internal/*"]
        Hooks["Evaluator Hooks\n/api/eval/team, /providers"]
        RL["Redis Sliding-Window\nRPM Rate Limiter"]
        GW["Central Gateway Orchestrator\nPOST /v1/chat/completions"]
        GR["AI Guardrails (M5)\nPII Redact • Topics • JSON Repair"]
        SC["Semantic Cache (M4)\npgvector Cosine Search"]
        RT["Routing Engine (M2)\ncheapest • fastest • best_quality"]
        CB["Retry + Fallback +\nRedis Circuit Breaker"]
        Cost["Token & Cost Accounting (M3)\nReserve → Settle (INR)"]
        Prompts["Prompt Registry & Evals (M6)"]
        RA["Refund Resolution Agent (M8)\nget_order • check_refund_policy\ncalculate_refund • process_refund"]
        TP["Non-blocking Trace Publisher"]
        TW["Trace Consumer Worker\n(Standalone or Embedded)"]
    end

    subgraph Providers["Upstream LLM Providers"]
        Gemini["Google Gemini API\n(chat + gemini-embedding-001)"]
        Groq["Groq API\n(OpenAI-compatible)"]
        OpenAI["OpenAI API\n(adapter preserved)"]
    end

    subgraph Data["Managed Persistence"]
        PG[("Neon PostgreSQL 16\n+ pgvector (24 tables)")]
        RD[("Upstash Redis 7 (TLS)\nStreams • RL • Breakers")]
    end

    Admin --> UI
    UI --> CP
    UI -->|"Bearer tai_..."| GW
    UI --> RA
    TeamA --> GW
    TeamB --> GW
    Eval --> Hooks
    Eval --> GW

    RA -->|"HTTP only\nPOST /v1/chat/completions"| GW
    Prompts --> GW

    GW --> Auth --> RL --> GR --> SC
    SC -->|"MISS / BYPASS"| RT --> CB
    SC -->|"HIT (non-stream & SSE)"| Cost
    CB --> Gemini & Groq & OpenAI
    GW --> Cost --> PG
    GR --> PG
    SC --> PG
    CP --> PG
    Hooks --> PG
    RL --> RD
    CB --> RD
    TP -->|"XADD tomato:trace:events"| RD
    RD -->|"XREADGROUP / XAUTOCLAIM / XACK"| TW
    TW --> PG
    TW -->|"Poison / max retries"| RD
```

---

## 2. Request Lifecycle (`POST /v1/chat/completions`)

1. **Authentication (`app/api/dependencies.py`):** Extracts `Authorization: Bearer tai_...`, verifies SHA-256 + `API_KEY_PEPPER` using a **short-lived DB session** (immediately closed before SSE streaming starts so streams never hold pooled DB connections).
2. **Rate Limiting (`app/services/rate_limit_service.py`):** Enforces distributed per-API-key RPM sliding-window limits via Redis; returns standardized `429` with `X-RateLimit-*` and `Retry-After`.
3. **Input Guardrails (`app/guardrails/`):** Runs input validation, PII detection/redaction (`EMAIL`, `PHONE`, `PAN`, Verhoeff-validated `AADHAAR`), and blocked-topic rules (keyword + regex) **before** cache lookup or provider calls.
4. **Semantic Cache (`app/cache/`):** Team-isolated `pgvector` similarity search (supports **both** non-streaming and SSE streaming; bypasses tools, PII, and blocked requests). On **HIT**, returns immediately (`X-Tomato-Cache: HIT`, `X-Tomato-Provider: cache`, `0` cost).
5. **Routing & Resilience (`app/gateway/`):**
   - `model: "auto"` **and** any unknown model name route by the team's policy (`cheapest`, `fastest`, `best_quality`, or `X-Tomato-Strategy`).
   - Applies retries with exponential backoff/`Retry-After`, provider fallback, Redis-backed circuit breakers, and optional `X-Tomato-Chaos: fail-provider=<name>` (gated by `TOMATO_CHAOS_ENABLED`).
   - For SSE streaming, fallback is permitted **only before** the first chunk is sent.
6. **Budget Reservation & Settlement (`app/services/budget_service.py`):** Atomically reserves estimated INR cost before calling providers (`429` on hard-limit exhaustion), then settles actual cost using `model_pricing` and `Decimal` arithmetic (`USD_TO_INR_RATE`).
7. **Output Guardrails (non-streaming):** Validates output and JSON Schema, performing at most **1 automatic repair retry**.
8. **Async Observability (`app/observability/`):** Emits trace events non-blockingly to Redis Stream `tomato:trace:events` (never blocks gateway latency). `TraceWorker` consumes via `XREADGROUP`, recovers stale pending entries via `XAUTOCLAIM`, routes poison messages to `tomato:trace:dlq`, and writes `request_traces` + `trace_provider_attempts`.

---

## 3. Data Model (24 Tables across 7 Alembic Migrations)

| Migration | Domain | Tables | Key Relationships & Guarantees |
|---|---|---|---|
| `0001_initial_schema` | Identity | `teams`, `api_keys` | UUID PKs; `teams.slug` unique; `api_keys` stores SHA-256+pepper `key_hash` & `key_prefix` (never raw keys) |
| `0002_team_routing_policy` | Routing | *(alters `teams`)* | Nullable `teams.routing_policy` (`cheapest`, `fastest`, `best_quality`) |
| `0003_cost_management` | FinOps & RPM | `model_pricing`, `team_budgets`, `budget_reservations`, `budget_alerts`, `usage_records`, `provider_attempt_records` | `api_keys.rpm_limit`; `Decimal` precision; atomic reserve/settle prevents concurrent overspending; attempts stored separately from billable client usage |
| `0004_cache_and_guardrails` | M4 & M5 | `semantic_cache_entries` (`pgvector(768)`), `cache_team_configs`, `cache_analytics_events`, `guardrail_policies`, `guardrail_audit_logs` | `CREATE EXTENSION IF NOT EXISTS vector`; SHA-256 compatibility fingerprint includes `team_id` + system/prior context + generation params; audit logs are strictly PII-free |
| `0005_prompts_and_evaluations` | M6 | `prompts`, `prompt_versions`, `prompt_audit_logs`, `evaluation_datasets`, `evaluation_cases`, `evaluation_runs`, `evaluation_results`, `evaluation_comparisons` | Immutable prompt versions (`draft` / `published`), publish & rollback audit trail, versioned datasets, case×version×model comparison matrix |
| `0006_observability_traces` | M7 | `request_traces`, `trace_provider_attempts` | Unique `event_id` for idempotent worker commits; latency, TTFT, tokens, INR cost, cache hit/similarity, fallback, guardrail actions |
| `0007_orders_table` | M8 | `orders` | Mock orders (`ORD101`–`ORD105`) with `status`, `return_eligible`, `refund_status`, and atomic duplicate-refund protection |
| `0008_ab_routing` | Bonus | `ab_experiments`, `ab_experiment_results` | Per-team weighted/sticky A/B provider/model experiments and online latency, token, cost & success-rate metrics |

### Bonus Platform Extensions
- **MCP Server (`app/mcp/`, `app/api/routes/mcp.py`):** Standard JSON-RPC 2.0 MCP server exposed both over live HTTP (`GET/POST /mcp`) and `stdio` (`python -m app.mcp.server`) with 6 read-only analytics tools (`top_spending_team`, `get_team_usage`, `get_provider_health`, `get_latency_metrics`, `get_guardrail_summary`, `list_recent_traces`).
- **A/B Routing (`app/routing/ab_router.py`, `app/api/routes/ab_routing.py`):** Prioritizes assigned Variant A/B while keeping full fallback & circuit-breaker safety; exposes `X-Tomato-AB-Experiment` and `X-Tomato-AB-Variant`.
- **Hindi / Devanagari PII Detection (`app/guardrails/pii_detector.py`):** 1:1 Devanagari digit normalization (`०–९` → `0–9`) preserving exact span offsets for Verhoeff Aadhaar and phone redaction, plus contextual Hindi name redaction.

---

## 4. Key Architecture & Engineering Trade-Offs

| Decision | Trade-Off Made | Rationale & Path Forward |
|---|---|---|
| **Short-lived auth DB session** | Creates a session inside `get_authenticated_context` instead of `Depends(get_db_session)` | Fixed a 50-concurrent-stream `QueuePool` deadlock caused by FastAPI keeping generator dependencies open for the lifetime of `StreamingResponse` (19.5× lower p95). |
| **PostgreSQL `pgvector` for semantic cache** | Slightly higher query latency than a dedicated vector DB (e.g., Qdrant/Pinecone) | Zero extra infrastructure on free tier; ACID consistency with team isolation, TTL, and analytics inside Neon. |
| **Embedded trace worker option on Render Free Tier** | Shares API process CPU/512 MB RAM; pauses processing while free Web Service sleeps | Render Free Tier offers no standalone background worker. Local Docker Compose keeps the dedicated `trace-worker` container (`TRACE_WORKER_EMBEDDED=false`); Render sets `TRACE_WORKER_EMBEDDED=true` while Redis Streams safely buffers traces across sleep/wake. |
| **`TRACE_WORKER_BLOCK_MS=30000`** | Slightly slower idle loop shutdown tick (up to 30 s if not woken) | Reduces idle `XREADGROUP` calls **6×** (~518K/mo → ~86K/mo) to stay comfortably within Upstash's 500K/mo free quota while still waking instantly on `XADD`. Verified live in Phase 8C. |
| **OpenAI adapter preserved, uncredited key removed in prod** | 2 live funded providers (`gemini`, `groq`) instead of 3 in production | Avoids `429 quota exceeded` failures during automated chaos failover while keeping OpenAI fully supported and mock-tested. |
| **Synchronous FinOps writes vs. `< 50 ms` p95 target** | Strong consistency (atomic reserve/settle, zero overspend) at ~109 ms single-request / ~3.4 s 50-way burst p95 on single worker | Exact numbers & optimization roadmap (pricing/policy TTL cache, debounced `last_used_at`, async usage settlement) documented honestly in [PERFORMANCE.md](PERFORMANCE.md). |
| **Open Admin Control Plane (`/internal/*`) for live demo** | Anyone with the demo URL can view teams/audits and create/revoke teams | Enables frictionless jury/demo evaluation while keeping every team/gateway endpoint strictly isolated by `Authorization: Bearer tai_...`. **Re-enable RBAC/login auth before real customer production traffic.** |
| **Deterministic Refund Agent tools + gateway-only client** | Slightly higher latency vs. direct SDK calls | Guarantees zero business-logic hallucination, duplicate-refund protection, and full gateway tracing/cost/guardrail coverage for every agent turn (`app/refund_agent/` has 0 provider SDK imports). |
| **Verhoeff checksum for Aadhaar (M5)** | Synthetic random 12-digit numbers fail checksum | Eliminates false positives on normal IDs/order numbers while accurately detecting real UIDAI-format Aadhaar numbers. |
| **Gemini 3.5 multi-turn tool replay quirk** | Multi-turn tool calls may trigger gateway fallback to Groq | Documented in [docs/refund-agent.md](docs/refund-agent.md); gateway fallback handles this transparently so agent workflows succeed end-to-end. |
