import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  createTeamApiKeyInternal,
  createTeamInternal,
  type CreatedApiKeyRecord,
  type TeamRecord,
} from "../../services/controlPlaneApi";
import {
  fetchTeamBudget,
  fetchUsageSummary,
  saveTeamBudget,
  updateKeyRateLimit,
} from "../../services/gatewayApi";
import {
  fetchTeams as fetchObservedTeams,
  fetchTraces,
  type TeamMetricsItem,
  type TraceItem,
} from "../../services/observabilityService";
import type { RoutingStrategy, TeamBudget, UsageSummary } from "../../types/gateway";
import {
  Badge,
  CopyButton,
  Dialog,
  EmptyState,
  KpiCard,
  formatDate,
  formatInr,
} from "../ui/Primitives";

export interface KnownTeamRow {
  id: string;
  name: string;
  slug?: string;
  status?: "active" | "inactive";
  routing_policy?: RoutingStrategy | null;
  created_at?: string;
  observed_requests?: number;
  observed_cost_inr?: string;
  observed_tokens?: number;
  source: "created" | "active_key" | "observability";
}

interface Props {
  baseUrl: string;
  apiKey: string;
  sessionTeams: TeamRecord[];
  onTeamCreated: (team: TeamRecord) => void;
  onKeyCreated: (key: CreatedApiKeyRecord) => void;
  onNavigate: (route: string) => void;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function TeamsPage({
  baseUrl,
  apiKey,
  sessionTeams,
  onTeamCreated,
  onKeyCreated,
  onNavigate,
  onError,
  onNotice,
}: Props) {
  const [observedTeams, setObservedTeams] = useState<TeamMetricsItem[]>([]);
  const [activeUsage, setActiveUsage] = useState<UsageSummary | null>(null);
  const [activeBudget, setActiveBudget] = useState<TeamBudget | null>(null);
  const [loading, setLoading] = useState(false);

  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState<"name" | "created">("name");
  const [page, setPage] = useState(1);
  const pageSize = 8;

  // Create team dialog
  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newSlug, setNewSlug] = useState("");
  const [newPolicy, setNewPolicy] = useState<"" | RoutingStrategy>("");
  const [initialBudget, setInitialBudget] = useState("");
  const [initialRpm, setInitialRpm] = useState("");
  const [issueKey, setIssueKey] = useState(true);
  const [keyName, setKeyName] = useState("default-key");
  const [submitting, setSubmitting] = useState(false);
  const [onceKey, setOnceKey] = useState<CreatedApiKeyRecord | null>(null);

  // Team detail dialog
  const [selectedTeam, setSelectedTeam] = useState<KnownTeamRow | null>(null);
  const [detailTraces, setDetailTraces] = useState<TraceItem[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);

  const loadRemote = useCallback(async () => {
    if (!apiKey.trim()) return;
    setLoading(true);
    try {
      const [obs, usage, budget] = await Promise.all([
        fetchObservedTeams(baseUrl, apiKey, 24 * 30).catch(() => ({ teams: [] })),
        fetchUsageSummary(baseUrl, apiKey).catch(() => null),
        fetchTeamBudget(baseUrl, apiKey).catch(() => null),
      ]);
      setObservedTeams(obs.teams);
      setActiveUsage(usage);
      setActiveBudget(budget);
    } finally {
      setLoading(false);
    }
  }, [baseUrl, apiKey]);

  useEffect(() => {
    void loadRemote();
  }, [loadRemote]);

  const rows = useMemo<KnownTeamRow[]>(() => {
    const byId = new Map<string, KnownTeamRow>();
    for (const t of sessionTeams) {
      byId.set(t.id, {
        id: t.id,
        name: t.name,
        slug: t.slug,
        status: t.status,
        routing_policy: t.routing_policy,
        created_at: t.created_at,
        source: "created",
      });
    }
    for (const obs of observedTeams) {
      const existing = byId.get(obs.team_id);
      if (existing) {
        existing.observed_requests = obs.requests;
        existing.observed_cost_inr = obs.total_cost_inr;
        existing.observed_tokens = obs.total_tokens;
      } else {
        byId.set(obs.team_id, {
          id: obs.team_id,
          name: obs.team_name,
          observed_requests: obs.requests,
          observed_cost_inr: obs.total_cost_inr,
          observed_tokens: obs.total_tokens,
          source: "observability",
        });
      }
    }
    if (activeUsage && !byId.has(activeUsage.team_id)) {
      byId.set(activeUsage.team_id, {
        id: activeUsage.team_id,
        name: "Authenticated Team",
        observed_requests: activeUsage.total_requests,
        observed_cost_inr: activeUsage.total_spent_inr,
        observed_tokens: activeUsage.total_tokens,
        source: "active_key",
      });
    }
    const list = Array.from(byId.values()).filter((row) => {
      const q = search.trim().toLowerCase();
      if (!q) return true;
      return (
        row.name.toLowerCase().includes(q) ||
        row.id.toLowerCase().includes(q) ||
        (row.slug ?? "").toLowerCase().includes(q)
      );
    });
    list.sort((a, b) => {
      if (sortBy === "created") {
        return (b.created_at ?? "").localeCompare(a.created_at ?? "");
      }
      return a.name.localeCompare(b.name);
    });
    return list;
  }, [sessionTeams, observedTeams, activeUsage, search, sortBy]);

  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
  const pagedRows = rows.slice((page - 1) * pageSize, page * pageSize);

  async function handleCreateTeam(event: React.FormEvent) {
    event.preventDefault();
    onError(null);
    onNotice(null);
    if (newName.trim().length < 2) {
      onError("Team name must be at least 2 characters.");
      return;
    }
    setSubmitting(true);
    try {
      const team = await createTeamInternal(baseUrl, {
        name: newName.trim(),
        slug: newSlug.trim() || undefined,
        routing_policy: newPolicy || null,
      });
      onTeamCreated(team);

      let createdKey: CreatedApiKeyRecord | null = null;
      if (issueKey && keyName.trim()) {
        createdKey = await createTeamApiKeyInternal(baseUrl, team.id, {
          name: keyName.trim(),
          role: "admin",
        });
        onKeyCreated(createdKey);

        const parsedBudget = Number(initialBudget);
        if (initialBudget.trim() && Number.isFinite(parsedBudget) && parsedBudget >= 0) {
          await saveTeamBudget(baseUrl, createdKey.api_key, {
            budget_amount: parsedBudget,
            currency: "INR",
            budget_period: "monthly",
            alert_thresholds: [50, 80, 90, 100],
            hard_limit_enabled: true,
          });
        }
        const parsedRpm = Number(initialRpm);
        if (initialRpm.trim() && Number.isInteger(parsedRpm) && parsedRpm >= 1) {
          await updateKeyRateLimit(baseUrl, createdKey.api_key, createdKey.id, parsedRpm);
        }
      }

      setCreateOpen(false);
      setNewName("");
      setNewSlug("");
      setNewPolicy("");
      setInitialBudget("");
      setInitialRpm("");
      setKeyName("default-key");
      onNotice(`Team "${team.name}" created (${team.id}).`);
      if (createdKey) {
        setOnceKey(createdKey);
      }
      await loadRemote();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to create team.");
    } finally {
      setSubmitting(false);
    }
  }

  async function openDetails(row: KnownTeamRow) {
    setSelectedTeam(row);
    setDetailTraces([]);
    if (!apiKey.trim() || activeUsage?.team_id !== row.id) return;
    setDetailLoading(true);
    try {
      const tr = await fetchTraces(baseUrl, apiKey, { page: 1, hours: 24 * 30 });
      setDetailTraces(tr.items.slice(0, 8));
    } catch {
      setDetailTraces([]);
    } finally {
      setDetailLoading(false);
    }
  }

  const approachingBudget =
    activeBudget && Number(activeBudget.consumption_percent) >= 80 ? 1 : 0;

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Team Management</h1>
          <p>Create teams, inspect real usage/traces, and jump directly to keys, budgets, and routing.</p>
        </div>
        <div className="btn-row">
          <button type="button" className="btn" onClick={() => void loadRemote()} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          <button type="button" className="btn btn-primary" onClick={() => setCreateOpen(true)}>
            + Create Team
          </button>
        </div>
      </div>

      <div className="banner banner-info">
        <span>
          <strong>Backend contract note:</strong> Existing backend exposes <code>POST /internal/teams</code> (dev only) and{" "}
          <code>GET /api/observability/teams</code>, but does not expose a global <code>GET /internal/teams</code> or{" "}
          <code>PATCH /internal/teams/&#123;id&#125;</code> edit endpoint. Teams shown below come strictly from real responses in this session and observability telemetry — nothing is fabricated.
        </span>
      </div>

      <div className="kpi-grid">
        <KpiCard label="Visible Teams" value={rows.length} hint="Session-created + observed" />
        <KpiCard
          label="Active Teams (Known)"
          value={rows.filter((r) => (r.status ?? "active") === "active").length}
          hint="Confirmed active status"
        />
        <KpiCard
          label="Observed Requests (30d)"
          value={observedTeams.reduce((acc, t) => acc + t.requests, 0)}
          hint="From /api/observability/teams"
        />
        <KpiCard
          label="Approaching Budget (≥80%)"
          value={activeBudget ? approachingBudget : "—"}
          hint="Active authenticated team"
        />
      </div>

      <section className="card">
        <div className="card-header">
          <div className="toolbar" style={{ width: "100%", justifyContent: "space-between" }}>
            <input
              type="search"
              placeholder="Search team name, slug, or ID..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
            />
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as "name" | "created")}
              style={{ width: 170 }}
            >
              <option value="name">Sort: Name (A–Z)</option>
              <option value="created">Sort: Created (Newest)</option>
            </select>
          </div>
        </div>

        {rows.length === 0 ? (
          <EmptyState
            title="No teams loaded yet"
            description="Create a team using POST /internal/teams or enter an existing team API key in the connection bar above to load its observed team metrics."
            action={
              <button type="button" className="btn btn-primary" onClick={() => setCreateOpen(true)}>
                + Create First Team
              </button>
            }
          />
        ) : (
          <>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Team</th>
                    <th>Status</th>
                    <th>Routing Policy</th>
                    <th>Budget</th>
                    <th>Spend</th>
                    <th>Requests</th>
                    <th>Created</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {pagedRows.map((row) => {
                    const isActiveTeam = activeUsage?.team_id === row.id;
                    return (
                      <tr key={row.id}>
                        <td>
                          <div style={{ fontWeight: 600 }}>{row.name}</div>
                          <div className="muted" style={{ fontSize: 11.5 }}>
                            <code>{row.id.slice(0, 13)}…</code>
                            {row.slug ? ` · ${row.slug}` : ""}
                          </div>
                        </td>
                        <td>
                          <Badge tone={row.status === "inactive" ? "err" : "ok"}>
                            {row.status ?? "active"}
                          </Badge>
                        </td>
                        <td>
                          {row.routing_policy ? (
                            <Badge tone="info">{row.routing_policy}</Badge>
                          ) : (
                            <span className="muted">default</span>
                          )}
                        </td>
                        <td>
                          {isActiveTeam && activeBudget
                            ? formatInr(activeBudget.budget_amount)
                            : "—"}
                        </td>
                        <td>
                          {row.observed_cost_inr != null
                            ? formatInr(row.observed_cost_inr)
                            : isActiveTeam && activeUsage
                              ? formatInr(activeUsage.total_spent_inr)
                              : "—"}
                        </td>
                        <td>{row.observed_requests ?? (isActiveTeam ? activeUsage?.total_requests : "—")}</td>
                        <td className="muted" style={{ fontSize: 12 }}>
                          {formatDate(row.created_at)}
                        </td>
                        <td>
                          <button type="button" className="btn btn-sm" onClick={() => void openDetails(row)}>
                            View
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="btn-row" style={{ marginTop: 12, justifyContent: "space-between" }}>
              <span className="muted" style={{ fontSize: 12 }}>
                Showing {pagedRows.length} of {rows.length} team(s)
              </span>
              <div className="btn-row">
                <button type="button" className="btn btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
                  Prev
                </button>
                <span style={{ fontSize: 12 }}>
                  Page {page} / {totalPages}
                </span>
                <button type="button" className="btn btn-sm" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>
                  Next
                </button>
              </div>
            </div>
          </>
        )}
      </section>

      <Dialog open={createOpen} title="Create Team" onClose={() => setCreateOpen(false)}>
        <form onSubmit={handleCreateTeam} style={{ display: "grid", gap: 12 }}>
          <label>
            Team Name *
            <input
              required
              minLength={2}
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="e.g. Support Platform"
            />
          </label>
          <label>
            Slug (optional, auto-generated if empty)
            <input
              value={newSlug}
              onChange={(e) => setNewSlug(e.target.value)}
              placeholder="support-platform"
            />
          </label>
          <label>
            Default Routing Policy (for model: auto)
            <select
              value={newPolicy}
              onChange={(e) => setNewPolicy(e.target.value as "" | RoutingStrategy)}
            >
              <option value="">Platform default</option>
              <option value="cheapest">cheapest</option>
              <option value="fastest">fastest</option>
              <option value="best_quality">best_quality</option>
            </select>
          </label>
          <label>
            <input
              type="checkbox"
              checked={issueKey}
              onChange={(e) => setIssueKey(e.target.checked)}
            />
            Generate initial API key (required below to apply initial budget/RPM)
          </label>
          {issueKey && (
            <div className="grid-2" style={{ gap: 10 }}>
              <label>
                Initial Key Name
                <input
                  value={keyName}
                  onChange={(e) => setKeyName(e.target.value)}
                  placeholder="default-key"
                />
              </label>
              <label>
                Initial RPM Limit (optional)
                <input
                  type="number"
                  min="1"
                  value={initialRpm}
                  onChange={(e) => setInitialRpm(e.target.value)}
                  placeholder="60"
                />
              </label>
              <label style={{ gridColumn: "1 / -1" }}>
                Initial Monthly Budget in INR (optional)
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={initialBudget}
                  onChange={(e) => setInitialBudget(e.target.value)}
                  placeholder="5000"
                />
              </label>
            </div>
          )}
          <div className="btn-row" style={{ justifyContent: "flex-end", marginTop: 4 }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Creating..." : "Create Team"}
            </button>
          </div>
        </form>
      </Dialog>

      <Dialog
        open={onceKey !== null}
        title="API Key Created — Copy Now"
        onClose={() => setOnceKey(null)}
      >
        {onceKey && (
          <div style={{ display: "grid", gap: 12 }}>
            <div className="banner banner-warn">
              <span>
                This plaintext API key is displayed <strong>only once</strong>. Store it securely — Tomato AI only persists a SHA-256 hash and cannot recover it later.
              </span>
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <code style={{ flex: 1, padding: "8px 10px", wordBreak: "break-all" }}>
                {onceKey.api_key}
              </code>
              <CopyButton text={onceKey.api_key} label="Copy Key" className="btn btn-primary btn-sm" />
            </div>
            <div className="muted" style={{ fontSize: 12 }}>
              Team ID: <code>{onceKey.team_id}</code> · Key Name: {onceKey.name} · Prefix: <code>{onceKey.key_prefix}</code>
            </div>
          </div>
        )}
      </Dialog>

      <Dialog
        open={selectedTeam !== null}
        title={selectedTeam ? `Team Details — ${selectedTeam.name}` : "Team Details"}
        onClose={() => setSelectedTeam(null)}
      >
        {selectedTeam && (
          <div style={{ display: "grid", gap: 12 }}>
            <div className="grid-2" style={{ gap: 10, fontSize: 13 }}>
              <div>
                <div className="muted">Team ID</div>
                <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <code style={{ wordBreak: "break-all" }}>{selectedTeam.id}</code>
                  <CopyButton text={selectedTeam.id} />
                </div>
              </div>
              <div>
                <div className="muted">Status</div>
                <Badge tone={selectedTeam.status === "inactive" ? "err" : "ok"}>
                  {selectedTeam.status ?? "active"}
                </Badge>
              </div>
              <div>
                <div className="muted">Routing Policy</div>
                <div>{selectedTeam.routing_policy ?? "platform default"}</div>
              </div>
              <div>
                <div className="muted">Created</div>
                <div>{formatDate(selectedTeam.created_at)}</div>
              </div>
            </div>

            {activeUsage?.team_id === selectedTeam.id && (
              <div style={{ padding: 12, background: "var(--bg-subtle)", borderRadius: 6, fontSize: 13 }}>
                <div>
                  <strong>Usage:</strong> {activeUsage.total_requests} reqs · {activeUsage.total_tokens.toLocaleString()} tokens · {formatInr(activeUsage.total_spent_inr)}
                </div>
                {activeBudget && (
                  <div style={{ marginTop: 4 }}>
                    <strong>Budget:</strong> {formatInr(activeBudget.budget_amount)} ({activeBudget.consumption_percent}% used)
                  </div>
                )}
              </div>
            )}

            <div>
              <strong style={{ fontSize: 13 }}>Recent Traces (this team)</strong>
              {detailLoading ? (
                <p className="muted">Loading traces...</p>
              ) : detailTraces.length === 0 ? (
                <p className="muted" style={{ margin: "4px 0 0", fontSize: 12.5 }}>
                  {activeUsage?.team_id === selectedTeam.id
                    ? "No traces recorded yet for this team."
                    : "Load an API key belonging to this team above to inspect its scoped traces."}
                </p>
              ) : (
                <div className="table-wrap" style={{ marginTop: 6 }}>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Request ID</th>
                        <th>Provider</th>
                        <th>Status</th>
                        <th>Cost</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detailTraces.map((tr) => (
                        <tr key={tr.id}>
                          <td><code>{tr.request_id}</code></td>
                          <td>{tr.actual_provider ?? "—"}</td>
                          <td><Badge tone={tr.status === "success" ? "ok" : "warn"}>{tr.status}</Badge></td>
                          <td>{formatInr(tr.cost_inr)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="btn-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="btn btn-sm" onClick={() => { setSelectedTeam(null); onNavigate("api-keys"); }}>
                Manage Keys
              </button>
              <button type="button" className="btn btn-sm" onClick={() => { setSelectedTeam(null); onNavigate("routing-policies"); }}>
                Routing Policy
              </button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
