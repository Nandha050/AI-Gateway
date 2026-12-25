export type RoutingStrategy = "cheapest" | "fastest" | "best_quality";

export interface ToolDefinition {
  type: "function";
  function: {
    name: string;
    description?: string;
    parameters?: Record<string, unknown>;
  };
}

export interface ChatCompletionRequest {
  model: string;
  messages: Array<{
    role: "system" | "user" | "assistant" | "tool";
    content: string | null;
  }>;
  temperature?: number;
  max_tokens?: number;
  stream: boolean;
  tools?: ToolDefinition[];
  tool_choice?: "auto" | "none" | "required";
}

export interface RoutingHeaders {
  provider: string | null;
  model: string | null;
  strategy: string | null;
  attempts: string | null;
  fallbackUsed: boolean;
  chaosTriggered: boolean;
}

export interface ChatCompletionResult {
  content: string;
  toolCalls: unknown[] | null;
  usage: { prompt_tokens: number; completion_tokens: number; total_tokens: number } | null;
  routing: RoutingHeaders;
  raw: unknown;
}

export interface GatewayCallOptions {
  baseUrl: string;
  apiKey: string;
  strategy?: RoutingStrategy;
  chaosHeader?: string;
  signal?: AbortSignal;
}

export interface UsageSummary {
  team_id: string;
  total_requests: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  total_spent_inr: string;
  reserved_inr: string;
  currency: string;
  budget_amount: string | null;
  remaining_budget_inr: string | null;
  budget_consumption_percent: string | null;
  budget_period: string | null;
}

export interface UsageRecordItem {
  id: string;
  request_id: string;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost_inr: string;
  currency: string;
  total_cost: string;
  usage_is_estimated: boolean;
  request_status: string;
  is_streaming: boolean;
  fallback_used: boolean;
  created_at: string;
}

export interface UsageHistoryResponse {
  items: UsageRecordItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface BudgetAlertItem {
  id: string;
  threshold_percent: number;
  consumed_percent: string;
  spent_inr: string;
  budget_amount: string;
  created_at: string;
}

export interface TeamBudget {
  id: string;
  team_id: string;
  budget_amount: string;
  currency: string;
  budget_period: "daily" | "monthly" | "custom";
  period_start: string;
  period_end: string;
  spent_amount: string;
  reserved_amount: string;
  remaining_amount: string;
  consumption_percent: string;
  alert_thresholds: number[];
  hard_limit_enabled: boolean;
  alerts: BudgetAlertItem[];
}

export interface TeamBudgetUpsert {
  budget_amount: number;
  currency: string;
  budget_period: "daily" | "monthly" | "custom";
  alert_thresholds: number[];
  hard_limit_enabled: boolean;
}

export interface ApiKeyRateLimitItem {
  key_id: string;
  team_id: string;
  name: string;
  key_prefix: string;
  status: string;
  rpm_limit_override: number | null;
  effective_rpm_limit: number;
  current_window_requests: number;
  remaining_requests: number;
}

export interface ApiKeyRateLimitListResponse {
  default_rpm_limit: number;
  keys: ApiKeyRateLimitItem[];
}

export interface CacheStats {
  total_lookups: number;
  cache_hits: number;
  cache_misses: number;
  hit_rate_percent: string;
  estimated_cost_avoided_inr: string;
  active_entries: number;
  expired_entries: number;
  storage_bytes: number;
  hits_by_model: Record<string, number>;
}

export interface CacheConfig {
  enabled: boolean;
  similarity_threshold: number;
  ttl_seconds: number;
  embedding_provider: string;
  embedding_model: string;
  embedding_dimensions: number;
}

export interface CacheEntryItem {
  id: string;
  provider: string;
  model: string;
  embedding_model: string;
  cached_total_tokens: number;
  original_cost_inr: string;
  cache_status: string;
  hit_count: number;
  created_at: string;
  expires_at: string;
}

export interface CacheEntriesResponse {
  items: CacheEntryItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface GuardrailPolicy {
  team_id: string;
  pii_detection_enabled: boolean;
  pii_action: "redact" | "block";
  blocked_topics: string[];
  topic_filter_action: "block" | "log_only";
  input_validation_enabled: boolean;
  output_validation_enabled: boolean;
  json_repair_enabled: boolean;
  max_repair_attempts: number;
}

export interface GuardrailAuditItem {
  id: string;
  request_id: string;
  guardrail_type: string;
  action: string;
  rule_identifier: string;
  detection_result: string;
  created_at: string;
}

export interface GuardrailAuditResponse {
  items: GuardrailAuditItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface GuardrailTestResponse {
  pii_detected: boolean;
  pii_categories: string[];
  redacted_text: string;
  blocked_topic_matched: boolean;
  blocked_topic_rule: string | null;
}
