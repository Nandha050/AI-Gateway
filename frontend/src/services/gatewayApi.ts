import type {
  ApiKeyRateLimitItem,
  ApiKeyRateLimitListResponse,
  CacheConfig,
  CacheEntriesResponse,
  CacheStats,
  ChatCompletionRequest,
  ChatCompletionResult,
  GatewayCallOptions,
  GuardrailAuditResponse,
  GuardrailPolicy,
  GuardrailTestResponse,
  RoutingHeaders,
  TeamBudget,
  TeamBudgetUpsert,
  UsageHistoryResponse,
  UsageSummary,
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

async function apiRequest<T>(
  baseUrl: string,
  apiKey: string,
  path: string,
  init?: RequestInit
): Promise<T> {
  const response = await fetch(normalizeUrl(baseUrl, path), {
    ...init,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey.trim()}`,
      ...(init?.headers ?? {}),
    },
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data?.error?.message || `HTTP ${response.status}`);
  }
  return data as T;
}

export function fetchUsageSummary(baseUrl: string, apiKey: string): Promise<UsageSummary> {
  return apiRequest<UsageSummary>(baseUrl, apiKey, "/api/usage/team");
}

export function fetchUsageHistory(
  baseUrl: string,
  apiKey: string,
  page = 1,
  pageSize = 10
): Promise<UsageHistoryResponse> {
  return apiRequest<UsageHistoryResponse>(
    baseUrl,
    apiKey,
    `/api/usage/history?page=${page}&page_size=${pageSize}`
  );
}

export function fetchTeamBudget(baseUrl: string, apiKey: string): Promise<TeamBudget> {
  return apiRequest<TeamBudget>(baseUrl, apiKey, "/api/budgets/team");
}

export function saveTeamBudget(
  baseUrl: string,
  apiKey: string,
  payload: TeamBudgetUpsert
): Promise<TeamBudget> {
  return apiRequest<TeamBudget>(baseUrl, apiKey, "/api/budgets/team", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function fetchRateLimits(
  baseUrl: string,
  apiKey: string
): Promise<ApiKeyRateLimitListResponse> {
  return apiRequest<ApiKeyRateLimitListResponse>(baseUrl, apiKey, "/api/rate-limits/keys");
}

export function updateKeyRateLimit(
  baseUrl: string,
  apiKey: string,
  keyId: string,
  rpmLimit: number | null
): Promise<ApiKeyRateLimitItem> {
  return apiRequest<ApiKeyRateLimitItem>(baseUrl, apiKey, `/api/rate-limits/keys/${keyId}`, {
    method: "PUT",
    body: JSON.stringify({ rpm_limit: rpmLimit }),
  });
}

export function fetchCacheStats(baseUrl: string, apiKey: string): Promise<CacheStats> {
  return apiRequest<CacheStats>(baseUrl, apiKey, "/api/cache/stats/team");
}

export function fetchCacheConfig(baseUrl: string, apiKey: string): Promise<CacheConfig> {
  return apiRequest<CacheConfig>(baseUrl, apiKey, "/api/cache/config");
}

export function updateCacheConfig(
  baseUrl: string,
  apiKey: string,
  payload: { enabled?: boolean; similarity_threshold?: number; ttl_seconds?: number }
): Promise<CacheConfig> {
  return apiRequest<CacheConfig>(baseUrl, apiKey, "/api/cache/config", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function fetchCacheEntries(
  baseUrl: string,
  apiKey: string,
  page = 1,
  pageSize = 10
): Promise<CacheEntriesResponse> {
  return apiRequest<CacheEntriesResponse>(
    baseUrl,
    apiKey,
    `/api/cache/entries?page=${page}&page_size=${pageSize}`
  );
}

export function deleteCacheEntry(
  baseUrl: string,
  apiKey: string,
  entryId: string
): Promise<{ invalidated_count: number }> {
  return apiRequest<{ invalidated_count: number }>(
    baseUrl,
    apiKey,
    `/api/cache/entries/${entryId}`,
    { method: "DELETE" }
  );
}

export function clearTeamCache(
  baseUrl: string,
  apiKey: string
): Promise<{ invalidated_count: number }> {
  return apiRequest<{ invalidated_count: number }>(baseUrl, apiKey, "/api/cache/team", {
    method: "DELETE",
  });
}

export function fetchGuardrailPolicy(
  baseUrl: string,
  apiKey: string
): Promise<GuardrailPolicy> {
  return apiRequest<GuardrailPolicy>(baseUrl, apiKey, "/api/guardrails/policy");
}

export function saveGuardrailPolicy(
  baseUrl: string,
  apiKey: string,
  payload: Omit<GuardrailPolicy, "team_id">
): Promise<GuardrailPolicy> {
  return apiRequest<GuardrailPolicy>(baseUrl, apiKey, "/api/guardrails/policy", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function fetchGuardrailAudit(
  baseUrl: string,
  apiKey: string,
  page = 1,
  pageSize = 10
): Promise<GuardrailAuditResponse> {
  return apiRequest<GuardrailAuditResponse>(
    baseUrl,
    apiKey,
    `/api/guardrails/audit?page=${page}&page_size=${pageSize}`
  );
}

export function testGuardrailText(
  baseUrl: string,
  apiKey: string,
  text: string
): Promise<GuardrailTestResponse> {
  return apiRequest<GuardrailTestResponse>(baseUrl, apiKey, "/api/guardrails/test", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}
