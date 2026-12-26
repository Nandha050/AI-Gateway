from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

from app.database.models import Team
from app.evaluations.scorers.base import BaseScorer, ScoreResult
from app.gateway.orchestrator import GatewayOrchestrator
from app.schemas.chat import ChatCompletionRequest, ChatMessage, JsonSchemaSpec, ResponseFormat

_JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "passed": {"type": "boolean"},
        "reasoning": {"type": "string"},
    },
    "required": ["score", "passed", "reasoning"],
    "additionalProperties": False,
}


class LLMJudgeScorer(BaseScorer):
    """Optional LLM-as-a-judge scorer routed through GatewayOrchestrator.

    Never fabricates scores. Requires a configured judge model and counts its
    real token usage and cost inside the team's budget and evaluation run ID.
    """

    def __init__(
        self,
        *,
        orchestrator: GatewayOrchestrator,
        team: Team,
        api_key_id: uuid.UUID | None,
        judge_model: str,
        evaluation_run_id: str,
        default_criteria: str | None = None,
    ) -> None:
        self._orchestrator = orchestrator
        self._team = team
        self._api_key_id = api_key_id
        self._judge_model = judge_model.strip()
        self._evaluation_run_id = evaluation_run_id
        self._default_criteria = default_criteria or (
            "Evaluate accuracy, completeness, helpfulness, and adherence to the expected output."
        )

    @property
    def name(self) -> str:
        return "llm_judge"

    async def score(
        self,
        *,
        output_text: str,
        expected_output: str | None,
        evaluation_config: dict[str, Any],
    ) -> ScoreResult:
        if not self._judge_model:
            return ScoreResult(
                name=self.name,
                score=None,
                passed=None,
                error="No LLM judge model configured.",
            )

        criteria = str(evaluation_config.get("criteria") or self._default_criteria)
        req = ChatCompletionRequest(
            model=self._judge_model,
            temperature=0.0,
            max_tokens=256,
            response_format=ResponseFormat(
                type="json_schema",
                json_schema=JsonSchemaSpec(name="judge_verdict", schema=_JUDGE_SCHEMA),
            ),
            messages=[
                ChatMessage(
                    role="system",
                    content=(
                        "You are an objective evaluation judge. Score the candidate output from 0.0 to 1.0 "
                        "strictly against the reference and criteria. Return JSON only with keys: "
                        "score (0.0..1.0), passed (boolean), reasoning (brief string)."
                    ),
                ),
                ChatMessage(
                    role="user",
                    content=(
                        f"Criteria: {criteria}\n\n"
                        f"Expected output: {expected_output or '(none provided)'}\n\n"
                        f"Candidate output: {output_text}"
                    ),
                ),
            ],
        )

        try:
            resp, trace = await self._orchestrator.complete(
                req,
                team=self._team,
                api_key_id=self._api_key_id,
                bypass_cache=True,
                usage_source="evaluation_judge",
                evaluation_run_id=self._evaluation_run_id,
            )
            raw = (resp.choices[0].message.content or "").strip() if resp.choices else ""
            parsed = json.loads(raw)
            score_val = float(parsed["score"])
            if not (0.0 <= score_val <= 1.0):
                raise ValueError(f"Judge score out of range: {score_val}")
            passed_val = bool(parsed["passed"])
            reasoning = str(parsed.get("reasoning", ""))[:500]
            return ScoreResult(
                name=self.name,
                score=round(score_val, 4),
                passed=passed_val,
                details={
                    "judge_model": trace.selected_model or self._judge_model,
                    "judge_provider": trace.selected_provider,
                    "reasoning": reasoning,
                },
                judge_cost_inr=trace.actual_cost_inr or Decimal("0"),
                judge_tokens=resp.usage.total_tokens if resp.usage else 0,
            )
        except Exception as exc:
            return ScoreResult(
                name=self.name,
                score=None,
                passed=None,
                details={"judge_model": self._judge_model},
                error=f"LLM judge evaluation failed: {str(exc)[:200]}",
            )
