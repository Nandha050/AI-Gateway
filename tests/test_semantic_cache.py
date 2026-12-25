from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.cache.cache_invalidation import invalidate_entry, invalidate_team_cache
from app.cache.cache_key import compute_request_fingerprint
from app.cache.cache_repository import CacheRepository
from app.cache.embedding_service import (
    BaseEmbeddingProvider,
    EmbeddingResult,
    cosine_similarity,
)
from app.cache.semantic_cache import SemanticCacheService
from app.core.config import Settings
from app.database.connection import DatabaseManager
from app.database.models import SemanticCacheEntry, Team, UsageRecord
from app.gateway.circuit_breaker import CircuitBreaker, InMemoryCircuitBreakerBackend
from app.gateway.model_catalog import ModelCatalog, ModelSpec
from app.gateway.orchestrator import GatewayOrchestrator
from app.gateway.retry import RetryPolicy
from app.gateway.router import GatewayRouter
from app.guardrails.guardrail_engine import GuardrailEngine
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.schemas.budget import TeamBudgetUpsert
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    ChatMessage,
    FunctionDefinition,
    ToolDefinition,
    UsageInfo,
)
from app.services.budget_service import BudgetService
from app.services.cache_analytics_service import CacheAnalyticsService
from app.services.cost_calculation_service import CostCalculationService
from app.services.guardrail_audit_service import GuardrailAuditService
from app.services.token_usage_service import TokenUsageService
from app.services.tool_call_service import ToolCallService


class DeterministicEmbeddingProvider(BaseEmbeddingProvider):
    """Test-only embedding provider returning controllable semantic vectors."""

    def __init__(self, vectors: dict[str, list[float]] | None = None, *, fail: bool = False) -> None:
        self._vectors = vectors or {}
        self._fail = fail

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return "mock-embed-v1"

    @property
    def version(self) -> str:
        return "v1"

    @property
    def dimensions(self) -> int:
        return 4

    def is_configured(self) -> bool:
        return True

    async def embed(self, text: str) -> EmbeddingResult:
        if self._fail:
            raise RuntimeError("embedding backend down")
        low = text.lower()
        for key, vec in self._vectors.items():
            if key.lower() in low:
                return EmbeddingResult(vector=vec, model=self.model_name, version=self.version, dimensions=len(vec))
        # Default vector by broad topic
        if "artificial intelligence" in low:
            vec = [0.99, 0.14, 0.0, 0.0]
        elif "explain ai" in low:
            vec = [0.98, 0.19, 0.0, 0.0]
        elif "chocolate cake" in low:
            vec = [0.0, 0.0, 1.0, 0.0]
        else:
            vec = [0.5, 0.5, 0.5, 0.5]
        return EmbeddingResult(vector=vec, model=self.model_name, version=self.version, dimensions=len(vec))

    async def close(self) -> None:
        return None


class CountingProvider(BaseLLMProvider):
    def __init__(self, name: str = "gemini", model: str = "gemini-3.5-flash-lite") -> None:
        self._name = name
        self._model = model
        self.calls = 0

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._model)

    def supports_model(self, model: str) -> bool:
        return model == self._model

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.calls += 1
        return ChatCompletionResponse(
            id=f"chatcmpl-c-{self.calls}",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(
                        content=f"Answer #{self.calls}: {request.messages[-1].content}"
                    ),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=100, completion_tokens=50, total_tokens=150),
        )

    async def stream_chat_completion(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:  # type: ignore[name-defined]
        raise NotImplementedError

    async def close(self) -> None:
        return None


def test_cosine_similarity_and_fingerprint_sensitivity() -> None:
    assert round(cosine_similarity([1.0, 0.0], [1.0, 0.0]), 4) == 1.0
    assert round(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 4) == 0.0

    t_a = uuid.uuid4()
    t_b = uuid.uuid4()
    r1 = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="system", content="Be brief."), ChatMessage(role="user", content="Q1")],
        temperature=0.2,
    )
    r_other_team = r1.model_copy()
    r_other_temp = r1.model_copy(update={"temperature": 0.9})
    r_other_sys = r1.model_copy(
        update={"messages": [ChatMessage(role="system", content="Be verbose."), ChatMessage(role="user", content="Q1")]}
    )

    fp1 = compute_request_fingerprint(team_id=t_a, request=r1)
    assert fp1 != compute_request_fingerprint(team_id=t_b, request=r_other_team)
    assert fp1 != compute_request_fingerprint(team_id=t_a, request=r_other_temp)
    assert fp1 != compute_request_fingerprint(team_id=t_a, request=r_other_sys)


async def test_semantic_cache_hit_miss_team_isolation_and_zero_cost(
    db_manager: DatabaseManager,
) -> None:
    settings = Settings(
        SEMANTIC_CACHE_ENABLED=True,
        SEMANTIC_CACHE_SIMILARITY_THRESHOLD=0.92,
        SEMANTIC_CACHE_TTL_SECONDS=3600,
        USD_TO_INR_RATE=Decimal("84.00"),
    )
    emb = DeterministicEmbeddingProvider(
        {
            "what is artificial intelligence": [0.99, 0.14, 0.0, 0.0],
            "can you explain artificial intelligence": [0.985, 0.17, 0.0, 0.0],
            "chocolate cake": [0.0, 0.0, 1.0, 0.0],
        }
    )
    provider = CountingProvider()
    registry = ProviderRegistry([provider])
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
    cache_svc = SemanticCacheService(settings=settings, embedding_provider=emb)
    orch = GatewayOrchestrator(
        registry=registry,
        catalog=catalog,
        router=GatewayRouter(
            registry=registry,
            catalog=catalog,
            circuit_breaker=CircuitBreaker(InMemoryCircuitBreakerBackend()),
        ),
        retry_policy=RetryPolicy(max_retries=0),
        circuit_breaker=CircuitBreaker(InMemoryCircuitBreakerBackend()),
        tool_call_service=ToolCallService(),
        settings=settings,
        db_manager=db_manager,
        cost_service=cost_svc,
        budget_service=budget_svc,
        token_usage_service=TokenUsageService(),
        semantic_cache=cache_svc,
        guardrail_engine=GuardrailEngine(),
        guardrail_audit_service=GuardrailAuditService(),
    )

    async with db_manager.session_factory() as s:
        await cost_svc.ensure_default_pricing_seeded(s)
        team_a = Team(name="Team A", slug="team-a", status="active")
        team_b = Team(name="Team B", slug="team-b", status="active")
        s.add_all([team_a, team_b])
        await s.commit()
        await s.refresh(team_a)
        await s.refresh(team_b)
        await budget_svc.upsert_budget(s, team_a.id, TeamBudgetUpsert(budget_amount=Decimal("10.00")))

    req1 = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content="What is artificial intelligence?")],
    )
    req2_similar = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content="Can you explain artificial intelligence?")],
    )
    req3_unrelated = ChatCompletionRequest(
        model="gemini-3.5-flash-lite",
        messages=[ChatMessage(role="user", content="How do I bake a chocolate cake?")],
    )

    # 1. Miss on Team A -> calls provider once
    r1, t1 = await orch.complete(req1, team=team_a)
    assert t1.cache_status == "MISS"
    assert provider.calls == 1

    # 2. Semantic HIT on Team A -> NO provider call, ZERO cost, exact cached response!
    r2, t2 = await orch.complete(req2_similar, team=team_a)
    assert t2.cache_status == "HIT"
    assert t2.selected_provider == "cache"
    assert provider.calls == 1
    assert r2.choices[0].message.content == r1.choices[0].message.content

    # 3. Unrelated prompt on Team A -> below threshold, MISS!
    _r3, t3 = await orch.complete(req3_unrelated, team=team_a)
    assert t3.cache_status == "MISS"
    assert provider.calls == 2

    # 4. Team B sends identical prompt -> MUST NEVER receive Team A's cached response!
    _rb, tb = await orch.complete(req1, team=team_b)
    assert tb.cache_status == "MISS"
    assert provider.calls == 3

    # 5. Cache bypass for tools, streaming, and PII!
    tool_req = req1.model_copy(
        update={"tools": [ToolDefinition(function=FunctionDefinition(name="ping"))]}
    )
    assert cache_svc.is_eligible(tool_req) is False
    assert cache_svc.is_eligible(req1.model_copy(update={"stream": True})) is False
    assert cache_svc.is_eligible(req1, had_pii=True) is False

    # 6. Verify zero provider cost recorded for cache hit + accurate analytics!
    async with db_manager.session_factory() as s:
        hit_usage = (
            await s.execute(
                select(UsageRecord).where(
                    UsageRecord.team_id == team_a.id,
                    UsageRecord.request_status == "cache_hit",
                )
            )
        ).scalar_one()
        assert hit_usage.total_tokens == 0
        assert Decimal(str(hit_usage.cost_inr)) == Decimal("0")
        assert hit_usage.provider == "cache"

        stats_a = await CacheAnalyticsService().get_stats(s, team_id=team_a.id)
        assert stats_a["cache_hits"] == 1
        assert stats_a["cache_misses"] == 2
        assert stats_a["total_lookups"] == 3
        assert Decimal(str(stats_a["estimated_cost_avoided_inr"])) > Decimal("0")


async def test_cache_ttl_expiration_invalidation_and_fail_open(
    db_manager: DatabaseManager,
) -> None:
    repo = CacheRepository()
    async with db_manager.session_factory() as s:
        team = Team(name="TTL Team", slug="ttl-team", status="active")
        s.add(team)
        await s.commit()
        await s.refresh(team)

        expired = await repo.store(
            s,
            team_id=team.id,
            request_fingerprint="fp1",
            embedding_vector=[1.0, 0.0, 0.0, 0.0],
            embedding_model="mock-embed-v1",
            embedding_version="v1",
            response_data={"id": "c1", "object": "chat.completion", "created": 1, "model": "m", "choices": [], "usage": {}},
            provider="gemini",
            model="m",
            generation_config={},
            cached_prompt_tokens=10,
            cached_completion_tokens=5,
            cached_total_tokens=15,
            original_cost_inr=Decimal("0.01"),
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=5),
        )
        await s.commit()

        match = await repo.find_best_match(
            s,
            team_id=team.id,
            request_fingerprint="fp1",
            embedding_vector=[1.0, 0.0, 0.0, 0.0],
            embedding_model="mock-embed-v1",
            embedding_version="v1",
            similarity_threshold=0.9,
        )
        assert match is None
        expired_count = await repo.expire_stale_entries(s)
        await s.commit()
        assert expired_count == 1
        row = (await s.execute(select(SemanticCacheEntry).where(SemanticCacheEntry.id == expired.id))).scalar_one()
        assert row.cache_status == "expired"

        active = await repo.store(
            s,
            team_id=team.id,
            request_fingerprint="fp2",
            embedding_vector=[1.0, 0.0, 0.0, 0.0],
            embedding_model="mock-embed-v1",
            embedding_version="v1",
            response_data={"id": "c2", "object": "chat.completion", "created": 1, "model": "m", "choices": [], "usage": {}},
            provider="gemini",
            model="m",
            generation_config={},
            cached_prompt_tokens=10,
            cached_completion_tokens=5,
            cached_total_tokens=15,
            original_cost_inr=Decimal("0.01"),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        await s.commit()
        assert await invalidate_entry(s, team_id=team.id, entry_id=active.id) is True
        assert await invalidate_team_cache(s, team_id=team.id) == 0

    # Embedding failure degrades gracefully (fail_open=True)
    failing_cache = SemanticCacheService(
        settings=Settings(SEMANTIC_CACHE_FAIL_OPEN=True),
        embedding_provider=DeterministicEmbeddingProvider(fail=True),
    )
    req = ChatCompletionRequest(model="m", messages=[ChatMessage(role="user", content="hello")])
    async with db_manager.session_factory() as s:
        outcome = await failing_cache.lookup(s, team_id=team.id, request_id="r_err", request=req)
    assert outcome.status == "error"
