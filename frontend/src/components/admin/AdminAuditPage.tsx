import React, { useCallback, useEffect, useState } from "react";
import {
  fetchAdminAudits,
  fetchAdminTeams,
  fetchAdminTraces,
  type AdminAuditResponse,
  type AdminTeamSummary,
  type AdminTraceResponse,
} from "../../services/controlPlaneApi";
import { Badge, EmptyState, TableSkeleton, formatDate, formatInr } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  onOpenTeam: (teamId: string) => void;
  onError: (msg: string | null) => void;
}

export function AdminAuditPage({ baseUrl, onOpenTeam, onError }: Props) {
  const [view, setView] = useState<"guardrails" | "traces">("guardrails");
  const [teams, setTeams] = useState<AdminTeamSummary[]>([]);
  const [teamFilter, setTeamFilter] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);

  const [audits, setAudits] = useState<AdminAuditResponse | null>(null);
  const [traces, setTraces] = useState<AdminTraceResponse | null>(null);

  const loadTeams = useCallback(async () => {
    try {
      const res = await fetchAdminTeams(baseUrl);
      setTeams(res.teams);
    } catch {
      // ignore
    }
  }, [baseUrl]);

  const loadData = useCallback(async () => {
    setLoading(true);
    onError(null);
    try {
      if (view === "guardrails") {
        const res = await fetchAdminAudits(baseUrl, {
          teamId: teamFilter || undefined,
          page,
          pageSize: 15,
        });
        setAudits(res);
      } else {
        const res = await fetchAdminTraces(baseUrl, {
          teamId: teamFilter || undefined,
          page,
          pageSize: 15,
        });
        setTraces(res);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load admin logs.");
    } finally {
      setLoading(false);
    }
  }, [baseUrl, view, teamFilter, page, onError]);

  useEffect(() => {
    void loadTeams();
  }, [loadTeams]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Team-wise Logs &amp; Guardrail Audits</h1>
          <p>Inspect PII-free guardrail triggers and distributed request traces across every team.</p>
        </div>
        <button type="button" className="btn" onClick={() => void loadData()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      <section className="card">
        <div className="card-header">
          <div className="btn-row">
            <button
              type="button"
              className={`btn btn-sm ${view === "guardrails" ? "btn-primary" : ""}`}
              onClick={() => { setView("guardrails"); setPage(1); }}
            >
              Guardrail Audits
            </button>
            <button
              type="button"
              className={`btn btn-sm ${view === "traces" ? "btn-primary" : ""}`}
              onClick={() => { setView("traces"); setPage(1); }}
            >
              Request Traces
            </button>
          </div>
          <select
            value={teamFilter}
            onChange={(e) => { setTeamFilter(e.target.value); setPage(1); }}
            style={{ width: 220 }}
          >
            <option value="">All Teams</option>
            {teams.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </div>

        {loading ? (
          <TableSkeleton rows={5} />
        ) : view === "guardrails" ? (
          !audits || audits.items.length === 0 ? (
            <EmptyState
              title="No guardrail audit events found"
              description="Dry-run tests in the Guardrails tab do NOT create audit rows. Send a real chat request containing PII or a blocked topic (from a Team Workspace or Gateway Tester) to record an audit event."
            />
          ) : (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>Timestamp</th><th>Team</th><th>Request ID</th><th>Type</th><th>Action</th><th>Rule</th><th>Result</th></tr>
                  </thead>
                  <tbody>
                    {audits.items.map((row) => (
                      <tr key={row.id}>
                        <td className="muted" style={{ fontSize: 12 }}>{formatDate(row.created_at)}</td>
                        <td>
                          <button type="button" className="btn btn-sm" onClick={() => onOpenTeam(row.team_id)}>
                            {row.team_name}
                          </button>
                        </td>
                        <td><code>{row.request_id}</code></td>
                        <td>{row.guardrail_type}</td>
                        <td><Badge tone={row.action === "block" ? "err" : "warn"}>{row.action}</Badge></td>
                        <td><code>{row.rule_identifier}</code></td>
                        <td>{row.detection_result}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="btn-row" style={{ marginTop: 12 }}>
                <button type="button" className="btn btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</button>
                <span style={{ fontSize: 12 }}>Page {audits.page} of {audits.total_pages} ({audits.total} total)</span>
                <button type="button" className="btn btn-sm" disabled={page >= audits.total_pages} onClick={() => setPage((p) => p + 1)}>Next</button>
              </div>
            </>
          )
        ) : !traces || traces.items.length === 0 ? (
          <EmptyState
            title="No traces found"
            description="Send a request through any Team Workspace, Gateway Tester, or Refund Agent to generate Redis Streams traces."
          />
        ) : (
          <>
            <div className="table-wrap">
              <table className="table table-compact">
                <thead>
                  <tr><th>Time</th><th>Team</th><th>Request ID</th><th>Provider / Model</th><th>Cache</th><th>Tok</th><th>Cost</th><th>ms</th><th>Status</th></tr>
                </thead>
                <tbody>
                  {traces.items.map((row) => (
                    <tr key={row.id}>
                      <td className="muted" style={{ whiteSpace: "nowrap" }}>{new Date(row.created_at).toLocaleTimeString()}</td>
                      <td>
                        <button type="button" className="btn btn-sm" onClick={() => onOpenTeam(row.team_id)}>
                          {row.team_name}
                        </button>
                      </td>
                      <td><code title={row.request_id}>{row.request_id.slice(0, 14)}…</code></td>
                      <td style={{ maxWidth: 190, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={`${row.actual_provider ?? "—"} / ${row.actual_model ?? row.requested_model}`}>
                        {row.actual_provider ?? "—"} / <code>{row.actual_model ?? row.requested_model}</code>
                      </td>
                      <td><Badge tone={row.cache_hit ? "ok" : "neutral"}>{row.cache_status}</Badge></td>
                      <td>{row.total_tokens ?? "—"}</td>
                      <td style={{ whiteSpace: "nowrap" }}>{formatInr(row.cost_inr)}</td>
                      <td style={{ whiteSpace: "nowrap" }}>{row.latency_ms.toFixed(0)}</td>
                      <td><Badge tone={row.status === "success" ? "ok" : row.status === "blocked" ? "err" : "warn"}>{row.status}</Badge></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="btn-row" style={{ marginTop: 12 }}>
              <button type="button" className="btn btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</button>
              <span style={{ fontSize: 12 }}>Page {traces.page} of {traces.total_pages} ({traces.total} total)</span>
              <button type="button" className="btn btn-sm" disabled={page >= traces.total_pages} onClick={() => setPage((p) => p + 1)}>Next</button>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
