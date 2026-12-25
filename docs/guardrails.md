# AI Guardrails (M5)

Tomato AI Platform runs a modular **guardrail engine** (`app/guardrails/guardrail_engine.py`) inside the central gateway lifecycle for both non-streaming and streaming requests.

## Pipeline Stages

1. **Input Validation** (`app/guardrails/input_validator.py`)
2. **PII Detection & Redaction/Blocking** (`app/guardrails/pii_detector.py`, `app/guardrails/pii_redactor.py`)
3. **Blocked-Topic Filtering** (`app/guardrails/topic_filter.py`)
4. **Output Validation** (`app/guardrails/output_validator.py`)
5. **Automatic JSON Repair (max 1 retry)** (`app/guardrails/json_repair.py`)
6. **PII-Free Audit Logging** (`app/services/guardrail_audit_service.py`)

## Input Validation

Enforced before PII scanning and provider dispatch:

- `messages` must be non-empty.
- Message `content` must be a string or `null`.
- Total character length across messages must not exceed `GUARDRAIL_MAX_INPUT_CHARS` (default `100000`).
- Messages with `role: "tool"` must include `tool_call_id`.
- Tool definitions are validated with `ToolCallService`.
- When `response_format.type == "json_schema"`, `response_format.json_schema` must be present.

Violations raise `GuardrailViolationError` (HTTP `400` / OpenAI-compatible JSON error) and record a safe audit event.

## PII Detection & Redaction

`PIIDetector` uses deterministic regex patterns paired with format and checksum validation:

| Category | Validation Method | Replacement Placeholder |
| --- | --- | --- |
| `EMAIL` | RFC-style email regex | `[REDACTED_EMAIL]` |
| `PHONE` | Indian (`+91`/`0`/10-digit starting `6-9`) & international `+CC` patterns (10–15 digits) | `[REDACTED_PHONE]` |
| `AADHAAR` | 12 digits starting `2-9` (spaces/hyphens allowed) + **Verhoeff checksum** | `[REDACTED_AADHAAR]` |
| `PAN` | `AAAAA9999A` with valid 4th entity character (`A, B, C, F, G, H, L, J, P, T`) | `[REDACTED_PAN]` |

Overlapping spans are deduplicated by priority (`EMAIL` > `PAN`/`AADHAAR` > `PHONE`) and span length.

> **Limitation**: Regex and checksum rules reliably detect structured identifiers, but do **not** claim to catch arbitrary unstructured personal data (such as names or postal addresses).

### Actions (`pii_action`)

- `redact` *(default)*: Replaces matched values in provider-bound messages before calling any LLM provider or opening a stream. Response includes `X-Tomato-PII-Redacted: true`. Requests containing PII **bypass semantic caching**.
- `block`: Rejects the request with HTTP `400` (`code: "pii_blocked"`).

Original PII values are **never** sent to providers (when `redact`), **never** stored in the semantic cache, and **never** written to `guardrail_audit_logs` or application logs.

## Blocked-Topic Filtering

`RuleBasedTopicFilter` implements the `TopicClassifier` interface for deterministic filtering against the team's `blocked_topics` list:

- **Plain phrase rules**: Matched using case-insensitive word boundaries (`(?<!\w)term(?!\w)`) to avoid naive substring false positives (e.g., rule `"gam"` does not match `"game"`).
- **Regex rules**: Entries prefixed with `re:` are evaluated as case-insensitive regular expressions (`re:confidential\s+roadmap`). Invalid regex patterns are safely ignored.

> This is a deterministic rule-based filter, not a semantic LLM safety classifier.

### Actions (`topic_filter_action`)

- `block` *(default)*: Rejects the request with HTTP `400` (`code: "blocked_topic"`).
- `log_only`: Allows the request through while writing a `topic_filter` / `log_only` audit log entry.

## Output Validation

For non-streaming responses (`OutputValidator`):

1. Rejects responses with empty `choices`.
2. When `tool_calls` are present, delegates to `ToolCallService.validate_tool_calls` (tools are never executed server-side).
3. Rejects empty assistant `content`.
4. When `response_format.type` is `json_object` or `json_schema`, parses `content` as JSON.
5. When `response_format.type == "json_schema"`, validates parsed JSON with `jsonschema.Draft202012Validator`.

## Automatic JSON Repair (Max 1 Attempt)

When output validation flags `needs_json_repair = True` and the team policy has `json_repair_enabled = true` and `max_repair_attempts >= 1`:

1. `guardrail_policies` enforces a database check constraint `max_repair_attempts >= 0 AND max_repair_attempts <= 1` — **at most one repair attempt** is ever allowed.
2. `build_json_repair_request` builds an internal `temperature=0.0`, `stream=False` prompt containing the validation error and optional JSON Schema.
3. The repair request runs an independent Phase 3 budget reservation (`<request_id>_repair`).
4. The repair call is sent to the same provider/model that produced the invalid output.
5. Actual repair usage and INR cost are reconciled, persisted as a separate `provider_attempt_records` row (`error_code="json_repair"`), and rolled into the final `usage_records` row so total client cost is accurate.
6. If the repaired JSON passes re-validation: returns the repaired response with `X-Tomato-JSON-Repaired: true`, logs `repair_succeeded`, and allows caching if otherwise eligible.
7. If repair fails validation or errors: logs `repair_failed`, raises HTTP `502` (`code: "output_validation_failed"` or `"json_repair_failed"`), and **never caches** the invalid output.

## Fail-Closed Policy Loading

If loading a team's `guardrail_policies` row from PostgreSQL fails:

- When `GUARDRAIL_FAIL_CLOSED=true` *(default)*: falls back to the strict default `EffectiveGuardrailPolicy` (input validation, PII redaction, output validation, and JSON repair remain enabled).
- When `GUARDRAIL_FAIL_CLOSED=false`: disables those checks only on DB policy-load failure.

## Audit Logging

`guardrail_audit_logs` records team-scoped, PII-free events:

- `request_id`, `team_id`, `guardrail_type` (`input_validation`, `pii`, `topic_filter`, `output_validation`, `json_repair`)
- `action` (`redact`, `block`, `log_only`, `repair_attempted`, `repair_succeeded`, `repair_failed`)
- `rule_identifier` (e.g., `pii:EMAIL,PHONE`, `topic_rule_1:gambling`, `output_invalid_json`)
- `detection_result` (counts/categories/reasons only — **never** raw PII or full prompt text)

## API Endpoints

All endpoints require `Authorization: Bearer <api_key>` and are strictly scoped to the authenticated team:

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/guardrails/policy` | Return effective team guardrail policy |
| `PUT` | `/api/guardrails/policy` | Create/update team guardrail policy |
| `GET` | `/api/guardrails/audit` | Paginated audit logs (filterable by `guardrail_type`, `action`) |
| `GET` | `/api/guardrails/stats` | Guardrail event counts by type and action |
| `POST` | `/api/guardrails/test` | Preview PII redaction and blocked-topic match on sample text (no LLM call) |

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `GUARDRAIL_MAX_INPUT_CHARS` | `100000` | Maximum total characters across request messages |
| `GUARDRAIL_FAIL_CLOSED` | `true` | Keep default guardrails active if policy DB lookup fails |

## Testing

```bash
pytest tests/test_guardrails.py -q
```
