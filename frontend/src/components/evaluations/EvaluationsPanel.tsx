import React, { useState } from "react";
import {
  cancelEvalRun,
  createDataset,
  createEvalRun,
  exportDatasetText,
  fetchDatasets,
  fetchEvalReport,
  fetchEvalResults,
  fetchEvalRuns,
  fetchPrompts,
  fetchPromptVersions,
  importDatasetCases,
} from "../../services/gatewayApi";
import type {
  DatasetItem,
  EvalReportResponse,
  EvalResultsResponse,
  EvalRunItem,
  PromptItem,
  PromptVersionItem,
} from "../../types/gateway";

interface Props {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

const SAMPLE_JSONL = [
  '{"input":{"question":"What is 2+2?"},"expected_output":"4","expected_keywords":["4"]}',
  '{"input":{"question":"Capital of India?"},"expected_output":"New Delhi","expected_keywords":["New Delhi"]}',
].join("\n");

const SAMPLE_JSON_ARRAY = JSON.stringify(
  [
    { input: { question: "What is 2+2?" }, expected_output: "4", expected_keywords: ["4"] },
    {
      input: { question: "Capital of India?" },
      expected_output: "New Delhi",
      expected_keywords: ["New Delhi"],
    },
  ],
  null,
  2
);

function detectImportFormat(text: string): "json" | "jsonl" | null {
  const trimmed = text.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith("[")) return "json";
  const nonEmptyLines = trimmed.split(/\r?\n/).filter((line) => line.trim().length > 0);
  if (nonEmptyLines.length > 1 && nonEmptyLines.every((line) => line.trim().startsWith("{"))) {
    return "jsonl";
  }
  if (trimmed.startsWith("{")) {
    try {
      JSON.parse(trimmed);
      return "json";
    } catch {
      return "jsonl";
    }
  }
  return null;
}

export function EvaluationsPanel({ baseUrl, apiKey, onError, onNotice }: Props) {
  const [datasets, setDatasets] = useState<DatasetItem[]>([]);
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [versions, setVersions] = useState<PromptVersionItem[]>([]);
  const [runs, setRuns] = useState<EvalRunItem[]>([]);
  const [report, setReport] = useState<EvalReportResponse | null>(null);
  const [results, setResults] = useState<EvalResultsResponse | null>(null);

  const [dsName, setDsName] = useState("");
  const [importDsId, setImportDsId] = useState("");
  const [importFmt, setImportFmt] = useState<"json" | "jsonl">("jsonl");
  const [importContent, setImportContent] = useState(SAMPLE_JSONL);
  const [exportedText, setExportedText] = useState("");

  const [runName, setRunName] = useState("Prompt & Model Comparison");
  const [runDsId, setRunDsId] = useState("");
  const [runPromptId, setRunPromptId] = useState("");
  const [selectedVersionIds, setSelectedVersionIds] = useState<string[]>([]);
  const [modelsText, setModelsText] = useState("gemini-3.5-flash-lite");
  const [scorersText, setScorersText] = useState("exact_match,contains_match");
  const [concurrency, setConcurrency] = useState("2");
  const [spendLimit, setSpendLimit] = useState("10.00");

  function ensureKey(): boolean {
    if (!apiKey.trim()) {
      onError("Enter a team API key (tai_...).");
      return false;
    }
    return true;
  }

  async function loadAll() {
    if (!ensureKey()) return;
    onError(null);
    try {
      const [dsRes, prRes, runRes] = await Promise.all([
        fetchDatasets(baseUrl, apiKey),
        fetchPrompts(baseUrl, apiKey),
        fetchEvalRuns(baseUrl, apiKey),
      ]);
      setDatasets(dsRes.items);
      setPrompts(prRes.items);
      setRuns(runRes.items);
      if (dsRes.items[0] && !importDsId) setImportDsId(dsRes.items[0].id);
      if (dsRes.items[0] && !runDsId) setRunDsId(dsRes.items[0].id);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load evaluation data.");
    }
  }

  async function handlePromptChange(promptId: string) {
    setRunPromptId(promptId);
    setSelectedVersionIds([]);
    if (!promptId || !ensureKey()) return;
    try {
      const vlist = await fetchPromptVersions(baseUrl, apiKey, promptId);
      setVersions(vlist);
      setSelectedVersionIds(vlist.map((v) => v.id));
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load prompt versions.");
    }
  }

  async function handleCreateDataset(e: React.FormEvent) {
    e.preventDefault();
    if (!ensureKey() || !dsName.trim()) return;
    try {
      const ds = await createDataset(baseUrl, apiKey, { name: dsName });
      setDsName("");
      setImportDsId(ds.id);
      setRunDsId(ds.id);
      onNotice(`Created dataset '${ds.name}'.`);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Dataset creation failed.");
    }
  }

  async function handleImport(e: React.FormEvent) {
    e.preventDefault();
    onError(null);
    if (!ensureKey()) return;
    if (!importDsId) {
      onError("Please select a target dataset before importing cases.");
      return;
    }
    if (!importContent.trim()) {
      onError("Paste at least one test case in JSON array or JSONL format.");
      return;
    }

    const detected = detectImportFormat(importContent);
    let effectiveFmt = importFmt;
    if (detected && detected !== importFmt) {
      effectiveFmt = detected;
      setImportFmt(detected);
    }

    // Client-side validation for crystal-clear errors before hitting the backend
    if (effectiveFmt === "json") {
      try {
        const parsed = JSON.parse(importContent);
        if (!Array.isArray(parsed) && typeof parsed !== "object") {
          onError("JSON import must be a JSON array ([{...}, {...}]) or select JSONL for one object per line.");
          return;
        }
      } catch (parseErr) {
        onError(
          `Invalid JSON syntax (${parseErr instanceof Error ? parseErr.message : "parse error"}). ` +
            "For multiple objects on separate lines, switch the format dropdown to JSONL."
        );
        return;
      }
    }

    try {
      const res = await importDatasetCases(baseUrl, apiKey, importDsId, effectiveFmt, importContent);
      const autoNote =
        detected && detected !== importFmt
          ? ` (auto-detected ${effectiveFmt.toUpperCase()} format)`
          : "";
      onNotice(
        `Imported ${res.imported_count} case(s)${autoNote}. Dataset v${res.dataset_version} (${res.total_case_count} total).`
      );
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Dataset import failed.");
    }
  }

  async function handleExport(dsId: string) {
    if (!ensureKey()) return;
    try {
      const txt = await exportDatasetText(baseUrl, apiKey, dsId, "json");
      setExportedText(txt);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Export failed.");
    }
  }

  async function handleStartRun(e: React.FormEvent) {
    e.preventDefault();
    if (!ensureKey() || !runDsId || !runPromptId || selectedVersionIds.length === 0) {
      onError("Select dataset, prompt, and at least one version.");
      return;
    }
    try {
      const run = await createEvalRun(baseUrl, apiKey, {
        name: runName,
        dataset_id: runDsId,
        prompt_id: runPromptId,
        prompt_version_ids: selectedVersionIds,
        models: modelsText.split(",").map((m) => m.trim()).filter(Boolean),
        scorers: scorersText.split(",").map((s) => s.trim()).filter(Boolean),
        max_concurrency: Number(concurrency) || 2,
        spending_limit_inr: Number(spendLimit) || 10,
      });
      onNotice(`Started evaluation run '${run.run_name}' (${run.status}).`);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to start evaluation run.");
    }
  }

  async function handleViewReport(runId: string) {
    if (!ensureKey()) return;
    try {
      const [rep, res] = await Promise.all([
        fetchEvalReport(baseUrl, apiKey, runId),
        fetchEvalResults(baseUrl, apiKey, runId),
      ]);
      setReport(rep);
      setResults(res);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load report.");
    }
  }

  async function handleCancel(runId: string) {
    if (!ensureKey()) return;
    try {
      await cancelEvalRun(baseUrl, apiKey, runId);
      onNotice("Cancellation requested.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Cancel failed.");
    }
  }

  return (
    <section style={{ display: "grid", gap: "1rem" }}>
      <button type="button" onClick={() => void loadAll()} style={{ width: "fit-content" }}>
        Refresh Datasets & Evaluations
      </button>

      <div style={{ border: "1px solid #ddd", padding: "0.75rem", display: "grid", gap: "0.5rem" }}>
        <strong>Datasets (Create / Import JSON or JSONL / Export)</strong>
        <form onSubmit={(e) => void handleCreateDataset(e)} style={{ display: "flex", gap: "0.5rem" }}>
          <input
            placeholder="New dataset name"
            value={dsName}
            onChange={(e) => setDsName(e.target.value)}
            required
          />
          <button type="submit">Create Dataset</button>
        </form>
        <form onSubmit={(e) => void handleImport(e)} style={{ display: "grid", gap: "0.5rem" }}>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <select value={importDsId} onChange={(e) => setImportDsId(e.target.value)}>
              <option value="">Select dataset...</option>
              {datasets.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} (v{d.dataset_version}, {d.case_count} cases)
                </option>
              ))}
            </select>
            <select
              value={importFmt}
              onChange={(e) => setImportFmt(e.target.value as "json" | "jsonl")}
            >
              <option value="jsonl">JSONL (one object per line)</option>
              <option value="json">JSON (array [...])</option>
            </select>
            <button
              type="button"
              onClick={() => {
                setImportFmt("jsonl");
                setImportContent(SAMPLE_JSONL);
              }}
            >
              Load JSONL Sample
            </button>
            <button
              type="button"
              onClick={() => {
                setImportFmt("json");
                setImportContent(SAMPLE_JSON_ARRAY);
              }}
            >
              Load JSON Sample
            </button>
            {importDsId && (
              <button type="button" onClick={() => void handleExport(importDsId)}>
                Export JSON
              </button>
            )}
          </div>
          <small style={{ color: "var(--text-subtle)" }}>
            Tip: <strong>JSONL</strong> accepts one JSON object per line. <strong>JSON</strong> requires an array <code>[&#123;...&#125;, &#123;...&#125;]</code>. Format is auto-detected on import.
          </small>
          <textarea
            rows={3}
            value={importContent}
            onChange={(e) => setImportContent(e.target.value)}
            style={{ width: "100%", fontFamily: "monospace" }}
          />
          <button type="submit" style={{ width: "fit-content" }}>
            Import Cases
          </button>
        </form>
        {exportedText && (
          <pre style={{ background: "#f7f7f7", padding: "0.5rem", maxHeight: 160, overflow: "auto" }}>
            {exportedText}
          </pre>
        )}
      </div>

      <form
        onSubmit={(e) => void handleStartRun(e)}
        style={{ border: "1px solid #ddd", padding: "0.75rem", display: "grid", gap: "0.5rem" }}
      >
        <strong>Run Evaluation (via Central Gateway)</strong>
        <input value={runName} onChange={(e) => setRunName(e.target.value)} placeholder="Run name" />
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.5rem" }}>
          <select value={runDsId} onChange={(e) => setRunDsId(e.target.value)}>
            <option value="">Select dataset...</option>
            {datasets.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.case_count} cases)
              </option>
            ))}
          </select>
          <select value={runPromptId} onChange={(e) => void handlePromptChange(e.target.value)}>
            <option value="">Select prompt...</option>
            {prompts.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        {versions.length > 0 && (
          <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap" }}>
            {versions.map((v) => (
              <label key={v.id}>
                <input
                  type="checkbox"
                  checked={selectedVersionIds.includes(v.id)}
                  onChange={(e) =>
                    setSelectedVersionIds((prev) =>
                      e.target.checked ? [...prev, v.id] : prev.filter((id) => id !== v.id)
                    )
                  }
                />{" "}
                v{v.version_number} ({v.status})
              </label>
            ))}
          </div>
        )}
        <div style={{ display: "grid", gridTemplateColumns: "2fr 2fr 1fr 1fr", gap: "0.5rem" }}>
          <input
            value={modelsText}
            onChange={(e) => setModelsText(e.target.value)}
            placeholder="Models (comma-separated)"
          />
          <input
            value={scorersText}
            onChange={(e) => setScorersText(e.target.value)}
            placeholder="Scorers"
          />
          <input
            type="number"
            min={1}
            max={32}
            value={concurrency}
            onChange={(e) => setConcurrency(e.target.value)}
            placeholder="Concurrency"
          />
          <input
            value={spendLimit}
            onChange={(e) => setSpendLimit(e.target.value)}
            placeholder="Cap INR"
          />
        </div>
        <button type="submit" style={{ width: "fit-content" }}>
          Start Evaluation Run
        </button>
      </form>

      {runs.length > 0 && (
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
          <thead>
            <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
              <th>Run</th>
              <th>Status</th>
              <th>Progress</th>
              <th>Failed</th>
              <th>Cost (INR)</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} style={{ borderBottom: "1px solid #eee" }}>
                <td>{r.run_name}</td>
                <td>{r.status}</td>
                <td>
                  {r.completed_cases}/{r.total_cases} ({r.progress_percentage}%)
                </td>
                <td>{r.failed_cases}</td>
                <td>₹{r.total_cost_inr}</td>
                <td style={{ display: "flex", gap: "0.25rem" }}>
                  <button type="button" onClick={() => void handleViewReport(r.id)}>
                    Report
                  </button>
                  {(r.status === "queued" || r.status === "running") && (
                    <button type="button" onClick={() => void handleCancel(r.id)}>
                      Cancel
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {report && (
        <div style={{ border: "1px solid #ccc", padding: "1rem", display: "grid", gap: "0.75rem" }}>
          <h3 style={{ margin: 0 }}>Report: {report.run.run_name}</h3>
          <p style={{ margin: 0, color: "#555", fontSize: "0.85rem" }}>
            Highest Accuracy: <strong>{report.winners.highest_accuracy ?? "—"}</strong> | Lowest
            Latency: <strong>{report.winners.lowest_latency ?? "—"}</strong> | Lowest Cost:{" "}
            <strong>{report.winners.lowest_cost ?? "—"}</strong> | Best Overall:{" "}
            <strong>{report.winners.best_overall ?? "—"}</strong>
          </p>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
                <th>Configuration</th>
                <th>Quality</th>
                <th>Exact</th>
                <th>Contains</th>
                <th>Avg / P95 ms</th>
                <th>Tokens</th>
                <th>Cost (INR)</th>
                <th>Fail %</th>
              </tr>
            </thead>
            <tbody>
              {report.configurations.map((c) => (
                <tr key={c.label} style={{ borderBottom: "1px solid #eee" }}>
                  <td>{c.label}</td>
                  <td>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
                      <span>{c.quality_score ?? "—"}</span>
                      {c.quality_score !== null && (
                        <span
                          style={{
                            display: "inline-block",
                            height: 8,
                            width: Math.max(4, Math.round(c.quality_score * 60)),
                            background: "#2d7d46",
                            borderRadius: 3,
                          }}
                        />
                      )}
                    </div>
                  </td>
                  <td>{c.exact_match_accuracy ?? "—"}</td>
                  <td>{c.contains_match_score ?? "—"}</td>
                  <td>
                    {c.avg_latency_ms ?? "—"} / {c.p95_latency_ms ?? "—"}
                  </td>
                  <td>{c.total_tokens ?? "—"}</td>
                  <td>₹{c.total_cost_inr}</td>
                  <td>{c.failure_rate_percent ?? "—"}%</td>
                </tr>
              ))}
            </tbody>
          </table>

          {results && results.items.length > 0 && (
            <>
              <strong>Per-Case Results ({results.total})</strong>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.8rem" }}>
                <thead>
                  <tr style={{ textAlign: "left", borderBottom: "1px solid #ccc" }}>
                    <th>Case</th>
                    <th>Version</th>
                    <th>Model</th>
                    <th>Status</th>
                    <th>Latency</th>
                    <th>Output</th>
                  </tr>
                </thead>
                <tbody>
                  {results.items.map((item) => (
                    <tr key={item.id} style={{ borderBottom: "1px solid #eee" }}>
                      <td>#{item.case_number}</td>
                      <td>v{item.prompt_version_number ?? "?"}</td>
                      <td>{item.actual_model ?? item.requested_model}</td>
                      <td>{item.status}</td>
                      <td>{item.latency_ms ? `${item.latency_ms}ms` : "—"}</td>
                      <td style={{ maxWidth: 320, overflow: "hidden", textOverflow: "ellipsis" }}>
                        {item.generated_output || item.error_message || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>
      )}
    </section>
  );
}
