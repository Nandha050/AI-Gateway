import React, { useCallback, useEffect, useState } from "react";
import {
  fetchHealth,
  fetchProvidersHealth,
  fetchReadiness,
  type HealthResponse,
  type ProviderHealthItem,
  type ReadinessResponse,
} from "../../services/controlPlaneApi";
import {
  fetchRateLimits,
  fetchTeamBudget,
  fetchUsageSummary,
} from "../../services/gatewayApi";
import {
  fetchOverview,
  fetchWorkerHealth,
  type ObservabilityOverview,
  type WorkerHealthResponse,
} from "../../services/observabilityService";
import type {
  ApiKeyRateLimitListResponse,
  TeamBudget,
  UsageSummary,
} from "../../types/gateway";
import { Badge, KpiCard, ProgressBar, formatInr } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  knownTeamCount: number;
  onNavigate: (route: string) => void;
  onError: (msg: string | null) => void;
}

export function DashboardPage({
  baseUrl,
  apiKey,
  knownTeamCount,
  onNavigate,
  onError,
}: Props) {
  const [loading, setLoading] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [providers, setProviders] = useState<ProviderHealthItem[]>([]);
  const [overview, setOverview] = useState<ObservabilityOverview | null>(null);
  const [workers, setWorkers] = useState<WorkerHealthResponse | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [budget, setBudget] = useState<TeamBudget | null>(null);
  const [rateLimits, setRateLimits] = useState<ApiKeyRateLimitListResponse | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    onError(null);
    try {
      const [h, r, p] = await Promise.all([
        fetchHealth(baseUrl),
        fetchReadiness(baseUrl).catch(() => null),
        fetchProvidersHealth(baseUrl).catch(() => ({ providers: [] })),
      ]);
      setHealth(h);
      setReadiness(r);
      setProviders(p.providers);

      if (apiKey.trim()) {
        const [ov, wh, us, rl] = await Promise.all([
          fetchOverview(baseUrl, apiKey, 24).catch(() => null),
          fetchWorkerHealth(baseUrl, apiKey).catch(() => null),
          fetchUsageSummary(baseUrl, apiKey).catch(() => null),
          fetchRateLimits(baseUrl, apiKey).catch(() => null),
        ]);
        setOverview(ov);
        setWorkers(wh);
        setUsage(us);
        setRateLimits(rl);
        const bg = await fetchTeamBudget(baseUrl, apiKey).catch(() => null);
        setBudget(bg);
      } else {
        setOverview(null);
        setWorkers(null);
        setUsage(null);
        setBudget(null);
        setRateLimits(null);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load dashboard.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey, onError]);

  useEffect(() => {
    void load();
  }, [load]);

  const activeKeys = rateLimits?.keys.filter((k) => k.status === "active").length ?? 0;
  const consumption = budget ? Number(budget.consumption_percent) : 0;

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Platform Overview</h1>
          <p>Live gateway health, provider readiness, team spend, and observability snapshot.</p>
        </div>
        <button type="button" className="btn" onClick={() => void load()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {!apiKey.trim() && (
        <div className="banner banner-info">
          <span>
            Showing public gateway health. Enter a team API key (<code>tai_...</code>) above to load scoped usage, budgets, rate limits, and traces.
          </span>
          <button type="button" className="btn btn-sm" onClick={() => onNavigate("teams")}>
            Create Team / Key
          </button>
        </div>
      )}

      <div className="kpi-grid">
        <KpiCard
          label="Gateway Status"
          value={health ? health.status.toUpperCase() : "—"}
          hint={health ? `${health.environment} · v${health.version}` : "Checking /health"}
        />
        <KpiCard
          label="Configured Providers"
          value={providers.filter((p) => p.configured).length}
          hint={`${providers.filter((p) => p.available).length} currently available`}
        />
        <KpiCard
          label="Requests (24h)"
          value={overview ? overview.total_requests : "—"}
          hint={
            overview?.success_rate_percent != null
              ? `${overview.success_rate_percent}% success rate`
              : "Requires team API key"
          }
        />
        <KpiCard
          label="Total Spend (24h)"
          value={overview ? formatInr(overview.total_cost_inr) : "—"}
          hint={
            overview?.p95_latency_ms != null
              ? `P95 latency: ${overview.p95_latency_ms.toFixed(0)} ms`
              : "Real traced cost"
          }
        />
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Infrastructure Readiness</h2>
              <p className="card-subtitle">Live status from /health/ready and trace workers</p>
            </div>
            {readiness && (
              <Badge tone={readiness.status === "ready" ? "ok" : "err"}>{readiness.status}</Badge>
            )}
          </div>
          <div style={{ display: "grid", gap: 10 }}>
            {readiness &&
              Object.entries(readiness.checks).map(([name, info]) => (
                <div
                  key={name}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "8px 10px",
                    borderRadius: 6,
                    background: "var(--bg-subtle)",
                  }}
                >
                  <span style={{ fontWeight: 500, textTransform: "capitalize" }}>{name}</span>
                  <Badge tone={info.status === "ok" ? "ok" : "err"}>{info.status}</Badge>
                </div>
              ))}
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "8px 10px",
                borderRadius: 6,
                background: "var(--bg-subtle)",
              }}
            >
              <span style={{ fontWeight: 500 }}>Trace Worker (Redis Streams)</span>
              {workers ? (
                <Badge tone={workers.status === "healthy" ? "ok" : "warn"}>
                  {workers.status} ({workers.active_worker_count} active)
                </Badge>
              ) : (
                <Badge tone="neutral">{apiKey.trim() ? "unavailable" : "needs key"}</Badge>
              )}
            </div>
          </div>
        </section>

        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Provider Health</h2>
              <p className="card-subtitle">Circuit breaker state & availability (/health/providers)</p>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate("routing-policies")}>
              Routing
            </button>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Default Model</th>
                  <th>Circuit</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {providers.map((p) => (
                  <tr key={p.name}>
                    <td style={{ fontWeight: 600 }}>{p.name}</td>
                    <td><code>{p.default_model ?? "—"}</code></td>
                    <td>
                      <Badge tone={p.circuit_state === "closed" ? "ok" : "warn"}>
                        {p.circuit_state}
                      </Badge>
                    </td>
                    <td>
                      <Badge tone={p.available ? "ok" : p.configured ? "warn" : "neutral"}>
                        {p.available ? "available" : p.configured ? "degraded" : "unconfigured"}
                      </Badge>
                    </td>
                  </tr>
                ))}
                {providers.length === 0 && (
                  <tr>
                    <td colSpan={4} className="muted">No providers reported yet.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Active Team Budget & Keys</h2>
              <p className="card-subtitle">
                Scoped to the currently loaded team API key · {knownTeamCount} team(s) tracked in session
              </p>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate("budgets")}>
              Manage
            </button>
          </div>
          {budget ? (
            <div style={{ display: "grid", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                <span>
                  Spent: <strong>{formatInr(budget.spent_amount)}</strong> / {formatInr(budget.budget_amount)}
                </span>
                <strong>{budget.consumption_percent}%</strong>
              </div>
              <ProgressBar percent={consumption} />
              <div className="muted" style={{ fontSize: 12 }}>
                Remaining: {formatInr(budget.remaining_amount)} · Reserved: {formatInr(budget.reserved_amount)} · Hard limit:{" "}
                {budget.hard_limit_enabled ? "On (HTTP 429)" : "Off"}
              </div>
            </div>
          ) : (
            <p className="muted" style={{ margin: 0 }}>
              {apiKey.trim()
                ? "No active budget configured for this team yet."
                : "Enter a team API key above to inspect team budget utilization."}
            </p>
          )}
          <div style={{ display: "flex", gap: 16, marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--border)", fontSize: 13 }}>
            <div>
              <span className="muted">Active Keys:</span> <strong>{rateLimits ? activeKeys : "—"}</strong>
            </div>
            <div>
              <span className="muted">Total Tokens:</span>{" "}
              <strong>{usage ? usage.total_tokens.toLocaleString() : "—"}</strong>
            </div>
            <div>
              <span className="muted">429s (24h):</span>{" "}
              <strong>{overview ? overview.rate_limited_requests : "—"}</strong>
            </div>
          </div>
        </section>

        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Control Plane Quick Actions</h2>
              <p className="card-subtitle">Jump directly to common administration tasks</p>
            </div>
          </div>
          <div className="grid-2" style={{ gap: 10 }}>
            {[
              { id: "teams", label: "Teams", desc: "Create & inspect teams" },
              { id: "api-keys", label: "API Keys", desc: "Issue & revoke keys" },
              { id: "rate-limits", label: "Rate Limits", desc: "Tune per-key RPM" },
              { id: "developer", label: "Developer Docs", desc: "Quick-start snippets" },
              { id: "observability", label: "Observability", desc: "Traces & latency" },
              { id: "refund-agent", label: "Refund Agent", desc: "M8 reference app" },
            ].map((item) => (
              <button
                key={item.id}
                type="button"
                className="btn"
                style={{ justifyContent: "flex-start", flexDirection: "column", alignItems: "flex-start", padding: "10px 12px", gap: 2 }}
                onClick={() => onNavigate(item.id)}
              >
                <span style={{ fontWeight: 600 }}>{item.label}</span>
                <span className="muted" style={{ fontSize: 11.5 }}>{item.desc}</span>
              </button>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
