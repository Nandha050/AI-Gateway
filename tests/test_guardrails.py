from __future__ import annotations

import json
from collections.abc import AsyncIterator
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.errors import GuardrailViolationError
from app.database.connection import DatabaseManager
from app.database.models import GuardrailAuditLog, Team, UsageRecord
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog, ModelSpec
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.guardrails.guardrail_engine import (
    EffectiveGuardrailPolicy,
    GuardrailEngine,
    _GuardrailBlockedInternal,
)
from app.guardrails.pii_detector import PIIDetector, verhoeff_valid
from app.guardrails.pii_redactor import PIIRedactor
from app.guardrails.topic_filter import RuleBasedTopicFilter
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.schemas.budget import TeamBudgetUpsert
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionChunkChoice,
    ChatCompletionDelta,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    ChatMessage,
    ResponseFormat,
    UsageInfo,
)
from app.services.budget_service import BudgetService
from app.services.cost_calculation_service import CostCalculationService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.token_usage_service import TokenUsageService
from app.services.tool_call_service import ToolCallService


def _make_valid_verhoeff_aadhaar(prefix11: str = "23456789012") -> str:
    for d in "0123456789":
        candidate = prefix11 + d
        if verhoeff_valid(candidate):
            return candidate
    raise AssertionError("No valid Verhoeff check digit found.")


class ScriptedGuardrailProvider(BaseLLMProvider):
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.received_prompts: list[str] = []

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name="gemini", default_model="gemini-3.5-flash-lite")

    def supports_model(self, model: str) -> bool:
        return model == "gemini-3.5-flash-lite"

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.received_prompts.append(
            "\n".join(m.content or "" for m in request.messages)
        )
        content = self._responses.pop(0) if self._responses else '{"ok": true}'
        return ChatCompletionResponse(
            id=f"chatcmpl-g-{len(self.received_prompts)}",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content=content),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        )

    async def stream_chat_completion(
        self, request: ChatCompletionRequest
    ) -> AsyncIterator[ChatCompletionChunk]:
        self.received_prompts.append(
            "\n".join(m.content or "" for m in request.messages)
        )

        async def _gen() -> AsyncIterator[ChatCompletionChunk]:
            yield ChatCompletionChunk(
                id="chatcmpl-gs",
                created=1700000000,
                model=request.model,
                choices=[
                    ChatCompletionChunkChoice(
                        index=0,
                        delta=ChatCompletionDelta(role="assistant", content="safe stream"),
                        finish_reason="stop",
                    )
                ],
                usage=UsageInfo(prompt_tokens=10, completion_tokens=2, total_tokens=12),
            )

        return _gen()

    async def close(self) -> None:
        return None


def test_pii_detection_redaction_and_verhoeff_validation() -> None:
    valid_aadhaar = _make_valid_verhoeff_aadhaar("23456789012")
    invalid_aadhaar = valid_aadhaar[:-1] + str((int(valid_aadhaar[-1]) + 1) % 10)
    formatted_aadhaar = f"{valid_aadhaar[:4]} {valid_aadhaar[4:8]} {valid_aadhaar[8:]}"
    valid_pan = "ABCPD1234F"
    invalid_pan = "ABCXD1234F"  # invalid 4th entity char

    sample = (
        f"Email: rahul@example.com, Phone: 9876543210, "
        f"Aadhaar: {formatted_aadhaar}, BadAadhaar: {invalid_aadhaar}, "
        f"PAN: {valid_pan}, BadPAN: {invalid_pan}"
    )
    redactor = PIIRedactor(PIIDetector())
    res = redactor.redact_text(sample)

    assert "rahul@example.com" not in res.text
    assert "[REDACTED_EMAIL]" in res.text
    assert "9876543210" not in res.text
    assert "[REDACTED_PHONE]" in res.text
    assert formatted_aadhaar not in res.text
    assert "[REDACTED_AADHAAR]" in res.text
    assert invalid_aadhaar in res.text  # fails Verhoeff -> not misclassified as Aadhaar
    assert valid_pan not in res.text
    assert "[REDACTED_PAN]" in res.text
    assert invalid_pan in res.text
    assert res.categories == ["AADHAAR", "EMAIL", "PAN", "PHONE"]


def test_topic_filter_word_boundaries_and_regex() -> None:
    tf = RuleBasedTopicFilter()
    assert tf.evaluate("Let's talk about gambling tips.", ["gambling"]).matched is True
    assert tf.evaluate("I love playing a great game.", ["gam"]).matched is False
    assert tf.evaluate("Share confidential roadmap leak.", ["re:confidential\\s+roadmap"]).matched is True
    assert tf.evaluate("Explain photosynthesis.", ["gambling", "adult content"]).matched is False


def test_pii_block_mode_and_topic_log_only() -> None:
    engine = GuardrailEngine()
    req = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content="My email is alice@example.com")],
    )
    with pytest.raises(_GuardrailBlockedInternal) as exc_info:
        engine.apply_input(
            req,
            EffectiveGuardrailPolicy(pii_detection_enabled=True, pii_action="block"),
        )
    assert exc_info.value.error.code == "pii_blocked"
    assert "alice@example.com" not in exc_info.value.audit_events[0].detection_result

    topic_req = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content="Tell me about gambling.")],
    )
    out = engine.apply_input(
        topic_req,
        EffectiveGuardrailPolicy(
            blocked_topics=["gambling"],
            topic_filter_action="log_only",
        ),
    )
    assert out.audit_events[0].action == "log_only"


async def test_pii_never_reaches_provider_or_audit_logs_including_streaming(
    db_manager: DatabaseManager,
) -> None:
    settings = Settings(USD_TO_INR_RATE=Decimal("84.00"))
    provider = ScriptedGuardrailProvider(['{"status": "ok"}'])
    catalog = ModelCatalog(
        [
            ModelSpec(
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_price_per_1m=0.10,
                output_price_per_1m=0.40,
                estimated_latency_ms=300.0,
                quality_score=85.0,
                max_context_tokens=100_000,
            )
        ]
    )
    registry = ProviderRegistry([provider])
    audit_svc = GuardrailAuditService()
    orch = GatewayOrchestrator(
        registry=registry,
        catalog=catalog,
        router=GatewayRouter(registry=registry, catalog=catalog, circuit_breaker=CircuitBreaker(InMemoryCircuitBreakerBackend())),
        retry_policy=RetryPolicy(max_retries=0),
        circuit_breaker=CircuitBreaker(InMemoryCircuitBreakerBackend()),
        tool_call_service=ToolCallService(),
        settings=settings,
        db_manager=db_manager,
        cost_service=CostCalculationService.from_settings(settings, catalog),
        budget_service=BudgetService(),
        token_usage_service=TokenUsageService(),
        guardrail_engine=GuardrailEngine(),
        guardrail_audit_service=audit_svc,
    )
    async with db_manager.session_factory() as s:
        team = Team(name="PII Team", slug="pii-team", status="active")
        s.add(team)
        await s.commit()
        await s.refresh(team)

    secret_email = "secret.user@example.com"
    secret_phone = "9876543210"
    req = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content=f"Contact {secret_email} or {secret_phone}")],
    )
    _resp, trace = await orch.complete(req, team=team)
    assert trace.pii_redacted is True
    assert secret_email not in provider.received_prompts[0]
    assert secret_phone not in provider.received_prompts[0]
    assert "[REDACTED_EMAIL]" in provider.received_prompts[0]
    assert "[REDACTED_PHONE]" in provider.received_prompts[0]

    # Streaming also redacts PII before calling provider!
    s_req = req.model_copy(update={"stream": True})
    s_iter, s_trace = await orch.open_stream(s_req, team=team)
    _events = [ev async for ev in s_iter]
    assert s_trace.pii_redacted is True
    assert secret_email not in provider.received_prompts[1]
    assert "[REDACTED_EMAIL]" in provider.received_prompts[1]

    async with db_manager.session_factory() as s:
        logs = (await s.execute(select(GuardrailAuditLog))).scalars().all()
    assert len(logs) == 2
    for log in logs:
        assert secret_email not in log.detection_result
        assert secret_phone not in log.detection_result


async def test_json_schema_validation_single_repair_and_cost_accounting(
    db_manager: DatabaseManager,
) -> None:
    settings = Settings(USD_TO_INR_RATE=Decimal("84.00"))
    # 1st response invalid JSON; 2nd (repair) valid JSON matching schema!
    provider = ScriptedGuardrailProvider(
        ["Here is your result: {not valid json}", '{"answer": 100}']
    )
    catalog = ModelCatalog(
        [
            ModelSpec(
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_price_per_1m=1.0,
                output_price_per_1m=2.0,
                estimated_latency_ms=300.0,
                quality_score=85.0,
                max_context_tokens=100_000,
            )
        ]
    )
    cost_svc = CostCalculationService.from_settings(settings, catalog)
    budget_svc = BudgetService()
    registry = ProviderRegistry([provider])
    orch = GatewayOrchestrator(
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

    async with db_manager.session_factory() as s:
        await cost_svc.ensure_default_pricing_seeded(s)
        team = Team(name="Repair Team", slug="repair-team", status="active")
        s.add(team)
        await s.commit()
        await s.refresh(team)
        await budget_svc.upsert_budget(s, team.id, TeamBudgetUpsert(budget_amount=Decimal("50.00")))

    schema_req = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content="Compute 25 * 4")],
        response_format=ResponseFormat.model_validate(
            {
                "type": "json_schema",
                "json_schema": {
                    "name": "calc",
                    "schema": {
                        "type": "object",
                        "properties": {"answer": {"type": "number"}},
                        "required": ["answer"],
                    },
                },
            }
        ),
    )

    resp, trace = await orch.complete(schema_req, team=team)
    assert trace.json_repaired is True
    assert json.loads(resp.choices[0].message.content or "") == {"answer": 100}
    assert len(provider.received_prompts) == 2  # Original + EXACTLY ONE repair attempt

    # Both primary (30 tokens) + repair (30 tokens) are billed in usage_records!
    async with db_manager.session_factory() as s:
        rec = (await s.execute(select(UsageRecord))).scalar_one()
        assert rec.total_tokens == 60
        logs = (await s.execute(select(GuardrailAuditLog))).scalars().all()
        actions = [l.action for l in logs]
        assert "repair_attempted" in actions
        assert "repair_succeeded" in actions

    # Failed repair stops after 1 attempt and raises GuardrailViolationError (502)
    provider._responses = ["bad1", "still bad2", "should never be called"]
    provider.received_prompts.clear()
    with pytest.raises(GuardrailViolationError) as exc_info:
        await orch.complete(schema_req, team=team)
    assert exc_info.value.code == "output_validation_failed"
    assert len(provider.received_prompts) == 2


async def test_phase4_cache_and_guardrail_api_endpoints(
    async_client: httpx.AsyncClient,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    _team, api_key = team_and_key
    headers = {"Authorization": f"Bearer {api_key['api_key']}"}

    cfg = await async_client.put(
        "/api/cache/config",
        headers=headers,
        json={"enabled": True, "similarity_threshold": 0.94, "ttl_seconds": 1800},
    )
    assert cfg.status_code == 200
    assert cfg.json()["similarity_threshold"] == 0.94

    assert (await async_client.get("/api/cache/stats", headers=headers)).status_code == 200
    assert (await async_client.get("/api/cache/stats/team", headers=headers)).status_code == 200
    assert (await async_client.get("/api/cache/entries", headers=headers)).status_code == 200
    assert (await async_client.delete("/api/cache/team", headers=headers)).status_code == 200

    pol = await async_client.put(
        "/api/guardrails/policy",
        headers=headers,
        json={
            "pii_detection_enabled": True,
            "pii_action": "redact",
            "blocked_topics": ["gambling"],
            "topic_filter_action": "block",
            "input_validation_enabled": True,
            "output_validation_enabled": True,
            "json_repair_enabled": True,
            "max_repair_attempts": 1,
        },
    )
    assert pol.status_code == 200

    dry = await async_client.post(
        "/api/guardrails/test",
        headers=headers,
        json={"text": "Email test@example.com about gambling"},
    )
    assert dry.status_code == 200
    body = dry.json()
    assert body["pii_detected"] is True
    assert "test@example.com" not in body["redacted_text"]
    assert body["blocked_topic_matched"] is True

    assert (await async_client.get("/api/guardrails/audit", headers=headers)).status_code == 200
    assert (await async_client.get("/api/guardrails/stats", headers=headers)).status_code == 200


def test_hindi_devanagari_pii_detection_and_redaction() -> None:
    detector = PIIDetector()
    redactor = PIIRedactor(detector)

    ascii_to_dev = str.maketrans("0123456789", "०१२३४५६७८९")
    valid_aadhaar_dev = _make_valid_verhoeff_aadhaar("23456789012").translate(ascii_to_dev)

    sample = (
        f"मेरा नाम राहुल शर्मा है। मेरा आधार नंबर {valid_aadhaar_dev} है, "
        "मोबाइल +९१ ९८७६५ ४३२१०, पैन ABCPE1234F और ईमेल rahul@example.com है।"
    )
    matches = detector.detect(sample)
    cats = {m.category for m in matches}
    assert {"NAME", "AADHAAR", "PHONE", "PAN", "EMAIL"}.issubset(cats)

    result = redactor.redact_text(sample)
    assert result.match_count >= 5
    assert "राहुल शर्मा" not in result.text
    assert valid_aadhaar_dev not in result.text
    assert "९८७६५ ४३२१०" not in result.text
    assert "ABCPE1234F" not in result.text
    assert "rahul@example.com" not in result.text
    assert "[REDACTED_NAME]" in result.text
    assert "[REDACTED_AADHAAR]" in result.text
    assert "[REDACTED_PHONE]" in result.text
    assert "[REDACTED_PAN]" in result.text
    assert "[REDACTED_EMAIL]" in result.text

    # Ordinary Hindi sentence with no PII must NOT trigger false positives.
    clean = "नमस्ते, कृपया मुझे कृत्रिम बुद्धिमत्ता के बारे में संक्षेप में बताएं।"
    assert detector.detect(clean) == []
