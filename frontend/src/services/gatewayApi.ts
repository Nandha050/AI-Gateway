import type {
  ChatCompletionRequest,
  ChatCompletionResult,
  GatewayCallOptions,
  RoutingHeaders,
} from "../types/gateway";

function readRoutingHeaders(headers: Headers): RoutingHeaders {
  return {
    provider: headers.get("X-Tomato-Provider"),
    model: headers.get("X-Tomato-Model"),
    strategy: headers.get("X-Tomato-Strategy"),
    attempts: headers.get("X-Tomato-Attempts"),
    fallbackUsed: headers.get("X-Tomato-Fallback-Used") === "true",
    chaosTriggered: headers.get("X-Tomato-Chaos-Triggered") === "true",
  };
}

function buildHeaders(options: GatewayCallOptions): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Authorization: `Bearer ${options.apiKey.trim()}`,
  };
  if (options.strategy) {
    headers["X-Tomato-Strategy"] = options.strategy;
  }
  if (options.chaosHeader?.trim()) {
    headers["X-Tomato-Chaos"] = options.chaosHeader.trim();
  }
  return headers;
}

function normalizeUrl(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/+$/, "")}${path}`;
}

export async function sendChatCompletion(
  payload: ChatCompletionRequest,
  options: GatewayCallOptions
): Promise<ChatCompletionResult> {
  const response = await fetch(
    normalizeUrl(options.baseUrl, "/v1/chat/completions"),
    {
      method: "POST",
      headers: buildHeaders(options),
      body: JSON.stringify({ ...payload, stream: false }),
      signal: options.signal,
    }
  );
  const routing = readRoutingHeaders(response.headers);
  const data = await response.json();
  if (!response.ok) {
    const msg = data?.error?.message || `HTTP ${response.status}`;
    throw new Error(msg);
  }
  const choice = data?.choices?.[0];
  return {
    content: choice?.message?.content ?? "",
    toolCalls: choice?.message?.tool_calls ?? null,
    usage: data?.usage ?? null,
    routing,
    raw: data,
  };
}

export async function streamChatCompletion(
  payload: ChatCompletionRequest,
  options: GatewayCallOptions,
  onChunk: (deltaText: string, rawChunk: unknown) => void
): Promise<RoutingHeaders> {
  const response = await fetch(
    normalizeUrl(options.baseUrl, "/v1/chat/completions"),
    {
      method: "POST",
      headers: buildHeaders(options),
      body: JSON.stringify({ ...payload, stream: true }),
      signal: options.signal,
    }
  );
  const routing = readRoutingHeaders(response.headers);
  if (!response.ok) {
    let msg = `HTTP ${response.status}`;
    try {
      const errData = await response.json();
      msg = errData?.error?.message || msg;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(msg);
  }
  if (!response.body) {
    throw new Error("Streaming response body is empty.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data:")) continue;
        const dataStr = trimmed.slice(5).trim();
        if (!dataStr || dataStr === "[DONE]") continue;
        const parsed = JSON.parse(dataStr);
        if (parsed?.error) {
          throw new Error(parsed.error.message || "Stream error.");
        }
        const delta = parsed?.choices?.[0]?.delta;
        const text = typeof delta?.content === "string" ? delta.content : "";
        onChunk(text, parsed);
      }
    }
  } finally {
    reader.releaseLock();
  }

  return routing;
}
