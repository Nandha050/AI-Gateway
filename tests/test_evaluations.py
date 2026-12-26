from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.database.connection import DatabaseManager
from app.database.models import EvaluationResult, Team, UsageRecord
from app.evaluations.dataset_service import DatasetService
from app.evaluations.evaluation_runner import EvaluationRunner
from app.evaluations.evaluation_service import EvaluationService
from app.evaluations.metrics import percentile
from app.evaluations.scorers.contains_match import ContainsMatchScorer
from app.evaluations.scorers.exact_match import ExactMatchScorer
from app.evaluations.scorers.json_schema import JsonSchemaScorer
from app.evaluations.scorers.llm_judge import LLMJudgeScorer
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog, ModelSpec
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.guardrails.guardrail_engine import GuardrailEngine
from app.prompts.prompt_service import PromptService
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.schemas.budget import TeamBudgetUpsert
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    UsageInfo,
)
from app.schemas.datasets import DatasetCreate, EvaluationCaseInput
from app.schemas.evaluations import EvaluationCompareCreate, EvaluationRunCreate
from app.schemas.prompts import PromptCreate, PromptMessageTemplate, PromptVariableDef, PromptVersionCreate
from app.services.budget_service import BudgetService
from app.services.cost_calculation_service import CostCalculationService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.token_usage_service import TokenUsageService
from app.services.tool_call_service import ToolCallService


class ScriptedProvider(BaseLLMProvider):
    def __init__(self, name: str, model: str, responder) -> None:  # type: ignore[no-untyped-def]
        self._name = name
        self._model = model
        self._responder = responder
        self.calls = 0

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._model)

    def supports_model(self, model: str) -> bool:
        return model == self._model

    async def chat_completion(self, request) -> ChatCompletionResponse:  # type: ignore[no-untyped-def]
        self.calls += 1
        text = self._responder(request, self.calls)
        return ChatCompletionResponse(
            id=f"chatcmpl-{self._name}-{self.calls}",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content=text),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=30, completion_tokens=15, total_tokens=45),
        )

    async def stream_chat_completion(self, request) -> AsyncIterator[ChatCompletionChunk]:  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def close(self) -> None:
        return None


async def test_scorers_exact_contains_schema_and_percentile() -> None:
    em = ExactMatchScorer()
    assert (await em.score(output_text="  New   Delhi ", expected_output="new delhi", evaluation_config={})).score == 1.0
    assert (await em.score(output_text="Mumbai", expected_output="New Delhi", evaluation_config={})).score == 0.0

    cm = ContainsMatchScorer()
    r_cm = await cm.score(
        output_text="Please share your order ID for tracking.",
        expected_output=None,
        evaluation_config={"expected_keywords": ["order", "tracking", "refund"]},
    )
    assert r_cm.score == round(2 / 3, 4)
    assert r_cm.passed is False

    js = JsonSchemaScorer()
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
    }
    assert (await js.score(output_text='{"answer":"4"}', expected_output=None, evaluation_config={"json_schema": schema})).passed is True
    assert (await js.score(output_text="not-json", expected_output=None, evaluation_config={"json_schema": schema})).passed is False
    assert (await js.score(output_text='{"other":1}', expected_output=None, evaluation_config={"json_schema": schema})).passed is False

    assert percentile([], 95) is None
    assert percentile([10.0, 20.0, 30.0, 40.0, 100.0], 50) == 30.0
    assert percentile([10.0, 20.0, 30.0, 40.0, 100.0], 95) == 88.0


async def test_dataset_import_export_and_limits(
    async_client: httpx.AsyncClient,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    _, key_a = team_and_key
    headers_a = {"Authorization": f"Bearer {key_a['api_key']}"}
    team_b = (await async_client.post("/internal/teams", json={"name": "DS Team B"})).json()
    key_b = (await async_client.post(f"/internal/teams/{team_b['id']}/api-keys", json={"name": "kb"})).json()
    headers_b = {"Authorization": f"Bearer {key_b['api_key']}"}

    ds = (
        await async_client.post("/api/eval/datasets", headers=headers_a, json={"name": "Support Eval"})
    ).json()
    ds_id = ds["id"]

    # JSONL import
    jsonl = "\n".join([
        '{"input":{"q":"2+2"},"expected_output":"4","expected_keywords":["4"]}',
        '{"input":{"q":"capital"},"expected_output":"New Delhi","expected_keywords":["New Delhi"]}',
    ])
    imp = await async_client.post(
        f"/api/eval/datasets/{ds_id}/import",
        headers=headers_a,
        json={"format": "jsonl", "content": jsonl},
    )
    assert imp.status_code == 200
    assert imp.json()["imported_count"] == 2
    assert imp.json()["dataset_version"] == 2

    # Invalid JSON import rejected
    bad = await async_client.post(
        f"/api/eval/datasets/{ds_id}/import",
        headers=headers_a,
        json={"format": "json", "content": "{not-valid-json"},
    )
    assert bad.status_code == 400

    # Export JSONL
    exp = await async_client.get(f"/api/eval/datasets/{ds_id}/export?format=jsonl", headers=headers_a)
    assert exp.status_code == 200
    assert len(exp.text.strip().splitlines()) == 2

    # Team isolation
    assert (await async_client.get(f"/api/eval/datasets/{ds_id}", headers=headers_b)).status_code == 404

    # Size and row limits enforced on DatasetService
    tiny = DatasetService(max_upload_bytes=100, max_rows=2)
    with pytest.raises(Exception, match="exceeds limit"):
        tiny.parse_import_payload(fmt="json", content="[" + '{"input":{}},' * 20 + '{"input":{}}]')
    with pytest.raises(Exception, match="exceeding limit"):
        tiny.parse_import_payload(
            fmt="jsonl",
            content='{"input":{}}\n{"input":{}}\n{"input":{}}',
        )


async def test_evaluation_run_two_versions_two_providers_judge_and_budget_cap(
    db_manager: DatabaseManager,
) -> None:
    settings = Settings(
        USD_TO_INR_RATE=Decimal("84.00"),
        EVAL_CACHE_ENABLED=False,
    )
    # Provider A ("gemini") always answers exact match on v2, misses on v1.
    def gemini_resp(req, _n):
        sys_txt = req.messages[0].content or ""
        return "New Delhi" if "exact" in sys_txt.lower() else "The capital of India is New Delhi."

    # Provider B ("groq") returns exact match on both, slightly more expensive in catalog.
    def groq_resp(req, _n):
        if req.response_format and req.response_format.type == "json_schema":
            return json.dumps({"score": 0.9, "passed": True, "reasoning": "Accurate answer."})
        return "New Delhi"

    p_gemini = ScriptedProvider("gemini", "gemini-3.5-flash-lite", gemini_resp)
    p_groq = ScriptedProvider("groq", "openai/gpt-oss-120b", groq_resp)
    registry = ProviderRegistry([p_gemini, p_groq])
    catalog = ModelCatalog([
        ModelSpec(provider="gemini", model="gemini-3.5-flash-lite", input_price_per_1m=0.10, output_price_per_1m=0.40, estimated_latency_ms=300, quality_score=85, max_context_tokens=100_000),
        ModelSpec(provider="groq", model="openai/gpt-oss-120b", input_price_per_1m=0.20, output_price_per_1m=0.80, estimated_latency_ms=200, quality_score=88, max_context_tokens=100_000),
    ])
    cost_svc = CostCalculationService.from_settings(settings, catalog)
    budget_svc = BudgetService()
    orchestrator = GatewayOrchestrator(
        registry=registry,
        catalog=catalog,
        router=GatewayRouter(registry=registry, catalog=catalog, circuit_breaker=CircuitBreaker(InMemoryCircuitBreakerBackend())),
        retry_policy=RetryPolicy(max_retries=0),
        circuit_breaker=CircuitBreaker(InMemoryCircuitBreakerBackend()),
        tool_call_service=ToolCallService(),
        settings=settings,
        db_manager=db_manager,
        cost_service=cost_svc,
        budget_service=budget_svc,
        token_usage_service=TokenUsageService(),
        guardrail_engine=GuardrailEngine(),
        guardrail_audit_service=GuardrailAuditService(),
    )
    prompt_svc = PromptService()
    ds_svc = DatasetService()
    eval_svc = EvaluationService(settings=settings, registry=registry)
    runner = EvaluationRunner(
        settings=settings,
        db_manager=db_manager,
        orchestrator=orchestrator,
        prompt_service=prompt_svc,
    )

    async with db_manager.session_factory() as s:
        await cost_svc.ensure_default_pricing_seeded(s)
        team = Team(name="Eval Team", slug="eval-team", status="active")
        s.add(team)
        await s.commit()
        await s.refresh(team)
        await budget_svc.upsert_budget(s, team.id, TeamBudgetUpsert(budget_amount=Decimal("50.00")))

        p = await prompt_svc.create_prompt(
            s,
            team_id=team.id,
            payload=PromptCreate(
                name="Capital QA",
                messages=[
                    PromptMessageTemplate(role="system", content="Answer politely."),
                    PromptMessageTemplate(role="user", content="Capital of {{country}}?"),
                ],
                variable_schema=[PromptVariableDef(name="country", type="string", required=True)],
            ),
            actor_id="tester",
        )
        v1 = (await prompt_svc.list_versions(s, team_id=team.id, prompt_id=p.id))[0]
        v2 = await prompt_svc.create_version(
            s,
            team_id=team.id,
            prompt_id=p.id,
            payload=PromptVersionCreate(
                messages=[
                    PromptMessageTemplate(role="system", content="Return exact short answer only."),
                    PromptMessageTemplate(role="user", content="Capital of {{country}}?"),
                ],
                variable_schema=[PromptVariableDef(name="country", type="string", required=True)],
                change_notes="Exact answer instruction",
            ),
            actor_id="tester",
        )
        ds = await ds_svc.create_dataset(
            s,
            team_id=team.id,
            payload=DatasetCreate(
                name="Geo DS",
                cases=[
                    EvaluationCaseInput(input={"country": "India"}, expected_output="New Delhi", expected_keywords=["New Delhi"]),
                ],
            ),
            actor_id="tester",
        )

        run = await eval_svc.create_and_start_run(
            s,
            runner=runner,
            team_id=team.id,
            api_key_id=None,
            payload=EvaluationRunCreate(
                name="2v x 2m eval",
                dataset_id=ds.id,
                prompt_id=p.id,
                prompt_version_ids=[v1.id, v2.id],
                models=["gemini-3.5-flash-lite", "openai/gpt-oss-120b"],
                scorers=["exact_match", "contains_match", "llm_judge"],
                judge_model="openai/gpt-oss-120b",
                max_concurrency=1,
            ),
            actor_id="tester",
            execute_inline=True,
        )
        assert run.status == "completed"
        assert run.total_cases == 4
        assert run.completed_cases == 4
        assert run.failed_cases == 0
        assert Decimal(str(run.total_cost_inr)) > Decimal("0")

        report = await eval_svc.build_report(s, team_id=team.id, run_id=run.id)
        by_label = {c["label"]: c for c in report.configurations}
        assert by_label["v1 + gemini-3.5-flash-lite"]["exact_match_accuracy"] == 0.0
        assert by_label["v2 + gemini-3.5-flash-lite"]["exact_match_accuracy"] == 1.0
        assert by_label["v1 + openai/gpt-oss-120b"]["exact_match_accuracy"] == 1.0
        assert by_label["v2 + openai/gpt-oss-120b"]["llm_judge_score"] == 0.9
        assert report.winners["lowest_cost"] is not None

        # Usage records tagged as 'evaluation' / 'evaluation_judge' (isolated from production)
        usage_sources = set(
            (await s.execute(select(UsageRecord.usage_source).where(UsageRecord.evaluation_run_id == str(run.id)))).scalars().all()
        )
        assert usage_sources == {"evaluation", "evaluation_judge"}

        # Spending limit = 0.00 INR stops evaluation cleanly without calling providers
        calls_before = p_gemini.calls
        capped = await eval_svc.create_and_start_run(
            s,
            runner=runner,
            team_id=team.id,
            api_key_id=None,
            payload=EvaluationRunCreate(
                name="Zero Cap Eval",
                dataset_id=ds.id,
                prompt_id=p.id,
                prompt_version_ids=[v1.id],
                models=["gemini-3.5-flash-lite"],
                scorers=["exact_match"],
                spending_limit_inr=Decimal("0.00"),
            ),
            actor_id="tester",
            execute_inline=True,
        )
        assert capped.status == "failed"
        assert p_gemini.calls == calls_before
        cap_rows = (await s.execute(select(EvaluationResult).where(EvaluationResult.run_id == capped.id))).scalars().all()
        assert cap_rows[0].status == "budget_exceeded"
