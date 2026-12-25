import React, { useState } from "react";
import {
  fetchRateLimits,
  fetchTeamBudget,
  fetchUsageHistory,
  fetchUsageSummary,
  saveTeamBudget,
  sendChatCompletion,
  streamChatCompletion,
  updateKeyRateLimit,
} from "./services/gatewayApi";
import type {
  ApiKeyRateLimitListResponse,
  RoutingHeaders,
  RoutingStrategy,
  TeamBudget,
  ToolDefinition,
  UsageHistoryResponse,
  UsageSummary,
} from "./types/gateway";

type Tab = "tester" | "usage" | "budgets" | "rate-limits";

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

  // Tester state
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

  // Usage state
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [history, setHistory] = useState<UsageHistoryResponse | null>(null);
  const [page, setPage] = useState(1);

  // Budget state
  const [budget, setBudget] = useState<TeamBudget | null>(null);
  const [budgetAmount, setBudgetAmount] = useState("10000");
  const [budgetPeriod, setBudgetPeriod] = useState<"daily" | "monthly" | "custom">("monthly");
  const [hardLimit, setHardLimit] = useState(true);
  const [thresholds, setThresholds] = useState("50,80,90,100");

  // Rate limits state
  const [rateLimits, setRateLimits] = useState<ApiKeyRateLimitListResponse | null>(null);
  const [rpmDrafts, setRpmDrafts] = useState<Record<string, string>>({});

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
    setNotice(null);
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
      if (!msg.toLowerCase().includes("no active budget")) {
        setError(msg);
      } else {
        setNotice("No budget configured yet — save the form below to create one.");
      }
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
      const parsedThresholds = thresholds
        .split(",")
        .map((s) => Number(s.trim()))
        .filter((n) => Number.isFinite(n) && n >= 1 && n <= 100);
      const saved = await saveTeamBudget(baseUrl, apiKey, {
        budget_amount: Number(budgetAmount),
        currency: "INR",
        budget_period: budgetPeriod,
        alert_thresholds: parsedThresholds.length ? parsedThresholds : [50, 80, 90, 100],
        hard_limit_enabled: hardLimit,
      });
      setBudget(saved);
      setNotice("Budget saved successfully.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save budget.");
    } finally {
      setLoading(false);
    }
  }

  async function loadRateLimits() {
    if (!requireKey()) return;
    setError(null);
    setNotice(null);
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
      setError(err instanceof Error ? err.message : "Failed to update RPM limit.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main style={{ maxWidth: 960, margin: "2rem auto", fontFamily: "system-ui, sans-serif", padding: "0 1rem" }}>
      <h1>Tomato AI Gateway Tester</h1>
      <p style={{ color: "#555" }}>
        Phase 3 tester: routing, SSE streaming, tool calling, token usage, budgets (INR), and per-key RPM limits.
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

      <nav style={{ display: "flex", gap: "0.5rem", marginBottom: "1rem", borderBottom: "1px solid #ddd", paddingBottom: "0.5rem" }}>
        {(["tester", "usage", "budgets", "rate-limits"] as Tab[]).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => {
              setTab(t);
              setError(null);
              setNotice(null);
              if (t === "usage" && apiKey.trim()) void loadUsage(1);
              if (t === "budgets" && apiKey.trim()) void loadBudget();
              if (t === "rate-limits" && apiKey.trim()) void loadRateLimits();
            }}
            style={{
              padding: "0.45rem 0.9rem",
              fontWeight: tab === t ? 700 : 400,
              cursor: "pointer",
            }}
          >
            {t === "tester" && "Gateway Tester"}
            {t === "usage" && "Cost & Usage"}
            {t === "budgets" && "Budgets"}
            {t === "rate-limits" && "Rate Limits"}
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
                <select
                  value={strategy}
                  onChange={(e) => setStrategy(e.target.value as RoutingStrategy)}
                  style={{ width: "100%" }}
                >
                  <option value="cheapest">cheapest</option>
                  <option value="fastest">fastest</option>
                  <option value="best_quality">best_quality</option>
                </select>
              </label>
            </div>
            <label>
              Optional <code>X-Tomato-Chaos</code> header
              <input
                value={chaosHeader}
                onChange={(e) => setChaosHeader(e.target.value)}
                placeholder="fail-provider=gemini"
                style={{ width: "100%" }}
              />
            </label>
            <div style={{ display: "flex", gap: "1.5rem" }}>
              <label>
                <input type="checkbox" checked={stream} onChange={(e) => setStream(e.target.checked)} /> Stream (SSE)
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={useTools}
                  onChange={(e) => {
                    setUseTools(e.target.checked);
                    if (e.target.checked) setPrompt("What is 25 multiplied by 4?");
                  }}
                />{" "}
                Include sample <code>multiply</code> tool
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
                Strategy: {routing.strategy ?? "n/a"} | Attempts: {routing.attempts ?? "n/a"} | Fallback:{" "}
                {routing.fallbackUsed ? "yes" : "no"} | Chaos: {routing.chaosTriggered ? "yes" : "no"}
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
          <button type="button" onClick={() => void loadUsage(page)} disabled={loading}>
            {loading ? "Loading..." : "Refresh Usage"}
          </button>
          {summary && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "0.75rem" }}>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}>
                <small>Total Tokens</small>
                <div style={{ fontSize: "1.2rem", fontWeight: 700 }}>{summary.total_tokens}</div>
                <small>In: {summary.total_input_tokens} / Out: {summary.total_output_tokens}</small>
              </div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}>
                <small>Total Spend (INR)</small>
                <div style={{ fontSize: "1.2rem", fontWeight: 700 }}>₹{summary.total_spent_inr}</div>
                <small>Reserved: ₹{summary.reserved_inr}</small>
              </div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}>
                <small>Budget</small>
                <div style={{ fontSize: "1.2rem", fontWeight: 700 }}>
                  {summary.budget_amount != null ? `₹${summary.budget_amount}` : "None"}
                </div>
                <small>Remaining: {summary.remaining_budget_inr != null ? `₹${summary.remaining_budget_inr}` : "n/a"}</small>
              </div>
              <div style={{ padding: "0.75rem", background: "#f3f4f6" }}>
                <small>Consumed</small>
                <div style={{ fontSize: "1.2rem", fontWeight: 700 }}>
                  {summary.budget_consumption_percent != null ? `${summary.budget_consumption_percent}%` : "n/a"}
                </div>
                <small>Requests: {summary.total_requests}</small>
              </div>
            </div>
          )}

          {history && history.items.length === 0 && <p>No usage records found for this team yet.</p>}
          {history && history.items.length > 0 && (
            <>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.9rem" }}>
                <thead>
                  <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
                    <th>Date</th>
                    <th>Provider</th>
                    <th>Model</th>
                    <th>Input</th>
                    <th>Output</th>
                    <th>Total</th>
                    <th>Cost (INR)</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {history.items.map((item) => (
                    <tr key={item.id} style={{ borderBottom: "1px solid #eee" }}>
                      <td>{new Date(item.created_at).toLocaleString()}</td>
                      <td>{item.provider}</td>
                      <td>{item.model}</td>
                      <td>{item.input_tokens}</td>
                      <td>{item.output_tokens}</td>
                      <td>{item.total_tokens}{item.usage_is_estimated ? "*" : ""}</td>
                      <td>₹{item.cost_inr}</td>
                      <td>{item.request_status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
                <button type="button" disabled={page <= 1} onClick={() => void loadUsage(page - 1)}>
                  Prev
                </button>
                <span>
                  Page {history.page} of {history.total_pages} ({history.total} total)
                </span>
                <button
                  type="button"
                  disabled={page >= history.total_pages}
                  onClick={() => void loadUsage(page + 1)}
                >
                  Next
                </button>
              </div>
            </>
          )}
        </section>
      )}

      {tab === "budgets" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <button type="button" onClick={() => void loadBudget()} disabled={loading}>
            {loading ? "Loading..." : "Refresh Budget"}
          </button>
          <form onSubmit={handleSaveBudget} style={{ display: "grid", gap: "0.75rem", maxWidth: 460 }}>
            <label>
              Budget Amount (INR)
              <input
                type="number"
                step="0.01"
                min="0"
                value={budgetAmount}
                onChange={(e) => setBudgetAmount(e.target.value)}
                style={{ width: "100%" }}
              />
            </label>
            <label>
              Budget Period
              <select
                value={budgetPeriod}
                onChange={(e) => setBudgetPeriod(e.target.value as "daily" | "monthly" | "custom")}
                style={{ width: "100%" }}
              >
                <option value="monthly">monthly</option>
                <option value="daily">daily</option>
              </select>
            </label>
            <label>
              Alert Thresholds (%)
              <input
                value={thresholds}
                onChange={(e) => setThresholds(e.target.value)}
                placeholder="50,80,90,100"
                style={{ width: "100%" }}
              />
            </label>
            <label>
              <input type="checkbox" checked={hardLimit} onChange={(e) => setHardLimit(e.target.checked)} /> Enable hard
              budget enforcement (HTTP 429)
            </label>
            <button type="submit" disabled={loading}>
              Save Budget
            </button>
          </form>

          {budget && (
            <div style={{ padding: "0.75rem", background: "#f3f4f6" }}>
              <div>
                <strong>Active Budget:</strong> ₹{budget.budget_amount} ({budget.budget_period}) | Spent: ₹
                {budget.spent_amount} | Reserved: ₹{budget.reserved_amount} | Remaining: ₹{budget.remaining_amount} (
                {budget.consumption_percent}%)
              </div>
              {budget.alerts.length > 0 && (
                <div style={{ marginTop: "0.5rem" }}>
                  <strong>Triggered Alerts:</strong>{" "}
                  {budget.alerts.map((a) => `${a.threshold_percent}% (${a.consumed_percent}%)`).join(", ")}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {tab === "rate-limits" && (
        <section style={{ display: "grid", gap: "1rem" }}>
          <button type="button" onClick={() => void loadRateLimits()} disabled={loading}>
            {loading ? "Loading..." : "Refresh Rate Limits"}
          </button>
          {rateLimits && (
            <>
              <p>Default RPM limit (when no per-key override is set): {rateLimits.default_rpm_limit}</p>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.9rem" }}>
                <thead>
                  <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
                    <th>Name</th>
                    <th>Prefix (masked)</th>
                    <th>Status</th>
                    <th>Current / Limit</th>
                    <th>RPM Override</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {rateLimits.keys.map((k) => (
                    <tr key={k.key_id} style={{ borderBottom: "1px solid #eee" }}>
                      <td>{k.name}</td>
                      <td><code>{k.key_prefix}...</code></td>
                      <td>{k.status}</td>
                      <td>
                        {k.current_window_requests} / {k.effective_rpm_limit}
                      </td>
                      <td>
                        <input
                          type="number"
                          min="1"
                          placeholder={`default (${rateLimits.default_rpm_limit})`}
                          value={rpmDrafts[k.key_id] ?? ""}
                          onChange={(e) =>
                            setRpmDrafts((prev) => ({ ...prev, [k.key_id]: e.target.value }))
                          }
                          style={{ width: 130 }}
                        />
                      </td>
                      <td>
                        <button type="button" disabled={loading} onClick={() => void handleSaveRpm(k.key_id)}>
                          Save
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </section>
      )}
    </main>
  );
}

export default App;
