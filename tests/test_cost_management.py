from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.errors import BudgetExceededError, ProviderError, RateLimitExceededError
from app.database.connection import DatabaseManager
from app.database.models import (
    BudgetAlert,
    BudgetReservation,
    ModelPricing,
    ProviderAttemptRecord,
    ReservationStatus,
    Team,
    UsageRecord,
)
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog, ModelSpec
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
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
    UsageInfo,
)
from app.services.budget_service import BudgetService
from app.services.cost_calculation_service import CostCalculationService, PricingRate
from app.services.rate_limit_service import (
    InMemoryRateLimitBackend,
    RateLimitService,
)
from app.services.token_usage_service import TokenUsageService
from app.services.tool_call_service import ToolCallService


class FakeClock:
    def __init__(self, start: float = 1_760_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


class MockAccountingProvider(BaseLLMProvider):
    def __init__(
        self,
        name: str,
        model: str,
        *,
        usage: UsageInfo | None = None,
        content: str = "hello world",
        fail_with: Exception | None = None,
        stream_chunks: list[ChatCompletionChunk] | None = None,
    ) -> None:
        self._name = name
        self._model = model
        self._usage = usage
        self._content = content
        self._fail_with = fail_with
        self._stream_chunks = stream_chunks
        self.calls = 0

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._model)

    def supports_model(self, model: str) -> bool:
        return model == self._model

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.calls += 1
        if self._fail_with is not None:
            raise self._fail_with
        return ChatCompletionResponse(
            id=f"chatcmpl-{self._name}",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content=self._content),
                    finish_reason="stop",
                )
            ],
            usage=self._usage if self._usage is not None else UsageInfo(),
        )

    async def stream_chat_completion(
        self, request: ChatCompletionRequest
    ) -> AsyncIterator[ChatCompletionChunk]:
        self.calls += 1
        if self._fail_with is not None:
            raise self._fail_with
        chunks = self._stream_chunks or [
            ChatCompletionChunk(
                id="chatcmpl-s1",
                created=1700000000,
                model=request.model,
                choices=[
                    ChatCompletionChunkChoice(
                        index=0,
                        delta=ChatCompletionDelta(role="assistant", content="Hello "),
                    )
                ],
            ),
            ChatCompletionChunk(
                id="chatcmpl-s1",
                created=1700000000,
                model=request.model,
                choices=[
                    ChatCompletionChunkChoice(
                        index=0,
                        delta=ChatCompletionDelta(content="stream!"),
                        finish_reason="stop",
                    )
                ],
                usage=self._usage,
            ),
        ]

        async def _gen() -> AsyncIterator[ChatCompletionChunk]:
            for c in chunks:
                yield c

        return _gen()

    async def close(self) -> None:
        return None


async def _noop_sleep(_delay: float) -> None:
    return None


def test_decimal_cost_calculation_and_inr_conversion() -> None:
    catalog = ModelCatalog()
    service = CostCalculationService(catalog=catalog, usd_to_inr_rate=Decimal("85.00"))
    rate = PricingRate(
        provider="gemini",
        model="gemini-3.5-flash-lite",
        input_price_per_1m=Decimal("0.10"),
        output_price_per_1m=Decimal("0.40"),
        currency="USD",
        pricing_version="2026-01",
    )
    breakdown = service.calculate(
        rate=rate,
        input_tokens=1_000_000,
        output_tokens=500_000,
        is_estimated=False,
    )
    assert breakdown.input_cost == Decimal("0.10000000")
    assert breakdown.output_cost == Decimal("0.20000000")
    assert breakdown.total_cost == Decimal("0.30000000")
    assert breakdown.cost_inr == Decimal("25.500000")
    assert breakdown.exchange_rate == Decimal("85.00")
    assert breakdown.pricing_version == "2026-01"
    assert breakdown.is_estimated is False


async def test_token_usage_actual_vs_estimated() -> None:
    svc = TokenUsageService()
    req = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content="Explain AI clearly.")],
    )
    actual = svc.resolve_usage(
        actual_usage=UsageInfo(prompt_tokens=1200, completion_tokens=350, total_tokens=1550),
        request=req,
        output_text="ignored when actual exists",
    )
    assert actual.input_tokens == 1200
    assert actual.output_tokens == 350
    assert actual.total_tokens == 1550
    assert actual.is_estimated is False

    estimated = svc.resolve_usage(
        actual_usage=None,
        request=req,
        output_text="12345678",
    )
    assert estimated.is_estimated is True
    assert estimated.input_tokens > 0
    assert estimated.output_tokens == 2
    assert estimated.total_tokens == estimated.input_tokens + 2


async def test_historical_pricing_preserved_after_price_update(
    db_manager: DatabaseManager,
) -> None:
    catalog = ModelCatalog(
        models=[
            ModelSpec(
                provider="gemini",
                model="gemini-test",
                input_price_per_1m=1.0,
                output_price_per_1m=2.0,
                estimated_latency_ms=300.0,
                quality_score=85.0,
                max_context_tokens=100_000,
            )
        ]
    )
    cost_svc = CostCalculationService(catalog=catalog, usd_to_inr_rate=Decimal("84.00"))
    usage_svc = TokenUsageService()

    async with db_manager.session_factory() as session:
        await cost_svc.ensure_default_pricing_seeded(session)
        team = Team(name="Hist", slug="hist", status="active")
        session.add(team)
        await session.flush()

        rate_v1 = await cost_svc.resolve_rate(session, "gemini", "gemini-test")
        cost_v1 = cost_svc.calculate(rate=rate_v1, input_tokens=100_000, output_tokens=50_000)
        usage_v1 = TokenUsageService.resolve_usage(
            actual_usage=UsageInfo(prompt_tokens=100_000, completion_tokens=50_000, total_tokens=150_000),
            request=ChatCompletionRequest(model="gemini-test", messages=[ChatMessage(role="user", content="hi")]),
            output_text="",
        )
        rec_v1 = await usage_svc.persist_usage(
            session,
            request_id="req_v1",
            team_id=team.id,
            api_key_id=None,
            provider="gemini",
            model="gemini-test",
            usage=usage_v1,
            cost=cost_v1,
            request_status="success",
            is_streaming=False,
            provider_attempts=1,
            fallback_used=False,
        )
        # Deactivate v1 and insert v2 with 10x price
        old = (await session.execute(select(ModelPricing))).scalar_one()
        old.is_active = False
        session.add(
            ModelPricing(
                provider="gemini",
                model="gemini-test",
                input_price_per_1m=Decimal("10.0"),
                output_price_per_1m=Decimal("20.0"),
                currency="USD",
                pricing_version="2026-06",
                is_active=True,
            )
        )
        await session.commit()

        fetched_v1 = (
            await session.execute(select(UsageRecord).where(UsageRecord.id == rec_v1.id))
        ).scalar_one()
        new_rate = await cost_svc.resolve_rate(session, "gemini", "gemini-test")
        assert new_rate.pricing_version == "2026-06"
        assert Decimal(str(fetched_v1.total_cost)) == Decimal("0.20000000")
        assert fetched_v1.pricing_version == "2026-01-default"


async def test_concurrent_budget_reservations_prevent_overspend(
    db_manager: DatabaseManager,
) -> None:
    """Two ₹80 requests against ₹100 remaining: strictly ONE must succeed."""
    budget_svc = BudgetService(reservation_ttl_seconds=300)
    async with db_manager.session_factory() as session:
        team = Team(name="BudgetTeam", slug="budget-team", status="active")
        session.add(team)
        await session.commit()
        await session.refresh(team)
        team_id = team.id

        await budget_svc.upsert_budget(
            session,
            team_id,
            TeamBudgetUpsert(budget_amount=Decimal("100.00"), hard_limit_enabled=True),
        )

    async def attempt_reserve(req_id: str) -> bool:
        async with db_manager.session_factory() as session:
            try:
                await budget_svc.reserve(
                    session,
                    team_id=team_id,
                    request_id=req_id,
                    estimated_cost_inr=Decimal("80.00"),
                )
                return True
            except BudgetExceededError:
                return False

    results = await asyncio.gather(
        attempt_reserve("req_c1"),
        attempt_reserve("req_c2"),
    )
    assert results.count(True) == 1
    assert results.count(False) == 1


async def test_budget_reconciliation_thresholds_release_and_crash_recovery(
    db_manager: DatabaseManager,
) -> None:
    budget_svc = BudgetService(reservation_ttl_seconds=300)
    async with db_manager.session_factory() as session:
        team = Team(name="AlertTeam", slug="alert-team", status="active")
        session.add(team)
        await session.commit()
        await session.refresh(team)
        team_id = team.id

        budget = await budget_svc.upsert_budget(
            session,
            team_id,
            TeamBudgetUpsert(
                budget_amount=Decimal("100.00"),
                alert_thresholds=[50, 80, 90, 100],
                hard_limit_enabled=True,
            ),
        )

        # Reserve 60, reconcile with actual 55 -> triggers 50% alert, releases 5 unused
        h1 = await budget_svc.reserve(
            session, team_id=team_id, request_id="req_r1", estimated_cost_inr=Decimal("60.00")
        )
        crossed = await budget_svc.reconcile(session, h1, actual_cost_inr=Decimal("55.00"))
        assert crossed == [50]

        # Idempotent double reconcile does nothing
        crossed_again = await budget_svc.reconcile(session, h1, actual_cost_inr=Decimal("55.00"))
        assert crossed_again == []

        # Reserve 20, release on failure -> reserved returns to 0
        h2 = await budget_svc.reserve(
            session, team_id=team_id, request_id="req_r2", estimated_cost_inr=Decimal("20.00")
        )
        await budget_svc.release(session, h2)
        b_after = await budget_svc.get_active_budget(session, team_id)
        assert b_after is not None
        assert Decimal(str(b_after.reserved_amount)) == Decimal("0")
        assert Decimal(str(b_after.spent_amount)) == Decimal("55")

        # Expired reservation recovery
        h3 = await budget_svc.reserve(
            session, team_id=team_id, request_id="req_exp", estimated_cost_inr=Decimal("10.00")
        )
        assert h3 is not None
        res_row = (
            await session.execute(select(BudgetReservation).where(BudgetReservation.id == h3.reservation_id))
        ).scalar_one()
        res_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        await session.commit()

        recovered = await budget_svc.recover_expired_reservations(session, team_id=team_id)
        assert recovered == 1
        b_rec = await budget_svc.get_active_budget(session, team_id)
        assert b_rec is not None and Decimal(str(b_rec.reserved_amount)) == Decimal("0")

        # Spend another 45 -> crosses 80, 90, 100
        h4 = await budget_svc.reserve(
            session, team_id=team_id, request_id="req_r4", estimated_cost_inr=Decimal("45.00")
        )
        crossed2 = await budget_svc.reconcile(session, h4, actual_cost_inr=Decimal("45.00"))
        assert crossed2 == [80, 90, 100]

        alerts = (
            await session.execute(select(BudgetAlert).where(BudgetAlert.budget_id == budget.id))
        ).scalars().all()
        assert sorted(a.threshold_percent for a in alerts) == [50, 80, 90, 100]


async def test_fallback_and_streaming_account_once_with_separate_attempts(
    db_manager: DatabaseManager,
) -> None:
    p_gemini = MockAccountingProvider(
        "gemini",
        "gemini-test",
        fail_with=ProviderError("down", provider="gemini", status_code=503),
    )
    p_groq = MockAccountingProvider(
        "groq",
        "groq-test",
        usage=UsageInfo(prompt_tokens=100, completion_tokens=50, total_tokens=150),
        content="fallback ok",
    )
    catalog = ModelCatalog(
        models=[
            ModelSpec(
                provider="gemini",
                model="gemini-test",
                input_price_per_1m=0.10,
                output_price_per_1m=0.40,
                estimated_latency_ms=300.0,
                quality_score=80.0,
                max_context_tokens=100_000,
            ),
            ModelSpec(
                provider="groq",
                model="groq-test",
                input_price_per_1m=0.50,
                output_price_per_1m=1.00,
                estimated_latency_ms=400.0,
                quality_score=85.0,
                max_context_tokens=100_000,
            ),
        ]
    )
    settings = Settings(GATEWAY_MAX_RETRIES=1, GATEWAY_RETRY_BASE_DELAY=0.0, USD_TO_INR_RATE=Decimal("84.00"))
    registry = ProviderRegistry([p_gemini, p_groq])
    cb = CircuitBreaker(InMemoryCircuitBreakerBackend())
    cost_svc = CostCalculationService.from_settings(settings, catalog)
    budget_svc = BudgetService()
    token_svc = TokenUsageService()
    orch = GatewayOrchestrator(
        registry=registry,
        catalog=catalog,
        router=GatewayRouter(registry=registry, catalog=catalog, circuit_breaker=cb),
        retry_policy=RetryPolicy(max_retries=1, base_delay=0.0, max_delay=0.0, sleep_fn=_noop_sleep),
        circuit_breaker=cb,
        tool_call_service=ToolCallService(),
        settings=settings,
        db_manager=db_manager,
        cost_service=cost_svc,
        budget_service=budget_svc,
        token_usage_service=token_svc,
    )

    async with db_manager.session_factory() as session:
        await cost_svc.ensure_default_pricing_seeded(session)
        team = Team(name="Acct", slug="acct", status="active")
        session.add(team)
        await session.commit()
        await session.refresh(team)

    # Non-streaming fallback: gemini fails, groq succeeds -> 1 UsageRecord, 2 attempt rows
    req = ChatCompletionRequest(model="auto", messages=[ChatMessage(role="user", content="hi")])
    resp, trace = await orch.complete(req, team=team)
    assert resp.choices[0].message.content == "fallback ok"
    assert trace.selected_provider == "groq"

    # Streaming: captures usage from final chunk without counting chunks as requests
    p_gemini._fail_with = None
    p_gemini._usage = UsageInfo(prompt_tokens=20, completion_tokens=10, total_tokens=30)
    stream_req = ChatCompletionRequest(
        model="gemini-test",
        messages=[ChatMessage(role="user", content="stream hi")],
        stream=True,
    )
    sse_iter, _s_trace = await orch.open_stream(stream_req, team=team)
    events = [ev async for ev in sse_iter]
    assert events[-1].strip() == "data: [DONE]"

    async with db_manager.session_factory() as session:
        usage_rows = (
            await session.execute(select(UsageRecord).order_by(UsageRecord.created_at.asc()))
        ).scalars().all()
        attempt_rows = (await session.execute(select(ProviderAttemptRecord))).scalars().all()

    assert len(usage_rows) == 2
    assert usage_rows[0].provider == "groq"
    assert usage_rows[0].fallback_used is True
    assert usage_rows[0].provider_attempts == 3  # 2 gemini (1 retry) + 1 groq
    assert usage_rows[0].total_tokens == 150
    assert usage_rows[1].provider == "gemini"
    assert usage_rows[1].is_streaming is True
    assert usage_rows[1].total_tokens == 30
    assert usage_rows[1].usage_is_estimated is False
    assert len(attempt_rows) == 3


async def test_per_key_sliding_window_rpm_and_redis_failure() -> None:
    clock = FakeClock()
    backend = InMemoryRateLimitBackend(time_fn=clock)
    svc = RateLimitService(backend, default_rpm_limit=2, fail_open=True)

    # Key A gets default 2 RPM; Key B overrides to 1 RPM
    r1 = await svc.enforce("key-a", key_override=None)
    r2 = await svc.enforce("key-a", key_override=None)
    assert r1.remaining == 1 and r2.remaining == 0

    with pytest.raises(RateLimitExceededError) as exc_info:
        await svc.enforce("key-a", key_override=None)
    assert exc_info.value.status_code == 429
    assert exc_info.value.code == "rate_limit_exceeded"
    assert int(exc_info.value.headers["Retry-After"]) >= 1
    assert exc_info.value.headers["X-RateLimit-Limit"] == "2"

    # Key B is isolated from Key A
    rb1 = await svc.enforce("key-b", key_override=1)
    assert rb1.allowed is True
    with pytest.raises(RateLimitExceededError):
        await svc.enforce("key-b", key_override=1)

    # Sliding window resets after 60s
    clock.now += 61.0
    r3 = await svc.enforce("key-a", key_override=None)
    assert r3.allowed is True

    # Fail-open vs fail-closed on backend error
    class BrokenBackend:
        async def check_and_record(self, *args, **kwargs):
            raise RuntimeError("redis down")

        async def peek(self, *args, **kwargs):
            raise RuntimeError("redis down")

    open_svc = RateLimitService(BrokenBackend(), default_rpm_limit=5, fail_open=True)
    assert (await open_svc.enforce("k", key_override=None)).allowed is True

    closed_svc = RateLimitService(BrokenBackend(), default_rpm_limit=5, fail_open=False)
    with pytest.raises(RateLimitExceededError):
        await closed_svc.enforce("k", key_override=None)


async def test_phase3_api_endpoints_and_429_headers(
    async_client: httpx.AsyncClient,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    _team, api_key = team_and_key
    headers = {"Authorization": f"Bearer {api_key['api_key']}"}
    provider_registry.register(
        MockAccountingProvider(
            "gemini",
            "gemini-3.5-flash-lite",
            usage=UsageInfo(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )
    )

    # Set per-key RPM limit to 1
    put_rl = await async_client.put(
        f"/api/rate-limits/keys/{api_key['id']}",
        headers=headers,
        json={"rpm_limit": 1},
    )
    assert put_rl.status_code == 200
    assert put_rl.json()["effective_rpm_limit"] == 1

    # Configure budget
    b_resp = await async_client.put(
        "/api/budgets/team",
        headers=headers,
        json={"budget_amount": 500, "currency": "INR", "budget_period": "monthly"},
    )
    assert b_resp.status_code == 200
    assert Decimal(b_resp.json()["budget_amount"]) == Decimal("500")

    # 1st chat request succeeds with X-RateLimit-* headers
    c1 = await async_client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "gemini-3.5-flash-lite", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert c1.status_code == 200
    assert c1.headers["X-RateLimit-Limit"] == "1"
    assert c1.headers["X-RateLimit-Remaining"] == "0"
    assert c1.headers["X-Tomato-Request-Id"].startswith("req_")

    # 2nd chat request hits HTTP 429 with standardized JSON + Retry-After
    c2 = await async_client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "gemini-3.5-flash-lite", "messages": [{"role": "user", "content": "hi again"}]},
    )
    assert c2.status_code == 429
    assert c2.json()["error"]["type"] == "rate_limit_error"
    assert c2.json()["error"]["code"] == "rate_limit_exceeded"
    assert "Retry-After" in c2.headers

    # Health endpoint stays exempt from RPM limit
    assert (await async_client.get("/health")).status_code == 200

    # Usage overview, history, pricing, rate-limit list
    u_sum = await async_client.get("/api/usage/team", headers=headers)
    assert u_sum.status_code == 200
    assert u_sum.json()["total_tokens"] == 15

    u_hist = await async_client.get(
        "/api/usage/history?page=1&page_size=10&provider=gemini",
        headers=headers,
    )
    assert u_hist.status_code == 200
    assert u_hist.json()["total"] == 1

    pricing = await async_client.get("/api/pricing/models", headers=headers)
    assert pricing.status_code == 200
    assert "exchange_rate_usd_to_inr" in pricing.json()

    rl_list = await async_client.get("/api/rate-limits/keys", headers=headers)
    assert rl_list.status_code == 200
    assert str(api_key["api_key"]) not in rl_list.text
