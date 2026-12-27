import { useCallback, useEffect, useState } from "react";
import { Badge, EmptyState } from "../ui/Primitives";

interface ABExperiment {
  id: string;
  team_id: string;
  name: string;
  variant_a_provider: string;
  variant_a_model: string;
  variant_b_provider: string;
  variant_b_model: string;
  traffic_split_percent: number;
  status: "active" | "paused" | "completed";
  created_at: string;
}

interface VariantMetrics {
  variant: "A" | "B";
  provider: string;
  model: string;
  requests: number;
  success_count: number;
  error_count: number;
  success_rate_percent: number | null;
  avg_latency_ms: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  avg_ttft_ms: number | null;
  total_tokens: number;
  avg_tokens: number | null;
  total_cost_inr: string;
  avg_cost_inr: string;
}

interface ABMetricsReport {
  experiment: {
    id: string;
    name: string;
    status: string;
    traffic_split_percent: number;
  };
  total_requests: number;
  variants: { A: VariantMetrics; B: VariantMetrics };
  leading_variant: "A" | "B" | null;
}

export function AbRoutingPanel({
  baseUrl,
  apiKey,
  onError,
  onNotice,
}: {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}) {
  const [experiments, setExperiments] = useState<ABExperiment[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [report, setReport] = useState<ABMetricsReport | null>(null);
  const [loading, setLoading] = useState(false);

  const [name, setName] = useState("Gemini vs Groq Split");
  const [aProvider, setAProvider] = useState("gemini");
  const [aModel, setAModel] = useState("gemini-3.5-flash-lite");
  const [bProvider, setBProvider] = useState("groq");
  const [bModel, setBModel] = useState("openai/gpt-oss-120b");
  const [splitPct, setSplitPct] = useState(50);

  const cleanBase = baseUrl.replace(/\/+$/, "");

  const loadExperiments = useCallback(async () => {
    if (!apiKey.trim()) return;
    setLoading(true);
    try {
      const res = await fetch(`${cleanBase}/api/ab/experiments`, {
        headers: { Authorization: `Bearer ${apiKey.trim()}` },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { experiments: ABExperiment[] };
      setExperiments(data.experiments);
      if (data.experiments.length > 0 && !selectedId) {
        setSelectedId(data.experiments[0].id);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load A/B experiments.");
    } finally {
      setLoading(false);
    }
  }, [cleanBase, apiKey, selectedId, onError]);

  const loadMetrics = useCallback(
    async (expId: string) => {
      if (!apiKey.trim()) return;
      try {
        const res = await fetch(`${cleanBase}/api/ab/experiments/${expId}/metrics`, {
          headers: { Authorization: `Bearer ${apiKey.trim()}` },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setReport((await res.json()) as ABMetricsReport);
      } catch (err) {
        onError(err instanceof Error ? err.message : "Failed to load A/B metrics.");
      }
    },
    [cleanBase, apiKey, onError]
  );

  useEffect(() => {
    void loadExperiments();
  }, [loadExperiments]);

  useEffect(() => {
    if (selectedId) void loadMetrics(selectedId);
  }, [selectedId, loadMetrics]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!apiKey.trim()) {
      onError("Enter a Team API Key (or click Demo Key) first.");
      return;
    }
    onError(null);
    onNotice(null);
    try {
      const res = await fetch(`${cleanBase}/api/ab/experiments`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey.trim()}`,
        },
        body: JSON.stringify({
          name,
          variant_a_provider: aProvider,
          variant_a_model: aModel,
          variant_b_provider: bProvider,
          variant_b_model: bModel,
          traffic_split_percent: splitPct,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const created = (await res.json()) as ABExperiment;
      onNotice(`Created A/B experiment "${created.name}" (${100 - splitPct}% A / ${splitPct}% B).`);
      setSelectedId(created.id);
      await loadExperiments();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to create experiment.");
    }
  }

  async function handleStatus(expId: string, nextStatus: "active" | "paused" | "completed") {
    try {
      const res = await fetch(`${cleanBase}/api/ab/experiments/${expId}/status`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey.trim()}`,
        },
        body: JSON.stringify({ status: nextStatus }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await loadExperiments();
      if (selectedId === expId) await loadMetrics(expId);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to update experiment status.");
    }
  }

  return (
    <div className="stack">
      <div className="page-header">
        <div>
          <h1>A/B Routing &amp; Online Metrics</h1>
          <p>Split live team traffic across two provider/model variants and compare success rate, latency, tokens, and cost.</p>
        </div>
        <button type="button" className="btn btn-sm" onClick={() => void loadExperiments()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {!apiKey.trim() && (
        <EmptyState
          title="Team API Key Required"
          description="Click Demo Key in the top bar (or paste a team tai_... key) to create A/B experiments and inspect online metrics."
        />
      )}

      {apiKey.trim() && (
        <>
          <form className="card stack" onSubmit={(e) => void handleCreate(e)}>
            <h3>Create A/B Experiment</h3>
            <div className="form-grid">
              <label>
                Experiment Name
                <input value={name} onChange={(e) => setName(e.target.value)} required />
              </label>
              <label>
                Traffic Split to Variant B: {splitPct}% (Variant A: {100 - splitPct}%)
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={splitPct}
                  onChange={(e) => setSplitPct(Number(e.target.value))}
                />
              </label>
              <label>
                Variant A Provider
                <input value={aProvider} onChange={(e) => setAProvider(e.target.value)} required />
              </label>
              <label>
                Variant A Model
                <input value={aModel} onChange={(e) => setAModel(e.target.value)} required />
              </label>
              <label>
                Variant B Provider
                <input value={bProvider} onChange={(e) => setBProvider(e.target.value)} required />
              </label>
              <label>
                Variant B Model
                <input value={bModel} onChange={(e) => setBModel(e.target.value)} required />
              </label>
            </div>
            <div>
              <button type="submit" className="btn btn-primary">
                Launch Experiment
              </button>
            </div>
          </form>

          <div className="card stack">
            <h3>Experiments</h3>
            {experiments.length === 0 ? (
              <p className="muted">No A/B experiments created for this team yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Variant A</th>
                      <th>Variant B</th>
                      <th>Split (A/B)</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {experiments.map((exp) => (
                      <tr key={exp.id}>
                        <td>{exp.name}</td>
                        <td>
                          <code>{exp.variant_a_provider}/{exp.variant_a_model}</code>
                        </td>
                        <td>
                          <code>{exp.variant_b_provider}/{exp.variant_b_model}</code>
                        </td>
                        <td>{100 - exp.traffic_split_percent}% / {exp.traffic_split_percent}%</td>
                        <td>
                          <Badge tone={exp.status === "active" ? "ok" : exp.status === "paused" ? "warn" : "neutral"}>
                            {exp.status}
                          </Badge>
                        </td>
                        <td style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                          <button type="button" className="btn btn-sm" onClick={() => setSelectedId(exp.id)}>
                            Metrics
                          </button>
                          {exp.status === "active" ? (
                            <button type="button" className="btn btn-sm" onClick={() => void handleStatus(exp.id, "paused")}>
                              Pause
                            </button>
                          ) : (
                            <button type="button" className="btn btn-sm" onClick={() => void handleStatus(exp.id, "active")}>
                              Resume
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {report && (
            <div className="card stack">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                <h3>Online Metrics: {report.experiment.name}</h3>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <Badge tone="neutral">{report.total_requests} requests</Badge>
                  {report.leading_variant && (
                    <Badge tone="ok">Leading: Variant {report.leading_variant}</Badge>
                  )}
                </div>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Variant</th>
                      <th>Provider / Model</th>
                      <th>Requests</th>
                      <th>Success %</th>
                      <th>Avg / P50 / P95 ms</th>
                      <th>Avg Tokens</th>
                      <th>Total / Avg Cost (INR)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(["A", "B"] as const).map((k) => {
                      const v = report.variants[k];
                      return (
                        <tr key={k}>
                          <td><strong>Variant {k}</strong></td>
                          <td><code>{v.provider}/{v.model}</code></td>
                          <td>{v.requests}</td>
                          <td>{v.success_rate_percent !== null ? `${v.success_rate_percent}%` : "—"}</td>
                          <td>
                            {v.avg_latency_ms ?? "—"} / {v.p50_latency_ms ?? "—"} / {v.p95_latency_ms ?? "—"}
                          </td>
                          <td>{v.avg_tokens ?? "—"}</td>
                          <td>₹{v.total_cost_inr} / ₹{v.avg_cost_inr}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="muted" style={{ fontSize: 12 }}>
                Every gateway response includes <code>X-Tomato-AB-Experiment</code> and <code>X-Tomato-AB-Variant</code>. Pass <code>X-Tomato-AB-Key</code> for sticky user routing.
              </p>
            </div>
          )}
        </>
      )}
    </div>
  );
}
