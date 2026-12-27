import React, { useCallback, useEffect, useState } from "react";
import {
  fetchAdminOverview,
  fetchAdminTeams,
  fetchHealth,
  fetchProvidersHealth,
  fetchReadiness,
  type AdminOverviewMetrics,
  type AdminTeamSummary,
  type HealthResponse,
  type ProviderHealthItem,
  type ReadinessResponse,
} from "../../services/controlPlaneApi";
import { Badge, KpiCard, ProgressBar, formatInr } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  onNavigate: (route: string) => void;
  onOpenTeam: (teamId: string) => void;
  onError: (msg: string | null) => void;
}

export function DashboardPage({ baseUrl, onNavigate, onOpenTeam, onError }: Props) {
  const [loading, setLoading] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [providers, setProviders] = useState<ProviderHealthItem[]>([]);
  const [overview, setOverview] = useState<AdminOverviewMetrics | null>(null);
  const [teams, setTeams] = useState<AdminTeamSummary[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    onError(null);
    try {
      const [h, r, p, ov, tm] = await Promise.all([
        fetchHealth(baseUrl),
        fetchReadiness(baseUrl).catch(() => null),
        fetchProvidersHealth(baseUrl).catch(() => ({ providers: [] })),
        fetchAdminOverview(baseUrl).catch(() => null),
        fetchAdminTeams(baseUrl).catch(() => ({ teams: [], total: 0 })),
      ]);
      setHealth(h);
      setReadiness(r);
      setProviders(p.providers);
      setOverview(ov);
      setTeams(tm.teams);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load admin overview.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, onError]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Admin Control Plane</h1>
          <p>Overall platform metrics, team-wise usage, and infrastructure health.</p>
        </div>
        <div className="btn-row">
          <button type="button" className="btn" onClick={() => void load()} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          <button type="button" className="btn btn-primary" onClick={() => onNavigate("teams")}>
            Manage Teams →
          </button>
        </div>
      </div>

      <div className="kpi-grid">
        <KpiCard
          label="Teams / Active Keys"
          value={overview ? `${overview.total_teams} / ${overview.active_api_keys}` : "—"}
          hint={overview ? `${overview.active_teams} active team(s)` : "From /internal/overview"}
        />
        <KpiCard
          label="Total Requests"
          value={overview ? overview.total_requests.toLocaleString() : "—"}
          hint={overview ? `${overview.total_tokens.toLocaleString()} tokens` : "All teams"}
        />
        <KpiCard
          label="Total Spend (INR)"
          value={overview ? formatInr(overview.total_spent_inr) : "—"}
          hint={overview ? `Cache hit rate: ${overview.cache_hit_rate_percent}%` : "All teams"}
        />
        <KpiCard
          label="Guardrail / 429 Events"
          value={overview ? `${overview.guardrail_events} / ${overview.rate_limited_requests}` : "—"}
          hint={overview ? `${overview.blocked_requests} blocked requests` : "Platform-wide"}
        />
      </div>

      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Team-wise Usage &amp; Cost</h2>
            <p className="card-subtitle">Click any team to open its isolated workspace (chat, keys, budget, logs)</p>
          </div>
          <button type="button" className="btn btn-sm" onClick={() => onNavigate("teams")}>
            View Team Cards
          </button>
        </div>
        {teams.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>No teams found yet. Create one from the Teams page.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Team</th>
                  <th>Keys</th>
                  <th>Requests</th>
                  <th>Tokens</th>
                  <th>Spend (INR)</th>
                  <th>Budget</th>
                  <th>Audits</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {teams.map((t) => {
                  const pct = t.budget ? Number(t.budget.consumption_percent) : 0;
                  return (
                    <tr key={t.id} style={{ cursor: "pointer" }} onClick={() => onOpenTeam(t.id)}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{t.name}</div>
                        <div className="muted" style={{ fontSize: 11.5 }}><code>{t.slug}</code></div>
                      </td>
                      <td>{t.active_key_count}/{t.api_key_count}</td>
                      <td>{t.total_requests}</td>
                      <td>{t.total_tokens.toLocaleString()}</td>
                      <td>{formatInr(t.total_spent_inr)}</td>
                      <td style={{ minWidth: 140 }}>
                        {t.budget ? (
                          <div style={{ display: "grid", gap: 3 }}>
                            <span style={{ fontSize: 11.5 }}>
                              {formatInr(t.budget.budget_amount)} ({t.budget.consumption_percent}%)
                            </span>
                            <ProgressBar percent={pct} />
                          </div>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td>
                        {t.guardrail_events > 0 ? (
                          <Badge tone="warn">{t.guardrail_events}</Badge>
                        ) : (
                          <span className="muted">0</span>
                        )}
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenTeam(t.id);
                          }}
                        >
                          Open
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="grid-2">
        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Infrastructure Readiness</h2>
              <p className="card-subtitle">
                {health ? `${health.service} · ${health.environment} · v${health.version}` : "Checking /health"}
              </p>
            </div>
            {readiness && <Badge tone={readiness.status === "ready" ? "ok" : "err"}>{readiness.status}</Badge>}
          </div>
          <div style={{ display: "grid", gap: 8 }}>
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
          </div>
        </section>

        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Provider Health</h2>
              <p className="card-subtitle">Circuit breakers &amp; live availability</p>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => onNavigate("routing-policies")}>
              Routing
            </button>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Provider</th><th>Model</th><th>Circuit</th><th>Status</th></tr>
              </thead>
              <tbody>
                {providers.map((p) => (
                  <tr key={p.name}>
                    <td style={{ fontWeight: 600 }}>{p.name}</td>
                    <td><code>{p.default_model ?? "—"}</code></td>
                    <td><Badge tone={p.circuit_state === "closed" ? "ok" : "warn"}>{p.circuit_state}</Badge></td>
                    <td>
                      <Badge tone={p.available ? "ok" : p.configured ? "warn" : "neutral"}>
                        {p.available ? "available" : p.configured ? "degraded" : "unconfigured"}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
