# API Reference (Phase 2)

All errors return an OpenAI-compatible JSON envelope:

```json
{
  "error": {
    "message": "...",
    "type": "...",
    "param": null,
    "code": "..."
  }
}
```

## Gateway Endpoint

### `POST /v1/chat/completions`

- **Auth**: `Authorization: Bearer <team_api_key>`
- **Optional Request Headers**:
  - `X-Tomato-Strategy`: `cheapest` | `fastest` | `best_quality` (overrides team default for `model: "auto"`)
  - `X-Tomato-Chaos`: `fail-provider=<name>` (honored only when `TOMATO_CHAOS_ENABLED=true`)
- **Response Routing Headers**:
  - `X-Tomato-Provider`: provider that served the response
  - `X-Tomato-Model`: model that served the response
  - `X-Tomato-Strategy`: `cheapest` | `fastest` | `best_quality` | `explicit`
  - `X-Tomato-Attempts`: comma-separated list of attempted providers
  - `X-Tomato-Fallback-Used`: `true` | `false`
  - `X-Tomato-Chaos-Triggered`: `true` | `false`

#### Auto Routing Example

```bash
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -H "X-Tomato-Strategy: fastest" \
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "Explain AI in two sentences."}],
    "max_tokens": 200
  }'
```

#### Streaming Example (SSE)

```bash
curl -N -i -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "Write a 4-line poem about gateways."}],
    "max_tokens": 256,
    "stream": true
  }'
```

#### Tool Calling Example

```bash
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "What is 25 multiplied by 4?"}],
    "tools": [
      {
        "type": "function",
        "function": {
          "name": "multiply",
          "description": "Multiply two numbers",
          "parameters": {
            "type": "object",
            "properties": {
              "a": {"type": "number"},
              "b": {"type": "number"}
            },
            "required": ["a", "b"]
          }
        }
      }
    ],
    "tool_choice": "auto"
  }'
```

The gateway validates the tool definitions and returned JSON arguments against their JSON Schema, then returns `tool_calls` to the client without executing any code on the server. Send the executed result back using a `role: "tool"` message with `tool_call_id`.

#### Chaos Fallback Test Example

Requires `TOMATO_CHAOS_ENABLED=true` on the server:

```bash
curl -i -X POST http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_TOMATO_API_KEY" \
  -H "Content-Type: application/json" \
  -H "X-Tomato-Chaos: fail-provider=gemini" \
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "Say hello."}],
    "max_tokens": 256
  }'
```

## Health & Routing Endpoints

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health` | None | Liveness probe |
| `GET` | `/health/ready` | None | PostgreSQL & Redis readiness probe |
| `GET` | `/health/providers` | None | Safe provider availability & circuit state (no secrets) |
| `GET` | `/api/routing/strategies` | Bearer API Key | Available strategies & default strategy |
| `GET` | `/api/routing/providers` | Bearer API Key | Model catalog, pricing, latency, capabilities, circuit state |
| `GET` | `/api/routing/circuit-breakers` | Bearer API Key | Current circuit-breaker state per provider |
| `PATCH` | `/internal/teams/{team_id}/routing-policy` | Dev only | Persist team default routing policy |
| `GET` | `/internal/providers` | Dev only | Legacy Phase 1 provider configuration summary |
