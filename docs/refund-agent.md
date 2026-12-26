# Refund Resolution Agent (M8) — Phase 7

The Refund Resolution Agent is a tool-using AI agent built on top of the **Tomato AI Platform**. Every single LLM request and tool-calling round trip executes exclusively through `POST /v1/chat/completions` on the Tomato AI Gateway — the agent never imports or calls OpenAI, Gemini, Groq, or any other provider SDK directly.

---

## Architecture

```mermaid
flowchart LR
    Customer["Customer / Frontend"] --> RefundAgent["Refund Resolution Agent<br/>(app/refund_agent/)"]
    RefundAgent -- "POST /v1/chat/completions<br/>(model: auto, tools)" --> Gateway["Tomato AI Gateway"]
    Gateway -- "Routing, Retry, Fallback,<br/>Budget, RPM, Guardrails" --> Provider["Configured LLM Provider<br/>(Gemini / Groq / OpenAI)"]
    RefundAgent -- "Local Backend Execution" --> Tools["Refund Tools<br/>get_order | check_refund_policy<br/>calculate_refund | process_refund"]
    Tools --> OrdersDB[("PostgreSQL<br/>orders table")]
    Gateway -- "Non-blocking XADD" --> Streams[("Redis Streams<br/>tomato:trace:events")]
    Streams --> Worker["Trace Worker<br/>(workers/run_trace_worker.py)"]
    Worker --> TracesDB[("PostgreSQL<br/>request_traces")]
    TracesDB --> Dashboard["Observability Dashboard<br/>(/api/observability & /api/traces)"]
```

---

## Mock Orders Database (`orders`)

Defined in `app/database/models.py` (`Order`) and created by Alembic migration `0007_orders_table`.

Seeded deterministically and idempotently with `scripts/seed_orders.py`:

| Order ID | Product | Amount (INR) | Status | Return Eligible | Scenario |
|---|---|---:|---|---|---|
| `ORD101` | Wireless Noise-Cancelling Headphones | ₹1,500.00 | `delivered` | Yes | Eligible for refund |
| `ORD102` | Custom Engraved Mechanical Keyboard | ₹2,500.00 | `delivered` | No | Delivered, not eligible |
| `ORD103` | USB-C Multiport Hub | ₹999.00 | `shipped` | No | Not yet delivered |
| `ORD104` | Ergonomic Laptop Stand | ₹3,000.00 | `delivered` | Yes | Eligible for refund |
| `ORD105` | Braided Charging Cable Pack | ₹750.00 | `cancelled` | No | Cancelled order |

### Migration & Seed Commands

```powershell
# Run migrations
docker compose exec api alembic upgrade head

# Seed mock orders (idempotent — safe to run repeatedly)
docker compose exec api python -m scripts.seed_orders

# Reset mock orders back to initial state for re-testing
docker compose exec api python -m scripts.seed_orders --reset
```

---

## Four Refund Tools (`app/refund_agent/tools/`)

| Tool | Input | Behaviour |
|---|---|---|
| `get_order` | `{"order_id": "ORD101"}` | Retrieves safe order fields (omits `customer_email`). Returns `ORDER_NOT_FOUND` if missing. |
| `check_refund_policy` | `{"order_id": "ORD101"}` | Deterministic policy evaluation: rejects unknown, already refunded (`ALREADY_REFUNDED`), processing (`REFUND_IN_PROGRESS`), cancelled (`ORDER_CANCELLED`), undelivered (`ORDER_NOT_DELIVERED`), or non-returnable (`NOT_RETURN_ELIGIBLE`). |
| `calculate_refund` | `{"order_id": "ORD101"}` | Uses `Decimal` arithmetic on database `amount` (full amount for eligible mock orders). Refuses ineligible orders. |
| `process_refund` | `{"order_id": "ORD101", "refund_amount": 1500}` | Runs inside a DB transaction with row locking (`SELECT ... FOR UPDATE` on PostgreSQL) and an atomic conditional `UPDATE ... WHERE status='delivered' AND return_eligible=true AND refund_status='none'` to prevent duplicates and concurrent double-refunds. Rejects `AMOUNT_MISMATCH`. |

### Defense-in-Depth Agent Safeguards

- Strict step ordering enforced in `RefundResolutionAgent`: `get_order` → `check_refund_policy` → `calculate_refund` → `process_refund` (`PREREQUISITE_NOT_MET` if an LLM attempts to skip steps).
- `REFUND_AGENT_MAX_ITERATIONS` (default `8`) prevents infinite tool loops.
- Truthfulness safeguard prevents reporting refund success unless `process_refund` actually succeeded.
- Malformed JSON tool arguments and gateway errors (429 budget/RPM, 400 guardrail, 5xx outage) are handled cleanly.
- Static AST test in `tests/test_refund_agent.py` guarantees zero imports of `openai`, `google`, `groq`, `anthropic`, or `app.providers` inside `app/refund_agent/`.

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `REFUND_AGENT_ENABLED` | `true` | Enables/disables `POST /api/refund-agent/chat`. |
| `TOMATO_GATEWAY_URL` | `http://localhost:8000` (`http://127.0.0.1:8000` in Compose) | Base URL of the Tomato AI Gateway. |
| `REFUND_AGENT_API_KEY` | `""` | Optional fallback Tomato team key (`tai_...`) when no caller token is passed internally. HTTP requests to `/api/refund-agent/chat` use the caller's verified Bearer key for strict team isolation. |
| `REFUND_AGENT_MODEL` | `auto` | Default model sent to the gateway. |
| `REFUND_AGENT_MAX_ITERATIONS` | `8` | Max tool-calling round trips per customer request. |
| `REFUND_AGENT_TIMEOUT_SECONDS` | `60.0` | Timeout per gateway HTTP call. |
| `EVAL_API_ENABLED` | `false` | Enables/disables mandatory evaluator hooks (`/api/eval/team`, `/api/eval/providers`). |

---

## Refund Agent API

| Endpoint | Auth | Description |
|---|---|---|
| `GET /api/refund-agent/health` | Public | Returns enabled flag, gateway reachability, model, and max iterations (no secrets). |
| `GET /api/refund-agent/orders` | Bearer `tai_...` | Lists mock orders without `customer_email`. |
| `GET /api/refund-agent/orders/{order_id}` | Bearer `tai_...` | Returns single mock order without `customer_email`. |
| `POST /api/refund-agent/chat` | Bearer `tai_...` | Runs the tool-calling refund agent via Tomato Gateway only. |

### Example Request

```json
POST /api/refund-agent/chat
Authorization: Bearer tai_your_team_key
Content-Type: application/json

{
  "message": "I purchased order ORD101, but the product arrived damaged. Can I get a refund?"
}
```

### Example Response

```json
{
  "success": true,
  "order_id": "ORD101",
  "message": "Your refund of ₹1,500 INR for order ORD101 has been processed successfully.",
  "refund_status": "refunded",
  "refund_amount": "1500.00",
  "currency": "INR",
  "iterations": 5,
  "tool_calls": [ ... ],
  "gateway_rounds": [ ... ],
  "total_input_tokens": 412,
  "total_output_tokens": 92,
  "total_tokens": 504
}
```

---

## Mandatory Evaluator Hooks (`EVAL_API_ENABLED=true`)

When `EVAL_API_ENABLED=false` (default), these routes are not mounted and return `404`.

### 1. `POST /api/eval/team`

Request (all fields optional; `{}` is valid):

```json
{
  "rpm": 60,
  "budget_inr": 5000,
  "blocked_topics": ["gambling"]
}
```

Response (plaintext key shown once; only SHA-256 hash stored in PostgreSQL):

```json
{
  "api_key": "tai_..."
}
```

### 2. `GET /api/eval/providers`

Response (sorted, deterministic list of actually configured providers matching `X-Tomato-Chaos`):

```json
{
  "providers": ["gemini", "groq"]
}
```

### 3. `model: "auto"` Routing

Using the API key from `POST /api/eval/team`:

```json
POST /v1/chat/completions
Authorization: Bearer tai_...

{
  "model": "auto",
  "messages": [{ "role": "user", "content": "Hello" }]
}
```

Routes through the normal Phase 2 `GatewayRouter` with fallback, retries, circuit breaker, budgets, RPM, guardrails, and Redis Streams tracing.

---

## Running & Verifying

```powershell
# Start full stack (Postgres + pgvector, Redis, API, Trace Worker, Frontend)
docker compose up -d --build

# Migrate & seed mock orders
docker compose exec api alembic upgrade head
docker compose exec api python -m scripts.seed_orders

# Run automated tests
pytest -m "not integration" -q
```

Verify traces in PostgreSQL & the UI:
1. Send a refund request via `POST /api/refund-agent/chat` (or the **Refund Agent** tab in `http://localhost:5173`).
2. Check each `request_id` in `gateway_rounds`.
3. Query `GET http://localhost:8000/api/traces?request_id=<request_id>` or open the **Observability** tab to inspect team, provider, model, token usage, cost in INR, latency, and status.

## Known Limitations

- Mock refunds simulate status updates in PostgreSQL; no real payment gateway is integrated.
- Full end-to-end live runs require at least one configured LLM provider with tool-calling support and credits (currently Gemini and Groq are verified live; OpenAI remains skipped without credits).
- On live `model: "auto"` tool-calling continuation rounds, `gemini-3.5-flash-lite` can return `INVALID_ARGUMENT` when OpenAI-compatible `tool_calls` replay lacks a Gemini `thoughtSignature`; the Tomato Gateway automatically falls back to Groq (`openai/gpt-oss-120b`), which completes the remaining tool calls and final answer seamlessly (and both attempts are recorded in `trace_provider_attempts`).
- `orders` is a single shared mock order catalog for Phase 7 evaluation/demo scenarios.
