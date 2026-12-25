# Per-API-Key Rate Limiting (Phase 3)

## Sliding-Window Algorithm (Redis Lua)

`RateLimitService` enforces independent requests-per-minute (RPM) limits per API key using an atomic Redis sorted-set sliding window (`tomato:rl:key:<api_key_id>`):

1. Remove timestamps older than `now_ms - 60_000` (`ZREMRANGEBYSCORE`).
2. Count remaining entries (`ZCARD`).
3. If `count >= limit`, compute exact `reset_ms` from the oldest timestamp in the window and return HTTP `429` with `Retry-After` and `X-RateLimit-*` headers.
4. Otherwise insert the request member (`ZADD`), set expiration (`PEXPIRE 65000`), and allow.

## Key Rules

- Enforced **once per logical client request** on `POST /v1/chat/completions` — retries and fallbacks do not consume extra RPM allowance.
- Each API key can define an optional `rpm_limit` override on `api_keys.rpm_limit`; otherwise `DEFAULT_API_KEY_RPM_LIMIT` (default `60`) applies.
- Health endpoints (`/health`, `/health/ready`, `/health/providers`) are exempt.
- Redis outages follow `RATE_LIMIT_FAIL_OPEN` (default `true`, logs a warning and allows; set `false` for strict fail-closed enforcement).

## Standardized HTTP 429 Payloads

### Rate Limit Exceeded

```json
{
  "error": {
    "message": "Rate limit exceeded. Your API key allows 60 requests per minute.",
    "type": "rate_limit_error",
    "param": null,
    "code": "rate_limit_exceeded"
  }
}
```

Headers: `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining: 0`, `X-RateLimit-Reset`.

### Budget Exceeded

```json
{
  "error": {
    "message": "Your team's monthly budget has been exhausted.",
    "type": "budget_exceeded",
    "param": null,
    "code": "team_budget_exceeded",
    "budget": {
      "currency": "INR",
      "budget_amount": "100.0000",
      "spent_amount": "100.000000",
      "reserved_amount": "0.000000",
      "remaining_amount": "0"
    }
  }
}
```

## Management Endpoints

- `GET /api/rate-limits/keys`
- `GET /api/rate-limits/keys/{key_id}`
- `PUT /api/rate-limits/keys/{key_id}` (pass `{"rpm_limit": 20}` or `{"rpm_limit": null}` to revert to default)
