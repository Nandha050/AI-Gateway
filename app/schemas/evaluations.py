from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

ScorerName = Literal["exact_match", "contains_match", "json_schema", "llm_judge"]
EvalRunStatusLiteral = Literal["queued", "running", "completed", "failed", "cancelled"]


class MetricWeights(BaseModel):
    quality: float = Field(default=0.6, ge=0.0, le=1.0)
    latency: float = Field(default=0.2, ge=0.0, le=1.0)
    cost: float = Field(default=0.2, ge=0.0, le=1.0)


class EvaluationRunCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    dataset_id: uuid.UUID
    prompt_id: uuid.UUID
    prompt_version_ids: list[uuid.UUID] = Field(..., min_length=1)
    models: list[str] = Field(..., min_length=1)
    scorers: list[ScorerName] = Field(default_factory=lambda: ["exact_match", "contains_match"])
    routing_strategy: Literal["cheapest", "fastest", "best_quality"] | None = None
    max_concurrency: int = Field(default=2, ge=1, le=32)
    case_timeout_seconds: float | None = Field(default=None, gt=0.0, le=600.0)
    spending_limit_inr: Decimal | None = Field(default=None, ge=Decimal("0"))
    judge_model: str | None = None
    judge_criteria: str | None = None
    weights: MetricWeights = Field(default_factory=MetricWeights)
    allow_drafts: bool = True


class EvaluationRunResponse(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    dataset_id: uuid.UUID | None = None
    dataset_name: str
    dataset_version: int
    run_name: str
    status: EvalRunStatusLiteral
    configuration: dict[str, Any]
    spending_limit_inr: Decimal | None = None
    total_cases: int
    completed_cases: int
    failed_cases: int
    progress_percentage: Decimal
    total_cost_inr: Decimal
    total_tokens: int
    metrics_summary: dict[str, Any]
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_by: str
    created_at: datetime


class EvaluationRunListResponse(BaseModel):
    items: list[EvaluationRunResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class EvaluationResultItem(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    case_id: uuid.UUID | None = None
    case_number: int
    prompt_id: uuid.UUID | None = None
    prompt_version_id: uuid.UUID | None = None
    prompt_version_number: int | None = None
    requested_model: str
    actual_provider: str | None = None
    actual_model: str | None = None
    generated_output: str
    scores: dict[str, Any]
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    actual_cost_inr: Decimal | None = None
    latency_ms: float | None = None
    status: str
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime


class EvaluationResultsResponse(BaseModel):
    items: list[EvaluationResultItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class EvaluationReportResponse(BaseModel):
    run: EvaluationRunResponse
    configurations: list[dict[str, Any]]
    winners: dict[str, Any]
    scoring_methodology: dict[str, Any]


class EvaluationCompareCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    run_ids: list[uuid.UUID] = Field(..., min_length=1)
    weights: MetricWeights = Field(default_factory=MetricWeights)


class EvaluationCompareResponse(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    name: str
    run_ids: list[str]
    weights: dict[str, float]
    summary: dict[str, Any]
    created_by: str
    created_at: datetime
