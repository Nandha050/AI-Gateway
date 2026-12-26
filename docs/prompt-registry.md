# Prompt Registry (M6)

The **Prompt Registry** provides centralized, team-isolated prompt management, safe variable templating, immutable versioning, and gateway-integrated execution.

## Architecture

- **Models** (`app/database/models.py`): `prompts`, `prompt_versions`, `prompt_audit_logs`
- **Core Modules** (`app/prompts/`):
  - `prompt_validator.py` — slug normalization, message/variable/response_format validation, SHA-256 content hashing
  - `prompt_renderer.py` — safe single-pass `{{variable_name}}` renderer (no `eval`, no arbitrary expressions)
  - `prompt_versioning.py` — sequential version numbering, strict immutability guard, unified diff comparison
  - `prompt_publisher.py` — atomic promote/publish and non-destructive rollback pointer swaps
  - `prompt_service.py` — team-isolated CRUD, audit logging, preview, and execution through `GatewayOrchestrator`
- **Routes** (`app/api/routes/prompts.py`): `/api/prompts/*`

## Safe Template Syntax & Variable Validation

Only plain identifier placeholders are allowed:

```text
You are a helpful support assistant.
Customer name: {{customer_name}}
Question: {{customer_question}}
```

Security & validation guarantees:
- **No code execution**: Python `eval`, Jinja block tags (`{% ... %}`), comments (`{# ... #}`), shell syntax (`${...}`), and dotted/expression placeholders (`{{ obj.attr }}`, `{{ 1 + 1 }}`) are rejected with HTTP `400`.
- **Single-pass literal substitution**: Variable values containing `{{other_var}}` are inserted literally and never recursively expanded.
- **Strict required variables**: Missing required variables raise HTTP `400` (`missing_prompt_variable`) instead of silently becoming empty strings.
- **Type checking**: Validates `string`, `integer`, `number`, `boolean`, `array`, and `object` values against `variable_schema` and applies explicit defaults when provided.
- **Role compatibility**: Supports `system`, `developer` (normalized to `system`), `user`, and `assistant`.

## Prompt Execution API

`POST /api/prompts/{prompt_id}/execute`

```json
{
  "variables": {
    "customer_name": "Rahul",
    "customer_question": "Where is my order?"
  },
  "model": "auto",
  "stream": false
}
```

Execution rules:
1. Authenticates Bearer API key and resolves its team.
2. Enforces per-API-key RPM limit.
3. Verifies team ownership of the prompt (cross-team requests return `404`).
4. Resolves the **active published** version (unpublished `draft` versions return `403 draft_execution_forbidden`).
5. Validates & renders variables safely.
6. Delegates directly to `GatewayOrchestrator.complete()` or `.open_stream()` — preserving routing (`auto` / strategies), retries, fallback, circuit breakers, team budgets, semantic cache, guardrails (PII redaction, topic filtering, output validation/JSON repair), and cost tracking.
7. Tags `usage_records.usage_source = "prompt_execute"` and `prompt_version_id`.
8. Returns OpenAI-compatible JSON or SSE with `X-Tomato-Prompt-Id`, `X-Tomato-Prompt-Version`, and `X-Tomato-Prompt-Version-Id`.

## Authorization & Audit Logging

- API keys support an optional `role` column (`admin`, `member`, `reader`; defaults to `admin` for backward compatibility).
- Publishing, rolling back, and deleting prompts require an `admin` API key (`403 insufficient_role` otherwise).
- Every `create`, `update_metadata`, `create_version`, `update_draft`, `publish`, `rollback`, and `execute` action writes an immutable `prompt_audit_logs` entry recording `actor_id` (`X-Tomato-Actor` header or `api_key:<id>`).

## API Endpoints

| Method | Path | Auth / Role | Description |
| --- | --- | --- | --- |
| `POST` | `/api/prompts` | Bearer | Create prompt (optionally with initial v1 draft) |
| `GET` | `/api/prompts` | Bearer | Paginated search & category filter (team-scoped) |
| `GET` | `/api/prompts/{prompt_id}` | Bearer | Get prompt metadata & active/latest version pointers |
| `PUT` | `/api/prompts/{prompt_id}` | Bearer | Update prompt metadata |
| `DELETE` | `/api/prompts/{prompt_id}` | Bearer (`admin`) | Delete prompt and its versions |
| `POST` | `/api/prompts/{prompt_id}/preview` | Bearer | Render variables without calling an LLM |
| `POST` | `/api/prompts/{prompt_id}/execute` | Bearer | Execute published version through the central gateway |
| `GET` | `/api/prompts/{prompt_id}/audit` | Bearer | Paginated prompt audit history |

## Testing

```bash
pytest tests/test_prompt_registry.py -q
```
