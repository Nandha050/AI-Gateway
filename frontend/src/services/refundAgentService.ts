export interface OrderPublicDetails {
  order_id: string;
  customer_name: string;
  product_name: string;
  amount: string;
  currency: string;
  status: "pending" | "shipped" | "delivered" | "cancelled";
  return_eligible: boolean;
  purchase_date: string;
  delivery_date: string | null;
  refund_status: "none" | "processing" | "refunded" | "rejected";
  refund_amount: string | null;
  created_at: string;
  updated_at: string;
}

export interface OrderListResponse {
  items: OrderPublicDetails[];
  total: number;
}

export interface ToolExecutionRecord {
  step: number;
  tool_name: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
  succeeded: boolean;
}

export interface GatewayRoundRecord {
  round_number: number;
  request_id: string | null;
  provider: string | null;
  model: string | null;
  strategy: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface RefundAgentChatResponse {
  success: boolean;
  order_id: string | null;
  message: string;
  refund_status: "none" | "processing" | "refunded" | "rejected" | null;
  refund_amount: string | null;
  currency: string | null;
  iterations: number;
  tool_calls: ToolExecutionRecord[];
  gateway_rounds: GatewayRoundRecord[];
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  order: OrderPublicDetails | null;
}

export interface RefundAgentHealthResponse {
  enabled: boolean;
  gateway_url: string;
  gateway_reachable: boolean;
  gateway_status: string | null;
  model: string;
  api_key_configured: boolean;
  max_iterations: number;
}

async function parseErrorMessage(res: Response): Promise<string> {
  try {
    const data = await res.json();
    if (data?.error?.message) return String(data.error.message);
    if (data?.detail) return String(data.detail);
  } catch {
    // ignore JSON parse error
  }
  return `HTTP ${res.status}`;
}

export async function fetchRefundAgentHealth(
  baseUrl: string
): Promise<RefundAgentHealthResponse> {
  const res = await fetch(`${baseUrl.replace(/\/$/, "")}/api/refund-agent/health`);
  if (!res.ok) throw new Error(await parseErrorMessage(res));
  return res.json();
}

export async function fetchMockOrders(
  baseUrl: string,
  apiKey: string
): Promise<OrderListResponse> {
  const res = await fetch(`${baseUrl.replace(/\/$/, "")}/api/refund-agent/orders`, {
    headers: { Authorization: `Bearer ${apiKey.trim()}` },
  });
  if (!res.ok) throw new Error(await parseErrorMessage(res));
  return res.json();
}

export async function sendRefundAgentChat(
  baseUrl: string,
  apiKey: string,
  payload: {
    message: string;
    model?: string;
    strategy?: "cheapest" | "fastest" | "best_quality";
    history?: Array<{ role: "user" | "assistant"; content: string }>;
  }
): Promise<RefundAgentChatResponse> {
  const res = await fetch(`${baseUrl.replace(/\/$/, "")}/api/refund-agent/chat`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey.trim()}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(await parseErrorMessage(res));
  return res.json();
}
