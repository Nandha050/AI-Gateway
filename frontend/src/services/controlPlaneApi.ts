import type { RoutingStrategy } from "../types/gateway";

export interface TeamRecord {
  id: string;
  name: string;
  slug: string;
  status: "active" | "inactive";
  routing_policy: RoutingStrategy | null;
  created_at: string;
  updated_at: string;
}

export interface CreatedApiKeyRecord {
  id: string;
  team_id: string;
  key_prefix: string;
  name: string;
  status: "active" | "revoked";
  role: string;
  created_at: string;
  last_used_at: string | null;
  api_key: string;
}

export interface ApiKeyMetadataRecord {
  id: string;
  team_id: string;
  key_prefix: string;
  name: string;
  status: "active" | "revoked";
  role: string;
  created_at: string;
  last_used_at: string | null;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  environment: string;
}

export interface ReadinessResponse {
  status: string;
  checks: Record<string, { status: string; detail: string | null }>;
}

export interface ProviderHealthItem {
  name: string;
  configured: boolean;
  registered: boolean;
  available: boolean;
  circuit_state: string;
  default_model: string | null;
}

export interface RoutingStrategyInfo {
  name: RoutingStrategy | string;
  description: string;
  is_default: boolean;
}

export interface RoutingStrategiesResponse {
  default_strategy: string;
  strategies: RoutingStrategyInfo[];
}

export interface RoutedModelInfo {
  provider: string;
  model: string;
  configured: boolean;
  available: boolean;
  circuit_state: string;
  input_price_per_1m: number;
  output_price_per_1m: number;
  estimated_latency_ms: number;
  measured_latency_ms: number | null;
  quality_score: number;
  max_context_tokens: number;
  supports_streaming: boolean;
  supports_tools: boolean;
}

export interface RoutingProvidersResponse {
  providers: string[];
  models: RoutedModelInfo[];
}

export interface CircuitBreakerItem {
  provider: string;
  state: string;
  consecutive_failures: number;
  opened_at: number | null;
  half_open_inflight: number;
  recovery_remaining_seconds: number;
}

export interface ModelPricingItem {
  id: string;
  provider: string;
  model: string;
  input_price_per_1m: string;
  output_price_per_1m: string;
  currency: string;
  pricing_version: string;
  is_active: boolean;
}

export interface ModelPricingResponse {
  exchange_rate_usd_to_inr: string;
  models: ModelPricingItem[];
}

// In-memory only: never persisted to localStorage, sessionStorage, or URLs.
let _adminApiKey = "";

export function setAdminApiKey(key: string): void {
  _adminApiKey = key.trim();
}

export function getDefaultApiBaseUrl(): string {
  const configured = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");
  return configured || "http://localhost:8000";
}

function url(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/+$/, "")}${path}`;
}

async function requestJson<T>(
  baseUrl: string,
  path: string,
  options?: { apiKey?: string; init?: RequestInit }
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options?.init?.headers as Record<string, string> | undefined),
  };
  if (options?.apiKey?.trim()) {
    headers.Authorization = `Bearer ${options.apiKey.trim()}`;
  }
  if (_adminApiKey && path.startsWith("/internal/")) {
    headers["X-Tomato-Admin-Key"] = _adminApiKey;
  }
  const res = await fetch(url(baseUrl, path), { ...options?.init, headers });
  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const errObj = data as { error?: { message?: string; code?: string }; detail?: string } | null;
    const message =
      errObj?.error?.message ||
      errObj?.detail ||
      `HTTP ${res.status}`;
    const err = new Error(message) as Error & { status?: number; code?: string };
    err.status = res.status;
    err.code = errObj?.error?.code;
    throw err;
  }
  return data as T;
}

// Public Evaluator Hook (available only when EVAL_API_ENABLED=true; no admin key needed)
export function createDemoTeamKey(
  baseUrl: string,
  payload?: { rpm?: number; budget_inr?: number }
): Promise<{ api_key: string }> {
  return requestJson<{ api_key: string }>(baseUrl, "/api/eval/team", {
    init: {
      method: "POST",
      body: JSON.stringify({
        rpm: payload?.rpm ?? 30,
        budget_inr: payload?.budget_inr ?? 200,
      }),
    },
  });
}

// Public Health Endpoints
export function fetchHealth(baseUrl: string): Promise<HealthResponse> {
  return requestJson<HealthResponse>(baseUrl, "/health");
}

export function fetchReadiness(baseUrl: string): Promise<ReadinessResponse> {
  return requestJson<ReadinessResponse>(baseUrl, "/health/ready");
}

export function fetchProvidersHealth(
  baseUrl: string
): Promise<{ providers: ProviderHealthItem[] }> {
  return requestJson<{ providers: ProviderHealthItem[] }>(baseUrl, "/health/providers");
}

export interface AdminOverviewMetrics {
  total_teams: number;
  active_teams: number;
  total_api_keys: number;
  active_api_keys: number;
  total_requests: number;
  total_tokens: number;
  total_spent_inr: string;
  trace_count: number;
  cache_hits: number;
  cache_hit_rate_percent: number;
  blocked_requests: number;
  rate_limited_requests: number;
  guardrail_events: number;
}

export interface AdminBudgetSummary {
  id: string;
  budget_amount: string;
  spent_amount: string;
  reserved_amount: string;
  remaining_amount: string;
  consumption_percent: string;
  currency: string;
  budget_period: string;
  hard_limit_enabled: boolean;
  period_start: string;
  period_end: string;
}

export interface AdminTeamSummary {
  id: string;
  name: string;
  slug: string;
  status: "active" | "inactive";
  routing_policy: RoutingStrategy | null;
  created_at: string;
  updated_at: string;
  api_key_count: number;
  active_key_count: number;
  total_requests: number;
  total_tokens: number;
  total_spent_inr: string;
  guardrail_events: number;
  budget: AdminBudgetSummary | null;
}

export interface AdminTeamDetail {
  team: TeamRecord;
  api_keys: Array<{
    id: string;
    team_id: string;
    name: string;
    key_prefix: string;
    status: "active" | "revoked";
    role: string;
    rpm_limit: number | null;
    created_at: string;
    last_used_at: string | null;
  }>;
  budget: AdminBudgetSummary | null;
  usage: {
    total_requests: number;
    total_input_tokens: number;
    total_output_tokens: number;
    total_tokens: number;
    total_spent_inr: string;
  };
  recent_usage: Array<{
    id: string;
    request_id: string;
    provider: string;
    model: string;
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
    cost_inr: string;
    request_status: string;
    created_at: string;
  }>;
}

export interface AdminAuditItem {
  id: string;
  team_id: string;
  team_name: string;
  request_id: string;
  guardrail_type: string;
  action: string;
  rule_identifier: string;
  detection_result: string;
  created_at: string;
}

export interface AdminAuditResponse {
  items: AdminAuditItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface AdminTraceItem {
  id: string;
  team_id: string;
  team_name: string;
  request_id: string;
  requested_model: string;
  actual_provider: string | null;
  actual_model: string | null;
  routing_strategy: string | null;
  total_tokens: number | null;
  cost_inr: string | null;
  latency_ms: number;
  cache_status: string;
  cache_hit: boolean;
  fallback: boolean;
  status: string;
  http_status_code: number;
  error_code: string | null;
  created_at: string;
}

export interface AdminTraceResponse {
  items: AdminTraceItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

// Internal Admin Read Endpoints (development only; zero secrets/hashes)
export function fetchAdminOverview(baseUrl: string): Promise<AdminOverviewMetrics> {
  return requestJson<AdminOverviewMetrics>(baseUrl, "/internal/overview");
}

export function fetchAdminTeams(
  baseUrl: string
): Promise<{ teams: AdminTeamSummary[]; total: number }> {
  return requestJson<{ teams: AdminTeamSummary[]; total: number }>(baseUrl, "/internal/teams");
}

export function fetchAdminTeamDetail(
  baseUrl: string,
  teamId: string
): Promise<AdminTeamDetail> {
  return requestJson<AdminTeamDetail>(
    baseUrl,
    `/internal/teams/${encodeURIComponent(teamId.trim())}`
  );
}

export function fetchAdminAudits(
  baseUrl: string,
  options?: { teamId?: string; page?: number; pageSize?: number }
): Promise<AdminAuditResponse> {
  const params = new URLSearchParams({
    page: String(options?.page ?? 1),
    page_size: String(options?.pageSize ?? 20),
  });
  if (options?.teamId) params.set("team_id", options.teamId);
  return requestJson<AdminAuditResponse>(baseUrl, `/internal/audits?${params.toString()}`);
}

export function fetchAdminTraces(
  baseUrl: string,
  options?: { teamId?: string; provider?: string; status?: string; page?: number; pageSize?: number }
): Promise<AdminTraceResponse> {
  const params = new URLSearchParams({
    page: String(options?.page ?? 1),
    page_size: String(options?.pageSize ?? 20),
  });
  if (options?.teamId) params.set("team_id", options.teamId);
  if (options?.provider) params.set("provider", options.provider);
  if (options?.status) params.set("status", options.status);
  return requestJson<AdminTraceResponse>(baseUrl, `/internal/traces?${params.toString()}`);
}

export function fetchChaosStatus(
  baseUrl: string
): Promise<{ chaos_enabled: boolean; environment: string }> {
  return requestJson<{ chaos_enabled: boolean; environment: string }>(baseUrl, "/internal/chaos");
}

export function setChaosStatus(
  baseUrl: string,
  enabled: boolean
): Promise<{ chaos_enabled: boolean; environment: string }> {
  return requestJson<{ chaos_enabled: boolean; environment: string }>(baseUrl, "/internal/chaos", {
    init: { method: "PUT", body: JSON.stringify({ enabled }) },
  });
}

// Internal Development-Only Control Plane Endpoints (ENVIRONMENT=development)
export function createTeamInternal(
  baseUrl: string,
  payload: { name: string; slug?: string; routing_policy?: RoutingStrategy | null }
): Promise<TeamRecord> {
  return requestJson<TeamRecord>(baseUrl, "/internal/teams", {
    init: { method: "POST", body: JSON.stringify(payload) },
  });
}

export function createTeamApiKeyInternal(
  baseUrl: string,
  teamId: string,
  payload: { name: string; role: "platform_admin" | "admin" | "member" | "reader" }
): Promise<CreatedApiKeyRecord> {
  return requestJson<CreatedApiKeyRecord>(
    baseUrl,
    `/internal/teams/${encodeURIComponent(teamId.trim())}/api-keys`,
    { init: { method: "POST", body: JSON.stringify(payload) } }
  );
}

export function revokeApiKeyInternal(
  baseUrl: string,
  keyId: string
): Promise<ApiKeyMetadataRecord> {
  return requestJson<ApiKeyMetadataRecord>(
    baseUrl,
    `/internal/api-keys/${encodeURIComponent(keyId.trim())}/revoke`,
    { init: { method: "POST" } }
  );
}

export function updateTeamRoutingPolicyInternal(
  baseUrl: string,
  teamId: string,
  routingPolicy: RoutingStrategy | null
): Promise<TeamRecord> {
  return requestJson<TeamRecord>(
    baseUrl,
    `/internal/teams/${encodeURIComponent(teamId.trim())}/routing-policy`,
    { init: { method: "PATCH", body: JSON.stringify({ routing_policy: routingPolicy }) } }
  );
}

// Authenticated Routing & Pricing Read Endpoints
export function fetchRoutingStrategies(
  baseUrl: string,
  apiKey: string
): Promise<RoutingStrategiesResponse> {
  return requestJson<RoutingStrategiesResponse>(baseUrl, "/api/routing/strategies", { apiKey });
}

export function fetchRoutingProviders(
  baseUrl: string,
  apiKey: string
): Promise<RoutingProvidersResponse> {
  return requestJson<RoutingProvidersResponse>(baseUrl, "/api/routing/providers", { apiKey });
}

export function fetchCircuitBreakers(
  baseUrl: string,
  apiKey: string
): Promise<{ circuit_breakers: CircuitBreakerItem[] }> {
  return requestJson<{ circuit_breakers: CircuitBreakerItem[] }>(
    baseUrl,
    "/api/routing/circuit-breakers",
    { apiKey }
  );
}

export function fetchModelPricing(
  baseUrl: string,
  apiKey: string
): Promise<ModelPricingResponse> {
  return requestJson<ModelPricingResponse>(baseUrl, "/api/pricing/models", { apiKey });
}
