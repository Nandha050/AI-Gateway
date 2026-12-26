from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.database.connection import DatabaseManager
from app.database.models import ApiKey
from app.main import create_app
from app.observability.trace_event import TraceEvent
from app.observability.trace_publisher import TracePublisher
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    UsageInfo,
)


class _DummyProvider(BaseLLMProvider):
    def __init__(self, name: str, model: str, configured: bool = True) -> None:
        self._name = name
        self._model = model
        self._configured = configured

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._model)

    def supports_model(self, model: str) -> bool:
        return model == self._model

    def is_configured(self) -> bool:
        return self._configured

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        return ChatCompletionResponse(
            id="chatcmpl-eval",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(
                        role="assistant",
                        content="Hello from auto-routed provider!",
                    ),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=5, completion_tokens=6, total_tokens=11),
        )

    async def stream_chat_completion(
        self, request: ChatCompletionRequest
    ) -> AsyncIterator[ChatCompletionChunk]:
        raise NotImplementedError

    async def close(self) -> None:
        return None


class _CapturingTraces(TracePublisher):
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def publish(self, event: TraceEvent) -> bool:
        self.events.append(event)
        return True


@pytest.mark.asyncio
async def test_eval_apis_disabled_by_default(
    test_settings: Settings,
    db_manager: DatabaseManager,
    fake_redis,
) -> None:
    assert test_settings.eval_api_enabled is False
    app = create_app(settings=test_settings, db_manager=db_manager, redis_manager=fake_redis)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            assert (await client.post("/api/eval/team", json={})).status_code == 404
            assert (await client.get("/api/eval/providers")).status_code == 404


@pytest.mark.asyncio
async def test_eval_team_providers_and_auto_routing(
    test_settings: Settings,
    db_manager: DatabaseManager,
    fake_redis,
) -> None:
    enabled_settings = test_settings.model_copy(update={"eval_api_enabled": True})
    registry = ProviderRegistry(
        providers=[
            _DummyProvider("gemini", "gemini-2.5-flash", configured=True),
            _DummyProvider("openai", "gpt-4o-mini", configured=False),
            _DummyProvider("groq", "openai/gpt-oss-120b", configured=True),
        ]
    )
    traces = _CapturingTraces()
    app = create_app(
        settings=enabled_settings,
        db_manager=db_manager,
        redis_manager=fake_redis,
        provider_registry=registry,
        trace_publisher=traces,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. Exact providers endpoint returns ONLY configured providers (sorted)
            prov_resp = await client.get("/api/eval/providers")
            assert prov_resp.status_code == 200
            assert prov_resp.json() == {"providers": ["gemini", "groq"]}

            # 2. Exact team creation endpoint with optional fields
            team_resp = await client.post(
                "/api/eval/team",
                json={"rpm": 12, "budget_inr": 5000, "blocked_topics": ["gambling"]},
            )
            assert team_resp.status_code == 200
            payload = team_resp.json()
            assert list(payload.keys()) == ["api_key"]
            raw_key = payload["api_key"]
            assert raw_key.startswith("tai_")

            # Confirm raw API key is NOT stored in DB
            async with db_manager.session_factory() as session:
                keys = (await session.execute(select(ApiKey))).scalars().all()
                assert len(keys) == 1
                assert keys[0].key_hash != raw_key
                assert keys[0].rpm_limit == 12

            # 3. Default empty body also works
            default_resp = await client.post("/api/eval/team", json={})
            assert default_resp.status_code == 200
            assert list(default_resp.json().keys()) == ["api_key"]

            # 4. model: "auto" routes cleanly using eval-created API key
            chat_resp = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {raw_key}"},
                json={"model": "auto", "messages": [{"role": "user", "content": "Hello"}]},
            )
            assert chat_resp.status_code == 200
            assert chat_resp.headers["X-Tomato-Provider"] == "gemini"
            assert chat_resp.headers["X-RateLimit-Limit"] == "12"
            assert any(e.requested_model == "auto" and e.status == "success" for e in traces.events)

            # 5. Blocked topic supplied via /api/eval/team is enforced immediately
            blocked_resp = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {raw_key}"},
                json={
                    "model": "auto",
                    "messages": [{"role": "user", "content": "Best gambling tips?"}],
                },
            )
            assert blocked_resp.status_code == 400
            assert blocked_resp.json()["error"]["code"] == "blocked_topic"
