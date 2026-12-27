import React, { useCallback, useEffect, useState } from "react";
import {
  fetchCircuitBreakers,
  fetchRoutingProviders,
  fetchRoutingStrategies,
  updateTeamRoutingPolicyInternal,
  type CircuitBreakerItem,
  type RoutedModelInfo,
  type RoutingStrategyInfo,
  type TeamRecord,
} from "../../services/controlPlaneApi";
import type { RoutingStrategy } from "../../types/gateway";
import { Badge, EmptyState, TableSkeleton } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  sessionTeams: TeamRecord[];
  onTeamUpdated: (team: TeamRecord) => void;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function RoutingPoliciesPage({
  baseUrl,
  apiKey,
  sessionTeams,
  onTeamUpdated,
  onError,
  onNotice,
}: Props) {
  const [loading, setLoading] = useState(false);
  const [defaultStrategy, setDefaultStrategy] = useState("cheapest");
  const [strategies, setStrategies] = useState<RoutingStrategyInfo[]>([]);
  const [models, setModels] = useState<RoutedModelInfo[]>([]);
  const [breakers, setBreakers] = useState<CircuitBreakerItem[]>([]);

  const [targetTeamId, setTargetTeamId] = useState("");
  const [selectedPolicy, setSelectedPolicy] = useState<"" | RoutingStrategy>("cheapest");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    if (!apiKey.trim()) {
      setStrategies([]);
      setModels([]);
      setBreakers([]);
      return;
    }
    setLoading(true);
    onError(null);
    try {
      const [st, pv, cb] = await Promise.all([
        fetchRoutingStrategies(baseUrl, apiKey),
        fetchRoutingProviders(baseUrl, apiKey),
        fetchCircuitBreakers(baseUrl, apiKey),
      ]);
      setDefaultStrategy(st.default_strategy);
      setStrategies(st.strategies);
      setModels(pv.models);
      setBreakers(cb.circuit_breakers);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load routing metadata.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey, onError]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleUpdatePolicy(event: React.FormEvent) {
    event.preventDefault();
    if (!targetTeamId.trim()) {
      onError("Enter or select a Team ID UUID.");
      return;
    }
    setSaving(true);
    onError(null);
    onNotice(null);
    try {
      const updated = await updateTeamRoutingPolicyInternal(
        baseUrl,
        targetTeamId.trim(),
        selectedPolicy || null
      );
      onTeamUpdated(updated);
      onNotice(
        `Updated routing policy for "${updated.name}" to ${updated.routing_policy ?? "platform default"}.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to update routing policy.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Routing Policies</h1>
          <p>Inspect live model: auto strategies, provider availability, circuit breakers, and update team policies.</p>
        </div>
        <button type="button" className="btn" onClick={() => void load()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      <div className="grid-2">
        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Update Team Routing Policy</h2>
              <p className="card-subtitle">Calls PATCH /internal/teams/&#123;team_id&#125;/routing-policy (dev mode)</p>
            </div>
          </div>
          <form onSubmit={handleUpdatePolicy} style={{ display: "grid", gap: 12 }}>
            {sessionTeams.length > 0 && (
              <label>
                Quick-select Team (from session)
                <select
                  value={sessionTeams.some((t) => t.id === targetTeamId) ? targetTeamId : ""}
                  onChange={(e) => {
                    const t = sessionTeams.find((item) => item.id === e.target.value);
                    if (t) {
                      setTargetTeamId(t.id);
                      setSelectedPolicy(t.routing_policy ?? "");
                    }
                  }}
                >
                  <option value="">— Paste Team ID manually —</option>
                  {sessionTeams.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} (current: {t.routing_policy ?? "default"})
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label>
              Team ID (UUID) *
              <input
                required
                value={targetTeamId}
                onChange={(e) => setTargetTeamId(e.target.value)}
                placeholder="00000000-0000-0000-0000-000000000000"
              />
            </label>
            <label>
              Routing Strategy
              <select
                value={selectedPolicy}
                onChange={(e) => setSelectedPolicy(e.target.value as "" | RoutingStrategy)}
              >
                <option value="">Platform default ({defaultStrategy})</option>
                <option value="cheapest">cheapest — lowest estimated token cost</option>
                <option value="fastest">fastest — lowest EWMA/estimated latency</option>
                <option value="best_quality">best_quality — highest model quality score</option>
              </select>
            </label>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Updating..." : "Save Routing Policy"}
            </button>
          </form>
        </section>

        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Supported Strategies</h2>
              <p className="card-subtitle">Live metadata from /api/routing/strategies</p>
            </div>
          </div>
          {!apiKey.trim() ? (
            <EmptyState title="Team API key required" description="Enter a team API key above to inspect live routing strategies." />
          ) : loading ? (
            <TableSkeleton rows={3} />
          ) : (
            <div style={{ display: "grid", gap: 10 }}>
              {strategies.map((s) => (
                <div
                  key={s.name}
                  style={{
                    padding: "10px 12px",
                    borderRadius: 6,
                    border: "1px solid var(--border)",
                    background: "var(--bg-subtle)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <strong style={{ fontSize: 13 }}>{s.name}</strong>
                    {s.is_default && <Badge tone="info">default</Badge>}
                  </div>
                  <div className="muted" style={{ fontSize: 12.5, marginTop: 3 }}>{s.description}</div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Configured Routing Catalog</h2>
            <p className="card-subtitle">Live availability, pricing, latency, and capabilities from /api/routing/providers</p>
          </div>
        </div>
        {!apiKey.trim() ? (
          <EmptyState title="Team API key required" description="Enter a team API key above to view the live model catalog." />
        ) : loading ? (
          <TableSkeleton rows={4} />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Model</th>
                  <th>Input / Output ($/1M)</th>
                  <th>Latency (est / live)</th>
                  <th>Quality</th>
                  <th>Circuit</th>
                  <th>Availability</th>
                </tr>
              </thead>
              <tbody>
                {models.map((m) => (
                  <tr key={`${m.provider}:${m.model}`}>
                    <td style={{ fontWeight: 600 }}>{m.provider}</td>
                    <td><code>{m.model}</code></td>
                    <td>${m.input_price_per_1m} / ${m.output_price_per_1m}</td>
                    <td>
                      {m.estimated_latency_ms} ms /{" "}
                      {m.measured_latency_ms != null ? `${m.measured_latency_ms} ms` : "—"}
                    </td>
                    <td>{m.quality_score}</td>
                    <td>
                      <Badge tone={m.circuit_state === "closed" ? "ok" : "warn"}>{m.circuit_state}</Badge>
                    </td>
                    <td>
                      <Badge tone={m.available ? "ok" : m.configured ? "warn" : "neutral"}>
                        {m.available ? "available" : m.configured ? "unavailable" : "unconfigured"}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {breakers.length > 0 && (
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Shared Circuit Breakers</h2>
          </div>
          <div className="grid-3">
            {breakers.map((b) => (
              <div key={b.provider} style={{ padding: 12, borderRadius: 6, border: "1px solid var(--border)" }}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <strong>{b.provider}</strong>
                  <Badge tone={b.state === "closed" ? "ok" : b.state === "open" ? "err" : "warn"}>{b.state}</Badge>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                  Consecutive failures: {b.consecutive_failures} · Recovery left: {b.recovery_remaining_seconds.toFixed(1)}s
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
