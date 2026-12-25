# Semantic Caching (M4)

Tomato AI Platform includes a team-isolated **semantic cache** backed by PostgreSQL **`pgvector`** cosine similarity search. Instead of relying solely on exact string matching, the gateway embeds eligible prompts and reuses previously validated responses when a semantically equivalent request arrives under the same team and generation settings.

## Embedding Generation

Embeddings are generated via real provider APIs through `BaseEmbeddingProvider` (`app/cache/embedding_service.py`):

| Provider | Model (Default) | Dimensions | Notes |
| --- | --- | --- | --- |
| `gemini` | `gemini-embedding-001` | `768` | Default. Reuses existing `GEMINI_API_KEY`; sends `taskType: "SEMANTIC_SIMILARITY"` and `outputDimensionality`. |
| `openai` | `text-embedding-3-small` | `768` | Optional. Uses existing `OPENAI_API_KEY` (`POST /v1/embeddings`). |

> Using `taskType: "SEMANTIC_SIMILARITY"` is essential with `gemini-embedding-001`: in live validation, paraphrases such as *"What is artificial intelligence?"* vs *"Can you explain artificial intelligence?"* scored **0.9788** cosine similarity, while unrelated prompts (*"How do I bake a chocolate cake?"*) scored **0.6933**.

If the embedding provider fails or is unreachable, `SemanticCacheService` honors `SEMANTIC_CACHE_FAIL_OPEN` (default `true`): it logs a warning and falls through to normal LLM routing without failing client traffic. No fake or synthetic embeddings are ever generated in production.

## Vector Storage & Distance Metric

- **Production (PostgreSQL 16 + `pgvector`)**: `docker-compose.yml` uses `pgvector/pgvector:pg16`, and migration `0004_cache_and_guardrails` installs `CREATE EXTENSION IF NOT EXISTS vector`. Embeddings are stored in `semantic_cache_entries.request_embedding` as `vector(768)` via `PgVectorType(768)`.
- **Similarity metric**: Cosine similarity via `pgvector`'s cosine distance operator (`<=>`):

  ```sql
  similarity = 1 - (request_embedding <=> :query_vector)
  ```

- **Isolated unit tests (SQLite)**: Falls back to storing JSON vectors in a `TEXT` column and computing exact cosine similarity in Python.

## Safe Matching & Request Fingerprinting

Semantic matching only runs within entries that share an identical SHA-256 **request fingerprint** (`app/cache/cache_key.py`), ensuring incompatible requests never collide:

- `team_id` (mandatory team isolation)
- `policy_version`
- `system_messages` (exact list)
- `prior_context` (all non-system messages prior to the final `user` turn)
- `generation` settings: `model`, `temperature`, `max_tokens`, `stop`, `response_format`, `tools`, `tool_choice`
- `embedding_model` and `embedding_version`

Only the final `user` turn text is embedded for semantic comparison inside that fingerprint bucket.

## Team Isolation

- Every row in `semantic_cache_entries` and `cache_analytics_events` carries a non-null `team_id` foreign key (`ON DELETE CASCADE`).
- Cache lookup, listing, analytics, config updates, and invalidation always filter by the authenticated API key's `team_id` — clients cannot override `team_id` via request body or headers.
- **Team B can never receive Team A's cached response**, even for identical prompts and generation parameters.

## Eligibility Rules & Guardrail Ordering

Input guardrails (validation, PII redaction/block, blocked-topic filtering) **always run before cache lookup**. Caching never bypasses guardrails.

By default, semantic caching is **bypassed** (`X-Tomato-Cache: BYPASS`) for:

- Streaming requests (`stream: true`)
- Requests with `tools`, `tool_choice`, `role: "tool"` messages, or `tool_calls`
- Requests where PII was detected (even after redaction)
- Requests blocked by guardrails
- Failed provider responses or outputs that failed validation (including unrepaired JSON)
- Requests with empty query text

## Cache Hit Behavior & Phase 3 Accounting

When a match meets `similarity >= threshold` and has not expired:

1. Returns the stored OpenAI-compatible `ChatCompletionResponse` with headers:
   - `X-Tomato-Cache: HIT`
   - `X-Tomato-Cache-Similarity: <score>`
   - `X-Tomato-Provider: cache`
   - `X-Tomato-PII-Redacted: false`
2. **Does not call any LLM provider.**
3. **Does not open a budget reservation.**
4. **Records zero provider token usage and zero INR cost** in `usage_records` (`provider="cache"`, `request_status="cache_hit"`).
5. Still counts as **one logical request** for per-API-key RPM limits.
6. Records a `cache_analytics_events` row (`event_type="hit"`) capturing `estimated_cost_avoided_inr` from the original cached request's INR cost.

## TTL & Expiration

- Default TTL: `SEMANTIC_CACHE_TTL_SECONDS=3600` (1 hour), configurable per team via `PUT /api/cache/config`.
- Each entry stores `expires_at`. Lookup filters strictly on `expires_at > now` and `cache_status = 'active'`.
- Stale active entries are lazily transitioned to `cache_status = 'expired'` during lookup (`expire_stale_entries`).
- Manual invalidation marks entries `cache_status = 'invalidated'`.

## Cost Savings Formula & Analytics

```text
hit_rate_percent = (cache_hits / (cache_hits + cache_misses)) * 100
estimated_cost_avoided_inr = SUM(original_cost_inr for cache hit events)
```

All analytics metrics are clearly labeled as **estimated** cost avoided based on the original request's pricing version at cache population time.

## API Endpoints

All endpoints require `Authorization: Bearer <api_key>` and are strictly scoped to the authenticated team:

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/cache/stats` | Cache analytics (scoped to authenticated team) |
| `GET` | `/api/cache/stats/team` | Team cache analytics (hits, misses, hit rate, avoided cost, storage, hits by model) |
| `GET` | `/api/cache/config` | Effective cache config (team overrides + global defaults) |
| `PUT` | `/api/cache/config` | Update team cache config (`enabled`, `similarity_threshold`, `ttl_seconds`) |
| `GET` | `/api/cache/entries` | Paginated cache metadata (**no raw embeddings or response payloads exposed**) |
| `DELETE` | `/api/cache/entries/{entry_id}` | Invalidate one team-owned active entry |
| `DELETE` | `/api/cache/team` | Invalidate all active entries for the authenticated team |

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `SEMANTIC_CACHE_ENABLED` | `true` | Global semantic cache toggle |
| `SEMANTIC_CACHE_SIMILARITY_THRESHOLD` | `0.92` | Minimum cosine similarity for a cache hit (`0.0`–`1.0`) |
| `SEMANTIC_CACHE_TTL_SECONDS` | `3600` | Default entry expiration in seconds |
| `SEMANTIC_CACHE_FAIL_OPEN` | `true` | Continue to LLM routing on embedding/cache lookup errors |
| `EMBEDDING_PROVIDER` | `gemini` | `gemini` or `openai` |
| `EMBEDDING_MODEL` | `gemini-embedding-001` | Embedding model identifier |
| `EMBEDDING_DIMENSIONS` | `768` | Vector dimensionality (must match `vector(768)` column on PG) |

## Testing

```bash
# Isolated unit tests (deterministic test embeddings + SQLite fallback)
pytest tests/test_semantic_cache.py -q
```
