# Evaluation Engine

The **Evaluation Engine** compares prompt versions and models on repeatable datasets using real calls routed strictly through `GatewayOrchestrator`. No evaluation metrics are fabricated, and no separate provider client exists.

## Architecture & Modules (`app/evaluations/`)

- `dataset_service.py` — team-isolated datasets, auto-versioning, manual cases, duplication, validated JSON/JSONL import & export (byte-size & row-count caps)
- `scorers/`:
  - `base.py` — `BaseScorer` ABC + `ScoreResult`
  - `exact_match.py` — normalized whitespace/case equality (`1.0` / `0.0`)
  - `contains_match.py` — fraction of `expected_keywords` present (or `expected_output` substring fallback)
  - `json_schema.py` — JSON parsing + `Draft202012Validator` validation
  - `llm_judge.py` — **optional** LLM-as-a-judge routed through `GatewayOrchestrator` (structured JSON schema verdict, real token/cost accounting, never fabricates scores)
- `metrics.py` — genuine quality, latency (`avg`, `P50`, `P95`), failure rate, token, and INR cost calculations (`None` when unavailable, never confused with `0`)
- `evaluation_runner.py` — background `asyncio.Task` executor with bounded concurrency, Redis `SET NX` deduplication lock, per-run spending cap, timeouts, and safe cancellation preserving partial results
- `comparison_service.py` — persisted cross-run / prompt-version / model comparisons with explicit weighted criteria
- `evaluation_service.py` — API orchestration and report generation

## Gateway Isolation Guarantees

Every evaluation case executes via `GatewayOrchestrator.complete(...)`:
- **Active budgets**: Team budgets and atomic reservations remain strictly enforced.
- **Active guardrails**: Input validation, PII redaction/block, topic filtering, output validation, and JSON repair remain active.
- **Usage isolation**: Tagged in `usage_records` with `usage_source = "evaluation"` (or `"evaluation_judge"`) and `evaluation_run_id`.
- **Cache isolation**: `bypass_cache = not EVAL_CACHE_ENABLED` (default `EVAL_CACHE_ENABLED=false`) prevents evaluation runs from reading or polluting production semantic cache.
- **Run-level spending cap**: Each run enforces `spending_limit_inr` (defaults to `EVAL_DEFAULT_SPENDING_LIMIT_INR=500.00`). Once reached, remaining cases are recorded as `budget_exceeded` and partial results are preserved.
- **Immutability**: Evaluations never publish or modify prompt versions.

## Metrics & Formulas

| Metric | Formula / Definition |
| --- | --- |
| `exact_match_accuracy` | Mean of `exact_match` scores (`0` or `1`) across successful cases with `expected_output` |
| `contains_match_score` | Mean of keyword coverage fractions across successful cases |
| `json_schema_pass_rate` | Mean of JSON Schema pass/fail (`0` or `1`) across successful cases with `json_schema` |
| `llm_judge_score` | Mean of validated judge verdicts (`0.0`–`1.0`); `null` when judge not enabled |
| `quality_score` | Mean of per-case average across active applicable scorers |
| `avg_latency_ms` / `p50` / `p95` | Linearly interpolated percentiles over measured gateway call latencies |
| `failure_rate_percent` | `(failed_cases / total_cases) * 100` |
| `total_cost_inr` | Sum of actual INR cost across all attempts (including billable failed requests) |
| `overall_score` | Normalized weighted score: `(w_q * quality + w_l * (1 - lat/max_lat) + w_c * (1 - cost/max_cost)) / sum(w)` |

Default weights: `quality=0.6`, `latency=0.2`, `cost=0.2` (configurable per run/comparison).

## Evaluation Workflow

1. Create dataset: `POST /api/eval/datasets`
2. Add or import cases (JSON/JSONL): `POST /api/eval/datasets/{dataset_id}/import`
3. Start background run: `POST /api/eval/runs` (returns `202 Accepted` with `status: "queued"`)
4. Poll progress / cancel: `GET /api/eval/runs/{run_id}`, `POST /api/eval/runs/{run_id}/cancel`
5. Inspect results & comparison report: `GET /api/eval/runs/{run_id}/results`, `GET /api/eval/runs/{run_id}/report`
6. Save cross-run comparison: `POST /api/eval/compare`, `GET /api/eval/compare/{comparison_id}`

## Concurrency & Cancellation

- Per-run concurrency is bounded by `min(payload.max_concurrency, EVAL_MAX_CONCURRENCY)`.
- Redis `SET tomato:eval_lock:{run_id} 1 NX EX 3600` (with in-process fallback) prevents duplicate execution.
- Cancellation sets a run flag checked before every case; completed rows remain persisted for partial inspection.
- Progress counters are updated strictly outside execution `try/except` blocks to avoid double-counting.

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `EVAL_MAX_CONCURRENCY` | `4` | Global max concurrent cases per evaluation run (`1`–`32`) |
| `EVAL_CASE_TIMEOUT_SECONDS` | `60.0` | Timeout applied per case |
| `EVAL_MAX_UPLOAD_BYTES` | `5242880` | Max JSON/JSONL import size (5 MB) |
| `EVAL_MAX_DATASET_ROWS` | `1000` | Max test cases per dataset |
| `EVAL_DEFAULT_SPENDING_LIMIT_INR` | `500.00` | Default per-run INR spending cap |
| `EVAL_CACHE_ENABLED` | `false` | Keep `false` to isolate eval outputs from production semantic cache |
| `EVAL_LLM_JUDGE_MODEL` | `""` | Optional judge model (leave empty for deterministic-only evals) |

## Testing

```bash
pytest tests/test_evaluations.py -q
```
