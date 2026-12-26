from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class ScoreResult:
    name: str
    score: float | None  # 0.0..1.0, or None when not applicable / unavailable
    passed: bool | None
    details: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    judge_cost_inr: Decimal = Decimal("0")
    judge_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "score": self.score,
            "passed": self.passed,
            "details": self.details,
        }
        if self.error is not None:
            payload["error"] = self.error
        if self.judge_tokens > 0:
            payload["judge_tokens"] = self.judge_tokens
        if self.judge_cost_inr > Decimal("0"):
            payload["judge_cost_inr"] = str(self.judge_cost_inr)
        return payload


class BaseScorer(ABC):
    """Common interface for all evaluation scorers."""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def score(
        self,
        *,
        output_text: str,
        expected_output: str | None,
        evaluation_config: dict[str, Any],
    ) -> ScoreResult: ...
