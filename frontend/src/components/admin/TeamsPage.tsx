import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  createTeamApiKeyInternal,
  createTeamInternal,
  fetchAdminTeams,
  type AdminTeamSummary,
  type CreatedApiKeyRecord,
  type TeamRecord,
} from "../../services/controlPlaneApi";
import { saveTeamBudget, updateKeyRateLimit } from "../../services/gatewayApi";
import type { RoutingStrategy } from "../../types/gateway";
import {
  Badge,
  CopyButton,
  Dialog,
  EmptyState,
  KpiCard,
  ProgressBar,
  TableSkeleton,
  formatInr,
} from "../ui/Primitives";

interface Props {
  baseUrl: string;
  teamKeys: Record<string, string>;
  onTeamCreated: (team: TeamRecord) => void;
  onKeyCreated: (key: CreatedApiKeyRecord) => void;
  onSetTeamKey: (teamId: string, rawKey: string) => void;
  onOpenTeam: (teamId: string) => void;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function TeamsPage({
  baseUrl,
  teamKeys,
  onTeamCreated,
  onKeyCreated,
  onSetTeamKey,
  onOpenTeam,
  onError,
  onNotice,
}: Props) {
  const [loading, setLoading] = useState(false);
  const [teams, setTeams] = useState<AdminTeamSummary[]>([]);
  const [search, setSearch] = useState("");

  // Create team dialog
  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newSlug, setNewSlug] = useState("");
  const [newPolicy, setNewPolicy] = useState<"" | RoutingStrategy>("");
  const [issueKey, setIssueKey] = useState(true);
  const [keyName, setKeyName] = useState("primary-key");
  const [initialBudget, setInitialBudget] = useState("");
  const [initialRpm, setInitialRpm] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [onceKey, setOnceKey] = useState<CreatedApiKeyRecord | null>(null);

  const loadTeams = useCallback(async () => {
    setLoading(true);
    onError(null);
    try {
      const data = await fetchAdminTeams(baseUrl);
      setTeams(data.teams);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load teams.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, onError]);

  useEffect(() => {
    void loadTeams();
  }, [loadTeams]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return teams;
    return teams.filter(
      (t) =>
        t.name.toLowerCase().includes(q) ||
        t.slug.toLowerCase().includes(q) ||
        t.id.toLowerCase().includes(q)
    );
  }, [teams, search]);

  const totalKeys = teams.reduce((sum, t) => sum + t.active_key_count, 0);
  const totalRequests = teams.reduce((sum, t) => sum + t.total_requests, 0);
  const totalSpend = teams.reduce((sum, t) => sum + Number(t.total_spent_inr || 0), 0);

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
        onSetTeamKey(team.id, createdKey.api_key);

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
      setKeyName("primary-key");
      setInitialBudget("");
      setInitialRpm("");
      onNotice(`Team "${team.name}" created. Click its card to manage keys and chat.`);
      if (createdKey) setOnceKey(createdKey);
      await loadTeams();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to create team.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Teams &amp; Workspaces</h1>
          <p>Click any team card to open its isolated workspace with its own API keys, AI chat, budget, and logs.</p>
        </div>
        <div className="btn-row">
          <button type="button" className="btn" onClick={() => void loadTeams()} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          <button type="button" className="btn btn-primary" onClick={() => setCreateOpen(true)}>
            + Create Team
          </button>
        </div>
      </div>

      <div className="kpi-grid">
        <KpiCard label="Total Teams" value={teams.length} hint={`${teams.filter((t) => t.status === "active").length} active`} />
        <KpiCard label="Active API Keys" value={totalKeys} hint="Across all teams" />
        <KpiCard label="Total Requests" value={totalRequests.toLocaleString()} hint="Real usage records" />
        <KpiCard label="Total Spend (INR)" value={formatInr(totalSpend)} hint="Combined across teams" />
      </div>

      <div className="toolbar">
        <input
          type="search"
          placeholder="Search team name, slug, or ID..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {loading && teams.length === 0 ? (
        <div className="card"><TableSkeleton rows={4} /></div>
      ) : filtered.length === 0 ? (
        <div className="card">
          <EmptyState
            title={teams.length === 0 ? "No teams created yet" : "No matching teams"}
            description={
              teams.length === 0
                ? "Create your first team to generate API keys and open its isolated chat workspace."
                : "Try a different search query."
            }
            action={
              teams.length === 0 ? (
                <button type="button" className="btn btn-primary" onClick={() => setCreateOpen(true)}>
                  + Create First Team
                </button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div className="grid-3">
          {filtered.map((team) => {
            const hasSessionKey = Boolean(teamKeys[team.id]?.trim());
            const budgetPct = team.budget ? Number(team.budget.consumption_percent) : 0;
            return (
              <article
                key={team.id}
                className="card"
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 12,
                  cursor: "pointer",
                  transition: "border-color 0.15s ease, box-shadow 0.15s ease",
                }}
                onClick={() => onOpenTeam(team.id)}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                  <div style={{ minWidth: 0 }}>
                    <h2 className="card-title" style={{ fontSize: 15.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {team.name}
                    </h2>
                    <div className="muted" style={{ fontSize: 11.5 }}>
                      <code>{team.slug}</code>
                    </div>
                  </div>
                  <Badge tone={team.status === "active" ? "ok" : "err"}>{team.status}</Badge>
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, fontSize: 12.5 }}>
                  <div>
                    <div className="muted">Active Keys</div>
                    <strong>{team.active_key_count} / {team.api_key_count}</strong>
                  </div>
                  <div>
                    <div className="muted">Requests</div>
                    <strong>{team.total_requests}</strong>
                  </div>
                  <div>
                    <div className="muted">Total Spend</div>
                    <strong>{formatInr(team.total_spent_inr)}</strong>
                  </div>
                  <div>
                    <div className="muted">Routing</div>
                    <strong>{team.routing_policy ?? "default"}</strong>
                  </div>
                </div>

                {team.budget ? (
                  <div style={{ display: "grid", gap: 4 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11.5 }}>
                      <span className="muted">Budget: {formatInr(team.budget.budget_amount)}</span>
                      <strong>{team.budget.consumption_percent}%</strong>
                    </div>
                    <ProgressBar percent={budgetPct} />
                  </div>
                ) : (
                  <div className="muted" style={{ fontSize: 11.5 }}>No budget configured</div>
                )}

                <div
                  style={{
                    marginTop: "auto",
                    paddingTop: 10,
                    borderTop: "1px solid var(--border)",
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 8,
                  }}
                >
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    <Badge tone={hasSessionKey ? "ok" : "neutral"}>
                      {hasSessionKey ? "key loaded" : "no key loaded"}
                    </Badge>
                    {team.guardrail_events > 0 && (
                      <Badge tone="warn">{team.guardrail_events} audits</Badge>
                    )}
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenTeam(team.id);
                    }}
                  >
                    Open →
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <Dialog open={createOpen} title="Create Team" onClose={() => setCreateOpen(false)}>
        <form onSubmit={handleCreateTeam} style={{ display: "grid", gap: 12 }}>
          <label>
            Team Name *
            <input
              required
              minLength={2}
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="e.g. Support Team"
            />
          </label>
          <label>
            Slug (optional)
            <input
              value={newSlug}
              onChange={(e) => setNewSlug(e.target.value)}
              placeholder="support-team"
            />
          </label>
          <label>
            Default Routing Policy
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
            Generate initial API key (also pre-loads it in this team&apos;s chat)
          </label>
          {issueKey && (
            <div className="grid-2" style={{ gap: 10 }}>
              <label>
                Initial Key Name
                <input value={keyName} onChange={(e) => setKeyName(e.target.value)} placeholder="primary-key" />
              </label>
              <label>
                Initial RPM Limit (optional)
                <input type="number" min="1" value={initialRpm} onChange={(e) => setInitialRpm(e.target.value)} placeholder="60" />
              </label>
              <label style={{ gridColumn: "1 / -1" }}>
                Initial Monthly Budget INR (optional)
                <input type="number" step="0.01" min="0" value={initialBudget} onChange={(e) => setInitialBudget(e.target.value)} placeholder="5000" />
              </label>
            </div>
          )}
          <div className="btn-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>Cancel</button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Creating..." : "Create Team"}
            </button>
          </div>
        </form>
      </Dialog>

      <Dialog open={onceKey !== null} title="API Key Created — Copy Now" onClose={() => setOnceKey(null)}>
        {onceKey && (
          <div style={{ display: "grid", gap: 12 }}>
            <div className="banner banner-warn">
              <span>
                Shown <strong>only once</strong>. It has been pre-loaded in this team&apos;s in-memory chat slot for testing — copy and save it securely before refreshing!
              </span>
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <code style={{ flex: 1, padding: "8px 10px", wordBreak: "break-all" }}>{onceKey.api_key}</code>
              <CopyButton text={onceKey.api_key} label="Copy Key" className="btn btn-primary btn-sm" />
            </div>
            <div className="btn-row" style={{ justifyContent: "flex-end" }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => {
                  const tid = onceKey.team_id;
                  setOnceKey(null);
                  onOpenTeam(tid);
                }}
              >
                Open Team Workspace →
              </button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
