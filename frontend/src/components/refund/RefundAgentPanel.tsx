import React, { useCallback, useEffect, useState } from "react";
import {
  fetchMockOrders,
  fetchRefundAgentHealth,
  sendRefundAgentChat,
  type OrderPublicDetails,
  type RefundAgentChatResponse,
  type RefundAgentHealthResponse,
} from "../../services/refundAgentService";
import { Badge, EmptyState, formatInr } from "../ui/Primitives";

interface Props {
  baseUrl: string;
  apiKey: string;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

interface ConversationEntry {
  id: string;
  role: "user" | "assistant";
  content: string;
  meta?: RefundAgentChatResponse;
}

const QUICK_SCENARIOS = [
  { label: "ORD101 (Eligible ₹1,500)", text: "I purchased order ORD101, but the product arrived damaged. Can I get a refund?" },
  { label: "ORD102 (Not Eligible)", text: "Please refund my order ORD102." },
  { label: "ORD103 (Shipped)", text: "Can I get a refund for order ORD103?" },
  { label: "ORD999 (Unknown)", text: "I want a refund for order ORD999." },
  { label: "Missing Order ID", text: "I want a refund for my damaged headphones." },
];

export function RefundAgentPanel({ baseUrl, apiKey, onError, onNotice }: Props) {
  const [health, setHealth] = useState<RefundAgentHealthResponse | null>(null);
  const [orders, setOrders] = useState<OrderPublicDetails[]>([]);
  const [message, setMessage] = useState(QUICK_SCENARIOS[0].text);
  const [model, setModel] = useState("auto");
  const [strategy, setStrategy] = useState<"cheapest" | "fastest" | "best_quality">("cheapest");
  const [loading, setLoading] = useState(false);
  const [conversation, setConversation] = useState<ConversationEntry[]>([]);
  const [latestResponse, setLatestResponse] = useState<RefundAgentChatResponse | null>(null);

  const loadHealthAndOrders = useCallback(async () => {
    try {
      const h = await fetchRefundAgentHealth(baseUrl);
      setHealth(h);
    } catch (err) {
      setHealth(null);
      onError(err instanceof Error ? err.message : "Failed to check refund agent health.");
    }
    if (!apiKey.trim()) return;
    try {
      const data = await fetchMockOrders(baseUrl, apiKey);
      setOrders(data.items);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to load orders.");
    }
  }, [baseUrl, apiKey, onError]);

  useEffect(() => {
    void loadHealthAndOrders();
  }, [loadHealthAndOrders]);

  async function handleSend(event: React.FormEvent) {
    event.preventDefault();
    if (!apiKey.trim()) {
      onError("Enter a team API key (tai_...) in the top connection bar to run the Refund Agent.");
      return;
    }
    const trimmed = message.trim();
    if (!trimmed) return;

    onError(null);
    onNotice(null);
    setLoading(true);
    const history = conversation.map((entry) => ({ role: entry.role, content: entry.content }));
    setConversation((prev) => [...prev, { id: `u_${Date.now()}`, role: "user", content: trimmed }]);

    try {
      const res = await sendRefundAgentChat(baseUrl, apiKey, { message: trimmed, model, strategy, history });
      setLatestResponse(res);
      setConversation((prev) => [...prev, { id: `a_${Date.now()}`, role: "assistant", content: res.message, meta: res }]);
      setMessage("");
      onNotice(`Completed in ${res.iterations} gateway round(s), ${res.tool_calls.length} tool call(s).`);
      await loadHealthAndOrders();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Refund agent request failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <section className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
        <div>
          <h2 className="card-title">Agent Status</h2>
          {health ? (
            <div className="muted" style={{ fontSize: 12.5, display: "flex", flexWrap: "wrap", gap: 8, marginTop: 4 }}>
              <Badge tone={health.enabled ? "ok" : "err"}>{health.enabled ? "Enabled" : "Disabled"}</Badge>
              <Badge tone={health.gateway_reachable ? "ok" : "err"}>
                Gateway: {health.gateway_reachable ? "Reachable" : "Unreachable"}
              </Badge>
              <span>Model: <code>{health.model}</code></span>
              <span>Max iterations: {health.max_iterations}</span>
            </div>
          ) : (
            <div className="muted" style={{ fontSize: 12.5 }}>Checking /api/refund-agent/health...</div>
          )}
        </div>
        <div className="btn-row">
          <button type="button" className="btn btn-sm" onClick={() => void loadHealthAndOrders()} disabled={loading}>Refresh</button>
          <button type="button" className="btn btn-sm" onClick={() => { setConversation([]); setLatestResponse(null); }} disabled={loading}>Clear Chat</button>
        </div>
      </section>

      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Mock Orders Database</h2>
            <p className="card-subtitle">Deterministic test orders stored in PostgreSQL (ORD101–ORD105)</p>
          </div>
        </div>
        {orders.length === 0 ? (
          <EmptyState
            title={apiKey.trim() ? "No mock orders loaded" : "Team API key required"}
            description={apiKey.trim() ? "Click Refresh to fetch mock orders." : "Enter a team API key in the top bar to load mock orders."}
          />
        ) : (
          <div className="table-wrap">
            <table className="table table-compact">
              <thead>
                <tr><th>Order ID</th><th>Product</th><th>Amount</th><th>Order Status</th><th>Return Eligible</th><th>Refund Status</th><th>Refund Amount</th></tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.order_id}>
                    <td><code>{o.order_id}</code></td>
                    <td>{o.product_name}</td>
                    <td>{formatInr(o.amount)}</td>
                    <td><Badge tone="neutral">{o.status}</Badge></td>
                    <td>{o.return_eligible ? <Badge tone="ok">Yes</Badge> : <Badge tone="err">No</Badge>}</td>
                    <td>
                      <Badge tone={o.refund_status === "refunded" ? "ok" : o.refund_status === "rejected" ? "err" : o.refund_status === "processing" ? "warn" : "neutral"}>
                        {o.refund_status}
                      </Badge>
                    </td>
                    <td>{o.refund_amount != null ? formatInr(o.refund_amount) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card" style={{ display: "grid", gap: 14 }}>
        <div className="card-header">
          <div>
            <h2 className="card-title">Customer Conversation</h2>
            <p className="card-subtitle">Every LLM round trip goes exclusively through Tomato Gateway (model: auto).</p>
          </div>
        </div>
        <div className="btn-row">
          {QUICK_SCENARIOS.map((s) => (
            <button key={s.label} type="button" className="btn btn-sm" onClick={() => setMessage(s.text)}>
              {s.label}
            </button>
          ))}
        </div>
        <form onSubmit={handleSend} style={{ display: "grid", gap: 12 }}>
          <div className="grid-2" style={{ gap: 12 }}>
            <label>
              Gateway Model
              <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="auto" />
            </label>
            <label>
              Routing Strategy
              <select value={strategy} onChange={(e) => setStrategy(e.target.value as "cheapest" | "fastest" | "best_quality")}>
                <option value="cheapest">cheapest</option>
                <option value="fastest">fastest</option>
                <option value="best_quality">best_quality</option>
              </select>
            </label>
          </div>
          <label>
            Customer Message
            <textarea rows={3} value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Describe your refund request and order ID..." />
          </label>
          <div>
            <button type="submit" className="btn btn-primary" disabled={loading}>
              {loading ? "Agent working via Tomato Gateway..." : "Send to Refund Agent"}
            </button>
          </div>
        </form>

        {conversation.length > 0 && (
          <div style={{ display: "grid", gap: 10 }}>
            {conversation.map((entry) => (
              <div
                key={entry.id}
                style={{
                  padding: "10px 12px",
                  borderRadius: 6,
                  background: entry.role === "user" ? "var(--info-bg)" : "var(--bg-subtle)",
                  border: "1px solid var(--border)",
                }}
              >
                <div style={{ fontSize: 11.5, fontWeight: 700, marginBottom: 4, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                  <span>{entry.role === "user" ? "Customer" : "Refund Agent"}</span>
                  {entry.meta?.refund_status && (
                    <Badge tone={entry.meta.refund_status === "refunded" ? "ok" : entry.meta.refund_status === "rejected" ? "err" : "warn"}>
                      {entry.meta.refund_status}
                      {entry.meta.refund_amount != null ? ` · ${formatInr(entry.meta.refund_amount)}` : ""}
                    </Badge>
                  )}
                </div>
                <div style={{ whiteSpace: "pre-wrap", fontSize: 13 }}>{entry.content}</div>
              </div>
            ))}
          </div>
        )}
      </section>

      {latestResponse && (
        <section className="card" style={{ display: "grid", gap: 14 }}>
          <h2 className="card-title">Agent Activity &amp; Gateway Trace</h2>
          {latestResponse.tool_calls.length > 0 && (
            <div className="sub-card">
              <strong style={{ fontSize: 13 }}>Tool Execution Trace</strong>
              <ol style={{ margin: "8px 0 0", paddingLeft: 18, display: "grid", gap: 8, fontSize: 12.5 }}>
                {latestResponse.tool_calls.map((tc) => (
                  <li key={tc.step}>
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                      <code>{tc.tool_name}({JSON.stringify(tc.arguments)})</code>
                      <Badge tone={tc.succeeded ? "ok" : "err"}>{tc.succeeded ? "ok" : "error"}</Badge>
                    </div>
                    <div className="muted" style={{ marginTop: 3 }}>
                      <code>{JSON.stringify(tc.result)}</code>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          )}
          {latestResponse.gateway_rounds.length > 0 && (
            <div>
              <div className="muted" style={{ fontSize: 12, marginBottom: 6 }}>
                Total tokens: <strong>{latestResponse.total_tokens}</strong> (in: {latestResponse.total_input_tokens} / out: {latestResponse.total_output_tokens})
              </div>
              <div className="table-wrap">
                <table className="table table-compact">
                  <thead><tr><th>Round</th><th>Request ID</th><th>Provider</th><th>Model</th><th>Strategy</th><th>Tokens</th></tr></thead>
                  <tbody>
                    {latestResponse.gateway_rounds.map((r) => (
                      <tr key={r.round_number}>
                        <td>{r.round_number}</td>
                        <td><code>{r.request_id ?? "—"}</code></td>
                        <td>{r.provider ?? "—"}</td>
                        <td><code>{r.model ?? "—"}</code></td>
                        <td>{r.strategy ?? "—"}</td>
                        <td>{r.total_tokens}</td>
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
