from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal

from app.core.errors import GatewayError
from app.gateway.model_catalog import ModelSpec

logger = logging.getLogger(__name__)


@dataclass
class AttemptRecord:
    provider: str
    model: str
    attempts: int
    succeeded: bool
    error_code: str | None = None
    chaos_triggered: bool = False


@dataclass
class ExecutionTrace:
    """Routing and resilience metadata attached to every gateway response."""

    strategy: str
    is_auto: bool
    request_id: str = ""
    selected_provider: str = ""
    selected_model: str = ""
    attempts: list[AttemptRecord] = field(default_factory=list)
    fallback_used: bool = False
    chaos_triggered: bool = False
    cache_status: str = "BYPASS"
    cache_similarity: float | None = None
    pii_redacted: bool = False
    json_repaired: bool = False
    actual_cost_inr: Decimal | None = None
    prompt_version_id: str | None = None
    evaluation_run_id: str | None = None
    ab_experiment_id: str | None = None
    ab_variant: str | None = None

    def attempted_providers(self) -> list[str]:
        return [record.provider for record in self.attempts]

    def to_headers(self) -> dict[str, str]:
        headers = {
            "X-Tomato-Provider": self.selected_provider,
            "X-Tomato-Model": self.selected_model,
            "X-Tomato-Strategy": self.strategy,
            "X-Tomato-Attempts": ",".join(self.attempted_providers()),
            "X-Tomato-Fallback-Used": "true" if self.fallback_used else "false",
            "X-Tomato-Chaos-Triggered": "true" if self.chaos_triggered else "false",
            "X-Tomato-Cache": self.cache_status,
            "X-Tomato-PII-Redacted": "true" if self.pii_redacted else "false",
            "X-Tomato-JSON-Repaired": "true" if self.json_repaired else "false",
        }
        if self.request_id:
            headers["X-Tomato-Request-Id"] = self.request_id
        if self.cache_similarity is not None:
            headers["X-Tomato-Cache-Similarity"] = f"{self.cache_similarity:.4f}"
        if self.prompt_version_id:
            headers["X-Tomato-Prompt-Version-Id"] = self.prompt_version_id
        if self.evaluation_run_id:
            headers["X-Tomato-Eval-Run-Id"] = self.evaluation_run_id
        if self.ab_experiment_id:
            headers["X-Tomato-AB-Experiment"] = self.ab_experiment_id
        if self.ab_variant:
            headers["X-Tomato-AB-Variant"] = self.ab_variant
        return headers


def select_next_provider_candidate(
    candidates: list[ModelSpec],
    failed_providers: set[str],
) -> ModelSpec | None:
    """Return the first candidate belonging to a provider that has not failed."""
    for spec in candidates:
        if spec.provider not in failed_providers:
            return spec
    return None


def summarize_fallback_failure(
    attempted: list[AttemptRecord],
    last_error: GatewayError | None,
) -> GatewayError:
    """Return the last provider error augmented with fallback attempt context."""
    providers_str = ", ".join(r.provider for r in attempted) or "none"
    if last_error is not None:
        return type(last_error)(
            f"All eligible providers failed ({providers_str}). Last error: {last_error.message}",
            provider=getattr(last_error, "provider", "gateway"),
            status_code=last_error.status_code,
            error_type=last_error.error_type,
            code=last_error.code,
        ) if hasattr(last_error, "provider") else last_error
    return GatewayError(
        f"All eligible providers failed ({providers_str}).",
        status_code=503,
        error_type="service_unavailable",
        code="all_providers_failed",
    )
