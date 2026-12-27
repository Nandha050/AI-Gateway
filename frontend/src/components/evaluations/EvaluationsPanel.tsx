import React, { useCallback, useEffect, useState } from "react";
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
import { Badge, EmptyState, formatInr } from "../ui/Primitives";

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

function extractTemplateVariables(versionList: PromptVersionItem[]): string[] {
  const found = new Set<string>();
  const re = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}/g;
  for (const v of versionList) {
    for (const msg of v.messages || []) {
      let match: RegExpExecArray | null;
      while ((match = re.exec(msg.content || "")) !== null) {
        found.add(match[1]);
      }
    }
    for (const schemaVar of v.variable_schema || []) {
      if (schemaVar.required && schemaVar.name) found.add(schemaVar.name);
    }
  }
  return Array.from(found);
}

export function EvaluationsPanel({ baseUrl, apiKey, onError, onNotice }: Props) {
  const [datasets, setDatasets] = useState<DatasetItem[]>([]);
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [versions, setVersions] = useState<PromptVersionItem[]>([]);
  const [runs, setRuns] = useState<EvalRunItem[]>([]);
  const [report, setReport] = useState<EvalReportResponse | null>(null);
  const [results, setResults] = useState<EvalResultsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);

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

  const loadAll = useCallback(async () => {
    if (!apiKey.trim()) return;
    setLoading(true);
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
    } finally {
      setLoading(false);
    }
  }, [apiKey, baseUrl, importDsId, onError, runDsId]);

  useEffect(() => {
    if (apiKey.trim()) void loadAll();
  }, [apiKey, loadAll]);

  function ensureKey(): boolean {
    if (!apiKey.trim()) {
      onError("Enter a team API key (tai_...) in the top connection bar.");
      return false;
    }
    return true;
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
    setBusy(true);
    try {
      const ds = await createDataset(baseUrl, apiKey, { name: dsName.trim() });
      setDsName("");
      setImportDsId(ds.id);
      setRunDsId(ds.id);
      onNotice(`Created dataset "${ds.name}".`);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Dataset creation failed.");
    } finally {
      setBusy(false);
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

    if (effectiveFmt === "json") {
      try {
        const parsed = JSON.parse(importContent);
        if (!Array.isArray(parsed) && typeof parsed !== "object") {
          onError("JSON import must be a JSON array ([{...}, {...}]) or select JSONL.");
          return;
        }
      } catch (parseErr) {
        onError(
          `Invalid JSON syntax (${parseErr instanceof Error ? parseErr.message : "parse error"}). For one object per line, switch format to JSONL.`
        );
        return;
      }
    }

    setBusy(true);
    try {
      const res = await importDatasetCases(baseUrl, apiKey, importDsId, effectiveFmt, importContent);
      const autoNote =
        detected && detected !== importFmt ? ` (auto-detected ${effectiveFmt.toUpperCase()})` : "";
      onNotice(
        `Imported ${res.imported_count} case(s)${autoNote}. Dataset v${res.dataset_version} (${res.total_case_count} total).`
      );
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Dataset import failed.");
    } finally {
      setBusy(false);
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
      onError("Select a dataset, prompt, and at least one prompt version.");
      return;
    }
    setBusy(true);
    try {
      const run = await createEvalRun(baseUrl, apiKey, {
        name: runName.trim() || "Evaluation Run",
        dataset_id: runDsId,
        prompt_id: runPromptId,
        prompt_version_ids: selectedVersionIds,
        models: modelsText.split(",").map((m) => m.trim()).filter(Boolean),
        scorers: scorersText.split(",").map((s) => s.trim()).filter(Boolean),
        max_concurrency: Number(concurrency) || 2,
        spending_limit_inr: Number(spendLimit) || 10,
      });
      onNotice(`Started evaluation run "${run.run_name}" (${run.status}).`);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to start evaluation run.");
    } finally {
      setBusy(false);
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

  const requiredVars = extractTemplateVariables(
    versions.filter((v) => selectedVersionIds.includes(v.id))
  );

  function loadPromptMatchedSample() {
    const vars = requiredVars.length > 0 ? requiredVars : ["question"];
    const sample1: Record<string, string> = {};
    const sample2: Record<string, string> = {};
    for (const name of vars) {
      if (name.toLowerCase().includes("name")) {
        sample1[name] = "Aarav";
        sample2[name] = "Priya";
      } else if (name.toLowerCase().includes("topic")) {
        sample1[name] = "order status";
        sample2[name] = "refund policy";
      } else {
        sample1[name] = "What is 2+2?";
        sample2[name] = "What is the capital of India?";
      }
    }
    const lines = [
      JSON.stringify({ input: sample1, expected_output: "4", expected_keywords: ["4"] }),
      JSON.stringify({ input: sample2, expected_output: "New Delhi", expected_keywords: ["New Delhi"] }),
    ].join("\n");
    setImportFmt("jsonl");
    setImportContent(lines);
    onNotice(`Loaded JSONL sample matching prompt variable(s): ${vars.join(", ")}.`);
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="btn-row" style={{ justifyContent: "flex-end" }}>
        <button type="button" className="btn" onClick={() => void loadAll()} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh Datasets & Runs"}
        </button>
      </div>

      {/* 1. Datasets */}
      <section className="card" style={{ display: "grid", gap: 14 }}>
        <div>
          <div className="section-step">Step 1</div>
          <h2 className="card-title">Evaluation Datasets</h2>
          <p className="card-subtitle">Create versioned datasets and import test cases in JSONL or JSON array format.</p>
        </div>

        <form onSubmit={(e) => void handleCreateDataset(e)} style={{ display: "flex", gap: 10, alignItems: "flex-end", flexWrap: "wrap" }}>
          <label style={{ flex: 1, minWidth: 220 }}>
            New Dataset Name
            <input placeholder="e.g. Support Accuracy Set" value={dsName} onChange={(e) => setDsName(e.target.value)} required />
          </label>
          <button type="submit" className="btn btn-primary" disabled={busy || !apiKey.trim()}>
            Create Dataset
          </button>
        </form>

        <form onSubmit={(e) => void handleImport(e)} style={{ display: "grid", gap: 10, borderTop: "1px solid var(--border)", paddingTop: 14 }}>
          <div className="grid-2" style={{ gap: 10 }}>
            <label>
              Target Dataset
              <select value={importDsId} onChange={(e) => setImportDsId(e.target.value)}>
                <option value="">Select dataset...</option>
                {datasets.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} (v{d.dataset_version}, {d.case_count} cases)
                  </option>
                ))}
              </select>
            </label>
            <label>
              Import Format
              <select value={importFmt} onChange={(e) => setImportFmt(e.target.value as "json" | "jsonl")}>
                <option value="jsonl">JSONL (one JSON object per line)</option>
                <option value="json">JSON (array [...])</option>
              </select>
            </label>
          </div>
          <label>
            Test Cases Payload
            <textarea
              rows={4}
              value={importContent}
              onChange={(e) => setImportContent(e.target.value)}
              style={{ fontFamily: "monospace" }}
            />
            <span className="field-hint">Format is auto-detected on submit (JSONL lines or JSON array).</span>
          </label>
          <div className="btn-row">
            <button type="submit" className="btn btn-primary" disabled={busy || !apiKey.trim()}>
              {busy ? "Importing..." : "Import Cases"}
            </button>
            <button type="button" className="btn btn-sm" onClick={() => { setImportFmt("jsonl"); setImportContent(SAMPLE_JSONL); }}>
              Load JSONL Sample
            </button>
            <button type="button" className="btn btn-sm" onClick={() => { setImportFmt("json"); setImportContent(SAMPLE_JSON_ARRAY); }}>
              Load JSON Sample
            </button>
            {requiredVars.length > 0 && (
              <button type="button" className="btn btn-sm btn-primary" onClick={loadPromptMatchedSample}>
                Load Sample Matching {requiredVars.join(", ")}
              </button>
            )}
            {importDsId && (
              <button type="button" className="btn btn-sm" onClick={() => void handleExport(importDsId)}>
                Export JSON
              </button>
            )}
          </div>
        </form>

        {exportedText && <pre style={{ maxHeight: 160 }}>{exportedText}</pre>}
      </section>

      {/* 2. Run Configuration */}
      <form onSubmit={(e) => void handleStartRun(e)} className="card" style={{ display: "grid", gap: 12 }}>
        <div>
          <div className="section-step">Step 2</div>
          <h2 className="card-title">Evaluation Configuration</h2>
          <p className="card-subtitle">Compare prompt versions and models through the central Tomato Gateway.</p>
        </div>
        <label>
          Run Name
          <input value={runName} onChange={(e) => setRunName(e.target.value)} placeholder="Prompt & Model Comparison" />
        </label>
        <div className="grid-2" style={{ gap: 12 }}>
          <label>
            Dataset
            <select value={runDsId} onChange={(e) => setRunDsId(e.target.value)}>
              <option value="">Select dataset...</option>
              {datasets.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} ({d.case_count} cases)
                </option>
              ))}
            </select>
          </label>
          <label>
            Prompt
            <select value={runPromptId} onChange={(e) => void handlePromptChange(e.target.value)}>
              <option value="">Select prompt...</option>
              {prompts.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </label>
        </div>
        {versions.length > 0 && (
          <div style={{ display: "grid", gap: 8 }}>
            <div className="muted" style={{ fontSize: 12 }}>Prompt Versions to Compare</div>
            <div style={{ display: "flex", gap: 14, flexWrap: "wrap" }}>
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
                  />
                  v{v.version_number} ({v.status})
                </label>
              ))}
            </div>
            {requiredVars.length > 0 && (
              <div className="banner banner-info" style={{ fontSize: 12.5 }}>
                <span>
                  Selected prompt version(s) require dataset <code>input</code> key(s):{" "}
                  {requiredVars.map((v, i) => (
                    <React.Fragment key={v}>
                      <code>{v}</code>
                      {i < requiredVars.length - 1 ? ", " : ""}
                    </React.Fragment>
                  ))}
                  . Missing keys cause <code>Missing required prompt variable</code>. Use{" "}
                  <strong>Load Sample Matching…</strong> above or update your prompt template to use{" "}
                  <code>{"{{question}}"}</code>.
                </span>
              </div>
            )}
          </div>
        )}
        <div className="grid-2" style={{ gap: 12 }}>
          <label>
            Models (comma-separated)
            <input value={modelsText} onChange={(e) => setModelsText(e.target.value)} placeholder="gemini-3.5-flash-lite, openai/gpt-oss-120b" />
          </label>
          <label>
            Scorers (comma-separated)
            <input value={scorersText} onChange={(e) => setScorersText(e.target.value)} placeholder="exact_match,contains_match" />
          </label>
          <label>
            Max Concurrency
            <input type="number" min={1} max={32} value={concurrency} onChange={(e) => setConcurrency(e.target.value)} />
          </label>
          <label>
            Spending Cap (INR)
            <input type="number" step="0.01" min="0" value={spendLimit} onChange={(e) => setSpendLimit(e.target.value)} />
          </label>
        </div>
        <div>
          <button type="submit" className="btn btn-primary" disabled={busy || !apiKey.trim()}>
            {busy ? "Starting..." : "Start Evaluation Run"}
          </button>
        </div>
      </form>

      {/* 3. Evaluation Runs */}
      <section className="card">
        <div className="card-header">
          <div>
            <div className="section-step">Step 3</div>
            <h2 className="card-title">Evaluation Runs</h2>
          </div>
        </div>
        {runs.length === 0 ? (
          <EmptyState title="No evaluation runs yet" description="Configure a run above to compare prompt versions and models." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Run</th><th>Status</th><th>Progress</th><th>Failed</th><th>Cost</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id}>
                    <td style={{ fontWeight: 600 }}>{r.run_name}</td>
                    <td><Badge tone={r.status === "completed" ? "ok" : r.status === "failed" ? "err" : "info"}>{r.status}</Badge></td>
                    <td>{r.completed_cases}/{r.total_cases} ({r.progress_percentage}%)</td>
                    <td>{r.failed_cases}</td>
                    <td>{formatInr(r.total_cost_inr)}</td>
                    <td className="btn-row">
                      <button type="button" className="btn btn-sm btn-primary" onClick={() => void handleViewReport(r.id)}>
                        View Report
                      </button>
                      {(r.status === "queued" || r.status === "running") && (
                        <button type="button" className="btn btn-sm btn-danger" onClick={() => void handleCancel(r.id)}>
                          Cancel
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 4. Comparison Results */}
      {report && (
        <section className="card" style={{ display: "grid", gap: 14 }}>
          <div className="card-header">
            <div>
              <div className="section-step">Step 4</div>
              <h2 className="card-title">Comparison Report: {report.run.run_name}</h2>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => { setReport(null); setResults(null); }}>
              Close Report
            </button>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, fontSize: 12.5 }}>
            <Badge tone="ok">Best Overall: {report.winners.best_overall ?? "—"}</Badge>
            <Badge tone="info">Highest Accuracy: {report.winners.highest_accuracy ?? "—"}</Badge>
            <Badge tone="neutral">Lowest Latency: {report.winners.lowest_latency ?? "—"}</Badge>
            <Badge tone="neutral">Lowest Cost: {report.winners.lowest_cost ?? "—"}</Badge>
          </div>
          <div className="table-wrap">
            <table className="table table-compact">
              <thead>
                <tr><th>Configuration</th><th>Quality</th><th>Exact</th><th>Contains</th><th>Avg / P95 ms</th><th>Tokens</th><th>Cost</th><th>Fail %</th></tr>
              </thead>
              <tbody>
                {report.configurations.map((c) => (
                  <tr key={c.label}>
                    <td style={{ fontWeight: 600 }}>{c.label}</td>
                    <td>{c.quality_score ?? "—"}</td>
                    <td>{c.exact_match_accuracy ?? "—"}</td>
                    <td>{c.contains_match_score ?? "—"}</td>
                    <td>{c.avg_latency_ms ?? "—"} / {c.p95_latency_ms ?? "—"}</td>
                    <td>{c.total_tokens ?? "—"}</td>
                    <td>{formatInr(c.total_cost_inr)}</td>
                    <td>{c.failure_rate_percent ?? "—"}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {results && results.items.length > 0 && (
            <div>
              <h3 className="card-title" style={{ marginBottom: 8 }}>Per-Case Results ({results.total})</h3>
              <div className="table-wrap">
                <table className="table table-compact">
                  <thead>
                    <tr><th>Case</th><th>Version</th><th>Model</th><th>Status</th><th>Latency</th><th>Output</th></tr>
                  </thead>
                  <tbody>
                    {results.items.map((item) => (
                      <tr key={item.id}>
                        <td>#{item.case_number}</td>
                        <td>v{item.prompt_version_number ?? "?"}</td>
                        <td><code>{item.actual_model ?? item.requested_model}</code></td>
                        <td><Badge tone={item.status === "success" ? "ok" : "warn"}>{item.status}</Badge></td>
                        <td>{item.latency_ms ? `${item.latency_ms}ms` : "—"}</td>
                        <td style={{ maxWidth: 320, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {item.generated_output || item.error_message || "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
