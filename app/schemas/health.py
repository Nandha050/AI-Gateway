from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DependencyStatus(BaseModel):
    """Health status for an individual backing service."""

    status: Literal["ok", "error"]
    detail: str | None = None


class HealthResponse(BaseModel):
    """Liveness probe response."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    """Readiness probe response including backing dependencies."""

    status: Literal["ready", "not_ready"]
    checks: dict[str, DependencyStatus]
