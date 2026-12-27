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
  cacheStatus?: string | null;
  cacheSimilarity?: string | null;
  piiRedacted?: boolean;
  requestId?: string | null;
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

// Phase 5: Prompt Registry & Evaluation Engine

export interface PromptMessageTemplate {
  role: "system" | "developer" | "user" | "assistant";
  content: string;
}

export interface PromptVariableDef {
  name: string;
  type: "string" | "number" | "integer" | "boolean" | "array" | "object";
  required: boolean;
  default?: unknown;
  description?: string;
}

export interface PromptItem {
  id: string;
  team_id: string;
  name: string;
  slug: string;
  description: string;
  category: string;
  tags: string[];
  active_version_id: string | null;
  active_version_number: number | null;
  latest_version_number: number | null;
  latest_draft_version_number: number | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface PromptListResponse {
  items: PromptItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface PromptVersionItem {
  id: string;
  prompt_id: string;
  version_number: number;
  status: "draft" | "published" | "archived";
  messages: PromptMessageTemplate[];
  variable_schema: PromptVariableDef[];
  model_preferences: { default_model: string; routing_strategy?: string | null };
  generation_config: { temperature?: number | null; max_tokens?: number | null };
  response_format?: Record<string, unknown> | null;
  content_hash: string;
  change_notes: string;
  created_by: string;
  created_at: string;
  published_at: string | null;
}

export interface PromptVersionCompare {
  prompt_id: string;
  from_version_number: number;
  to_version_number: number;
  content_changed: boolean;
  unified_diff: string;
  metadata_changes: Record<string, unknown>;
}

export interface DatasetItem {
  id: string;
  name: string;
  description: string;
  dataset_version: number;
  case_count: number;
  created_at: string;
  updated_at: string;
}

export interface DatasetListResponse {
  items: DatasetItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface EvalRunItem {
  id: string;
  dataset_id: string | null;
  dataset_name: string;
  dataset_version: number;
  run_name: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  spending_limit_inr: string | null;
  total_cases: number;
  completed_cases: number;
  failed_cases: number;
  progress_percentage: string;
  total_cost_inr: string;
  total_tokens: number;
  metrics_summary: Record<string, unknown>;
  error_message: string | null;
  created_at: string;
}

export interface EvalRunListResponse {
  items: EvalRunItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface EvalConfigMetric {
  label: string;
  prompt_version: string;
  requested_model: string;
  total_cases: number;
  successful_cases: number;
  failed_cases: number;
  failure_rate_percent: number | null;
  exact_match_accuracy: number | null;
  contains_match_score: number | null;
  json_schema_pass_rate: number | null;
  llm_judge_score: number | null;
  quality_score: number | null;
  overall_score: number;
  avg_latency_ms: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  total_tokens: number | null;
  total_cost_inr: string;
}

export interface EvalReportResponse {
  run: EvalRunItem;
  configurations: EvalConfigMetric[];
  winners: Record<string, string | null>;
  scoring_methodology: Record<string, unknown>;
}

export interface EvalResultItem {
  id: string;
  case_number: number;
  prompt_version_number: number | null;
  requested_model: string;
  actual_provider: string | null;
  actual_model: string | null;
  generated_output: string;
  scores: Record<string, { score: number | null; passed: boolean | null; error?: string }>;
  total_tokens: number | null;
  actual_cost_inr: string | null;
  latency_ms: number | null;
  status: string;
  error_message: string | null;
}

export interface EvalResultsResponse {
  items: EvalResultItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}
