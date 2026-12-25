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
