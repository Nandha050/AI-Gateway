# Routing Strategies, Retry & Fallback

When a request specifies `"model": "auto"`, `GatewayRouter` selects a ranked list of eligible models using:

1. **Strategy Resolution Precedence**:
   1. `X-Tomato-Strategy` request header (if valid)
   2. Team `routing_policy` stored in PostgreSQL (`teams.routing_policy`)
   3. `GATEWAY_DEFAULT_ROUTING_STRATEGY` environment variable (default: `cheapest`)
2. **Eligibility Filters** (applied before ranking):
   - Provider must be registered and configured (credentials present).
   - Provider circuit breaker must be available (`CLOSED` or `HALF_OPEN` with remaining probe capacity, or `OPEN` past recovery timeout).
   - Model must support requested capabilities (`stream: true`, `tools`).
   - Estimated input tokens must fit within `max_context_tokens`.

## Strategies

### `cheapest`
Computes estimated total cost using:

```text
cost = (input_tokens * input_price_per_1m + expected_output_tokens * output_price_per_1m) / 1,000,000
```

Ranks eligible models ascending by estimated cost (tie-break by effective latency).

### `fastest`
Ranks eligible models ascending by measured EWMA latency recorded from live requests. Before live measurements exist for a model, configurable benchmark `estimated_latency_ms` values in `ModelCatalog` are used.

### `best_quality`
Ranks eligible models descending by configured `quality_score` (tie-break by lower estimated cost).

## Retry & Fallback Interaction

- Each candidate is attempted with `RetryPolicy` (`GATEWAY_MAX_RETRIES`, exponential backoff, jitter, and `Retry-After` honoring).
- **Retryable**: HTTP `429`, `500`, `502`, `503`, `504`, timeouts, transient network errors, and chaos failures.
- **Non-retryable**: HTTP `400`, `401`, `403`, `404`, `422`, `provider_auth_failed`, `provider_not_configured`, `invalid_tool_arguments`, `circuit_open`.
- If a provider still fails after retries, `GatewayOrchestrator` marks that provider failed (never falling back to the same failed provider) and moves to the next eligible provider in the ranked plan.
- For **streaming** requests, retry and fallback run **strictly before the first chunk is sent** to the client. Once output begins streaming, the gateway never switches providers mid-stream.
