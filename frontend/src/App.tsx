import React, { useState } from "react";
import { sendChatCompletion, streamChatCompletion } from "./services/gatewayApi";
import type {
  RoutingHeaders,
  RoutingStrategy,
  ToolDefinition,
} from "./types/gateway";

const SAMPLE_MULTIPLY_TOOL: ToolDefinition = {
  type: "function",
  function: {
    name: "multiply",
    description: "Multiply two numbers",
    parameters: {
      type: "object",
      properties: {
        a: { type: "number" },
        b: { type: "number" },
      },
      required: ["a", "b"],
    },
  },
};

export function App() {
  const [baseUrl, setBaseUrl] = useState("http://localhost:8000");
  const [apiKey, setApiKey] = useState("");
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

  async function handleSend(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setResponseText("");
    setToolCalls(null);
    setRouting(null);

    if (!apiKey.trim()) {
      setError("Enter a team API key (tai_...). Never enter provider API keys here.");
      return;
    }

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
          if (deltaText) {
            setResponseText((prev) => prev + deltaText);
          }
          const tc = (rawChunk as { choices?: Array<{ delta?: { tool_calls?: unknown[] } }> })
            ?.choices?.[0]?.delta?.tool_calls;
          if (tc) {
            setToolCalls((prev) => [...(prev ?? []), ...tc]);
          }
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

  return (
    <main style={{ maxWidth: 820, margin: "2rem auto", fontFamily: "system-ui, sans-serif", padding: "0 1rem" }}>
      <h1>Tomato AI Gateway Tester</h1>
      <p style={{ color: "#555" }}>
        Developer test client for Phase 2 routing, SSE streaming, tool calling, fallback, and chaos headers.
      </p>

      <form onSubmit={handleSend} style={{ display: "grid", gap: "0.75rem" }}>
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
          <textarea
            rows={4}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            style={{ width: "100%" }}
          />
        </label>

        <button type="submit" disabled={loading} style={{ padding: "0.6rem 1.2rem", cursor: "pointer" }}>
          {loading ? "Sending..." : "Send Request"}
        </button>
      </form>

      {error && (
        <section style={{ marginTop: "1rem", padding: "0.75rem", background: "#fee2e2", color: "#991b1b" }}>
          <strong>Error:</strong> {error}
        </section>
      )}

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
          <pre style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>
            {JSON.stringify(toolCalls, null, 2)}
          </pre>
        </section>
      )}
    </main>
  );
}

export default App;
