# Tomato AI Platform

Enterprise-grade LLM Gateway (**Phase 6: Observability & Distributed Tracing**).

Tomato AI Platform provides a unified, OpenAI-compatible HTTP gateway sitting in front of multiple LLM providers (**OpenAI**, **Google Gemini**, and optional **Groq**) with team-scoped API key authentication, async PostgreSQL (`pgvector`) and Redis foundations, structured secret-safe logging, unbuffered SSE streaming, tool/function calling, `model: "auto"` routing (`cheapest`, `fastest`, `best_quality`), retries with backoff/jitter/`Retry-After`, provider fallback, Redis-backed circuit breakers, chaos testing (`X-Tomato-Chaos`), token accounting, `Decimal` cost calculation (USD→INR), concurrency-safe team budgets with threshold alerts, distributed per-API-key RPM sliding-window rate limits, team-isolated semantic caching (`pgvector`), AI guardrails, centralized Prompt Registry (M6), Evaluation Engine, asynchronous **Redis Streams distributed tracing** with standalone workers (`trace-worker`), metrics/latency percentiles/analytics APIs, and a standalone developer frontend (`frontend/`).

### Documentation

- [docs/refund-agent.md](docs/refund-agent.md) — Phase 7 Refund Resolution Agent (M8), mock orders, tools, evaluator hooks (`EVAL_API_ENABLED`)

- [Architecture & Circuit Breaker](docs/architecture.md)
- [API Reference & curl Examples](docs/api-reference.md)
- [Routing Strategies, Retry & Fallback](docs/routing-strategies.md)
- [Cost Management & Team Budgets](docs/cost-management.md)
- [Token Accounting](docs/token-accounting.md)
- [Per-API-Key Rate Limiting](docs/rate-limiting.md)
- [Semantic Caching (M4)](docs/semantic-caching.md)
- [AI Guardrails (M5)](docs/guardrails.md)
- [Cache & Guardrail Architecture](docs/cache-architecture.md)
- [Prompt Registry (M6)](docs/prompt-registry.md)
- [Prompt Versioning, Publishing & Rollback](docs/prompt-versioning.md)
- [Evaluation Engine](docs/evaluation-engine.md)
- [Observability Architecture](docs/observability-architecture.md)
- [Tracing Pipeline (Redis Streams)](docs/tracing-pipeline.md)
- [Metrics & Analytics](docs/metrics-and-analytics.md)

## Architecture

```mermaid
flowchart LR
    Client["Client Application"] -->|"Authorization: Bearer tai_..."| API["FastAPI Gateway<br/>POST /v1/chat/completions"]

    subgraph Core["Tomato AI Platform"]
        Auth["API Key Auth<br/>(SHA-256 + Pepper)"]
        Gateway["Gateway Service<br/>(Non-streaming & SSE)"]
        Registry["Provider Registry<br/>(Model Resolution)"]
        OpenAIAdapter["OpenAI Adapter<br/>(httpx async)"]
        GeminiAdapter["Gemini Adapter<br/>(httpx async)"]
        GroqAdapter["Groq Adapter (optional)<br/>(OpenAI-compatible)"]
    end

    API --> Auth
    Auth --> DB[("PostgreSQL<br/>teams, api_keys")]
    API --> Gateway
    Gateway --> Registry
    Registry --> OpenAIAdapter
    Registry --> GeminiAdapter
    Registry --> GroqAdapter

    OpenAIAdapter --> OpenAI["OpenAI API"]
    GeminiAdapter --> Gemini["Google Gemini API"]
    GroqAdapter --> Groq["Groq API"]

    Health["GET /health/ready"] --> DB
    Health --> Redis[("Redis<br/>Readiness & Future State")]
```

### Project Structure

```text
├── app/
│   ├── main.py                  # FastAPI application factory and lifespan
│   ├── core/
│   │   ├── config.py            # Pydantic v2 settings and startup validation
│   │   ├── security.py          # CSPRNG key generation, SHA-256 hashing, Bearer parsing
│   │   ├── logging.py           # Structured logging with secret redaction filter
│   │   ├── redis.py             # Async Redis connection manager
│   │   └── errors.py            # Domain exceptions and OpenAI-compatible error payloads
│   ├── api/
│   │   ├── dependencies.py      # Shared DI (DB session, auth context, services)
│   │   └── routes/
│   │       ├── health.py        # GET /health, GET /health/ready
│   │       ├── chat.py          # POST /v1/chat/completions (JSON + SSE)
│   │       ├── teams.py         # Development-only /internal/* team & key endpoints
│   │       └── providers.py     # Development-only GET /internal/providers
│   ├── database/
│   │   ├── connection.py        # Async SQLAlchemy engine & session manager
│   │   ├── models.py            # Team and ApiKey ORM models
│   │   └── migrations/          # Alembic async migrations
│   ├── schemas/
│   │   ├── chat.py              # OpenAI-compatible request/response/chunk schemas
│   │   ├── team.py              # Team and API key schemas
│   │   ├── provider.py          # Provider capability schemas (no secrets)
│   │   └── health.py            # Health & readiness schemas
│   ├── services/
│   │   ├── team_service.py      # Team business logic
│   │   ├── api_key_service.py   # API key issuance, verification, revocation
│   │   └── gateway_service.py   # Provider orchestration & SSE framing
│   ├── providers/
│   │   ├── base.py              # BaseLLMProvider abstract contract
│   │   ├── openai_provider.py   # Real OpenAI REST adapter
│   │   ├── gemini_provider.py   # Real Google Gemini REST adapter
│   │   ├── groq_provider.py     # Optional Groq OpenAI-compatible adapter
│   │   └── registry.py          # Isolated model-to-provider resolution registry
│   └── utils/
│       └── ids.py               # UUID and chat completion ID helpers
├── scripts/
│   └── seed.py                  # Bootstrap team and API key CLI
├── tests/
│   ├── conftest.py
│   ├── test_health.py
│   ├── test_auth.py
│   ├── test_teams.py
│   ├── test_chat.py
│   ├── test_openai_adapter.py   # Comprehensive mocked OpenAI adapter tests
│   ├── test_groq_provider.py    # Mocked Groq adapter & /internal/providers tests
│   └── test_providers_integration.py  # Live integration tests (opt-in OpenAI)
├── alembic.ini
├── docker-compose.yml
├── Dockerfile
├── pytest.ini
├── requirements.txt
└── .env.example
```

## Technology Stack

- **Runtime**: Python 3.11+ (Docker uses Python 3.12-slim)
- **Web Framework**: FastAPI + Uvicorn
- **Database**: PostgreSQL 16 + SQLAlchemy 2.0 (async) + `asyncpg` + Alembic
- **Cache / Readiness**: Redis 7 (async `redis.asyncio`)
- **Validation & Config**: Pydantic v2 + `pydantic-settings`
- **Provider HTTP Client**: `httpx` (async, unbuffered SSE streaming)
- **Testing**: `pytest` + `pytest-asyncio` + `aiosqlite` (for isolated DB tests)
- **Containers**: Docker & Docker Compose

## Prerequisites

- Docker and Docker Compose (recommended)
- Or for local execution: Python 3.11+, PostgreSQL 16, Redis 7
- Valid API credentials for at least one provider (`OPENAI_API_KEY` and/or `GEMINI_API_KEY`) to execute live LLM calls

## Environment Setup

Copy `.env.example` to `.env` and populate your provider keys and pepper:

```bash
cp .env.example .env
```

Generate a strong `API_KEY_PEPPER`:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `APP_NAME` | No | `Tomato AI Platform` | Service display name |
| `ENVIRONMENT` | No | `development` | `development`, `staging`, `production`, or `test` |
| `DEBUG` | No | `true` | Must be `false` in `production` |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `DATABASE_URL` | Yes | `postgresql+asyncpg://...` | Async SQLAlchemy connection string |
| `REDIS_URL` | Yes | `redis://localhost:6379/0` | Async Redis connection URL |
| `OPENAI_API_KEY` | For OpenAI | `""` | OpenAI secret key |
| `OPENAI_MODEL` | No | `gpt-4o-mini` | Default OpenAI model name |
| `OPENAI_BASE_URL` | No | `https://api.openai.com/v1` | OpenAI API base URL |
| `GEMINI_API_KEY` | For Gemini | `""` | Google Gemini API key (sent via `x-goog-api-key`) |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Default Gemini model name |
| `GEMINI_BASE_URL` | No | `https://generativelanguage.googleapis.com/v1beta` | Gemini API base URL |
| `GROQ_API_KEY` | For Groq | `""` | Optional Groq API key |
| `GROQ_MODEL` | For Groq | `""` | Required with `GROQ_API_KEY` to register Groq (no hardcoded default) |
| `GROQ_BASE_URL` | No | `https://api.groq.com/openai/v1` | Groq official OpenAI-compatible base URL |
| `REQUEST_TIMEOUT_SECONDS` | No | `60.0` | Timeout applied to provider HTTP calls |
| `GATEWAY_DEFAULT_ROUTING_STRATEGY` | No | `cheapest` | Default strategy for `model: "auto"` (`cheapest`, `fastest`, `best_quality`) |
| `GATEWAY_MAX_RETRIES` | No | `2` | Maximum retries for transient provider failures |
| `GATEWAY_RETRY_BASE_DELAY` | No | `0.5` | Initial exponential backoff delay (seconds) |
| `GATEWAY_RETRY_MAX_DELAY` | No | `5.0` | Maximum backoff / `Retry-After` cap (seconds) |
| `CIRCUIT_BREAKER_FAILURE_THRESHOLD` | No | `5` | Consecutive failures before opening a provider circuit |
| `CIRCUIT_BREAKER_RECOVERY_TIMEOUT` | No | `30` | Seconds before an `OPEN` circuit transitions to `HALF_OPEN` |
| `CIRCUIT_BREAKER_HALF_OPEN_REQUESTS` | No | `1` | Max concurrent probe requests allowed in `HALF_OPEN` |
| `TOMATO_CHAOS_ENABLED` | No | `false` | Enables `X-Tomato-Chaos: fail-provider=<name>` (keep `false` in production) |
| `CORS_ORIGINS` | No | `http://localhost:5173,...` | Allowed origins for the standalone `frontend/` dev tester |
| `USD_TO_INR_RATE` | No | `84.00` | Exchange rate used to normalize USD provider costs into INR |
| `DEFAULT_API_KEY_RPM_LIMIT` | No | `60` | Default per-API-key requests-per-minute limit |
| `RATE_LIMIT_FAIL_OPEN` | No | `true` | Allow (`true`) or reject (`false`) requests if Redis is unreachable |
| `BUDGET_RESERVATION_TTL_SECONDS` | No | `300` | Crash-recovery TTL for stale in-flight budget reservations |
| `BUDGET_DEFAULT_OUTPUT_ESTIMATE_TOKENS` | No | `512` | Conservative output estimate when `max_tokens` is omitted |
| `SEMANTIC_CACHE_ENABLED` | No | `true` | Enables team-isolated semantic caching (`pgvector`) |
| `SEMANTIC_CACHE_SIMILARITY_THRESHOLD` | No | `0.92` | Minimum cosine similarity required for a cache hit (`0.0`–`1.0`) |
| `SEMANTIC_CACHE_TTL_SECONDS` | No | `3600` | Default cache entry TTL in seconds |
| `SEMANTIC_CACHE_FAIL_OPEN` | No | `true` | Continue to LLM routing if embedding/cache lookup fails |
| `EMBEDDING_PROVIDER` | No | `gemini` | Embedding backend (`gemini` or `openai`) |
| `EMBEDDING_MODEL` | No | `gemini-embedding-001` | Embedding model name |
| `EMBEDDING_DIMENSIONS` | No | `768` | Embedding vector dimensions (matches PG `vector(768)`) |
| `GUARDRAIL_MAX_INPUT_CHARS` | No | `100000` | Maximum total input characters across messages |
| `GUARDRAIL_FAIL_CLOSED` | No | `true` | Keep default guardrails active if team policy DB load fails |
| `EVAL_MAX_CONCURRENCY` | No | `4` | Max concurrent cases per evaluation run |
| `EVAL_CASE_TIMEOUT_SECONDS` | No | `60.0` | Timeout per evaluation case |
| `EVAL_MAX_UPLOAD_BYTES` | No | `5242880` | Max JSON/JSONL dataset import size (5 MB) |
| `EVAL_MAX_DATASET_ROWS` | No | `1000` | Max cases per evaluation dataset |
| `EVAL_DEFAULT_SPENDING_LIMIT_INR` | No | `500.00` | Default per-run INR spending cap |
| `EVAL_CACHE_ENABLED` | No | `false` | Keep `false` to isolate evals from production cache |
| `EVAL_LLM_JUDGE_MODEL` | No | `""` | Optional judge model for `llm_judge` scorer |
| `TRACE_STREAM_ENABLED` | No | `true` | Toggle non-blocking Redis Streams trace publishing |
| `TRACE_STREAM_NAME` | No | `tomato:trace:events` | Primary Redis Stream for trace events |
| `TRACE_DLQ_STREAM_NAME` | No | `tomato:trace:dlq` | Dead-letter stream for malformed/failed events |
| `TRACE_CONSUMER_GROUP` | No | `tomato-trace-workers` | Consumer group shared by trace workers |
| `TRACE_WORKER_BATCH_SIZE` | No | `100` | Max trace messages read per worker batch |
| `TRACE_WORKER_BLOCK_MS` | No | `5000` | Worker blocking read timeout (ms) |
| `TRACE_WORKER_MAX_RETRIES` | No | `5` | Max retries before moving event to DLQ |
| `TRACE_WORKER_CLAIM_IDLE_MS` | No | `30000` | Idle time before recovering pending messages (ms) |
| `TRACE_PUBLISH_TIMEOUT_MS` | No | `100` | Strict gateway publish timeout (ms) |
| `TRACE_RETENTION_DAYS` | No | `30` | Retention window for `request_traces` |
| `API_KEY_PEPPER` | Prod | `""` | Secret pepper mixed into SHA-256 API key hashes |

## Docker Setup

Start PostgreSQL, Redis, and the FastAPI gateway (migrations run automatically on container startup):

```bash
docker compose up --build
```

Run detached:

```bash
docker compose up --build -d
```

Stop services:

```bash
docker compose down
```

Verify readiness:

```bash
curl http://localhost:8000/health
curl http://localhost:8000/health/ready
```

## Database Migrations

Migrations are managed with Alembic using the async SQLAlchemy engine.

Inside Docker Compose:

```bash
docker compose exec api alembic upgrade head
```

Locally (with PostgreSQL running and `DATABASE_URL` configured):

```bash
alembic upgrade head
```

Inspect SQL without executing against a database:

```bash
alembic upgrade head --sql
```

Rollback one migration:

```bash
alembic downgrade -1
```

## Team and API Key Creation

Raw API keys are generated with `secrets.token_urlsafe(32)`, prefixed with `tai_`, displayed **only once**, and stored solely as SHA-256 hashes (with optional `API_KEY_PEPPER`).

### Option 1: Seed Script (Recommended)

Inside Docker Compose:

```bash
docker compose exec api python -m scripts.seed --team-name "Engineering" --key-name "dev-key"
```

Locally:

```bash
python -m scripts.seed --team-name "Engineering" --key-name "dev-key"
```

### Option 2: Development-Only Internal Endpoints

When `ENVIRONMENT=development`, internal routes are mounted at `/internal`. They are **not mounted** in staging or production.

Create a team:

```bash
curl -X POST http://localhost:8000/internal/teams \
  -H "Content-Type: application/json" \
  -d '{"name": "Engineering", "slug": "engineering"}'
```

Create an API key for that team:

```bash
curl -X POST http://localhost:8000/internal/teams/<TEAM_ID>/api-keys \
  -H "Content-Type: application/json" \
  -d '{"name": "local-cli"}'
```

Revoke an API key:

```bash
curl -X POST http://localhost:8000/internal/api-keys/<API_KEY_ID>/revoke
```

## API Endpoints

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health` | None | Liveness probe |
| `GET` | `/health/ready` | None | Readiness probe (checks PostgreSQL and Redis) |
| `POST` | `/v1/chat/completions` | Bearer API Key | OpenAI-compatible chat completions (JSON or SSE) |
| `POST` | `/internal/teams` | Dev only | Create a team |
| `POST` | `/internal/teams/{team_id}/api-keys` | Dev only | Generate a hashed API key (raw key shown once) |
| `POST` | `/internal/api-keys/{key_id}/revoke` | Dev only | Revoke an API key |
| `GET` | `/internal/providers` | Dev only | Inspect configured/registered providers (no secrets exposed) |
| `GET` | `/api/cache/stats` | Bearer API Key | Semantic cache analytics scoped to authenticated team |
| `GET` | `/api/cache/stats/team` | Bearer API Key | Team semantic cache analytics |
| `GET` / `PUT` | `/api/cache/config` | Bearer API Key | Read/update team semantic cache settings |
| `GET` | `/api/cache/entries` | Bearer API Key | Paginated cache entry metadata (no raw vectors/responses) |
| `DELETE` | `/api/cache/entries/{entry_id}` | Bearer API Key | Invalidate one team-owned cache entry |
| `DELETE` | `/api/cache/team` | Bearer API Key | Invalidate all active cache entries for the team |
| `GET` / `PUT` | `/api/guardrails/policy` | Bearer API Key | Read/update team guardrail policy |
| `GET` | `/api/guardrails/audit` | Bearer API Key | Paginated PII-free guardrail audit logs |
| `GET` | `/api/guardrails/stats` | Bearer API Key | Guardrail event statistics by type and action |
| `POST` | `/api/guardrails/test` | Bearer API Key | Preview PII redaction & topic match without calling an LLM |
| `GET`/`POST`/`PUT`/`DELETE` | `/api/prompts` | Bearer (`admin` for delete) | Team-isolated Prompt Registry CRUD & search |
| `POST`/`GET`/`PUT` | `/api/prompts/{id}/versions` | Bearer | Sequential immutable versioning & draft edits |
| `POST` | `/api/prompts/{id}/versions/{vid}/publish` | Bearer (`admin`) | Promote draft to active published version |
| `POST` | `/api/prompts/{id}/versions/{vid}/rollback` | Bearer (`admin`) | Switch active pointer without deleting history |
| `GET` | `/api/prompts/{id}/versions/compare` | Bearer | Unified diff & metadata delta between versions |
| `POST` | `/api/prompts/{id}/execute` | Bearer | Execute published prompt through the central gateway |
| `GET`/`POST`/`PUT`/`DELETE` | `/api/eval/datasets` | Bearer | Versioned evaluation datasets, JSON/JSONL import & export |
| `POST`/`GET` | `/api/eval/runs` | Bearer | Launch & monitor background evaluation runs |
| `POST` | `/api/eval/runs/{id}/cancel` | Bearer (`admin`) | Safely cancel run preserving partial results |
| `GET` | `/api/eval/runs/{id}/results` & `/report` | Bearer | Per-case results & prompt/model comparison report |
| `POST`/`GET` | `/api/eval/compare` | Bearer | Saved cross-run comparisons with weighted scoring |
| `GET` | `/api/observability/overview` | Bearer | Dashboard KPI overview (requests, errors, P50/P95, cost, cache) |
| `GET` | `/api/observability/metrics/{requests\|latency\|cost\|tokens}` | Bearer | Aggregated observability metrics & percentiles |
| `GET` | `/api/observability/{providers\|teams\|cache}` | Bearer | Provider, team, and cache analytics |
| `GET` | `/api/observability/workers/health` | Bearer | Redis stream length, pending, lag, DLQ, worker heartbeats |
| `POST` | `/api/observability/retention/cleanup` | Bearer (`admin`) | Batched deletion of expired `request_traces` |
| `GET` | `/api/traces` & `/api/traces/{trace_id}` | Bearer | Searchable trace explorer & real event timeline |

All errors follow an OpenAI-compatible structure:

```json
{
  "error": {
    "message": "The model 'unknown-model' is not supported by this gateway.",
    "type": "invalid_request_error",
    "param": "model",
    "code": "model_not_found"
  }
}
```

## Example Requests

Replace `YOUR_TOMATO_API_KEY` with the `tai_...` key printed by the seed script or internal creation endpoint.

### OpenAI (Non-Streaming)

```bash
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "messages": [
      {"role": "system", "content": "You are a helpful assistant."},
      {"role": "user", "content": "Explain artificial intelligence in two sentences."}
    ],
    "temperature": 0.7,
    "max_tokens": 200,
    "stream": false
  }'
```

### Google Gemini (Non-Streaming)

```bash
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gemini-3.5-flash-lite",
    "messages": [
      {"role": "system", "content": "You are a helpful assistant."},
      {"role": "user", "content": "Explain artificial intelligence in two sentences."}
    ],
    "temperature": 0.7,
    "max_tokens": 200,
    "stream": false
  }'
```

### Groq (Optional OpenAI-Compatible Provider)

Set both `GROQ_API_KEY` and `GROQ_MODEL` in `.env` (no model name is hardcoded in the codebase), then restart the gateway. Groq is registered in `ProviderRegistry` only when both variables are present.

```bash
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "<YOUR_CONFIGURED_GROQ_MODEL>",
    "messages": [
      {"role": "system", "content": "You are a helpful assistant."},
      {"role": "user", "content": "Explain artificial intelligence in two sentences."}
    ],
    "temperature": 0.7,
    "max_tokens": 200,
    "stream": false
  }'
```

Verify which providers are configured and registered (development only; never returns API keys):

```bash
curl http://localhost:8000/internal/providers
```

### Streaming (Server-Sent Events)

Use `-N` with `curl` to disable output buffering:

```bash
curl -N -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "messages": [
      {"role": "user", "content": "Write a haiku about API gateways."}
    ],
    "stream": true
  }'
```

Change `"model"` to `"gemini-3.5-flash-lite"` to stream from Google Gemini using the exact same OpenAI-compatible SSE chunk format ending with `data: [DONE]`.

## Running Tests

Install dependencies (if running outside Docker):

```bash
pip install -r requirements.txt
```

Run isolated unit/mocked tests (no external API keys or billing credits required):

```bash
pytest -m "not integration"
```

Run live provider integration tests (Gemini and Groq run when their credentials/model are configured; OpenAI is opt-in so accounts without credits don't fail):

```bash
# Live Gemini + live Groq (when configured)
pytest -m integration

# Live Gemini only
pytest -m live_gemini

# Live Groq only (requires GROQ_API_KEY and GROQ_MODEL)
pytest -m live_groq

# Optional live OpenAI (requires OPENAI_API_KEY and billing credits)
RUN_LIVE_OPENAI=1 pytest -m live_openai
```

## Production Deployment & Evaluator Reference

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full system diagram, data model, and engineering trade-offs, [DEPLOYMENT.md](DEPLOYMENT.md) for Render + Neon + Upstash + Vercel setup, and [PERFORMANCE.md](PERFORMANCE.md) for benchmark methodology and full tables.

- **Backend (Render Docker Web Service):** `https://tomato-ai-gateway-pse1.onrender.com`
- **Health / Readiness:** `GET /health` · `GET /health/ready` · `GET /health/providers`
- **Refund Agent Health:** `GET /api/refund-agent/health` (gateway-only; zero direct provider SDK imports)
- **Live Providers (`GET /api/eval/providers`):** `["gemini", "groq"]` (OpenAI adapter preserved; excluded while uncredited)
- **Required Evaluator Hooks (`EVAL_API_ENABLED=true`):**
  - `POST /api/eval/team` (optional `{"rpm", "budget_inr", "blocked_topics"}`) → `{"api_key": "tai_..."}`
  - `GET /api/eval/providers` → `{"providers": [...]}`
  - `POST /v1/chat/completions` (`Authorization: Bearer tai_...`, `stream: true`, `tools`, `X-Tomato-Chaos: fail-provider=<name>`, `"model": "auto"` or any unknown model name routes by team policy)
- **Exact Refund Agent Tool Names (M8):** `get_order`, `check_refund_policy`, `calculate_refund`, `process_refund`

## Test Logins & Demo Access

| Role | Access Method | What It Unlocks |
|---|---|---|
| **Admin / Jury (No login required for demo)** | Open the live Vercel URL directly | Dashboard, Teams (create named teams & generate/revoke `tai_...` keys), Routing Policies, Provider Health, Team-wise Audits & Traces |
| **Team / Developer** | Click **`Demo Key`** in the top bar (calls `POST /api/eval/team`), or paste any `tai_...` key generated from **Teams** | Isolated per-team workspace: Gateway Tester (chat, SSE, tools, cache HIT), Semantic Cache, Guardrails, Guardrail Audit, Prompts, Evaluations, Cost & Usage, Budgets, Rate Limits, Observability, Refund Agent |
| **Automated Evaluators** | Call `POST /api/eval/team` → use returned `Authorization: Bearer tai_...` | Full OpenAI-compatible gateway contract with strict per-team isolation |

*(Security note: `/internal/*` admin routes are intentionally open for the public assignment/jury demo; every team/gateway endpoint remains strictly protected by `Authorization: Bearer tai_...` and isolated per `team_id`. Re-enable login/RBAC before real customer production workloads.)*

## Feature Status Matrix

| ID | Requirement | Status | Key Verification |
|---|---|---|---|
| **M1** | OpenAI-compatible Gateway (`stream: true`, `tools`, 2+ live providers, per-team API keys) | **Implemented & Live** | Verified with **Gemini** + **Groq** (`OpenAI` adapter preserved & mock-tested) |
| **M2** | Routing (`cheapest`, `fastest`, `best_quality`), fallback, retries, circuit breaker, chaos header | **Implemented & Live** | Unknown model names & `model: "auto"` route by team policy; `X-Tomato-Chaos` verified |
| **M3** | Per-team token & ₹ budgets, per-key RPM limits, clear `429`s | **Implemented & Live** | Atomic reserve/settle prevents concurrent overspend; Redis sliding-window RPM |
| **M4** | Semantic cache (`pgvector`, configurable threshold & TTL, team-isolated, hit rate) | **Implemented & Live** | Supports **both non-streaming & SSE streaming** (`test_semantic_cache.py`: 4/4 passed) |
| **M5** | Guardrails (phone, email, Aadhaar/Verhoeff, PAN redaction, blocked topics, JSON schema + 1 repair retry) | **Implemented & Live** | PII-free audit logs; `test_guardrails.py`: 6/6 passed |
| **M6** | Prompt registry (versioned, variables, promote/rollback) & Evaluations (datasets, v1 vs v2 across models) | **Implemented & Live** | Safe `{{var}}` rendering, JSON/JSONL import, comparison reports |
| **M7** | Async Observability (Redis Streams traces, worker, DLQ, p50/p95/p99, error rate, spend by team) | **Implemented & Live** | Upstash `rediss://` TLS + `XAUTOCLAIM` recovery verified live in Phase 8C |
| **M8** | Refund Resolution Agent (`get_order`, `check_refund_policy`, `calculate_refund`, `process_refund`, mock orders) | **Implemented & Live** | Gateway-only HTTP client (0 provider SDK imports); idempotent `ORD101`–`ORD105` seed |
| **G1** | Admin UI for teams, keys, budgets, policies, audits & traces | **Implemented & Live** | 16 responsive routes with dark/light mode |
| **G2** | Load test: 50 concurrent streams, gateway overhead p95 < 50 ms | **Partially met** | **50/50 (100%)** completed after SSE pool fix (p95 `3,406.99 ms` on single worker; honest gap analysis in [PERFORMANCE.md](PERFORMANCE.md)) |
| **G3** | Shadow traffic comparison | **Not implemented** | Deferred |
| **Bonus 1** | **MCP server over the platform** (`POST /mcp` + `python -m app.mcp.server` stdio; `"which team spent the most yesterday?"`) | **Implemented & Verified** | 6 read-only DB-backed tools; `test_mcp_server.py` passed |
| **Bonus 2** | **A/B routing with online metrics** (`ab_experiments`, `ab_experiment_results`, sticky `X-Tomato-AB-Key`, live UI tab) | **Implemented & Verified** | Migration `0008_ab_routing`; `test_ab_routing.py`: 2/2 passed |
| **Bonus 3** | **PII detection for Hindi / Devanagari text** (`०–९` Aadhaar/phone + contextual Hindi names + PAN/email) | **Implemented & Verified** | `test_guardrails.py`: 7/7 passed (zero false positives) |

## Controlled Streaming Benchmark (`scripts/benchmark_streaming.py`)

Measured inside Docker against real PostgreSQL 16 (`pgvector`) + Redis 7 (`provider_delay_ms=0.0`, `pool 5/5` matching Render free tier):

| Metric | Before SSE Pool Fix (`20/30`) | After Fix (`5/5`, `c=50`) | Single Request (`5/5`, `c=1`) |
|---|---:|---:|---:|
| Success / Failed | `40 / 10` (`80.0%`) | **`50 / 0` (`100.0%`)** | `1 / 0` (`100.0%`) |
| Wall Time | `66,476.27 ms` | **`3,456.55 ms`** | `109.60 ms` |
| Throughput | `0.75 rps` | **`14.47 rps`** | `9.12 rps` |
| p50 / p95 / p99 | `65,945.5` / `66,446.44` / `66,451.84 ms` | **`3,111.66` / `3,406.99` / `3,444.28 ms`** | `109.09 ms` |
| Peak Python Heap | `17.66 MB` | **`11.89 MB`** | `8.02 MB` |

*Note: Eliminating the held DB session during `StreamingResponse` fixed the `QueuePool` deadlock (**19.5× lower p95**, **100% completion**). Under 50-way burst on a single worker process, synchronous per-request PostgreSQL writes/commits keep p95 above the 50 ms target — see [PERFORMANCE.md](PERFORMANCE.md) for the breakdown and optimization path.*

## AI Usage Log

This project was developed with AI-assisted engineering (Antigravity / Gemini coding assistant) under human architectural direction, review, and live verification:

| Phase | How AI Assisted | Human Verification & Decisions |
|---|---|---|
| Phases 1–2 | Scaffolded FastAPI gateway, OpenAI/Gemini/Groq adapters, routing strategies, retry/fallback, circuit breaker, chaos header | Configured API keys, verified live Gemini & Groq completions and SSE failover in Postman |
| Phases 3–4 | Built token/INR cost accounting, atomic budget reservation, Redis RPM limiter, `pgvector` semantic cache, and guardrails | Tested 80% budget alerts, 429 RPM isolation, team-isolated cache hits, and PII/topic blocks |
| Phases 5–6 | Implemented Prompt Registry, Evaluation Engine, Redis Streams trace pipeline, standalone `trace-worker`, and analytics APIs | Verified prompt versioning/evals, DLQ poison-message recovery, and trace filtering |
| Phase 7 | Implemented mock `orders` table, 4 deterministic refund tools, and gateway-only Refund Agent + `/api/eval/*` hooks | Verified end-to-end `ORD101`–`ORD105` workflows and evaluator hooks |
| UI Refinement | Built React/TS Admin Control Plane (16 routes, team workspaces, dark mode, responsive layout, `Demo Key` UX) | Reviewed screenshots, caught eval/cache/audit UX bugs, requested open Admin demo mode |
| Phase 8 | Fixed Dockerfile `$PORT`, Neon `asyncpg` SSL/URL normalization, Upstash 30 s polling, SSE `QueuePool` deadlock, streaming cache hits, and docs | Provisioned Neon/Upstash/Render/Vercel, executed Phase 8C live infra tests (`4/4` passed), approved each GitHub push |

## Known Free-Tier Limitations

- **Render Free Web Service:** Sleeps after ~15 minutes of inactivity (first request experiences cold-start delay). Separate background workers are not available on the free tier, so Render runs `TRACE_WORKER_EMBEDDED=true` inside the API lifespan (queued traces remain safely in Upstash Redis Streams during sleep and drain on wake-up).
- **Upstash Redis Free Tier:** `TRACE_WORKER_BLOCK_MS=30000` (verified live in Phase 8C) reduces idle `XREADGROUP` polling from ~518K to ~86K commands/month (~17% of the 500K/mo free quota).
- **OpenAI Provider:** Adapter preserved and mock-tested; live test opt-in (`RUN_LIVE_OPENAI=1`) while the account has no billing credits.
