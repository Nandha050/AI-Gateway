import React, { useState } from "react";
import {
  clearTeamCache,
  deleteCacheEntry,
  fetchCacheConfig,
  fetchCacheEntries,
  fetchCacheStats,
  fetchGuardrailAudit,
  fetchGuardrailPolicy,
  fetchRateLimits,
  fetchTeamBudget,
  fetchUsageHistory,
  fetchUsageSummary,
  saveGuardrailPolicy,
  saveTeamBudget,
  sendChatCompletion,
  streamChatCompletion,
  testGuardrailText,
  updateCacheConfig,
  updateKeyRateLimit,
} from "./services/gatewayApi";
import type {
  ApiKeyRateLimitListResponse,
  CacheConfig,
  CacheEntriesResponse,
  CacheStats,
  GuardrailAuditResponse,
  GuardrailPolicy,
  GuardrailTestResponse,
  RoutingHeaders,
  RoutingStrategy,
  TeamBudget,
  ToolDefinition,
  UsageHistoryResponse,
  UsageSummary,
} from "./types/gateway";
import { PromptsPanel } from "./components/prompts/PromptsPanel";
import { EvaluationsPanel } from "./components/evaluations/EvaluationsPanel";
import { ObservabilityPanel } from "./components/observability/ObservabilityPanel";
import { RefundAgentPanel } from "./components/refund/RefundAgentPanel";

type Tab =
  | "tester"
  | "usage"
  | "budgets"
  | "rate-limits"
  | "cache"
  | "guardrails"
  | "audit"
  | "prompts"
  | "evaluations"
  | "observability"
  | "refund-agent";

const SAMPLE_MULTIPLY_TOOL: ToolDefinition = {
  type: "function",
  function: {
    name: "multiply",
    description: "Multiply two numbers",
    parameters: {
      type: "object",
      properties: { a: { type: "number" }, b: { type: "number" } },
      required: ["a", "b"],
    },
  },
};

export function App() {
  const [baseUrl, setBaseUrl] = useState("http://localhost:8000");
  const [apiKey, setApiKey] = useState("");
  const [tab, setTab] = useState<Tab>("tester");

  const [model, setModel] = useState("auto");
  const [strategy, setStrategy] = useState<RoutingStrategy>("cheapest");
  const [prompt, setPrompt] = useState("Explain artificial intelligence in two sentences.");
  const [stream, setStream] = useState(false);
  const [useTools, setUseTools] = useState(false);
  const [chaosHeader, setChaosHeader] = useState("");
  const [loading, setLoading] = useState(false);
  const [responseText, setResponseText] = useState("");
  const [toolCalls, setToolCalls] = useState<unknown[] | null>(null);
  const [routing, setRouting] = useState<RoutingHeaders | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [history, setHistory] = useState<UsageHistoryResponse | null>(null);
  const [page, setPage] = useState(1);

  const [budget, setBudget] = useState<TeamBudget | null>(null);
  const [budgetAmount, setBudgetAmount] = useState("10000");
  const [budgetPeriod, setBudgetPeriod] = useState<"daily" | "monthly" | "custom">("monthly");
  const [hardLimit, setHardLimit] = useState(true);
  const [thresholds, setThresholds] = useState("50,80,90,100");

  const [rateLimits, setRateLimits] = useState<ApiKeyRateLimitListResponse | null>(null);
  const [rpmDrafts, setRpmDrafts] = useState<Record<string, string>>({});

  // Phase 4: Cache
  const [cacheStats, setCacheStats] = useState<CacheStats | null>(null);
  const [cacheConfig, setCacheConfig] = useState<CacheConfig | null>(null);
  const [cacheEntries, setCacheEntries] = useState<CacheEntriesResponse | null>(null);
  const [cacheEnabled, setCacheEnabled] = useState(true);
  const [cacheThreshold, setCacheThreshold] = useState("0.92");
  const [cacheTtl, setCacheTtl] = useState("3600");

  // Phase 4: Guardrails & Audit
  const [policy, setPolicy] = useState<GuardrailPolicy | null>(null);
  const [topicsText, setTopicsText] = useState("");
  const [sampleText, setSampleText] = useState(
    "My email is rahul@example.com and phone is 9876543210."
  );
  const [testResult, setTestResult] = useState<GuardrailTestResponse | null>(null);
  const [audit, setAudit] = useState<GuardrailAuditResponse | null>(null);
  const [auditPage, setAuditPage] = useState(1);

  function requireKey(): boolean {
    if (!apiKey.trim()) {
      setError("Enter a team API key (tai_...). Never enter provider API keys here.");
      return false;
    }
    return true;
  }

  async function handleSend(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setResponseText("");
    setToolCalls(null);
    setRouting(null);
    if (!requireKey()) return;

    setLoading(true);
    const payload = {
      model,
      messages: [{ role: "user" as const, content: prompt }],
      stream,
      ...(useTools ? { tools: [SAMPLE_MULTIPLY_TOOL], tool_choice: "auto" as const } : {}),
    };
    const options = {
      baseUrl,
      apiKey,
      strategy,
      chaosHeader: chaosHeader.trim() || undefined,
    };

    try {
      if (stream) {
        const meta = await streamChatCompletion(payload, options, (deltaText, rawChunk) => {
          if (deltaText) setResponseText((prev) => prev + deltaText);
          const tc = (rawChunk as { choices?: Array<{ delta?: { tool_calls?: unknown[] } }> })
            ?.choices?.[0]?.delta?.tool_calls;
          if (tc) setToolCalls((prev) => [...(prev ?? []), ...tc]);
        });
        setRouting(meta);
      } else {
        const result = await sendChatCompletion(payload, options);
        setResponseText(result.content);
        setToolCalls(result.toolCalls);
        setRouting(result.routing);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed.");
    } finally {
      setLoading(false);
    }
  }

  async function loadUsage(targetPage = 1) {
    if (!requireKey()) return;
    setError(null);
    setLoading(true);
    try {
      const [sum, hist] = await Promise.all([
        fetchUsageSummary(baseUrl, apiKey),
        fetchUsageHistory(baseUrl, apiKey, targetPage, 10),
      ]);
      setSummary(sum);
      setHistory(hist);
      setPage(targetPage);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load usage.");
    } finally {
      setLoading(false);
    }
  }

  async function loadBudget() {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const data = await fetchTeamBudget(baseUrl, apiKey);
      setBudget(data);
      setBudgetAmount(data.budget_amount);
      setBudgetPeriod(data.budget_period);
      setHardLimit(data.hard_limit_enabled);
      setThresholds(data.alert_thresholds.join(","));
    } catch (err) {
      setBudget(null);
      const msg = err instanceof Error ? err.message : "Failed to load budget.";
      if (!msg.toLowerCase().includes("no active budget")) setError(msg);
      else setNotice("No budget configured yet — save below to create one.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSaveBudget(event: React.FormEvent) {
    event.preventDefault();
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const parsed = thresholds
        .split(",")
        .map((s) => Number(s.trim()))
        .filter((n) => Number.isFinite(n) && n >= 1 && n <= 100);
      const saved = await saveTeamBudget(baseUrl, apiKey, {
        budget_amount: Number(budgetAmount),
        currency: "INR",
        budget_period: budgetPeriod,
        alert_thresholds: parsed.length ? parsed : [50, 80, 90, 100],
        hard_limit_enabled: hardLimit,
      });
      setBudget(saved);
      setNotice("Budget saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save budget.");
    } finally {
      setLoading(false);
    }
  }

  async function loadRateLimits() {
    if (!requireKey()) return;
    setError(null);
    setLoading(true);
    try {
      const data = await fetchRateLimits(baseUrl, apiKey);
      setRateLimits(data);
      const drafts: Record<string, string> = {};
      for (const k of data.keys) {
        drafts[k.key_id] = k.rpm_limit_override != null ? String(k.rpm_limit_override) : "";
      }
      setRpmDrafts(drafts);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load rate limits.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSaveRpm(keyId: string) {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    const raw = (rpmDrafts[keyId] ?? "").trim();
    const limit = raw === "" ? null : Number(raw);
    if (limit !== null && (!Number.isInteger(limit) || limit < 1)) {
      setError("RPM limit must be a positive integer (or blank for default).");
      return;
    }
    setLoading(true);
    try {
      await updateKeyRateLimit(baseUrl, apiKey, keyId, limit);
      setNotice("RPM limit updated.");
      await loadRateLimits();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update RPM.");
    } finally {
      setLoading(false);
    }
  }

  async function loadCache() {
    if (!requireKey()) return;
    setError(null);
    setLoading(true);
    try {
      const [stats, cfg, entries] = await Promise.all([
        fetchCacheStats(baseUrl, apiKey),
        fetchCacheConfig(baseUrl, apiKey),
        fetchCacheEntries(baseUrl, apiKey, 1, 10),
      ]);
      setCacheStats(stats);
      setCacheConfig(cfg);
      setCacheEntries(entries);
      setCacheEnabled(cfg.enabled);
      setCacheThreshold(String(cfg.similarity_threshold));
      setCacheTtl(String(cfg.ttl_seconds));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load cache data.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSaveCacheConfig(event: React.FormEvent) {
    event.preventDefault();
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const updated = await updateCacheConfig(baseUrl, apiKey, {
        enabled: cacheEnabled,
        similarity_threshold: Number(cacheThreshold),
        ttl_seconds: Number(cacheTtl),
      });
      setCacheConfig(updated);
      setNotice("Semantic cache config updated.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save cache config.");
    } finally {
      setLoading(false);
    }
  }

  async function handleInvalidateEntry(entryId: string) {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    try {
      await deleteCacheEntry(baseUrl, apiKey, entryId);
      setNotice("Cache entry invalidated.");
      await loadCache();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalidation failed.");
    }
  }

  async function handleClearCache() {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
    try {
      const res = await clearTeamCache(baseUrl, apiKey);
      setNotice(`Invalidated ${res.invalidated_count} team cache entries.`);
      await loadCache();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to clear team cache.");
    }
  }

  async function loadGuardrails() {
    if (!requireKey()) return;
    setError(null);
    setLoading(true);
    try {
      const data = await fetchGuardrailPolicy(baseUrl, apiKey);
      setPolicy(data);
      setTopicsText(data.blocked_topics.join("\n"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load guardrail policy.");
    } finally {
      setLoading(false);
    }
  }

  async function handleSavePolicy(event: React.FormEvent) {
    event.preventDefault();
    if (!requireKey() || !policy) return;
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const blocked_topics = topicsText
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);
      const saved = await saveGuardrailPolicy(baseUrl, apiKey, {
        pii_detection_enabled: policy.pii_detection_enabled,
        pii_action: policy.pii_action,
        blocked_topics,
        topic_filter_action: policy.topic_filter_action,
        input_validation_enabled: policy.input_validation_enabled,
        output_validation_enabled: policy.output_validation_enabled,
        json_repair_enabled: policy.json_repair_enabled,
        max_repair_attempts: policy.max_repair_attempts,
      });
      setPolicy(saved);
      setNotice("Guardrail policy saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save policy.");
    } finally {
      setLoading(false);
    }
  }

  async function handleTestGuardrails() {
    if (!requireKey()) return;
    setError(null);
    try {
      setTestResult(await testGuardrailText(baseUrl, apiKey, sampleText));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Guardrail test failed.");
    }
  }

  async function loadAudit(targetPage = 1) {
    if (!requireKey()) return;
    setError(null);
    setLoading(true);
    try {
      const data = await fetchGuardrailAudit(baseUrl, apiKey, targetPage, 10);
      setAudit(data);
      setAuditPage(targetPage);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load guardrail audit logs.");
    } finally {
      setLoading(false);
    }
  }

  const tabs: Array<{ id: Tab; label: string }> = [
    { id: "tester", label: "Gateway Tester" },
    { id: "usage", label: "Cost & Usage" },
    { id: "budgets", label: "Budgets" },
    { id: "rate-limits", label: "Rate Limits" },
    { id: "cache", label: "Semantic Cache" },
    { id: "guardrails", label: "Guardrails" },
    { id: "audit", label: "Guardrail Audit" },
    { id: "prompts", label: "Prompts" },
    { id: "evaluations", label: "Evaluations" },
    { id: "observability", label: "Observability" },
    { id: "refund-agent", label: "Refund Agent" },
  ];

  return (
    <main style={{ maxWidth: 1020, margin: "2rem auto", fontFamily: "system-ui, sans-serif", padding: "0 1rem" }}>
      <h1>Tomato AI Gateway Tester</h1>
      <p style={{ color: "#555" }}>
        Phase 7 tester: routing, streaming, tools, cost/budgets, RPM, cache, guardrails, prompts, evaluations, tracing, and Refund Resolution Agent.
      </p>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.75rem", marginBottom: "1rem" }}>
        <label>
          Gateway Base URL
          <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} style={{ width: "100%" }} />
        </label>
        <label>
          Team API Key (<code>tai_...</code>)
          <input
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="tai_..."
            style={{ width: "100%" }}
          />
        </label>
      </div>

      <nav style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginBottom: "1rem", borderBottom: "1px solid #ddd", paddingBottom: "0.5rem" }}>
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => {
              setTab(t.id);
              setError(null);
              setNotice(null);
              if (!apiKey.trim()) return;
              if (t.id === "usage") void loadUsage(1);
              if (t.id === "budgets") void loadBudget();
              if (t.id === "rate-limits") void loadRateLimits();
              if (t.id === "cache") void loadCache();
              if (t.id === "guardrails") void loadGuardrails();
              if (t.id === "audit") void loadAudit(1);
            }}
            style={{ padding: "0.4rem 0.8rem", fontWeight: tab === t.id ? 700 : 400, cursor: "pointer" }}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {error && (
        <section style={{ marginBottom: "1rem", padding: "0.75rem", background: "#fee2e2", color: "#991b1b" }}>
          <strong>Error:</strong> {error}
        </section>
      )}
      {notice && (
        <section style={{ marginBottom: "1rem", padding: "0.75rem", background: "#ecfdf5", color: "#065f46" }}>
          {notice}
        </section>
      )}

      {tab === "tester" && (
        <>
          <form onSubmit={handleSend} style={{ display: "grid", gap: "0.75rem" }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.75rem" }}>
              <label>
                Model
                <select value={model} onChange={(e) => setModel(e.target.value)} style={{ width: "100%" }}>
                  <option value="auto">auto</option>
                  <option value="gemini-3.5-flash-lite">gemini-3.5-flash-lite</option>
                  <option value="gpt-4o-mini">gpt-4o-mini</option>
                  <option value="gpt-4o">gpt-4o</option>
                </select>
              </label>
              <label>
                Routing Strategy
                <select value={strategy} onChange={(e) => setStrategy(e.target.value as RoutingStrategy)} style={{ width: "100%" }}>
                  <option value="cheapest">cheapest</option>
                  <option value="fastest">fastest</option>
                  <option value="best_quality">best_quality</option>
                </select>
              </label>
            </div>
            <label>
              Optional <code>X-Tomato-Chaos</code> header
              <input value={chaosHeader} onChange={(e) => setChaosHeader(e.target.value)} placeholder="fail-provider=gemini" style={{ width: "100%" }} />
            </label>
            <div style={{ display: "flex", gap: "1.5rem" }}>
              <label><input type="checkbox" checked={stream} onChange={(e) => setStream(e.target.checked)} /> Stream (SSE)</label>
              <label>
                <input
                  type="checkbox"
                  checked={useTools}
                  onChange={(e) => {
                    setUseTools(e.target.checked);
                    if (e.target.checked) setPrompt("What is 25 multiplied by 4?");
                  }}
                /> Include sample <code>multiply</code> tool
              </label>
            </div>
            <label>
              Message
              <textarea rows={4} value={prompt} onChange={(e) => setPrompt(e.target.value)} style={{ width: "100%" }} />
            </label>
            <button type="submit" disabled={loading} style={{ padding: "0.6rem 1.2rem", cursor: "pointer" }}>
              {loading ? "Sending..." : "Send Request"}
            </button>
          </form>

          {routing && (
            <section style={{ marginTop: "1rem", padding: "0.75rem", background: "#f3f4f6" }}>
              <strong>Routing Metadata</strong>
              <div>Provider: {routing.provider ?? "n/a"} | Model: {routing.model ?? "n/a"}</div>
              <div>
                Strategy: {routing.strategy ?? "n/a"} | Attempts: {routing.attempts ?? "n/a"} | Fallback: {routing.fallbackUsed ? "yes" : "no"} | Chaos: {routing.chaosTriggered ? "yes" : "no"}
              </div>
            </section>
          )}
          {responseText && (
            <section style={{ marginTop: "1rem", padding: "0.75rem", border: "1px solid #ddd" }}>
              <strong>Response</strong>
              <pre style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{responseText}</pre>
            </section>
          )}
          {toolCalls && (
            <section style={{ marginTop: "1rem", padding: "0.75rem", border: "1px solid #ddd" }}>
              <strong>Tool Calls (returned to client — not executed on server)</strong>
              <pre style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{JSON.stringify(toolCalls, null, 2)}</pre>
            </section>
          )}
        </>
      )}

      {tab === "usage" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <button type="button" onClick={() => void loadUsage(page)} disabled={loading}>Refresh Usage</button>
          {summary && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "0.75rem" }}>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Total Tokens</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>{summary.total_tokens}</div><small>In: {summary.total_input_tokens} / Out: {summary.total_output_tokens}</small></div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Total Spend (INR)</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>₹{summary.total_spent_inr}</div><small>Reserved: ₹{summary.reserved_inr}</small></div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Budget</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>{summary.budget_amount != null ? `₹${summary.budget_amount}` : "None"}</div><small>Remaining: {summary.remaining_budget_inr != null ? `₹${summary.remaining_budget_inr}` : "n/a"}</small></div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Consumed</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>{summary.budget_consumption_percent != null ? `${summary.budget_consumption_percent}%` : "n/a"}</div><small>Requests: {summary.total_requests}</small></div>
            </div>
          )}
          {history && history.items.length === 0 && <p>No usage records yet.</p>}
          {history && history.items.length > 0 && (
            <>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.9rem" }}>
                <thead><tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}><th>Date</th><th>Provider</th><th>Model</th><th>In</th><th>Out</th><th>Total</th><th>Cost (INR)</th><th>Status</th></tr></thead>
                <tbody>
                  {history.items.map((item) => (
                    <tr key={item.id} style={{ borderBottom: "1px solid #eee" }}>
                      <td>{new Date(item.created_at).toLocaleString()}</td><td>{item.provider}</td><td>{item.model}</td><td>{item.input_tokens}</td><td>{item.output_tokens}</td><td>{item.total_tokens}{item.usage_is_estimated ? "*" : ""}</td><td>₹{item.cost_inr}</td><td>{item.request_status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
                <button type="button" disabled={page <= 1} onClick={() => void loadUsage(page - 1)}>Prev</button>
                <span>Page {history.page} of {history.total_pages}</span>
                <button type="button" disabled={page >= history.total_pages} onClick={() => void loadUsage(page + 1)}>Next</button>
              </div>
            </>
          )}
        </section>
      )}

      {tab === "budgets" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <button type="button" onClick={() => void loadBudget()} disabled={loading}>Refresh Budget</button>
          <form onSubmit={handleSaveBudget} style={{ display: "grid", gap: "0.75rem", maxWidth: 460 }}>
            <label>Budget Amount (INR)<input type="number" step="0.01" min="0" value={budgetAmount} onChange={(e) => setBudgetAmount(e.target.value)} style={{ width: "100%" }} /></label>
            <label>Budget Period<select value={budgetPeriod} onChange={(e) => setBudgetPeriod(e.target.value as "daily" | "monthly" | "custom")} style={{ width: "100%" }}><option value="monthly">monthly</option><option value="daily">daily</option></select></label>
            <label>Alert Thresholds (%)<input value={thresholds} onChange={(e) => setThresholds(e.target.value)} style={{ width: "100%" }} /></label>
            <label><input type="checkbox" checked={hardLimit} onChange={(e) => setHardLimit(e.target.checked)} /> Enable hard budget enforcement (HTTP 429)</label>
            <button type="submit" disabled={loading}>Save Budget</button>
          </form>
          {budget && (
            <div style={{ padding: "0.75rem", background: "#f3f4f6" }}>
              <div><strong>Active:</strong> ₹{budget.budget_amount} ({budget.budget_period}) | Spent: ₹{budget.spent_amount} | Reserved: ₹{budget.reserved_amount} | Remaining: ₹{budget.remaining_amount} ({budget.consumption_percent}%)</div>
              {budget.alerts.length > 0 && <div style={{ marginTop: "0.4rem" }}><strong>Alerts:</strong> {budget.alerts.map((a) => `${a.threshold_percent}% (${a.consumed_percent}%)`).join(", ")}</div>}
            </div>
          )}
        </section>
      )}

      {tab === "rate-limits" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <button type="button" onClick={() => void loadRateLimits()} disabled={loading}>Refresh Rate Limits</button>
          {rateLimits && (
            <>
              <p>Default RPM limit: {rateLimits.default_rpm_limit}</p>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.9rem" }}>
                <thead><tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}><th>Name</th><th>Prefix</th><th>Status</th><th>Used / Limit</th><th>Override</th><th>Action</th></tr></thead>
                <tbody>
                  {rateLimits.keys.map((k) => (
                    <tr key={k.key_id} style={{ borderBottom: "1px solid #eee" }}>
                      <td>{k.name}</td><td><code>{k.key_prefix}...</code></td><td>{k.status}</td><td>{k.current_window_requests} / {k.effective_rpm_limit}</td>
                      <td><input type="number" min="1" placeholder="default" value={rpmDrafts[k.key_id] ?? ""} onChange={(e) => setRpmDrafts((prev) => ({ ...prev, [k.key_id]: e.target.value }))} style={{ width: 100 }} /></td>
                      <td><button type="button" onClick={() => void handleSaveRpm(k.key_id)}>Save</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </section>
      )}

      {tab === "cache" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <button type="button" onClick={() => void loadCache()} disabled={loading}>Refresh Cache</button>
            <button type="button" onClick={() => void handleClearCache()} disabled={loading}>Invalidate Team Cache</button>
          </div>
          {cacheStats && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "0.75rem" }}>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Lookups / Hits</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>{cacheStats.total_lookups} / {cacheStats.cache_hits}</div><small>Misses: {cacheStats.cache_misses}</small></div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Hit Rate</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>{cacheStats.hit_rate_percent}%</div></div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Est. Cost Avoided</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>₹{cacheStats.estimated_cost_avoided_inr}</div></div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}><small>Active Entries</small><div style={{ fontSize: "1.2rem", fontWeight: 700 }}>{cacheStats.active_entries}</div><small>Expired: {cacheStats.expired_entries}</small></div>
            </div>
          )}
          <form onSubmit={handleSaveCacheConfig} style={{ display: "grid", gap: "0.6rem", maxWidth: 420 }}>
            <label><input type="checkbox" checked={cacheEnabled} onChange={(e) => setCacheEnabled(e.target.checked)} /> Semantic Cache Enabled</label>
            <label>Similarity Threshold (0–1)<input type="number" step="0.01" min="0" max="1" value={cacheThreshold} onChange={(e) => setCacheThreshold(e.target.value)} style={{ width: "100%" }} /></label>
            <label>Default TTL (seconds)<input type="number" min="1" value={cacheTtl} onChange={(e) => setCacheTtl(e.target.value)} style={{ width: "100%" }} /></label>
            <button type="submit" disabled={loading}>Save Cache Config</button>
          </form>
          {cacheConfig && <small>Embedding model: <code>{cacheConfig.embedding_provider}/{cacheConfig.embedding_model}</code> ({cacheConfig.embedding_dimensions} dims)</small>}
          {cacheEntries && cacheEntries.items.length > 0 && (
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
              <thead><tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}><th>Provider</th><th>Model</th><th>Status</th><th>Hits</th><th>Saved/Hit (INR)</th><th>Expires</th><th>Action</th></tr></thead>
              <tbody>
                {cacheEntries.items.map((e) => (
                  <tr key={e.id} style={{ borderBottom: "1px solid #eee" }}>
                    <td>{e.provider}</td><td>{e.model}</td><td>{e.cache_status}</td><td>{e.hit_count}</td><td>₹{e.original_cost_inr}</td><td>{new Date(e.expires_at).toLocaleString()}</td>
                    <td>{e.cache_status === "active" && <button type="button" onClick={() => void handleInvalidateEntry(e.id)}>Invalidate</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === "guardrails" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <button type="button" onClick={() => void loadGuardrails()} disabled={loading}>Refresh Policy</button>
          {policy && (
            <form onSubmit={handleSavePolicy} style={{ display: "grid", gap: "0.6rem", maxWidth: 520 }}>
              {(!policy.pii_detection_enabled || !policy.input_validation_enabled || !policy.output_validation_enabled) && (
                <div style={{ padding: "0.6rem", background: "#fef3c7", color: "#92400e" }}>
                  Warning: one or more security guardrail protections are currently disabled.
                </div>
              )}
              <label><input type="checkbox" checked={policy.pii_detection_enabled} onChange={(e) => setPolicy({ ...policy, pii_detection_enabled: e.target.checked })} /> PII Detection Enabled</label>
              <label>PII Action<select value={policy.pii_action} onChange={(e) => setPolicy({ ...policy, pii_action: e.target.value as "redact" | "block" })} style={{ width: "100%" }}><option value="redact">redact</option><option value="block">block</option></select></label>
              <label>Blocked Topics (one per line; prefix <code>re:</code> for regex)<textarea rows={4} value={topicsText} onChange={(e) => setTopicsText(e.target.value)} style={{ width: "100%" }} /></label>
              <label>Topic Filter Action<select value={policy.topic_filter_action} onChange={(e) => setPolicy({ ...policy, topic_filter_action: e.target.value as "block" | "log_only" })} style={{ width: "100%" }}><option value="block">block</option><option value="log_only">log_only</option></select></label>
              <label><input type="checkbox" checked={policy.input_validation_enabled} onChange={(e) => setPolicy({ ...policy, input_validation_enabled: e.target.checked })} /> Input Validation Enabled</label>
              <label><input type="checkbox" checked={policy.output_validation_enabled} onChange={(e) => setPolicy({ ...policy, output_validation_enabled: e.target.checked })} /> Output Validation Enabled</label>
              <label><input type="checkbox" checked={policy.json_repair_enabled} onChange={(e) => setPolicy({ ...policy, json_repair_enabled: e.target.checked })} /> JSON Repair Enabled (max 1 attempt)</label>
              <button type="submit" disabled={loading}>Save Guardrail Policy</button>
            </form>
          )}
          <div style={{ borderTop: "1px solid #ddd", paddingTop: "0.75rem", maxWidth: 520 }}>
            <h3>Test Guardrails (dry run)</h3>
            <textarea rows={3} value={sampleText} onChange={(e) => setSampleText(e.target.value)} style={{ width: "100%" }} />
            <button type="button" onClick={() => void handleTestGuardrails()} style={{ marginTop: "0.4rem" }}>Run Guardrail Test</button>
            {testResult && (
              <pre style={{ background: "#f3f4f6", padding: "0.6rem", marginTop: "0.5rem", whiteSpace: "pre-wrap" }}>
                {JSON.stringify(testResult, null, 2)}
              </pre>
            )}
          </div>
        </section>
      )}

      {tab === "audit" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <button type="button" onClick={() => void loadAudit(auditPage)} disabled={loading}>Refresh Audit Logs</button>
          {audit && audit.items.length === 0 && <p>No guardrail audit events recorded yet.</p>}
          {audit && audit.items.length > 0 && (
            <>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
                <thead><tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}><th>Timestamp</th><th>Request ID</th><th>Type</th><th>Action</th><th>Rule</th><th>Result</th></tr></thead>
                <tbody>
                  {audit.items.map((row) => (
                    <tr key={row.id} style={{ borderBottom: "1px solid #eee" }}>
                      <td>{new Date(row.created_at).toLocaleString()}</td><td><code>{row.request_id}</code></td><td>{row.guardrail_type}</td><td>{row.action}</td><td>{row.rule_identifier}</td><td>{row.detection_result}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
                <button type="button" disabled={auditPage <= 1} onClick={() => void loadAudit(auditPage - 1)}>Prev</button>
                <span>Page {audit.page} of {audit.total_pages}</span>
                <button type="button" disabled={auditPage >= audit.total_pages} onClick={() => void loadAudit(auditPage + 1)}>Next</button>
              </div>
            </>
          )}
        </section>
      )}

      {tab === "prompts" && (
        <PromptsPanel
          baseUrl={baseUrl}
          apiKey={apiKey}
          onError={setError}
          onNotice={setNotice}
        />
      )}

      {tab === "evaluations" && (
        <EvaluationsPanel
          baseUrl={baseUrl}
          apiKey={apiKey}
          onError={setError}
          onNotice={setNotice}
        />
      )}

      {tab === "observability" && (
        <ObservabilityPanel
          baseUrl={baseUrl}
          apiKey={apiKey}
          onError={setError}
        />
      )}

      {tab === "refund-agent" && (
        <RefundAgentPanel
          baseUrl={baseUrl}
          apiKey={apiKey}
          onError={setError}
          onNotice={setNotice}
        />
      )}
    </main>
  );
}

export default App;
