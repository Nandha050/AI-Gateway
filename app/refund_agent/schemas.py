from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

OrderStatusLiteral = Literal["pending", "shipped", "delivered", "cancelled"]
RefundStatusLiteral = Literal["none", "processing", "refunded", "rejected"]


class OrderIdInput(BaseModel):
    """Validated input for tools that accept an order identifier."""

    order_id: str = Field(..., min_length=1, max_length=32)

    @field_validator("order_id")
    @classmethod
    def normalize_order_id(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("order_id must not be empty.")
        return cleaned


class ProcessRefundInput(OrderIdInput):
    """Validated input for the process_refund tool."""

    refund_amount: Decimal = Field(..., gt=Decimal("0"))


class OrderPublicDetails(BaseModel):
    """Safe order details exposed via API and tools (omits unnecessary email)."""

    model_config = ConfigDict(from_attributes=True)

    order_id: str
    customer_name: str
    product_name: str
    amount: Decimal
    currency: str = "INR"
    status: OrderStatusLiteral
    return_eligible: bool
    purchase_date: datetime
    delivery_date: datetime | None = None
    refund_status: RefundStatusLiteral
    refund_amount: Decimal | None = None
    created_at: datetime
    updated_at: datetime


class OrderListResponse(BaseModel):
    items: list[OrderPublicDetails]
    total: int


class ToolExecutionRecord(BaseModel):
    """Audit summary of a single local backend tool invocation by the agent."""

    step: int
    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any]
    succeeded: bool


class GatewayRoundRecord(BaseModel):
    """Metadata of a single Tomato Gateway round trip made by the agent."""

    round_number: int
    request_id: str | None = None
    provider: str | None = None
    model: str | None = None
    strategy: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class RefundChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)


class RefundAgentChatRequest(BaseModel):
    """Request body for POST /api/refund-agent/chat."""

    message: str = Field(..., min_length=1, max_length=4000)
    history: list[RefundChatMessage] = Field(default_factory=list, max_length=20)
    model: str | None = Field(default=None, min_length=1, max_length=128)
    strategy: Literal["cheapest", "fastest", "best_quality"] | None = None

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("message must not be empty.")
        return cleaned


class RefundAgentChatResponse(BaseModel):
    """Structured response from POST /api/refund-agent/chat."""

    success: bool
    order_id: str | None = None
    message: str
    refund_status: RefundStatusLiteral | None = None
    refund_amount: Decimal | None = None
    currency: str | None = "INR"
    iterations: int = 0
    tool_calls: list[ToolExecutionRecord] = Field(default_factory=list)
    gateway_rounds: list[GatewayRoundRecord] = Field(default_factory=list)
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_tokens: int = 0
    order: OrderPublicDetails | None = None


class RefundAgentHealthResponse(BaseModel):
    """Health status for GET /api/refund-agent/health (never exposes secrets)."""

    enabled: bool
    gateway_url: str
    gateway_reachable: bool
    gateway_status: str | None = None
    model: str
    api_key_configured: bool
    max_iterations: int
