# Token Accounting (Phase 3)

## Logical Request vs Provider Attempts

Tomato AI Platform separates client-facing billing records from internal attempt telemetry:

- **`usage_records`** (1 row per logical client request, unique `request_id`):
  - Tracks final `input_tokens`, `output_tokens`, `total_tokens`, provider/model that served the response, `cost_inr`, `pricing_version`, `usage_is_estimated`, `cost_is_estimated`, `is_streaming`, `provider_attempts`, `fallback_used`, and `request_status` (`success` | `error` | `disconnected`).
- **`provider_attempt_records`** (1 row per provider attempt during retries/fallbacks):
  - Captures `provider`, `model`, `attempt_number`, `succeeded`, `error_code`, `chaos_triggered`, and tokens/cost attributable to that attempt.

## Actual vs Estimated Usage

1. All adapters normalize provider token usage (`prompt_tokens`, `completion_tokens`, `total_tokens`).
2. Streaming requests request usage on the final SSE chunk (`stream_options: {"include_usage": true}` for OpenAI/Groq; `usageMetadata` for Gemini) and **never count individual chunks as separate requests**.
3. If an upstream provider omits usage, `TokenUsageService` computes a `~4 chars/token` estimate and explicitly sets `usage_is_estimated = true` and `cost_is_estimated = true`.
4. Even when a streaming client disconnects mid-response, the `finally:` block opens a fresh DB session to reconcile the reservation and persist the final `UsageRecord` with `request_status = "disconnected"`.
