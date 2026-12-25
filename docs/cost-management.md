# Cost Management & Team Budgets (Phase 3)

## Cost Calculation Formula

All monetary math in `app/services/cost_calculation_service.py` uses Python `Decimal` (`ROUND_HALF_UP`), never floating-point arithmetic:

```text
input_cost  = (input_tokens  / 1,000,000) * input_price_per_million_tokens
output_cost = (output_tokens / 1,000,000) * output_price_per_million_tokens
total_cost  = input_cost + output_cost
cost_inr    = total_cost * exchange_rate
```

- Pricing is centralized in the `model_pricing` table (seeded from `ModelCatalog` defaults under version `2026-01-default`).
- Each `usage_records` row snapshots `currency`, `exchange_rate`, `pricing_version`, `input_cost`, `output_cost`, `total_cost`, and `cost_inr`. Updating model pricing by inserting a new active version **never mutates historical records**.

## Atomic Budget Reservation & Reconciliation

Before forwarding any request to a provider:

1. Recover expired in-flight reservations (`expires_at <= now`) left behind by crashes.
2. Estimate maximum expected cost in INR using the selected model's active pricing and requested `max_tokens` (or `BUDGET_DEFAULT_OUTPUT_ESTIMATE_TOKENS`).
3. Execute an atomic conditional `UPDATE` on `team_budgets`:
   ```sql
   UPDATE team_budgets
   SET reserved_amount = reserved_amount + :est
   WHERE id = :budget_id
     AND is_active = true
     AND (hard_limit_enabled = false OR (spent_amount + reserved_amount + :est) <= budget_amount)
   ```
   If `rowcount == 0`, return HTTP `429` (`team_budget_exceeded` or `budget_reservation_exceeded`) **without calling any provider**.
4. After completion (including streaming finalization), atomically mark the reservation `reconciled`, subtract `reserved_inr` from `reserved_amount`, add `actual_inr` to `spent_amount`, and persist any newly crossed threshold alerts (`50%`, `80%`, `90%`, `100%`) in `budget_alerts`.
5. If all providers fail before producing output, mark the reservation `released` idempotently and return the reserved amount.

## API Endpoints

- `GET /api/usage/team` — token and spending summary with budget remaining and consumption %.
- `GET /api/usage/history` — paginated & filtered (`start_date`, `end_date`, `provider`, `model`, `api_key_id`, `request_status`).
- `GET /api/budgets/team` — current active budget + triggered alerts.
- `POST /api/budgets/team` / `PUT /api/budgets/team` — create or update the team's single active budget.
- `GET /api/pricing/models` — active model pricing catalog and USD→INR rate.
