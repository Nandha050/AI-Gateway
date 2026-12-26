from __future__ import annotations

from typing import Any

from app.evaluations.scorers.base import BaseScorer, ScoreResult


class ContainsMatchScorer(BaseScorer):
    """Checks presence of expected_keywords (fraction matched) or expected_output substring."""

    @property
    def name(self) -> str:
        return "contains_match"

    async def score(
        self,
        *,
        output_text: str,
        expected_output: str | None,
        evaluation_config: dict[str, Any],
    ) -> ScoreResult:
        out_lower = output_text.lower()
        keywords_raw = evaluation_config.get("expected_keywords") or []
        keywords = [str(k).strip() for k in keywords_raw if str(k).strip()]

        if keywords:
            matched = [k for k in keywords if k.lower() in out_lower]
            missing = [k for k in keywords if k.lower() not in out_lower]
            fraction = len(matched) / len(keywords)
            return ScoreResult(
                name=self.name,
                score=round(fraction, 4),
                passed=len(missing) == 0,
                details={"matched": matched, "missing": missing, "total_keywords": len(keywords)},
            )

        if expected_output and expected_output.strip():
            found = expected_output.strip().lower() in out_lower
            return ScoreResult(
                name=self.name,
                score=1.0 if found else 0.0,
                passed=found,
                details={"mode": "expected_output_substring", "matched": found},
            )

        return ScoreResult(
            name=self.name,
            score=None,
            passed=None,
            details={"reason": "no_keywords_or_expected_output"},
        )
