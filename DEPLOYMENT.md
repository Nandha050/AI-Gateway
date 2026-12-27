# Deployment Guide — Tomato AI Platform

Production deployment architecture using free-tier-friendly managed services:

| Component | Platform | Notes |
|---|---|---|
| FastAPI Gateway | **Render** (Docker Web Service) | Binds `0.0.0.0:${PORT:-8000}`, runs `alembic upgrade head` on start |
| PostgreSQL + pgvector | **Neon** | Serverless PostgreSQL with `CREATE EXTENSION IF NOT EXISTS vector` (migration `0004`) |
| Redis (TLS + Streams) | **Upstash** | `rediss://` TLS connection, `XREADGROUP` block tuned to `30000` ms |
| React Frontend | **Vercel** | Root directory `frontend`, build `npm run build`, output `dist` |
| Source Repository | **GitHub** | `https://github.com/Nandha050/AI-Gateway` |

---

## 1. Neon PostgreSQL Setup

1. Create a Neon project and copy the **pooled** connection string (contains `-pooler.`).
2. `DATABASE_URL` accepts both `postgresql://` / `postgres://` and `postgresql+asyncpg://`.
3. `app/database/db_url.py` automatically:
   - Converts `postgresql://` / `postgres://` → `postgresql+asyncpg://`
   - Strips unsupported `asyncpg` query parameters (`sslmode`, `channel_binding`, `ssl`)
   - Maps SSL intent to SQLAlchemy `connect_args={"ssl": ssl.SSLContext}`
   - Preserves percent-encoded passwords without decoding or `configparser` interpolation bugs
4. Migration `0004_cache_and_guardrails` executes `CREATE EXTENSION IF NOT EXISTS vector`.
5. Recommended Render free-tier pool sizing:
   - `DB_POOL_SIZE=5`
   - `DB_MAX_OVERFLOW=5`
6. After first boot, seed mock orders safely (idempotent — does not duplicate existing orders):
   ```bash
   python -m scripts.seed_orders
   ```

---

## 2. Upstash Redis Setup

1. Create an Upstash Redis database and copy the **TLS URL** starting with `rediss://`.
2. Set `REDIS_URL=rediss://default:<password>@<endpoint>:6379`.
3. **Free-tier command quota math (Redis Streams polling):**
   - Previous default `TRACE_WORKER_BLOCK_MS=5000` (5 s) → ~12 idle `XREADGROUP` commands/min = **~518,400 commands/month** (exceeds Upstash's 500K/month free limit before real traffic).
   - New default `TRACE_WORKER_BLOCK_MS=30000` (30 s) → ~2 idle commands/min = **~86,400 commands/month**, while new `XADD` events still wake the worker immediately.
   - **Verified live (Phase 8C):** Upstash reliably held `XREADGROUP BLOCK 30000` over `rediss://` without premature disconnect (`test_upstash_long_blocking_read_30s` passed). Actual dashboard command totals can be monitored in the Upstash console after Render goes live.

---

## 3. Render Backend Deployment (Docker Web Service)

- **Repository:** `https://github.com/Nandha050/AI-Gateway`
- **Branch:** `main`
- **Runtime:** Docker
- **Dockerfile Path:** `Dockerfile`
- **Build Context:** `.`
- **Health Check Path:** `/health` (liveness; use `/health/ready` for full DB + Redis readiness smoke checks)
- **Start Command:** Leave default (uses Dockerfile `CMD`: runs `alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}` — no `--reload`).

### Required Render Environment Variables

| Variable | Value / Source | Required |
|---|---|---|
| `ENVIRONMENT` | `production` | Yes |
| `DEBUG` | `false` | Yes |
| `LOG_LEVEL` | `INFO` | No |
| `API_KEY_PEPPER` | `python -c "import secrets; print(secrets.token_hex(32))"` | Yes |
| `DATABASE_URL` | Neon pooled connection string | Yes |
| `DB_POOL_SIZE` | `5` | Recommended |
| `DB_MAX_OVERFLOW` | `5` | Recommended |
| `REDIS_URL` | Upstash `rediss://` URL | Yes |
| `GEMINI_API_KEY` | Google AI Studio key | Yes (Gemini chat & embeddings) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Yes |
| `GROQ_API_KEY` | Groq Console key | Recommended |
| `GROQ_MODEL` | e.g., `openai/gpt-oss-120b` (both key & model required to register) | Recommended |
| `OPENAI_API_KEY` | OpenAI key (optional; skipped if empty) | Optional |
| `OPENAI_MODEL` | `gpt-4o-mini` | Optional |
| `CORS_ORIGINS` | `https://<your-app>.vercel.app,http://localhost:5173` | Yes |
| `GATEWAY_DEFAULT_ROUTING_STRATEGY` | `cheapest` | No |
| `SEMANTIC_CACHE_ENABLED` | `true` | No |
| `TRACE_STREAM_ENABLED` | `true` | No |
| `TRACE_WORKER_EMBEDDED` | `true` *(Render free tier only — default in code is `false`)* | Yes (free tier) |
| `TRACE_WORKER_BLOCK_MS` | `30000` | Recommended |
| `EVAL_API_ENABLED` | `true` *(enables `POST /api/eval/team` & `GET /api/eval/providers`)* | Yes (Phase 8) |
| `TOMATO_CHAOS_ENABLED` | `false` *(keep false in production unless running controlled chaos tests)* | No |
| `REFUND_AGENT_ENABLED` | `true` | Yes |
| `TOMATO_GATEWAY_URL` | `http://127.0.0.1:10000` (match Render `PORT`) or public HTTPS URL | Yes |
| `REFUND_AGENT_API_KEY` | Valid `tai_...` team key created via `POST /api/eval/team` or `scripts/seed.py` | Yes (Refund Agent) |
| `ADMIN_API_ENABLED` | `false` (default) or `true` to protect `/internal/*` for Admin UI | Optional |
| `ADMIN_API_KEY` | `python -c "import secrets; print(secrets.token_urlsafe(32))"` *(required when `ADMIN_API_ENABLED=true`)* | Required if `ADMIN_API_ENABLED=true` |

---

## 4. Admin API Security (`ADMIN_API_ENABLED` & `ADMIN_API_KEY`)

- When `ENVIRONMENT=production` and `ADMIN_API_ENABLED=false` (default), all `/internal/*` routes are **not mounted** (`404`).
- When `ADMIN_API_ENABLED=true`, `ADMIN_API_KEY` is required and validated using constant-time `hmac.compare_digest` via the `X-Tomato-Admin-Key` header.
- Missing or invalid credentials return **HTTP `401`**.
- The frontend **never** stores `ADMIN_API_KEY` in `localStorage`, `sessionStorage`, URLs, or Vite build-time env vars — an administrator enters it into the in-memory `Admin Key` field in the top bar.
- Chaos controls (`/internal/chaos`) return **HTTP `403`** in production unless `TOMATO_CHAOS_ENABLED=true`.
- Evaluator endpoints (`POST /api/eval/team`, `GET /api/eval/providers`) remain strictly separate and controlled only by `EVAL_API_ENABLED`.

---

## 5. Embedded Trace Worker & Free-Tier Limitations

- Local Docker Compose keeps `TRACE_WORKER_EMBEDDED=false` and runs the standalone `trace-worker` container.
- Render Free Tier does **not** include free background worker services. Setting `TRACE_WORKER_EMBEDDED=true` runs `TraceWorker` as a supervised `asyncio.Task` inside FastAPI's lifespan:
  - Reuses the existing `DatabaseManager` connection pool (no duplicate DB pools).
  - Opens one dedicated `RedisManager` with `socket_timeout = (TRACE_WORKER_BLOCK_MS / 1000) + 10.0` so blocking `XREADGROUP` calls do not time out prematurely.
  - Stops cleanly on `SIGTERM` with bounded timeout and task cancellation.
- **Known Free-Tier Limitations:**
  - Render free Web Services sleep after ~15 minutes of inactivity. While sleeping, **no background trace processing occurs** — events remain queued in Upstash Redis Streams and drain automatically on wake-up via pending-message recovery.
  - Cold starts increase first-request latency noticeably after idle periods.
  - An embedded worker shares the single web service's CPU and 512 MB RAM ceiling. For high-throughput production workloads, run the standalone `trace-worker` on a dedicated worker instance.

---

## 6. Vercel Frontend Deployment

1. Import `https://github.com/Nandha050/AI-Gateway` into Vercel.
2. Configure:
   - **Root Directory:** `frontend`
   - **Framework Preset:** Vite
   - **Build Command:** `npm run build`
   - **Output Directory:** `dist`
3. Add Vercel Environment Variable:
   - **`VITE_API_BASE_URL`** = `https://<your-render-service>.onrender.com` *(no trailing slash)*
4. Routing uses hash URLs (`#/dashboard`, `#/teams`, etc.), so SPA rewrites are not strictly required.
5. Add the deployed Vercel URL (`https://<your-app>.vercel.app`) to Render's `CORS_ORIGINS`.
