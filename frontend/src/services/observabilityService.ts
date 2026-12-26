export interface ObservabilityOverview {
  window_start: string;
  window_end: string;
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  blocked_requests: number;
  rate_limited_requests: number;
  budget_exceeded_requests: number;
  success_rate_percent: number | null;
  error_rate_percent: number | null;
  avg_latency_ms: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  p99_latency_ms: number | null;
  total_input_tokens: number | null;
  total_output_tokens: number | null;
  total_tokens: number | null;
  total_cost_inr: string;
  cache_hit_rate_percent: number | null;
  estimated_cache_savings_inr: string;
}

export interface RequestTimeseriesResponse {
  total_requests: number;
  requests_per_minute: number;
  requests_per_hour: number;
  series: Array<{
    bucket: string;
    total: number;
    success: number;
    failed: number;
    blocked: number;
    rate_limited: number;
  }>;
}

export interface LatencyMetricsResponse {
  observation_count: number;
  avg_latency_ms: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  p99_latency_ms: number | null;
  avg_ttft_ms: number | null;
  p95_ttft_ms: number | null;
  by_provider: Array<{
    provider: string;
    count: number;
    avg_latency_ms: number;
    p50_latency_ms: number | null;
    p95_latency_ms: number | null;
    p99_latency_ms: number | null;
  }>;
}

export interface CostMetricsResponse {
  currency: string;
  total_cost_inr: string;
  evaluation_cost_inr: string;
  avg_cost_per_request_inr: string | null;
  cost_per_successful_request_inr: string | null;
  estimated_cache_savings_inr: string;
  by_provider: Record<string, string>;
  by_model: Record<string, string>;
  by_day: Array<{ day: string; cost_inr: string }>;
}

export interface ProviderMetricsItem {
  provider: string;
  requests: number;
  success_rate_percent: number | null;
  failure_rate_percent: number | null;
  avg_latency_ms: number | null;
  p95_latency_ms: number | null;
  total_tokens: number | null;
  total_cost_inr: string;
  retry_count: number;
  fallback_count: number;
}

export interface TeamMetricsItem {
  team_id: string;
  team_name: string;
  requests: number;
  error_rate_percent: number | null;
  cache_hit_rate_percent: number | null;
  p95_latency_ms: number | null;
  total_tokens: number;
  total_cost_inr: string;
}

export interface WorkerHealthResponse {
  status: string;
  active_worker_count: number;
  stream_name: string;
  consumer_group: string;
  stream_length: number;
  pending_messages: number;
  oldest_pending_age_ms: number | null;
  registered_consumers: number;
  consumer_lag: number | null;
  dead_letter_count: number;
  worker_processed_count: number;
  worker_failed_count: number;
  publisher: {
    enabled: boolean;
    published_count: number;
    dropped_count: number;
    error_count: number;
  };
}

export interface TraceItem {
  id: string;
  event_id: string;
  request_id: string;
  trace_id: string;
  team_id: string;
  request_type: string;
  requested_model: string;
  actual_provider: string | null;
  actual_model: string | null;
  routing_strategy: string | null;
  total_tokens: number | null;
  cost_inr: string | null;
  latency_ms: number;
  time_to_first_token_ms: number | null;
  cache_status: string;
  cache_hit: boolean;
  fallback: boolean;
  retry_count: number;
  status: string;
  http_status_code: number;
  error_code: string | null;
  created_at: string;
}

export interface TraceDetailResponse extends TraceItem {
  attempts: Array<{
    attempt_number: number;
    provider: string;
    model: string;
    status: string;
    error_code: string | null;
    fallback_triggered: boolean;
    retry_number: number;
    chaos_triggered: boolean;
  }>;
  timeline: Array<{ stage: string; timestamp?: string; detail: string }>;
}

export interface TraceListResponse {
  items: TraceItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

async function obsFetch<T>(baseUrl: string, apiKey: string, path: string): Promise<T> {
  const url = `${baseUrl.replace(/\/+$/, "")}${path}`;
  const res = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey.trim()}`,
    },
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `HTTP ${res.status}`);
  }
  return data as T;
}

function rangeQuery(hours: number): string {
  const to = new Date();
  const from = new Date(to.getTime() - hours * 3600 * 1000);
  return `from=${encodeURIComponent(from.toISOString())}&to=${encodeURIComponent(to.toISOString())}`;
}

export function fetchOverview(baseUrl: string, apiKey: string, hours = 24) {
  return obsFetch<ObservabilityOverview>(baseUrl, apiKey, `/api/observability/overview?${rangeQuery(hours)}`);
}

export function fetchRequestSeries(baseUrl: string, apiKey: string, hours = 24) {
  const interval = hours <= 2 ? "minute" : hours <= 48 ? "hour" : "day";
  return obsFetch<RequestTimeseriesResponse>(
    baseUrl,
    apiKey,
    `/api/observability/metrics/requests?${rangeQuery(hours)}&interval=${interval}`
  );
}

export function fetchLatency(baseUrl: string, apiKey: string, hours = 24) {
  return obsFetch<LatencyMetricsResponse>(baseUrl, apiKey, `/api/observability/metrics/latency?${rangeQuery(hours)}`);
}

export function fetchCostMetrics(baseUrl: string, apiKey: string, hours = 24) {
  return obsFetch<CostMetricsResponse>(baseUrl, apiKey, `/api/observability/metrics/cost?${rangeQuery(hours)}`);
}

export function fetchProviders(baseUrl: string, apiKey: string, hours = 24) {
  return obsFetch<{ providers: ProviderMetricsItem[] }>(baseUrl, apiKey, `/api/observability/providers?${rangeQuery(hours)}`);
}

export function fetchTeams(baseUrl: string, apiKey: string, hours = 24) {
  return obsFetch<{ teams: TeamMetricsItem[] }>(baseUrl, apiKey, `/api/observability/teams?${rangeQuery(hours)}`);
}

export function fetchWorkerHealth(baseUrl: string, apiKey: string) {
  return obsFetch<WorkerHealthResponse>(baseUrl, apiKey, "/api/observability/workers/health");
}

export function fetchTraces(
  baseUrl: string,
  apiKey: string,
  filters: { requestId?: string; provider?: string; status?: string; page?: number; hours?: number }
) {
  const params = new URLSearchParams({
    page: String(filters.page ?? 1),
    page_size: "15",
  });
  if (filters.requestId?.trim()) params.set("request_id", filters.requestId.trim());
  if (filters.provider?.trim()) params.set("provider", filters.provider.trim());
  if (filters.status?.trim()) params.set("status", filters.status.trim());
  const q = filters.hours ? `&${rangeQuery(filters.hours)}` : "";
  return obsFetch<TraceListResponse>(baseUrl, apiKey, `/api/traces?${params.toString()}${q}`);
}

export function fetchTraceDetail(baseUrl: string, apiKey: string, traceId: string) {
  return obsFetch<TraceDetailResponse>(baseUrl, apiKey, `/api/traces/${encodeURIComponent(traceId)}`);
}
