from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class EvaluationCaseInput(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    expected_output: str | None = None
    evaluation_type: str | None = None
    expected_keywords: list[str] = Field(default_factory=list)
    json_schema: dict[str, Any] | None = None
    criteria: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvaluationCaseUpdate(BaseModel):
    input: dict[str, Any] | None = None
    expected_output: str | None = None
    evaluation_type: str | None = None
    expected_keywords: list[str] | None = None
    json_schema: dict[str, Any] | None = None
    criteria: str | None = None
    metadata: dict[str, Any] | None = None


class EvaluationCaseResponse(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    case_number: int
    input_data: dict[str, Any]
    expected_output: str | None = None
    evaluation_config: dict[str, Any]
    metadata: dict[str, Any]
    created_at: datetime


class DatasetCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    cases: list[EvaluationCaseInput] = Field(default_factory=list)


class DatasetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None


class DatasetImportRequest(BaseModel):
    format: str = Field(default="json", pattern=r"^(json|jsonl)$")
    content: str = Field(..., min_length=1)
    replace_existing: bool = False


class DatasetResponse(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    name: str
    description: str
    dataset_version: int
    case_count: int
    created_by: str
    created_at: datetime
    updated_at: datetime


class DatasetDetailResponse(DatasetResponse):
    cases: list[EvaluationCaseResponse]


class DatasetListResponse(BaseModel):
    items: list[DatasetResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class DatasetImportResponse(BaseModel):
    dataset_id: uuid.UUID
    dataset_version: int
    imported_count: int
    total_case_count: int
