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
    if (!apiKey.trim()) {
      onError("Enter a team API key (tai_...) to load observability metrics.");
      return;
    }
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
    if (!autoRefresh || !apiKey.trim()) return;
    const timer = window.setInterval(() => {
      void loadAll();
    }, 30_000);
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

  return (
    <section style={{ display: "grid", gap: "1rem" }}>
      <div style={{ display: "flex", gap: "0.75rem", alignItems: "center", flexWrap: "wrap" }}>
        <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          <option value={1}>Last 1 hour</option>
          <option value={24}>Last 24 hours</option>
          <option value={168}>Last 7 days</option>
          <option value={720}>Last 30 days</option>
        </select>
        <button type="button" onClick={() => void loadAll()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh Dashboard"}
        </button>
        <label style={{ fontSize: "0.9rem" }}>
          <input
            type="checkbox"
            checked={autoRefresh}
            onChange={(e) => setAutoRefresh(e.target.checked)}
          />{" "}
          Auto-refresh (30s)
        </label>
      </div>

      {overview && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
            gap: "0.5rem",
          }}
        >
          {[
            ["Total Requests", String(overview.total_requests)],
            ["Successful", String(overview.successful_requests)],
            ["Error Rate", overview.error_rate_percent !== null ? `${overview.error_rate_percent}%` : "—"],
            ["P50 Latency", overview.p50_latency_ms !== null ? `${overview.p50_latency_ms} ms` : "—"],
            ["P95 Latency", overview.p95_latency_ms !== null ? `${overview.p95_latency_ms} ms` : "—"],
            ["Total Spend", `₹${overview.total_cost_inr}`],
            ["Total Tokens", overview.total_tokens !== null ? String(overview.total_tokens) : "—"],
            [
              "Cache Hit Rate",
              overview.cache_hit_rate_percent !== null ? `${overview.cache_hit_rate_percent}%` : "—",
            ],
          ].map(([label, val]) => (
            <div
              key={label}
              style={{ border: "1px solid #ddd", borderRadius: 6, padding: "0.6rem" }}
            >
              <div style={{ fontSize: "0.75rem", color: "#666" }}>{label}</div>
              <div style={{ fontSize: "1.15rem", fontWeight: 600 }}>{val}</div>
            </div>
          ))}
        </div>
      )}

      {workerHealth && (
        <div style={{ border: "1px solid #ddd", borderRadius: 6, padding: "0.75rem", fontSize: "0.85rem" }}>
          <strong>Trace Pipeline & Worker Health</strong> — Status:{" "}
          <strong style={{ color: workerHealth.status === "healthy" ? "#1e7e34" : "#b45309" }}>
            {workerHealth.status}
          </strong>{" "}
          | Workers: {workerHealth.active_worker_count} | Stream Length: {workerHealth.stream_length} | Pending:{" "}
          {workerHealth.pending_messages} | DLQ: {workerHealth.dead_letter_count} | Published (API):{" "}
          {workerHealth.publisher.published_count} | Dropped: {workerHealth.publisher.dropped_count}
        </div>
      )}

      {series && series.series.length > 0 && (
        <div style={{ border: "1px solid #ddd", borderRadius: 6, padding: "0.75rem" }}>
          <strong>Request Volume</strong>{" "}
          <span style={{ color: "#666", fontSize: "0.85rem" }}>
            ({series.requests_per_minute} req/min, {series.requests_per_hour} req/hr)
          </span>
          <div style={{ display: "flex", gap: 4, alignItems: "flex-end", height: 70, marginTop: 8, overflowX: "auto" }}>
            {series.series.map((b) => (
              <div
                key={b.bucket}
                title={`${b.bucket}: total=${b.total}, ok=${b.success}, fail=${b.failed}, blocked=${b.blocked}`}
                style={{
                  minWidth: 14,
                  height: Math.max(4, Math.round((b.total / maxBucket) * 60)),
                  background: b.failed > 0 ? "#c0392b" : "#2563eb",
                  borderRadius: "2px 2px 0 0",
                }}
              />
            ))}
          </div>
        </div>
      )}

      {latency && (
        <div style={{ border: "1px solid #ddd", borderRadius: 6, padding: "0.75rem", fontSize: "0.85rem" }}>
          <strong>Latency Percentiles</strong> ({latency.observation_count} observations): Avg{" "}
          {latency.avg_latency_ms ?? "—"} ms | P50 {latency.p50_latency_ms ?? "—"} ms | P95{" "}
          {latency.p95_latency_ms ?? "—"} ms | P99 {latency.p99_latency_ms ?? "—"} ms
          {latency.avg_ttft_ms !== null && (
            <> | Stream TTFT avg {latency.avg_ttft_ms} ms (P95 {latency.p95_ttft_ms ?? "—"} ms)</>
          )}
        </div>
      )}

      {cost && (
        <div style={{ border: "1px solid #ddd", borderRadius: 6, padding: "0.75rem", fontSize: "0.85rem" }}>
          <strong>Cost Analytics (INR — Phase 3 Ledger)</strong>: Total ₹{cost.total_cost_inr} | Eval Spend ₹
          {cost.evaluation_cost_inr} | Estimated Cache Savings ₹{cost.estimated_cache_savings_inr}
        </div>
      )}

      {providers.length > 0 && (
        <div>
          <strong>Provider Analytics</strong>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem", marginTop: 4 }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
                <th>Provider</th>
                <th>Requests</th>
                <th>Success %</th>
                <th>P95 ms</th>
                <th>Retries</th>
                <th>Fallbacks</th>
                <th>Cost (INR)</th>
              </tr>
            </thead>
            <tbody>
              {providers.map((p) => (
                <tr key={p.provider} style={{ borderBottom: "1px solid #eee" }}>
                  <td>{p.provider}</td>
                  <td>{p.requests}</td>
                  <td>{p.success_rate_percent ?? "—"}%</td>
                  <td>{p.p95_latency_ms ?? "—"}</td>
                  <td>{p.retry_count}</td>
                  <td>{p.fallback_count}</td>
                  <td>₹{p.total_cost_inr}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {teams.length > 0 && (
        <div>
          <strong>Team Analytics</strong>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem", marginTop: 4 }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
                <th>Team</th>
                <th>Requests</th>
                <th>Error %</th>
                <th>Cache Hit %</th>
                <th>P95 ms</th>
                <th>Tokens</th>
                <th>Cost (INR)</th>
              </tr>
            </thead>
            <tbody>
              {teams.map((t) => (
                <tr key={t.team_id} style={{ borderBottom: "1px solid #eee" }}>
                  <td>{t.team_name}</td>
                  <td>{t.requests}</td>
                  <td>{t.error_rate_percent ?? "—"}%</td>
                  <td>{t.cache_hit_rate_percent ?? "—"}%</td>
                  <td>{t.p95_latency_ms ?? "—"}</td>
                  <td>{t.total_tokens}</td>
                  <td>₹{t.total_cost_inr}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div style={{ display: "grid", gap: "0.5rem" }}>
        <strong>Trace Explorer</strong>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <input
            placeholder="Request ID"
            value={filterReqId}
            onChange={(e) => setFilterReqId(e.target.value)}
          />
          <input
            placeholder="Provider (gemini/groq/cache)"
            value={filterProvider}
            onChange={(e) => setFilterProvider(e.target.value)}
          />
          <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
            <option value="">All statuses</option>
            <option value="success">success</option>
            <option value="error">error</option>
            <option value="blocked">blocked</option>
            <option value="rate_limited">rate_limited</option>
            <option value="budget_exceeded">budget_exceeded</option>
            <option value="timeout">timeout</option>
          </select>
          <button type="button" onClick={() => void loadAll()}>
            Apply Filters
          </button>
        </div>

        {traces && traces.items.length === 0 && <p>No traces found for the selected window.</p>}
        {traces && traces.items.length > 0 && (
          <>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.8rem" }}>
              <thead>
                <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
                  <th>Request ID</th>
                  <th>Provider</th>
                  <th>Model</th>
                  <th>Tokens</th>
                  <th>Cost</th>
                  <th>Latency</th>
                  <th>Cache</th>
                  <th>Fallback</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {traces.items.map((t) => (
                  <tr key={t.id} style={{ borderBottom: "1px solid #eee" }}>
                    <td><code>{t.request_id.slice(0, 14)}</code></td>
                    <td>{t.actual_provider ?? "—"}</td>
                    <td>{t.actual_model ?? t.requested_model}</td>
                    <td>{t.total_tokens ?? "—"}</td>
                    <td>{t.cost_inr !== null ? `₹${t.cost_inr}` : "—"}</td>
                    <td>{t.latency_ms} ms</td>
                    <td>{t.cache_hit ? "HIT" : t.cache_status}</td>
                    <td>{t.fallback ? "yes" : "no"}</td>
                    <td>{t.status}</td>
                    <td>
                      <button type="button" onClick={() => void inspectTrace(t.trace_id)}>
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
              <button
                type="button"
                disabled={tracePage <= 1}
                onClick={() => setTracePage((p) => Math.max(1, p - 1))}
              >
                Prev
              </button>
              <span>
                Page {traces.page} of {traces.total_pages} ({traces.total} total)
              </span>
              <button
                type="button"
                disabled={tracePage >= traces.total_pages}
                onClick={() => setTracePage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          </>
        )}
      </div>

      {selectedTrace && (
        <div style={{ border: "1px solid #999", borderRadius: 6, padding: "0.75rem", fontSize: "0.85rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between" }}>
            <strong>Trace Detail: <code>{selectedTrace.trace_id}</code></strong>
            <button type="button" onClick={() => setSelectedTrace(null)}>Close</button>
          </div>
          <p style={{ margin: "0.4rem 0" }}>
            Type: {selectedTrace.request_type} | Strategy: {selectedTrace.routing_strategy ?? "—"} | HTTP{" "}
            {selectedTrace.http_status_code} | Latency: {selectedTrace.latency_ms} ms
            {selectedTrace.error_code ? ` | Error: ${selectedTrace.error_code}` : ""}
          </p>
          <strong>Actual Event Timeline</strong>
          <ul style={{ margin: "0.4rem 0", paddingLeft: "1.25rem" }}>
            {selectedTrace.timeline.map((step, i) => (
              <li key={i}>
                <strong>{step.stage}</strong>: {step.detail}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
