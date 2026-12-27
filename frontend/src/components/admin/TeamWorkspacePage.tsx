import React, { useCallback, useEffect, useState } from "react";
import {
  createTeamApiKeyInternal,
  fetchAdminAudits,
  fetchAdminTeamDetail,
  fetchAdminTraces,
  revokeApiKeyInternal,
  updateTeamRoutingPolicyInternal,
  type AdminAuditItem,
  type AdminTeamDetail,
  type AdminTraceItem,
  type CreatedApiKeyRecord,
} from "../../services/controlPlaneApi";
import {
  saveTeamBudget,
  sendChatCompletion,
  streamChatCompletion,
  updateKeyRateLimit,
} from "../../services/gatewayApi";
import type { RoutingHeaders, RoutingStrategy } from "../../types/gateway";
import {
  Badge,
  CopyButton,
  Dialog,
  EmptyState,
  KpiCard,
  ProgressBar,
  TableSkeleton,
  formatDate,
  formatInr,
} from "../ui/Primitives";

type WorkspaceTab = "chat" | "keys" | "budget" | "logs";

interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  routing?: RoutingHeaders;
  error?: boolean;
}

interface Props {
  baseUrl: string;
  teamId: string;
  teamApiKey: string;
  onSetTeamKey: (teamId: string, rawKey: string) => void;
  onKeyCreated: (key: CreatedApiKeyRecord) => void;
  onBack: () => void;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function TeamWorkspacePage({
  baseUrl,
  teamId,
  teamApiKey,
  onSetTeamKey,
  onKeyCreated,
  onBack,
  onError,
  onNotice,
}: Props) {
  const [subTab, setSubTab] = useState<WorkspaceTab>("chat");
  const [loading, setLoading] = useState(false);
  const [detail, setDetail] = useState<AdminTeamDetail | null>(null);
  const [traces, setTraces] = useState<AdminTraceItem[]>([]);
  const [audits, setAudits] = useState<AdminAuditItem[]>([]);

  // Chat state (isolated strictly to this team!)
  const [model, setModel] = useState("auto");
  const [strategy, setStrategy] = useState<RoutingStrategy>("cheapest");
  const [stream, setStream] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [sending, setSending] = useState(false);
  const [turns, setTurns] = useState<ChatTurn[]>([]);

  // Key generation / revoke
  const [keyOpen, setKeyOpen] = useState(false);
  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyRole, setNewKeyRole] = useState<"platform_admin" | "admin" | "member" | "reader">("admin");
  const [onceKey, setOnceKey] = useState<CreatedApiKeyRecord | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<{ id: string; name: string; prefix: string } | null>(null);

  // Budget & routing edit
  const [budgetAmount, setBudgetAmount] = useState("");
  const [routingPolicy, setRoutingPolicy] = useState<"" | RoutingStrategy>("");
  const [rpmDrafts, setRpmDrafts] = useState<Record<string, string>>({});

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [det, tr, au] = await Promise.all([
        fetchAdminTeamDetail(baseUrl, teamId),
        fetchAdminTraces(baseUrl, { teamId, pageSize: 20 }),
        fetchAdminAudits(baseUrl, { teamId, pageSize: 20 }),
      ]);
      setDetail(det);
      setTraces(tr.items);
      setAudits(au.items);
      setRoutingPolicy(det.team.routing_policy ?? "");
      if (det.budget) setBudgetAmount(String(det.budget.budget_amount));
      const drafts: Record<string, string> = {};
      for (const k of det.api_keys) {
        drafts[k.id] = k.rpm_limit != null ? String(k.rpm_limit) : "";
      }
      setRpmDrafts(drafts);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load team workspace.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, teamId, onError]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleSendChat(e: React.FormEvent) {
    e.preventDefault();
    if (!teamApiKey.trim()) {
      onError(`Paste an active API key for "${detail?.team.name ?? "this team"}" (or generate one in the API Keys tab).`);
      return;
    }
    const text = prompt.trim();
    if (!text) return;

    onError(null);
    onNotice(null);
    setSending(true);
    const userTurn: ChatTurn = { id: `u_${Date.now()}`, role: "user", content: text };
    setTurns((prev) => [...prev, userTurn]);
    setPrompt("");

    const payload = {
      model,
      messages: [{ role: "user" as const, content: text }],
      stream,
    };
    const options = { baseUrl, apiKey: teamApiKey, strategy };

    try {
      if (stream) {
        const assistantId = `a_${Date.now()}`;
        setTurns((prev) => [...prev, { id: assistantId, role: "assistant", content: "" }]);
        const meta = await streamChatCompletion(payload, options, (deltaText) => {
          if (!deltaText) return;
          setTurns((prev) =>
            prev.map((t) => (t.id === assistantId ? { ...t, content: t.content + deltaText } : t))
          );
        });
        setTurns((prev) =>
          prev.map((t) => (t.id === assistantId ? { ...t, routing: meta } : t))
        );
      } else {
        const result = await sendChatCompletion(payload, options);
        setTurns((prev) => [
          ...prev,
          {
            id: `a_${Date.now()}`,
            role: "assistant",
            content: result.content,
            routing: result.routing,
          },
        ]);
      }
      setTimeout(() => void loadAll(), 1200);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Request failed.";
      setTurns((prev) => [
        ...prev,
        { id: `e_${Date.now()}`, role: "assistant", content: msg, error: true },
      ]);
      onError(msg);
      setTimeout(() => void loadAll(), 1000);
    } finally {
      setSending(false);
    }
  }

  async function handleGenerateKey(e: React.FormEvent) {
    e.preventDefault();
    if (!newKeyName.trim()) return;
    onError(null);
    onNotice(null);
    try {
      const created = await createTeamApiKeyInternal(baseUrl, teamId, {
        name: newKeyName.trim(),
        role: newKeyRole,
      });
      onKeyCreated(created);
      onSetTeamKey(teamId, created.api_key);
      setOnceKey(created);
      setKeyOpen(false);
      setNewKeyName("");
      onNotice(`Key "${created.name}" created and loaded into this team's chat.`);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to generate API key.");
    }
  }

  async function handleRevokeKey() {
    if (!revokeTarget) return;
    onError(null);
    onNotice(null);
    try {
      await revokeApiKeyInternal(baseUrl, revokeTarget.id);
      onNotice(`Revoked key "${revokeTarget.name}".`);
      setRevokeTarget(null);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to revoke API key.");
    }
  }

  async function handleSaveRpm(keyId: string) {
    if (!teamApiKey.trim()) {
      onError("Load an active API key for this team above to update RPM overrides.");
      return;
    }
    const raw = (rpmDrafts[keyId] ?? "").trim();
    const limit = raw === "" ? null : Number(raw);
    if (limit !== null && (!Number.isInteger(limit) || limit < 1)) {
      onError("RPM limit must be a positive integer (or blank for default).");
      return;
    }
    try {
      await updateKeyRateLimit(baseUrl, teamApiKey, keyId, limit);
      onNotice("RPM limit updated.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to update RPM limit.");
    }
  }

  async function handleSaveBudget(e: React.FormEvent) {
    e.preventDefault();
    if (!teamApiKey.trim()) {
      onError("Load an active API key for this team above to save its budget.");
      return;
    }
    const val = Number(budgetAmount);
    if (!Number.isFinite(val) || val < 0) {
      onError("Enter a valid non-negative INR budget.");
      return;
    }
    try {
      await saveTeamBudget(baseUrl, teamApiKey, {
        budget_amount: val,
        currency: "INR",
        budget_period: "monthly",
        alert_thresholds: [50, 80, 90, 100],
        hard_limit_enabled: true,
      });
      onNotice("Team budget saved.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to save budget.");
    }
  }

  async function handleSaveRoutingPolicy() {
    try {
      const updated = await updateTeamRoutingPolicyInternal(
        baseUrl,
        teamId,
        routingPolicy || null
      );
      onNotice(`Routing policy set to ${updated.routing_policy ?? "platform default"}.`);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to update routing policy.");
    }
  }

  if (loading && !detail) {
    return (
      <div className="card">
        <TableSkeleton rows={5} />
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="card">
        <EmptyState
          title="Team not found"
          description="This team ID could not be loaded from the backend."
          action={<button type="button" className="btn" onClick={onBack}>← Back to Teams</button>}
        />
      </div>
    );
  }

  const pct = detail.budget ? Number(detail.budget.consumption_percent) : 0;

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <button type="button" className="btn btn-sm" onClick={onBack} style={{ marginBottom: 8 }}>
            ← All Teams
          </button>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <h1>{detail.team.name}</h1>
            <Badge tone={detail.team.status === "active" ? "ok" : "err"}>{detail.team.status}</Badge>
            <Badge tone="info">routing: {detail.team.routing_policy ?? "default"}</Badge>
          </div>
          <p>
            Team ID: <code>{detail.team.id}</code> <CopyButton text={detail.team.id} label="Copy ID" />
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void loadAll()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {/* Per-team isolated in-memory API key slot */}
      <div className="card" style={{ padding: "12px 16px" }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "flex-end" }}>
          <label style={{ flex: 1, minWidth: 260 }}>
            Active API Key for {detail.team.name} (stored separately per team, in-memory only)
            <input
              type="password"
              value={teamApiKey}
              onChange={(e) => onSetTeamKey(teamId, e.target.value)}
              placeholder={`Paste a ${detail.team.name} key (tai_...)`}
              autoComplete="off"
            />
          </label>
          <Badge tone={teamApiKey.trim() ? "ok" : "neutral"}>
            {teamApiKey.trim() ? "Team key ready" : "No key loaded"}
          </Badge>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => setKeyOpen(true)}>
            + New Key
          </button>
        </div>
      </div>

      <div className="kpi-grid">
        <KpiCard label="Requests" value={detail.usage.total_requests} hint="Total logical requests" />
        <KpiCard label="Total Tokens" value={detail.usage.total_tokens.toLocaleString()} hint={`In: ${detail.usage.total_input_tokens} / Out: ${detail.usage.total_output_tokens}`} />
        <KpiCard label="Total Spend" value={formatInr(detail.usage.total_spent_inr)} />
        <KpiCard
          label="Budget Used"
          value={detail.budget ? `${detail.budget.consumption_percent}%` : "—"}
          hint={detail.budget ? `${formatInr(detail.budget.spent_amount)} / ${formatInr(detail.budget.budget_amount)}` : "No active budget"}
        />
      </div>

      <div className="btn-row" style={{ borderBottom: "1px solid var(--border)", paddingBottom: 10 }}>
        {(
          [
            ["chat", "AI Chat"],
            ["keys", `API Keys (${detail.api_keys.length})`],
            ["budget", "Budget & Policy"],
            ["logs", `Logs & Audits (${traces.length + audits.length})`],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={`btn btn-sm ${subTab === id ? "btn-primary" : ""}`}
            onClick={() => setSubTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {subTab === "chat" && (
        <section className="card" style={{ display: "grid", gap: 14 }}>
          <div style={{ display: "grid", gap: 10, maxHeight: 380, overflowY: "auto" }}>
            {turns.length === 0 ? (
              <EmptyState
                title={`Chat as ${detail.team.name}`}
                description="Every message uses this team's own API key, budget, RPM limit, guardrails, semantic cache, and trace stream."
              />
            ) : (
              turns.map((turn) => (
                <div
                  key={turn.id}
                  style={{
                    padding: "10px 12px",
                    borderRadius: 6,
                    background: turn.error
                      ? "var(--err-bg)"
                      : turn.role === "user"
                        ? "var(--info-bg)"
                        : "var(--bg-subtle)",
                    color: turn.error ? "var(--err-fg)" : "var(--text)",
                  }}
                >
                  <div style={{ fontSize: 11.5, fontWeight: 700, marginBottom: 4, display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                    <span>{turn.role === "user" ? detail.team.name : "Tomato Gateway"}</span>
                    {turn.routing?.provider && <Badge tone="neutral">{turn.routing.provider}/{turn.routing.model}</Badge>}
                    {turn.routing?.cacheStatus && (
                      <Badge tone={turn.routing.cacheStatus === "HIT" ? "ok" : turn.routing.cacheStatus === "BYPASS" ? "warn" : "neutral"}>
                        Cache: {turn.routing.cacheStatus}
                        {turn.routing.cacheSimilarity ? ` (${turn.routing.cacheSimilarity})` : ""}
                      </Badge>
                    )}
                    {turn.routing?.piiRedacted && <Badge tone="warn">PII redacted</Badge>}
                    {turn.routing?.fallbackUsed && <Badge tone="warn">fallback</Badge>}
                  </div>
                  <div style={{ whiteSpace: "pre-wrap", fontSize: 13 }}>{turn.content}</div>
                </div>
              ))
            )}
          </div>

          <form onSubmit={handleSendChat} style={{ display: "grid", gap: 10 }}>
            <div className="grid-2" style={{ gap: 10 }}>
              <label>
                Model
                <select value={model} onChange={(e) => setModel(e.target.value)}>
                  <option value="auto">auto</option>
                  <option value="gemini-3.5-flash-lite">gemini-3.5-flash-lite</option>
                  <option value="gpt-4o-mini">gpt-4o-mini</option>
                  <option value="gpt-4o">gpt-4o</option>
                </select>
              </label>
              <label>
                Strategy
                <select value={strategy} onChange={(e) => setStrategy(e.target.value as RoutingStrategy)}>
                  <option value="cheapest">cheapest</option>
                  <option value="fastest">fastest</option>
                  <option value="best_quality">best_quality</option>
                </select>
              </label>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
              <label>
                <input type="checkbox" checked={stream} onChange={(e) => setStream(e.target.checked)} />
                Stream (SSE)
              </label>
              <span className="muted" style={{ fontSize: 11.5 }}>
                SSE streaming supports semantic cache HITs (tool calls &amp; PII bypass).
              </span>
            </div>
            <textarea
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder={`Send a message as ${detail.team.name}...`}
            />
            <div className="btn-row">
              <button type="submit" className="btn btn-primary" disabled={sending}>
                {sending ? "Sending..." : "Send Message"}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setTurns([])}>Clear Chat</button>
            </div>
          </form>
        </section>
      )}

      {subTab === "keys" && (
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Masked API Keys for {detail.team.name}</h2>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => setKeyOpen(true)}>
              + Generate Key
            </button>
          </div>
          {detail.api_keys.length === 0 ? (
            <EmptyState title="No API keys yet" description="Generate a key to start sending requests for this team." />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>Name</th><th>Prefix</th><th>Role</th><th>Status</th><th>RPM Override</th><th>Last Used</th><th>Action</th></tr>
                </thead>
                <tbody>
                  {detail.api_keys.map((k) => (
                    <tr key={k.id}>
                      <td style={{ fontWeight: 600 }}>{k.name}</td>
                      <td><code>{k.key_prefix}••••••••</code></td>
                      <td><Badge tone="neutral">{k.role}</Badge></td>
                      <td><Badge tone={k.status === "active" ? "ok" : "err"}>{k.status}</Badge></td>
                      <td>
                        <div style={{ display: "flex", gap: 6, alignItems: "center", maxWidth: 150 }}>
                          <input
                            type="number"
                            min="1"
                            placeholder="default"
                            value={rpmDrafts[k.id] ?? ""}
                            onChange={(e) => setRpmDrafts((prev) => ({ ...prev, [k.id]: e.target.value }))}
                          />
                          <button type="button" className="btn btn-sm" onClick={() => void handleSaveRpm(k.id)}>Save</button>
                        </div>
                      </td>
                      <td className="muted" style={{ fontSize: 12 }}>{formatDate(k.last_used_at)}</td>
                      <td>
                        {k.status === "active" ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            onClick={() => setRevokeTarget({ id: k.id, name: k.name, prefix: k.key_prefix })}
                          >
                            Revoke
                          </button>
                        ) : (
                          <span className="muted" style={{ fontSize: 12 }}>Revoked</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {subTab === "budget" && (
        <div className="grid-2">
          <section className="card">
            <h2 className="card-title" style={{ marginBottom: 10 }}>Monthly INR Budget</h2>
            {detail.budget && (
              <div style={{ display: "grid", gap: 6, marginBottom: 14 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                  <span>{formatInr(detail.budget.spent_amount)} / {formatInr(detail.budget.budget_amount)}</span>
                  <strong>{detail.budget.consumption_percent}%</strong>
                </div>
                <ProgressBar percent={pct} />
              </div>
            )}
            <form onSubmit={handleSaveBudget} style={{ display: "grid", gap: 10 }}>
              <label>
                Budget Amount (INR)
                <input type="number" step="0.01" min="0" value={budgetAmount} onChange={(e) => setBudgetAmount(e.target.value)} placeholder="5000" />
              </label>
              <button type="submit" className="btn btn-primary btn-sm">Save Team Budget</button>
            </form>
          </section>
          <section className="card">
            <h2 className="card-title" style={{ marginBottom: 10 }}>Default Routing Policy</h2>
            <div style={{ display: "grid", gap: 10 }}>
              <label>
                Strategy for model: auto
                <select value={routingPolicy} onChange={(e) => setRoutingPolicy(e.target.value as "" | RoutingStrategy)}>
                  <option value="">Platform default</option>
                  <option value="cheapest">cheapest</option>
                  <option value="fastest">fastest</option>
                  <option value="best_quality">best_quality</option>
                </select>
              </label>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => void handleSaveRoutingPolicy()}>
                Save Routing Policy
              </button>
            </div>
          </section>
        </div>
      )}

      {subTab === "logs" && (
        <div style={{ display: "grid", gap: 16 }}>
          <section className="card">
            <h2 className="card-title" style={{ marginBottom: 10 }}>Team Traces ({traces.length})</h2>
            {traces.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>No traces recorded for this team yet.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Request ID</th><th>Provider / Model</th><th>Cache</th><th>Tokens</th><th>Cost</th><th>Latency</th><th>Status</th></tr></thead>
                  <tbody>
                    {traces.map((tr) => (
                      <tr key={tr.id}>
                        <td><code>{tr.request_id}</code></td>
                        <td>{tr.actual_provider ?? "—"} / <code>{tr.actual_model ?? tr.requested_model}</code></td>
                        <td><Badge tone={tr.cache_hit ? "ok" : "neutral"}>{tr.cache_status}</Badge></td>
                        <td>{tr.total_tokens ?? "—"}</td>
                        <td>{formatInr(tr.cost_inr)}</td>
                        <td>{tr.latency_ms.toFixed(0)} ms</td>
                        <td><Badge tone={tr.status === "success" ? "ok" : tr.status === "blocked" ? "err" : "warn"}>{tr.status}</Badge></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card">
            <h2 className="card-title" style={{ marginBottom: 10 }}>Team Guardrail Audits ({audits.length})</h2>
            {audits.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>No live guardrail triggers recorded for this team yet. Send a real chat message containing PII or a blocked topic.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Time</th><th>Request ID</th><th>Type</th><th>Action</th><th>Rule</th><th>Result</th></tr></thead>
                  <tbody>
                    {audits.map((a) => (
                      <tr key={a.id}>
                        <td className="muted" style={{ fontSize: 12 }}>{formatDate(a.created_at)}</td>
                        <td><code>{a.request_id}</code></td>
                        <td>{a.guardrail_type}</td>
                        <td><Badge tone={a.action === "block" ? "err" : "warn"}>{a.action}</Badge></td>
                        <td><code>{a.rule_identifier}</code></td>
                        <td>{a.detection_result}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      <Dialog open={keyOpen} title={`Generate API Key — ${detail.team.name}`} onClose={() => setKeyOpen(false)}>
        <form onSubmit={handleGenerateKey} style={{ display: "grid", gap: 12 }}>
          <label>
            Key Name *
            <input required value={newKeyName} onChange={(e) => setNewKeyName(e.target.value)} placeholder="app-key" />
          </label>
          <label>
            Role
            <select value={newKeyRole} onChange={(e) => setNewKeyRole(e.target.value as "platform_admin" | "admin" | "member" | "reader")}>
              <option value="admin">admin</option>
              <option value="member">member</option>
              <option value="reader">reader</option>
              <option value="platform_admin">platform_admin</option>
            </select>
          </label>
          <div className="btn-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setKeyOpen(false)}>Cancel</button>
            <button type="submit" className="btn btn-primary">Generate</button>
          </div>
        </form>
      </Dialog>

      <Dialog open={onceKey !== null} title="API Key Created — Copy Now" onClose={() => setOnceKey(null)}>
        {onceKey && (
          <div style={{ display: "grid", gap: 12 }}>
            <div className="banner banner-warn">
              <span>Shown <strong>only once</strong>. Already loaded into this team&apos;s chat slot (in memory only).</span>
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <code style={{ flex: 1, padding: "8px 10px", wordBreak: "break-all" }}>{onceKey.api_key}</code>
              <CopyButton text={onceKey.api_key} label="Copy Key" className="btn btn-primary btn-sm" />
            </div>
          </div>
        )}
      </Dialog>

      <Dialog open={revokeTarget !== null} title="Revoke API Key" onClose={() => setRevokeTarget(null)}>
        {revokeTarget && (
          <div style={{ display: "grid", gap: 12 }}>
            <p style={{ margin: 0 }}>Revoke <strong>{revokeTarget.name}</strong> (<code>{revokeTarget.prefix}••••••••</code>)?</p>
            <div className="btn-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="btn" onClick={() => setRevokeTarget(null)}>Cancel</button>
              <button type="button" className="btn btn-danger" onClick={() => void handleRevokeKey()}>Revoke</button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
