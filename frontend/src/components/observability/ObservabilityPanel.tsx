import React, { useCallback, useEffect, useState } from "react";
import {
  fetchCostMetrics,
  fetchLatency,
  fetchOverview,
  fetchProviders,
  fetchRequestSeries,
  fetchTeams,
  fetchTraceDetail,
  fetchTraces,
  fetchWorkerHealth,
  type CostMetricsResponse,
  type LatencyMetricsResponse,
  type ObservabilityOverview,
  type ProviderMetricsItem,
  type RequestTimeseriesResponse,
  type TeamMetricsItem,
  type TraceDetailResponse,
  type TraceListResponse,
  type WorkerHealthResponse,
} from "../../services/observabilityService";
import { Badge, Dialog, EmptyState, KpiCard, TableSkeleton, formatInr } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
}

export function ObservabilityPanel({ baseUrl, apiKey, onError }: Props) {
  const [hours, setHours] = useState(24);
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [loading, setLoading] = useState(false);

  const [overview, setOverview] = useState<ObservabilityOverview | null>(null);
  const [series, setSeries] = useState<RequestTimeseriesResponse | null>(null);
  const [latency, setLatency] = useState<LatencyMetricsResponse | null>(null);
  const [cost, setCost] = useState<CostMetricsResponse | null>(null);
  const [providers, setProviders] = useState<ProviderMetricsItem[]>([]);
  const [teams, setTeams] = useState<TeamMetricsItem[]>([]);
  const [workerHealth, setWorkerHealth] = useState<WorkerHealthResponse | null>(null);
  const [traces, setTraces] = useState<TraceListResponse | null>(null);
  const [selectedTrace, setSelectedTrace] = useState<TraceDetailResponse | null>(null);

  const [filterReqId, setFilterReqId] = useState("");
  const [filterProvider, setFilterProvider] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [tracePage, setTracePage] = useState(1);

  const loadAll = useCallback(async () => {
    if (!apiKey.trim()) return;
    setLoading(true);
    onError(null);
    try {
      const [ov, sr, lt, cs, pv, tm, wh, tr] = await Promise.all([
        fetchOverview(baseUrl, apiKey, hours),
        fetchRequestSeries(baseUrl, apiKey, hours),
        fetchLatency(baseUrl, apiKey, hours),
        fetchCostMetrics(baseUrl, apiKey, hours),
        fetchProviders(baseUrl, apiKey, hours),
        fetchTeams(baseUrl, apiKey, hours),
        fetchWorkerHealth(baseUrl, apiKey),
        fetchTraces(baseUrl, apiKey, {
          requestId: filterReqId,
          provider: filterProvider,
          status: filterStatus,
          page: tracePage,
          hours,
        }),
      ]);
      setOverview(ov);
      setSeries(sr);
      setLatency(lt);
      setCost(cs);
      setProviders(pv.providers);
      setTeams(tm.teams);
      setWorkerHealth(wh);
      setTraces(tr);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load observability data.");
    } finally {
      setLoading(false);
    }
  }, [apiKey, baseUrl, filterProvider, filterReqId, filterStatus, hours, onError, tracePage]);

  useEffect(() => {
    if (apiKey.trim()) void loadAll();
  }, [apiKey, loadAll]);

  useEffect(() => {
    if (!autoRefresh || !apiKey.trim()) return;
    const timer = window.setInterval(() => void loadAll(), 30_000);
    return () => window.clearInterval(timer);
  }, [apiKey, autoRefresh, loadAll]);

  async function inspectTrace(traceId: string) {
    try {
      const detail = await fetchTraceDetail(baseUrl, apiKey, traceId);
      setSelectedTrace(detail);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load trace details.");
    }
  }

  const maxBucket = series?.series.reduce((m, b) => Math.max(m, b.total), 0) || 1;

  if (!apiKey.trim()) {
    return (
      <div className="card">
        <EmptyState
          title="Team API key required for scoped observability"
          description="Enter a team API key in the top bar (or browse cross-team traces inside Guardrail Audit → Request Traces)."
        />
      </div>
    );
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
        <div className="toolbar">
          <select value={hours} onChange={(e) => setHours(Number(e.target.value))} style={{ width: 150 }}>
            <option value={1}>Last 1 hour</option>
            <option value={24}>Last 24 hours</option>
            <option value={168}>Last 7 days</option>
            <option value={720}>Last 30 days</option>
          </select>
          <button type="button" className="btn btn-primary" onClick={() => void loadAll()} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh Dashboard"}
          </button>
        </div>
        <label>
          <input type="checkbox" checked={autoRefresh} onChange={(e) => setAutoRefresh(e.target.checked)} />
          Auto-refresh (30s)
        </label>
      </div>

      {overview && (
        <div className="kpi-grid">
          <KpiCard label="Total Requests" value={overview.total_requests} hint={`${overview.successful_requests} succeeded`} />
          <KpiCard label="Error Rate" value={overview.error_rate_percent !== null ? `${overview.error_rate_percent}%` : "—"} hint={`${overview.failed_requests} failed`} />
          <KpiCard label="P50 / P95 Latency" value={`${overview.p50_latency_ms ?? "—"} / ${overview.p95_latency_ms ?? "—"} ms`} hint={latency?.avg_ttft_ms != null ? `TTFT avg: ${latency.avg_ttft_ms} ms` : "Linear percentile"} />
          <KpiCard label="Total Spend" value={formatInr(overview.total_cost_inr)} hint={`Cache hit: ${overview.cache_hit_rate_percent ?? 0}%`} />
        </div>
      )}

      {workerHealth && (
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Async Trace Pipeline &amp; Worker Health</h2>
            <Badge tone={workerHealth.status === "healthy" ? "ok" : "warn"}>{workerHealth.status}</Badge>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 16, fontSize: 13 }}>
            <span>Workers: <strong>{workerHealth.active_worker_count}</strong></span>
            <span>Stream Length: <strong>{workerHealth.stream_length}</strong></span>
            <span>Pending: <strong>{workerHealth.pending_messages}</strong></span>
            <span>DLQ: <strong>{workerHealth.dead_letter_count}</strong></span>
            <span>Published (API): <strong>{workerHealth.publisher.published_count}</strong></span>
            <span>Dropped: <strong>{workerHealth.publisher.dropped_count}</strong></span>
          </div>
        </section>
      )}

      {series && series.series.length > 0 && (
        <section className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">Request Volume</h2>
              <p className="card-subtitle">{series.requests_per_minute} req/min · {series.requests_per_hour} req/hr</p>
            </div>
          </div>
          <div className="bar-chart">
            {series.series.map((b) => (
              <div
                key={b.bucket}
                className="bar-col"
                title={`${b.bucket}: total=${b.total}, ok=${b.success}, fail=${b.failed}, blocked=${b.blocked}`}
                style={{
                  height: Math.max(6, Math.round((b.total / maxBucket) * 76)),
                  background: b.failed > 0 ? "var(--accent)" : "#2563eb",
                }}
              />
            ))}
          </div>
        </section>
      )}

      {cost && (
        <section className="card">
          <div style={{ display: "flex", flexWrap: "wrap", gap: 16, fontSize: 13 }}>
            <span><strong>Cost Ledger (INR):</strong> {formatInr(cost.total_cost_inr)}</span>
            <span>Eval Spend: <strong>{formatInr(cost.evaluation_cost_inr)}</strong></span>
            <span>Est. Cache Savings: <strong>{formatInr(cost.estimated_cache_savings_inr)}</strong></span>
          </div>
        </section>
      )}

      {providers.length > 0 && (
        <section className="card">
          <div className="card-header"><h2 className="card-title">Provider Analytics</h2></div>
          <div className="table-wrap">
            <table className="table table-compact">
              <thead><tr><th>Provider</th><th>Requests</th><th>Success %</th><th>P95 ms</th><th>Retries</th><th>Fallbacks</th><th>Cost</th></tr></thead>
              <tbody>
                {providers.map((p) => (
                  <tr key={p.provider}>
                    <td style={{ fontWeight: 600 }}>{p.provider}</td>
                    <td>{p.requests}</td>
                    <td>{p.success_rate_percent ?? "—"}%</td>
                    <td>{p.p95_latency_ms ?? "—"}</td>
                    <td>{p.retry_count}</td>
                    <td>{p.fallback_count}</td>
                    <td>{formatInr(p.total_cost_inr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {teams.length > 0 && (
        <section className="card">
          <div className="card-header"><h2 className="card-title">Team Analytics</h2></div>
          <div className="table-wrap">
            <table className="table table-compact">
              <thead><tr><th>Team</th><th>Requests</th><th>Error %</th><th>Cache Hit %</th><th>P95 ms</th><th>Tokens</th><th>Cost</th></tr></thead>
              <tbody>
                {teams.map((t) => (
                  <tr key={t.team_id}>
                    <td style={{ fontWeight: 600 }}>{t.team_name}</td>
                    <td>{t.requests}</td>
                    <td>{t.error_rate_percent ?? "—"}%</td>
                    <td>{t.cache_hit_rate_percent ?? "—"}%</td>
                    <td>{t.p95_latency_ms ?? "—"}</td>
                    <td>{t.total_tokens}</td>
                    <td>{formatInr(t.total_cost_inr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="card" style={{ display: "grid", gap: 12 }}>
        <div className="card-header">
          <h2 className="card-title">Trace Explorer</h2>
        </div>
        <div className="toolbar">
          <input type="text" placeholder="Request ID" value={filterReqId} onChange={(e) => setFilterReqId(e.target.value)} style={{ width: 180 }} />
          <input type="text" placeholder="Provider (gemini/groq/cache)" value={filterProvider} onChange={(e) => setFilterProvider(e.target.value)} style={{ width: 200 }} />
          <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)} style={{ width: 160 }}>
            <option value="">All statuses</option>
            <option value="success">success</option>
            <option value="error">error</option>
            <option value="blocked">blocked</option>
            <option value="rate_limited">rate_limited</option>
            <option value="budget_exceeded">budget_exceeded</option>
            <option value="timeout">timeout</option>
          </select>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => { setTracePage(1); void loadAll(); }}>
            Apply Filters
          </button>
        </div>

        {loading && !traces ? (
          <TableSkeleton rows={4} />
        ) : traces && traces.items.length === 0 ? (
          <EmptyState title="No traces found" description="No traces match your selected filters and time window." />
        ) : (
          traces && (
            <>
              <div className="table-wrap">
                <table className="table table-compact">
                  <thead>
                    <tr><th>Request ID</th><th>Provider</th><th>Model</th><th>Tok</th><th>Cost</th><th>ms</th><th>Cache</th><th>FB</th><th>Status</th><th></th></tr>
                  </thead>
                  <tbody>
                    {traces.items.map((t) => (
                      <tr key={t.id}>
                        <td><code title={t.request_id}>{t.request_id.slice(0, 12)}…</code></td>
                        <td>{t.actual_provider ?? "—"}</td>
                        <td style={{ maxWidth: 160, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          <code>{t.actual_model ?? t.requested_model}</code>
                        </td>
                        <td>{t.total_tokens ?? "—"}</td>
                        <td>{formatInr(t.cost_inr)}</td>
                        <td>{t.latency_ms.toFixed(0)}</td>
                        <td><Badge tone={t.cache_hit ? "ok" : "neutral"}>{t.cache_hit ? "HIT" : t.cache_status}</Badge></td>
                        <td>{t.fallback ? <Badge tone="warn">yes</Badge> : "no"}</td>
                        <td><Badge tone={t.status === "success" ? "ok" : t.status === "blocked" ? "err" : "warn"}>{t.status}</Badge></td>
                        <td>
                          <button type="button" className="btn btn-sm" onClick={() => void inspectTrace(t.trace_id)}>
                            Inspect
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="btn-row">
                <button type="button" className="btn btn-sm" disabled={tracePage <= 1} onClick={() => setTracePage((p) => Math.max(1, p - 1))}>Prev</button>
                <span style={{ fontSize: 12 }}>Page {traces.page} of {traces.total_pages} ({traces.total} total)</span>
                <button type="button" className="btn btn-sm" disabled={tracePage >= traces.total_pages} onClick={() => setTracePage((p) => p + 1)}>Next</button>
              </div>
            </>
          )
        )}
      </section>

      <Dialog
        open={selectedTrace !== null}
        title={selectedTrace ? `Trace Detail — ${selectedTrace.request_id}` : "Trace Detail"}
        onClose={() => setSelectedTrace(null)}
      >
        {selectedTrace && (
          <div style={{ display: "grid", gap: 12, fontSize: 13 }}>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              <Badge tone="neutral">{selectedTrace.request_type}</Badge>
              <Badge tone="info">strategy: {selectedTrace.routing_strategy ?? "—"}</Badge>
              <Badge tone={selectedTrace.status === "success" ? "ok" : "err"}>HTTP {selectedTrace.http_status_code}</Badge>
              <Badge tone="neutral">{selectedTrace.latency_ms.toFixed(0)} ms</Badge>
            </div>
            {selectedTrace.error_code && (
              <div className="banner banner-err">Error code: <code>{selectedTrace.error_code}</code></div>
            )}
            <div>
              <strong>Chronological Event Timeline</strong>
              <ol style={{ margin: "8px 0 0", paddingLeft: 18, display: "grid", gap: 6 }}>
                {selectedTrace.timeline.map((step, i) => (
                  <li key={i}>
                    <strong>{step.stage}:</strong> <span className="muted">{step.detail}</span>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
