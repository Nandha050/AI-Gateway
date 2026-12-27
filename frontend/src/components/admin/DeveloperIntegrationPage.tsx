import React, { useEffect, useState } from "react";
import {
  fetchProvidersHealth,
  type ProviderHealthItem,
} from "../../services/controlPlaneApi";
import { Badge, CopyButton } from "../ui/Primitives";

interface Props {
  baseUrl: string;
}

export function DeveloperIntegrationPage({ baseUrl }: Props) {
  const cleanUrl = baseUrl.replace(/\/+$/, "");
  const endpoint = `${cleanUrl}/v1/chat/completions`;
  const [providers, setProviders] = useState<ProviderHealthItem[]>([]);
  const [lang, setLang] = useState<"python" | "javascript" | "curl" | "streaming" | "tools">("python");

  useEffect(() => {
    void fetchProvidersHealth(cleanUrl)
      .then((res) => setProviders(res.providers))
      .catch(() => setProviders([]));
  }, [cleanUrl]);

  const snippets: Record<typeof lang, string> = {
    python: `import requests

url = "${endpoint}"

headers = {
    "Authorization": "Bearer YOUR_TEAM_API_KEY",
    "Content-Type": "application/json",
    # Optional routing override: "cheapest" | "fastest" | "best_quality"
    "X-Tomato-Strategy": "cheapest",
}

payload = {
    "model": "auto",
    "messages": [
        {
            "role": "user",
            "content": "Explain artificial intelligence in two sentences."
        }
    ]
}

response = requests.post(url, headers=headers, json=payload, timeout=60)
response.raise_for_status()
print(response.json())`,
    javascript: `const response = await fetch("${endpoint}", {
  method: "POST",
  headers: {
    "Authorization": "Bearer YOUR_TEAM_API_KEY",
    "Content-Type": "application/json"
  },
  body: JSON.stringify({
    model: "auto",
    messages: [
      {
        role: "user",
        content: "Explain artificial intelligence."
      }
    ]
  })
});

const result = await response.json();
console.log(result);`,
    curl: `curl -X POST "${endpoint}" \\
  -H "Authorization: Bearer YOUR_TEAM_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "Hello from Tomato AI"}]
  }'`,
    streaming: `curl -N -X POST "${endpoint}" \\
  -H "Authorization: Bearer YOUR_TEAM_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "auto",
    "stream": true,
    "messages": [{"role": "user", "content": "Write a haiku about APIs."}]
  }'`,
    tools: `{
  "model": "auto",
  "messages": [{"role": "user", "content": "What is 25 multiplied by 4?"}],
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "multiply",
        "description": "Multiply two numbers",
        "parameters": {
          "type": "object",
          "properties": {
            "a": {"type": "number"},
            "b": {"type": "number"}
          },
          "required": ["a", "b"]
        }
      }
    }
  ],
  "tool_choice": "auto"
}`,
  };

  return (
    <div style={{ display: "grid", gap: 18 }}>
      <div className="page-header">
        <div>
          <h1>Developer Integration</h1>
          <p>Everything teams need to call the OpenAI-compatible Tomato AI Gateway securely.</p>
        </div>
        <div className="btn-row">
          <a className="btn" href={`${cleanUrl}/docs`} target="_blank" rel="noreferrer">
            OpenAPI Docs (/docs)
          </a>
          <a className="btn" href={`${cleanUrl}/openapi.json`} target="_blank" rel="noreferrer">
            openapi.json
          </a>
        </div>
      </div>

      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Gateway Connection Info</h2>
            <p className="card-subtitle">Replace localhost with your deployed HTTPS gateway URL in production.</p>
          </div>
        </div>
        <div className="grid-2" style={{ gap: 12 }}>
          <div>
            <div className="muted" style={{ fontSize: 12, marginBottom: 4 }}>Gateway Base URL</div>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <code style={{ flex: 1, padding: "6px 10px" }}>{cleanUrl}</code>
              <CopyButton text={cleanUrl} />
            </div>
          </div>
          <div>
            <div className="muted" style={{ fontSize: 12, marginBottom: 4 }}>Chat Completions Endpoint</div>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <code style={{ flex: 1, padding: "6px 10px" }}>{endpoint}</code>
              <CopyButton text={endpoint} />
            </div>
          </div>
          <div style={{ gridColumn: "1 / -1" }}>
            <div className="muted" style={{ fontSize: 12, marginBottom: 4 }}>Authentication Header</div>
            <code style={{ display: "block", padding: "6px 10px" }}>
              Authorization: Bearer YOUR_TEAM_API_KEY
            </code>
          </div>
        </div>
        {providers.length > 0 && (
          <div style={{ marginTop: 14, display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <span className="muted" style={{ fontSize: 12 }}>Live provider status:</span>
            {providers.map((p) => (
              <Badge key={p.name} tone={p.available ? "ok" : p.configured ? "warn" : "neutral"}>
                {p.name}: {p.available ? "available" : p.configured ? "degraded" : "unconfigured"}
              </Badge>
            ))}
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-header">
          <div className="btn-row">
            {(
              [
                ["python", "Python"],
                ["javascript", "JavaScript"],
                ["curl", "cURL"],
                ["streaming", "Streaming (SSE)"],
                ["tools", "Tool Calling"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={`btn btn-sm ${lang === id ? "btn-primary" : ""}`}
                onClick={() => setLang(id)}
              >
                {label}
              </button>
            ))}
          </div>
          <CopyButton text={snippets[lang]} label="Copy Snippet" className="btn btn-sm" />
        </div>
        <pre>{snippets[lang]}</pre>
      </section>

      <section className="card">
        <div className="card-header">
          <h2 className="card-title">Integration Guide</h2>
        </div>
        <ol style={{ margin: 0, paddingLeft: 20, display: "grid", gap: 8, fontSize: 13 }}>
          <li><strong>Obtain a team API key:</strong> Ask the platform administrator to create a team and issue a <code>tai_...</code> key from <em>Teams</em> or <em>API Keys</em>. It is shown once.</li>
          <li><strong>Authenticate:</strong> Send <code>Authorization: Bearer YOUR_TEAM_API_KEY</code> on every request. Never call provider APIs directly from client applications.</li>
          <li><strong>Call chat completions:</strong> Send OpenAI-compatible JSON to <code>POST /v1/chat/completions</code>.</li>
          <li><strong>Use automatic routing:</strong> Set <code>&quot;model&quot;: &quot;auto&quot;</code> and optionally pass <code>X-Tomato-Strategy: cheapest | fastest | best_quality</code>.</li>
          <li><strong>Enable streaming:</strong> Set <code>&quot;stream&quot;: true</code> to receive Server-Sent Events terminated by <code>data: [DONE]</code>.</li>
          <li><strong>Tool calling:</strong> Supply <code>tools</code> and <code>tool_choice</code>. The gateway validates schemas and returns tool calls to your app (never executing arbitrary code server-side).</li>
          <li><strong>Budgets & RPM:</strong> Requests exceeding team INR budgets or key RPM limits return standardized <code>HTTP 429</code> responses with <code>Retry-After</code> and <code>X-RateLimit-*</code> headers.</li>
          <li><strong>Guardrails:</strong> PII is redacted/blocked and blocked topics return <code>HTTP 400</code> (<code>code: &quot;blocked_topic&quot;</code>).</li>
          <li><strong>Error format:</strong> All errors return OpenAI-compatible <code>&#123;&quot;error&quot;: &#123;&quot;message&quot;, &quot;type&quot;, &quot;param&quot;, &quot;code&quot;&#125;&#125;</code> payloads.</li>
          <li><strong>Usage & traces:</strong> Every request emits non-blocking Redis Streams traces viewable in <em>Cost &amp; Usage</em> and <em>Observability</em>.</li>
        </ol>
      </section>
    </div>
  );
}
