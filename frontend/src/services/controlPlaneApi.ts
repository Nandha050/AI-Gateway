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
