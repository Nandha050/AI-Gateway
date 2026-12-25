# Tomato AI Platform Architecture (Phase 2)

## High-Level Flow

```mermaid
flowchart TD
    Client["Client / Dev Frontend Tester"] -->|"Bearer tai_... + optional X-Tomato-Strategy / X-Tomato-Chaos"| API["FastAPI Gateway"]
    API --> Auth["API Key Auth (PostgreSQL SHA-256 + Pepper)"]
    API --> ToolVal["ToolCallService (JSON Schema Validation)"]
    API --> Orch["GatewayOrchestrator"]

    Orch --> Chaos["Chaos Parser (gated by TOMATO_CHAOS_ENABLED)"]
    Orch --> Router["GatewayRouter (cheapest / fastest / best_quality)"]
    Router --> Catalog["ModelCatalog + EWMA Latency"]
    Router --> CB["CircuitBreaker (Shared Redis Lua State)"]
    Orch --> Retry["RetryPolicy (Backoff + Jitter + Retry-After)"]

    Orch --> OpenAI["OpenAIProvider"]
    Orch --> Gemini["GeminiProvider"]
    Orch --> Groq["GroqProvider (when configured)"]

    CB --> Redis[("Redis 7")]
    Auth --> PG[("PostgreSQL 16")]
```

## Backend vs Frontend Responsibilities

- **Backend (`app/`)**:
  - Authenticates requests via team-scoped SHA-256 hashed Bearer API keys.
  - Validates tool definitions and provider-returned tool-call arguments against JSON Schemas (never executes arbitrary code server-side).
  - Resolves `model: "auto"` using `ModelCatalog`, team routing policy (or `X-Tomato-Strategy`), capability filtering, and circuit-breaker availability.
  - Executes retries with exponential backoff, jitter, and `Retry-After` compliance, falling back across distinct providers without repeating a failed provider.
  - Maintains shared provider-level circuit-breaker state (`CLOSED`, `OPEN`, `HALF_OPEN`) atomically in Redis via Lua scripts.
  - Normalizes non-streaming JSON responses, SSE streaming chunks, tool calls, token usage, and errors into the OpenAI Chat Completions format.
- **Frontend (`frontend/`)**:
  - Standalone React + TypeScript + Vite developer gateway tester.
  - Communicates exclusively through `frontend/src/services/gatewayApi.ts`.
  - Accepts only a team API key (`tai_...`) entered by the developer — never holds or exposes provider credentials (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`).

## Provider Integration Architecture

Every upstream provider implements `BaseLLMProvider` (`app/providers/base.py`):

- **`OpenAIProvider`**: Native OpenAI Chat Completions API (including tool calls & streaming tool deltas).
- **`GeminiProvider`**: Native Google Gemini `generateContent` / `streamGenerateContent?alt=sse` using `x-goog-api-key` header, full `functionDeclarations` / `functionCall` / `functionResponse` conversion.
- **`GroqProvider`**: Optional provider using Groq's official OpenAI-compatible API endpoint (`GROQ_BASE_URL`), registered only when both `GROQ_API_KEY` and `GROQ_MODEL` are configured.

## Circuit Breaker State Machine

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN : consecutive failures >= threshold
    OPEN --> HALF_OPEN : elapsed >= recovery_timeout
    HALF_OPEN --> CLOSED : probe request succeeds
    HALF_OPEN --> OPEN : probe request fails
```

- Shared atomically in Redis under `tomato:cb:<provider>:*`.
- Client-side validation errors (`400`, `404`, `422`, `invalid_tool_arguments`) and intentional chaos simulations (`is_chaos=True`) never trip the circuit breaker.
