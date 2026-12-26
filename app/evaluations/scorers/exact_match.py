from __future__ import annotations

import re
from typing import Any

from app.evaluations.scorers.base import BaseScorer, ScoreResult

_WS_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    return _WS_RE.sub(" ", text.strip().lower())


class ExactMatchScorer(BaseScorer):
    """Normalized whitespace/case exact-match scorer returning 1.0 or 0.0."""

    @property
    def name(self) -> str:
        return "exact_match"

    async def score(
        self,
        *,
        output_text: str,
        expected_output: str | None,
        evaluation_config: dict[str, Any],
    ) -> ScoreResult:
        if expected_output is None or not expected_output.strip():
            return ScoreResult(
                name=self.name,
                score=None,
                passed=None,
                details={"reason": "no_expected_output"},
            )
        norm_out = _normalize(output_text)
        norm_exp = _normalize(expected_output)
        matched = norm_out == norm_exp
        return ScoreResult(
            name=self.name,
            score=1.0 if matched else 0.0,
            passed=matched,
            details={"normalized_match": matched},
        )
