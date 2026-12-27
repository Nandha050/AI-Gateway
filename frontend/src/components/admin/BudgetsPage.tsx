import React, { useCallback, useEffect, useState } from "react";
import {
  fetchTeamBudget,
  fetchUsageSummary,
  saveTeamBudget,
} from "../../services/gatewayApi";
import type { TeamBudget, UsageSummary } from "../../types/gateway";
import {
  Badge,
  Dialog,
  EmptyState,
  KpiCard,
  ProgressBar,
  TableSkeleton,
  formatDate,
  formatInr,
} from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function BudgetsPage({ baseUrl, apiKey, onError, onNotice }: Props) {
  const [loading, setLoading] = useState(false);
  const [budget, setBudget] = useState<TeamBudget | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [editOpen, setEditOpen] = useState(false);

  const [amount, setAmount] = useState("5000");
  const [period, setPeriod] = useState<"daily" | "monthly" | "custom">("monthly");
  const [thresholds, setThresholds] = useState("50,80,90,100");
  const [hardLimit, setHardLimit] = useState(true);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    if (!apiKey.trim()) {
      setBudget(null);
      setUsage(null);
      return;
    }
    setLoading(true);
    onError(null);
    try {
      const [bg, us] = await Promise.all([
        fetchTeamBudget(baseUrl, apiKey).catch(() => null),
        fetchUsageSummary(baseUrl, apiKey).catch(() => null),
      ]);
      setBudget(bg);
      setUsage(us);
      if (bg) {
        setAmount(String(bg.budget_amount));
        setPeriod(bg.budget_period);
        setThresholds(bg.alert_thresholds.join(","));
        setHardLimit(bg.hard_limit_enabled);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load budget.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey, onError]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleSave(event: React.FormEvent) {
    event.preventDefault();
    if (!apiKey.trim()) {
      onError("Enter a team API key above to update this team's budget.");
      return;
    }
    const parsedAmount = Number(amount);
    if (!Number.isFinite(parsedAmount) || parsedAmount < 0) {
      onError("Budget amount must be a non-negative number.");
      return;
    }
    const parsedThresholds = thresholds
      .split(",")
      .map((s) => Number(s.trim()))
      .filter((n) => Number.isFinite(n) && n >= 1 && n <= 100);

    setSaving(true);
    onError(null);
    onNotice(null);
    try {
      const updated = await saveTeamBudget(baseUrl, apiKey, {
        budget_amount: parsedAmount,
        currency: "INR",
        budget_period: period,
        alert_thresholds: parsedThresholds.length ? parsedThresholds : [50, 80, 90, 100],
        hard_limit_enabled: hardLimit,
      });
      setBudget(updated);
      setEditOpen(false);
      onNotice("Team budget saved.");
      await load();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to save team budget.");
    } finally {
      setSaving(false);
    }
  }

  const pct = budget ? Number(budget.consumption_percent) : 0;
  const statusTone = pct >= 100 ? "err" : pct >= 80 ? "warn" : "ok";
  const statusLabel = pct >= 100 ? "exhausted" : pct >= 80 ? "approaching limit" : "healthy";

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Budget Management</h1>
          <p>Configure INR spending limits, alert thresholds, and hard enforcement (HTTP 429).</p>
        </div>
        <div className="btn-row">
          <button type="button" className="btn" onClick={() => void load()} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!apiKey.trim()}
            onClick={() => setEditOpen(true)}
          >
            {budget ? "Edit Budget" : "+ Configure Budget"}
          </button>
        </div>
      </div>

      <div className="banner banner-info">
        <span>
          <strong>Scope note:</strong> Existing endpoints <code>GET/PUT /api/budgets/team</code> are scoped to the authenticated team key. Cross-team budget listing (<code>GET /api/budgets</code>) is not currently exposed by the backend.
        </span>
      </div>

      <div className="kpi-grid">
        <KpiCard
          label="Configured Budget"
          value={budget ? formatInr(budget.budget_amount) : "—"}
          hint={budget ? `Period: ${budget.budget_period} (${budget.currency})` : "Not configured"}
        />
        <KpiCard
          label="Current Spend"
          value={budget ? formatInr(budget.spent_amount) : usage ? formatInr(usage.total_spent_inr) : "—"}
          hint={budget ? `Reserved: ${formatInr(budget.reserved_amount)}` : "From /api/usage/team"}
        />
        <KpiCard
          label="Remaining Budget"
          value={budget ? formatInr(budget.remaining_amount) : "—"}
          hint={budget ? `Hard limit: ${budget.hard_limit_enabled ? "On" : "Off"}` : "—"}
        />
        <KpiCard
          label="Utilization"
          value={budget ? `${budget.consumption_percent}%` : "—"}
          hint={budget ? statusLabel : "—"}
        />
      </div>

      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Team Budget Status</h2>
            <p className="card-subtitle">Real accounting metrics from /api/budgets/team</p>
          </div>
          {budget && <Badge tone={statusTone}>{statusLabel}</Badge>}
        </div>

        {!apiKey.trim() ? (
          <EmptyState
            title="Team API key required"
            description="Enter a team API key in the connection bar above to view and manage its INR budget."
          />
        ) : loading ? (
          <TableSkeleton rows={3} />
        ) : !budget ? (
          <EmptyState
            title="No active budget configured"
            description="Create a monthly or daily INR budget to enable threshold alerts and hard spend caps."
            action={
              <button type="button" className="btn btn-primary" onClick={() => setEditOpen(true)}>
                + Configure Budget
              </button>
            }
          />
        ) : (
          <div style={{ display: "grid", gap: 14 }}>
            <div style={{ display: "grid", gap: 6 }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                <span>
                  {formatInr(budget.spent_amount)} spent of {formatInr(budget.budget_amount)}
                </span>
                <strong>{budget.consumption_percent}%</strong>
              </div>
              <ProgressBar percent={pct} />
              <div className="muted" style={{ fontSize: 12 }}>
                Window: {formatDate(budget.period_start)} → {formatDate(budget.period_end)} · Alert thresholds: {budget.alert_thresholds.join("%, ")}%
              </div>
            </div>

            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Team ID</th>
                    <th>Budget</th>
                    <th>Spend</th>
                    <th>Reserved</th>
                    <th>Remaining</th>
                    <th>Utilization</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td><code>{budget.team_id.slice(0, 13)}…</code></td>
                    <td>{formatInr(budget.budget_amount)}</td>
                    <td>{formatInr(budget.spent_amount)}</td>
                    <td>{formatInr(budget.reserved_amount)}</td>
                    <td>{formatInr(budget.remaining_amount)}</td>
                    <td>{budget.consumption_percent}%</td>
                    <td><Badge tone={statusTone}>{statusLabel}</Badge></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {budget && (
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Triggered Threshold Alerts</h2>
          </div>
          {budget.alerts.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>No threshold alerts triggered in this period.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Threshold</th>
                    <th>Consumed %</th>
                    <th>Spent (INR)</th>
                    <th>Budget (INR)</th>
                    <th>Triggered At</th>
                  </tr>
                </thead>
                <tbody>
                  {budget.alerts.map((a) => (
                    <tr key={a.id}>
                      <td><Badge tone={a.threshold_percent >= 90 ? "err" : "warn"}>{a.threshold_percent}%</Badge></td>
                      <td>{a.consumed_percent}%</td>
                      <td>{formatInr(a.spent_inr)}</td>
                      <td>{formatInr(a.budget_amount)}</td>
                      <td className="muted" style={{ fontSize: 12 }}>{formatDate(a.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <Dialog open={editOpen} title={budget ? "Edit Team Budget" : "Configure Team Budget"} onClose={() => setEditOpen(false)}>
        <form onSubmit={handleSave} style={{ display: "grid", gap: 12 }}>
          <label>
            Budget Amount (INR) *
            <input type="number" step="0.01" min="0" required value={amount} onChange={(e) => setAmount(e.target.value)} />
          </label>
          <label>
            Budget Period
            <select value={period} onChange={(e) => setPeriod(e.target.value as "daily" | "monthly" | "custom")}>
              <option value="monthly">monthly</option>
              <option value="daily">daily</option>
            </select>
          </label>
          <label>
            Alert Thresholds (% comma-separated)
            <input value={thresholds} onChange={(e) => setThresholds(e.target.value)} placeholder="50,80,90,100" />
          </label>
          <label>
            <input type="checkbox" checked={hardLimit} onChange={(e) => setHardLimit(e.target.checked)} />
            Enable hard budget enforcement (reject with HTTP 429)
          </label>
          <div className="btn-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setEditOpen(false)}>Cancel</button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Saving..." : "Save Budget"}
            </button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
