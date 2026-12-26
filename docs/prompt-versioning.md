# Prompt Versioning, Publishing & Rollback

Every prompt content change is tracked through sequential, immutable versions in `prompt_versions`.

## Version Lifecycle States

| State | Mutable? | Executable via `/execute`? | Notes |
| --- | --- | --- | --- |
| `draft` | Yes (`PUT .../versions/{id}`) | No (`403`) | Safe workspace for editing and preview/evaluation |
| `published` | **No** (`409 immutable_prompt_version`) | Yes | Immutable snapshot with SHA-256 `content_hash` and `published_at` |
| `archived` | **No** (`409`) | Yes (if explicitly requested / rolled back) | Preserved in history; never deleted |

## Sequential & Concurrency-Safe Numbering

- `prompt_versions` enforces `UNIQUE (prompt_id, version_number)`.
- `PromptService.create_version()` computes `MAX(version_number) + 1` and retries on unique-constraint collision under concurrent writes.

## Version Fields

Each version stores:
- `version_number`, `status`, `change_notes`, `created_by`, `created_at`, `published_at`
- `messages` (JSON array of `{role, content}`)
- `variable_schema` (JSON array of `{name, type, required, default, description}`)
- `model_preferences` (`default_model`, `routing_strategy`, `allowed_models`)
- `generation_config` (`temperature`, `max_tokens`, `stop`)
- `response_format` (optional OpenAI-compatible JSON/Schema spec)
- `content_hash` (deterministic SHA-256 digest of the fields above)

## Publishing & Promotion

```text
POST /api/prompts/{prompt_id}/versions/{version_id}/publish
```

1. Requires `admin` API key role.
2. Marks the version `published` and stamps `published_at` (never overwrites existing content).
3. Updates `prompts.active_version_id` to point to the promoted version.
4. Optionally archives the previously active version (`archive_previous: true`).
5. Writes a `publish` audit entry with previous active version ID, actor, and reason.

## Rollback (Non-Destructive)

```text
POST /api/prompts/{prompt_id}/versions/{version_id}/rollback
```

Body: `{ "reason": "Reverting tone regression" }`

1. Requires `admin` API key role.
2. Rejects rolling back to an unpublished `draft`.
3. Moves `prompts.active_version_id` pointer back to the target historical version.
4. If the target version was `archived`, flips its status back to `published`.
5. **Never deletes newer versions** — full version history remains intact for auditing and future comparison.
6. Writes a `rollback` audit entry capturing the actor and reason.

## Version Comparison

```text
GET /api/prompts/{prompt_id}/versions/compare?from_version_id=<ID1>&to_version_id=<ID2>
```

Returns:
- `content_changed` (comparing SHA-256 `content_hash`)
- `unified_diff` (line-by-line unified diff across message templates)
- `metadata_changes` (deltas in `variable_schema`, `model_preferences`, `generation_config`, `response_format`)
