import React, { useCallback, useEffect, useState } from "react";
import {
  fetchMockOrders,
  fetchRefundAgentHealth,
  sendRefundAgentChat,
  type OrderPublicDetails,
  type RefundAgentChatResponse,
  type RefundAgentHealthResponse,
} from "../../services/refundAgentService";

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

const STATUS_STYLES: Record<string, { bg: string; fg: string }> = {
  refunded: { bg: "#dcfce7", fg: "#166534" },
  processing: { bg: "#fef3c7", fg: "#92400e" },
  rejected: { bg: "#fee2e2", fg: "#991b1b" },
  none: { bg: "#e5e7eb", fg: "#374151" },
};

const QUICK_SCENARIOS = [
  {
    label: "ORD101 (Eligible ₹1,500)",
    text: "I purchased order ORD101, but the product arrived damaged. Can I get a refund?",
  },
  {
    label: "ORD102 (Not Eligible)",
    text: "Please refund my order ORD102.",
  },
  {
    label: "ORD103 (Shipped)",
    text: "Can I get a refund for order ORD103?",
  },
  {
    label: "ORD999 (Unknown)",
    text: "I want a refund for order ORD999.",
  },
  {
    label: "Missing Order ID",
    text: "I want a refund for my damaged headphones.",
  },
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
      onError("Enter a team API key (tai_...) to run the Refund Agent.");
      return;
    }
    const trimmed = message.trim();
    if (!trimmed) return;

    onError(null);
    onNotice(null);
    setLoading(true);

    const history = conversation.map((entry) => ({
      role: entry.role,
      content: entry.content,
    }));

    setConversation((prev) => [
      ...prev,
      { id: `u_${Date.now()}`, role: "user", content: trimmed },
    ]);

    try {
      const res = await sendRefundAgentChat(baseUrl, apiKey, {
        message: trimmed,
        model,
        strategy,
        history,
      });
      setLatestResponse(res);
      setConversation((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}`,
          role: "assistant",
          content: res.message,
          meta: res,
        },
      ]);
      setMessage("");
      onNotice(
        `Completed in ${res.iterations} gateway round(s), ${res.tool_calls.length} tool call(s).`
      );
      await loadHealthAndOrders();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Refund agent request failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <section style={{ display: "grid", gap: "1rem" }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "0.75rem",
          background: "#f3f4f6",
          borderRadius: 4,
          flexWrap: "wrap",
          gap: "0.5rem",
        }}
      >
        <div>
          <strong>Refund Resolution Agent (M8)</strong>
          {health && (
            <div style={{ fontSize: "0.85rem", color: "#374151" }}>
              Status: {health.enabled ? "Enabled" : "Disabled"} | Gateway:{" "}
              {health.gateway_reachable ? "Reachable" : "Unreachable"} ({health.gateway_url}) |
              Default model: <code>{health.model}</code>
            </div>
          )}
        </div>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <button type="button" onClick={() => void loadHealthAndOrders()} disabled={loading}>
            Refresh
          </button>
          <button
            type="button"
            onClick={() => {
              setConversation([]);
              setLatestResponse(null);
            }}
            disabled={loading}
          >
            Clear Chat
          </button>
        </div>
      </div>

      {orders.length > 0 && (
        <div>
          <h3 style={{ margin: "0 0 0.4rem 0" }}>Mock Orders Database</h3>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem" }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "2px solid #ddd" }}>
                <th>Order ID</th>
                <th>Product</th>
                <th>Amount</th>
                <th>Status</th>
                <th>Return Eligible</th>
                <th>Refund Status</th>
                <th>Refund Amount</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((o) => {
                const badge = STATUS_STYLES[o.refund_status] ?? STATUS_STYLES.none;
                return (
                  <tr key={o.order_id} style={{ borderBottom: "1px solid #eee" }}>
                    <td><code>{o.order_id}</code></td>
                    <td>{o.product_name}</td>
                    <td>₹{o.amount}</td>
                    <td>{o.status}</td>
                    <td>{o.return_eligible ? "Yes" : "No"}</td>
                    <td>
                      <span
                        style={{
                          padding: "0.1rem 0.45rem",
                          borderRadius: 4,
                          background: badge.bg,
                          color: badge.fg,
                          fontSize: "0.8rem",
                        }}
                      >
                        {o.refund_status}
                      </span>
                    </td>
                    <td>{o.refund_amount != null ? `₹${o.refund_amount}` : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
        {QUICK_SCENARIOS.map((s) => (
          <button
            key={s.label}
            type="button"
            onClick={() => setMessage(s.text)}
            style={{ fontSize: "0.8rem", padding: "0.25rem 0.6rem", cursor: "pointer" }}
          >
            {s.label}
          </button>
        ))}
      </div>

      <form onSubmit={handleSend} style={{ display: "grid", gap: "0.6rem" }}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.6rem" }}>
          <label>
            Gateway Model
            <input
              value={model}
              onChange={(e) => setModel(e.target.value)}
              style={{ width: "100%" }}
              placeholder="auto"
            />
          </label>
          <label>
            Routing Strategy
            <select
              value={strategy}
              onChange={(e) =>
                setStrategy(e.target.value as "cheapest" | "fastest" | "best_quality")
              }
              style={{ width: "100%" }}
            >
              <option value="cheapest">cheapest</option>
              <option value="fastest">fastest</option>
              <option value="best_quality">best_quality</option>
            </select>
          </label>
        </div>
        <label>
          Customer Message
          <textarea
            rows={3}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="Describe your refund request and order ID..."
            style={{ width: "100%" }}
          />
        </label>
        <button type="submit" disabled={loading} style={{ padding: "0.55rem 1rem", cursor: "pointer" }}>
          {loading ? "Agent working via Tomato Gateway..." : "Send to Refund Agent"}
        </button>
      </form>

      {conversation.length > 0 && (
        <div style={{ display: "grid", gap: "0.6rem", border: "1px solid #ddd", padding: "0.75rem" }}>
          <h3 style={{ margin: 0 }}>Conversation</h3>
          {conversation.map((entry) => (
            <div
              key={entry.id}
              style={{
                padding: "0.6rem",
                borderRadius: 4,
                background: entry.role === "user" ? "#eff6ff" : "#f9fafb",
                border: "1px solid #e5e7eb",
              }}
            >
              <div style={{ fontSize: "0.75rem", fontWeight: 700, marginBottom: "0.25rem" }}>
                {entry.role === "user" ? "Customer" : "Refund Agent"}
                {entry.meta?.refund_status && (
                  <span style={{ marginLeft: "0.5rem", fontWeight: 400 }}>
                    [Status: {entry.meta.refund_status}
                    {entry.meta.refund_amount != null
                      ? ` | Amount: ₹${entry.meta.refund_amount} ${entry.meta.currency ?? "INR"}`
                      : ""}
                    ]
                  </span>
                )}
              </div>
              <div style={{ whiteSpace: "pre-wrap" }}>{entry.content}</div>
            </div>
          ))}
        </div>
      )}

      {latestResponse && (
        <div style={{ display: "grid", gap: "0.75rem" }}>
          {latestResponse.tool_calls.length > 0 && (
            <div style={{ padding: "0.75rem", background: "#f3f4f6", borderRadius: 4 }}>
              <strong>Tool Execution Trace</strong>
              <ol style={{ margin: "0.4rem 0 0 1.25rem", fontSize: "0.85rem" }}>
                {latestResponse.tool_calls.map((tc) => (
                  <li key={tc.step} style={{ marginBottom: "0.3rem" }}>
                    <code>{tc.tool_name}({JSON.stringify(tc.arguments)})</code>{" "}
                    <span style={{ color: tc.succeeded ? "#166534" : "#991b1b" }}>
                      [{tc.succeeded ? "ok" : "error"}]
                    </span>
                    <div style={{ color: "#374151" }}>
                      <code>{JSON.stringify(tc.result)}</code>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          )}

          {latestResponse.gateway_rounds.length > 0 && (
            <div style={{ padding: "0.75rem", background: "#f3f4f6", borderRadius: 4 }}>
              <strong>Gateway Trace Rounds (check Observability tab)</strong>
              <div style={{ fontSize: "0.82rem", marginTop: "0.3rem" }}>
                Total tokens: {latestResponse.total_tokens} (in:{" "}
                {latestResponse.total_input_tokens} / out: {latestResponse.total_output_tokens})
              </div>
              <table
                style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.82rem", marginTop: "0.4rem" }}
              >
                <thead>
                  <tr style={{ textAlign: "left", borderBottom: "1px solid #ccc" }}>
                    <th>Round</th>
                    <th>Request ID</th>
                    <th>Provider</th>
                    <th>Model</th>
                    <th>Strategy</th>
                    <th>Tokens</th>
                  </tr>
                </thead>
                <tbody>
                  {latestResponse.gateway_rounds.map((r) => (
                    <tr key={r.round_number} style={{ borderBottom: "1px solid #e5e7eb" }}>
                      <td>{r.round_number}</td>
                      <td><code>{r.request_id ?? "—"}</code></td>
                      <td>{r.provider ?? "—"}</td>
                      <td>{r.model ?? "—"}</td>
                      <td>{r.strategy ?? "—"}</td>
                      <td>{r.total_tokens}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
