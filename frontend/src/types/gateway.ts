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
