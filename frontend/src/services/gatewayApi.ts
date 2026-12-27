import type {
  ApiKeyRateLimitItem,
  ApiKeyRateLimitListResponse,
  CacheConfig,
  CacheEntriesResponse,
  CacheStats,
  ChatCompletionRequest,
  ChatCompletionResult,
  DatasetItem,
  DatasetListResponse,
  EvalReportResponse,
  EvalResultsResponse,
  EvalRunItem,
  EvalRunListResponse,
  GatewayCallOptions,
  GuardrailAuditResponse,
  GuardrailPolicy,
  GuardrailTestResponse,
  PromptItem,
  PromptListResponse,
  PromptMessageTemplate,
  PromptVariableDef,
  PromptVersionCompare,
  PromptVersionItem,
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
    cacheStatus: headers.get("X-Tomato-Cache"),
    cacheSimilarity: headers.get("X-Tomato-Cache-Similarity"),
    piiRedacted: headers.get("X-Tomato-PII-Redacted") === "true",
    requestId: headers.get("X-Tomato-Request-Id"),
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


// Phase 5: Prompt Registry
export function fetchPrompts(
  baseUrl: string,
  apiKey: string,
  search = "",
  category = ""
): Promise<PromptListResponse> {
  const params = new URLSearchParams({ page: "1", page_size: "50" });
  if (search.trim()) params.set("search", search.trim());
  if (category.trim()) params.set("category", category.trim());
  return apiRequest<PromptListResponse>(baseUrl, apiKey, `/api/prompts?${params.toString()}`);
}

export function createPrompt(
  baseUrl: string,
  apiKey: string,
  payload: {
    name: string;
    description?: string;
    category?: string;
    messages?: PromptMessageTemplate[];
    variable_schema?: PromptVariableDef[];
    change_notes?: string;
  }
): Promise<PromptItem> {
  return apiRequest<PromptItem>(baseUrl, apiKey, "/api/prompts", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function fetchPromptVersions(
  baseUrl: string,
  apiKey: string,
  promptId: string
): Promise<PromptVersionItem[]> {
  return apiRequest<PromptVersionItem[]>(baseUrl, apiKey, `/api/prompts/${promptId}/versions`);
}

export function createPromptVersion(
  baseUrl: string,
  apiKey: string,
  promptId: string,
  payload: {
    messages: PromptMessageTemplate[];
    variable_schema: PromptVariableDef[];
    model_preferences: { default_model: string };
    generation_config: { temperature?: number | null; max_tokens?: number | null };
    change_notes: string;
  }
): Promise<PromptVersionItem> {
  return apiRequest<PromptVersionItem>(baseUrl, apiKey, `/api/prompts/${promptId}/versions`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function publishPromptVersion(
  baseUrl: string,
  apiKey: string,
  promptId: string,
  versionId: string
): Promise<PromptVersionItem> {
  return apiRequest<PromptVersionItem>(
    baseUrl,
    apiKey,
    `/api/prompts/${promptId}/versions/${versionId}/publish`,
    { method: "POST", body: JSON.stringify({ archive_previous: false }) }
  );
}

export function rollbackPromptVersion(
  baseUrl: string,
  apiKey: string,
  promptId: string,
  versionId: string,
  reason: string
): Promise<PromptItem> {
  return apiRequest<PromptItem>(
    baseUrl,
    apiKey,
    `/api/prompts/${promptId}/versions/${versionId}/rollback`,
    { method: "POST", body: JSON.stringify({ reason }) }
  );
}

export function comparePromptVersions(
  baseUrl: string,
  apiKey: string,
  promptId: string,
  fromVersionId: string,
  toVersionId: string
): Promise<PromptVersionCompare> {
  return apiRequest<PromptVersionCompare>(
    baseUrl,
    apiKey,
    `/api/prompts/${promptId}/versions/compare?from_version_id=${fromVersionId}&to_version_id=${toVersionId}`
  );
}

export function previewPrompt(
  baseUrl: string,
  apiKey: string,
  promptId: string,
  versionId: string,
  variables: Record<string, unknown>
): Promise<{ messages: PromptMessageTemplate[] }> {
  return apiRequest<{ messages: PromptMessageTemplate[] }>(
    baseUrl,
    apiKey,
    `/api/prompts/${promptId}/preview`,
    { method: "POST", body: JSON.stringify({ version_id: versionId, variables }) }
  );
}

export function executePrompt(
  baseUrl: string,
  apiKey: string,
  promptId: string,
  payload: { variables: Record<string, unknown>; model?: string }
): Promise<{ choices?: Array<{ message?: { content?: string } }>; model?: string }> {
  return apiRequest(baseUrl, apiKey, `/api/prompts/${promptId}/execute`, {
    method: "POST",
    body: JSON.stringify({ ...payload, stream: false }),
  });
}

// Phase 5: Datasets & Evaluations
export function fetchDatasets(baseUrl: string, apiKey: string): Promise<DatasetListResponse> {
  return apiRequest<DatasetListResponse>(baseUrl, apiKey, "/api/eval/datasets?page=1&page_size=50");
}

export function createDataset(
  baseUrl: string,
  apiKey: string,
  payload: { name: string; description?: string }
): Promise<DatasetItem> {
  return apiRequest<DatasetItem>(baseUrl, apiKey, "/api/eval/datasets", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function importDatasetCases(
  baseUrl: string,
  apiKey: string,
  datasetId: string,
  format: "json" | "jsonl",
  content: string
): Promise<{ imported_count: number; dataset_version: number; total_case_count: number }> {
  return apiRequest(baseUrl, apiKey, `/api/eval/datasets/${datasetId}/import`, {
    method: "POST",
    body: JSON.stringify({ format, content }),
  });
}

export async function exportDatasetText(
  baseUrl: string,
  apiKey: string,
  datasetId: string,
  format: "json" | "jsonl"
): Promise<string> {
  const response = await fetch(
    normalizeUrl(baseUrl, `/api/eval/datasets/${datasetId}/export?format=${format}`),
    { headers: { Authorization: `Bearer ${apiKey.trim()}` } }
  );
  if (!response.ok) throw new Error(`Export failed: HTTP ${response.status}`);
  return response.text();
}

export function fetchEvalRuns(baseUrl: string, apiKey: string): Promise<EvalRunListResponse> {
  return apiRequest<EvalRunListResponse>(baseUrl, apiKey, "/api/eval/runs?page=1&page_size=30");
}

export function createEvalRun(
  baseUrl: string,
  apiKey: string,
  payload: {
    name: string;
    dataset_id: string;
    prompt_id: string;
    prompt_version_ids: string[];
    models: string[];
    scorers: string[];
    max_concurrency: number;
    spending_limit_inr?: number;
  }
): Promise<EvalRunItem> {
  return apiRequest<EvalRunItem>(baseUrl, apiKey, "/api/eval/runs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function cancelEvalRun(
  baseUrl: string,
  apiKey: string,
  runId: string
): Promise<EvalRunItem> {
  return apiRequest<EvalRunItem>(baseUrl, apiKey, `/api/eval/runs/${runId}/cancel`, {
    method: "POST",
  });
}

export function fetchEvalReport(
  baseUrl: string,
  apiKey: string,
  runId: string
): Promise<EvalReportResponse> {
  return apiRequest<EvalReportResponse>(baseUrl, apiKey, `/api/eval/runs/${runId}/report`);
}

export function fetchEvalResults(
  baseUrl: string,
  apiKey: string,
  runId: string
): Promise<EvalResultsResponse> {
  return apiRequest<EvalResultsResponse>(
    baseUrl,
    apiKey,
    `/api/eval/runs/${runId}/results?page=1&page_size=100`
  );
}
