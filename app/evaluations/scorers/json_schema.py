from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from app.evaluations.scorers.base import BaseScorer, ScoreResult


class JsonSchemaScorer(BaseScorer):
    """Validates generated output JSON against an expected JSON Schema."""

    @property
    def name(self) -> str:
        return "json_schema"

    async def score(
        self,
        *,
        output_text: str,
        expected_output: str | None,
        evaluation_config: dict[str, Any],
    ) -> ScoreResult:
        schema = evaluation_config.get("json_schema")
        if not schema or not isinstance(schema, dict):
            return ScoreResult(
                name=self.name,
                score=None,
                passed=None,
                details={"reason": "no_json_schema_provided"},
            )

        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            return ScoreResult(
                name=self.name,
                score=0.0,
                passed=False,
                error=f"Invalid expected JSON schema: {exc.message}",
            )

        try:
            parsed = json.loads(output_text.strip())
        except ValueError as exc:
            return ScoreResult(
                name=self.name,
                score=0.0,
                passed=False,
                details={"error_type": "invalid_json"},
                error=f"Output is not valid JSON: {exc}",
            )

        validator = Draft202012Validator(schema)
        errors = [e.message for e in validator.iter_errors(parsed)]
        if errors:
            return ScoreResult(
                name=self.name,
                score=0.0,
                passed=False,
                details={"validation_errors": errors[:10]},
                error=errors[0],
            )

        return ScoreResult(
            name=self.name,
            score=1.0,
            passed=True,
            details={"validation_errors": []},
        )
