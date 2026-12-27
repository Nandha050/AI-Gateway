from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx

from app.core.config import Settings
from app.database.models import ABExperiment
from app.providers.base import BaseLLMProvider, ProviderMetadata
from app.providers.registry import ProviderRegistry
from app.routing.ab_router import choose_ab_variant
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    UsageInfo,
)


class _StubProvider(BaseLLMProvider):
    def __init__(self, name: str, model: str, text: str) -> None:
        self._name = name
        self._model = model
        self._text = text

    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name=self._name, default_model=self._model)

    def supports_model(self, model: str) -> bool:
        return model == self._model

    async def chat_completion(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        return ChatCompletionResponse(
            id=f"chatcmpl-{self._name}",
            created=1730000000,
            model=self._model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content=self._text),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )

    async def stream_chat_completion(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        raise NotImplementedError

    async def close(self) -> None:
        return None


def test_ab_sticky_hashing_and_split_distribution() -> None:
    exp = ABExperiment(
        id=uuid.uuid4(),
        team_id=uuid.uuid4(),
        name="50-50 Test",
        variant_a_provider="gemini",
        variant_a_model="gemini-3.5-flash-lite",
        variant_b_provider="groq",
        variant_b_model="openai/gpt-oss-120b",
        traffic_split_percent=50,
        status="active",
    )
    # Deterministic sticky routing
    first = choose_ab_variant(exp, sticky_key="user-42")
    for _ in range(10):
        assert choose_ab_variant(exp, sticky_key="user-42").variant == first.variant

    # Balanced distribution across 200 distinct keys
    b_count = sum(1 for i in range(200) if choose_ab_variant(exp, sticky_key=f"u-{i}").variant == "B")
    assert 65 <= b_count <= 135

    # Edge splits: 0% B and 100% B
    exp_a = ABExperiment(**{k: getattr(exp, k) for k in ("id", "team_id", "name", "variant_a_provider", "variant_a_model", "variant_b_provider", "variant_b_model", "status")}, traffic_split_percent=0)
    assert all(choose_ab_variant(exp_a, sticky_key=f"x-{i}").variant == "A" for i in range(25))
    exp_b = ABExperiment(**{k: getattr(exp, k) for k in ("id", "team_id", "name", "variant_a_provider", "variant_a_model", "variant_b_provider", "variant_b_model", "status")}, traffic_split_percent=100)
    assert all(choose_ab_variant(exp_b, sticky_key=f"x-{i}").variant == "B" for i in range(25))


async def test_ab_routing_end_to_end_headers_metrics_and_pause(
    async_client: httpx.AsyncClient,
    test_settings: Settings,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    provider_registry.register(_StubProvider("gemini", "gemini-3.5-flash-lite", "from-A"))
    provider_registry.register(_StubProvider("groq", "openai/gpt-oss-120b", "from-B"))
    _team, api_key = team_and_key
    headers = {"Authorization": f"Bearer {api_key['api_key']}"}

    # Create experiment: 100% A first -> record observation -> switch/check
    create = await async_client.post(
        "/api/ab/experiments",
        headers=headers,
        json={
            "name": "Live AB Test",
            "variant_a_provider": "gemini",
            "variant_a_model": "gemini-3.5-flash-lite",
            "variant_b_provider": "groq",
            "variant_b_model": "openai/gpt-oss-120b",
            "traffic_split_percent": 50,
        },
    )
    assert create.status_code == 201
    exp_id = create.json()["id"]

    # Send 12 requests with distinct sticky keys (unique prompts to avoid cache hits)
    variants_seen: set[str] = set()
    for i in range(12):
        resp = await async_client.post(
            "/v1/chat/completions",
            headers={**headers, "X-Tomato-AB-Key": f"session-{i}"},
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": f"AB test prompt number {i}"}],
            },
        )
        assert resp.status_code == 200
        assert resp.headers.get("X-Tomato-AB-Experiment") == exp_id
        var = resp.headers.get("X-Tomato-AB-Variant")
        assert var in {"A", "B"}
        variants_seen.add(var)

    # Check online metrics report
    metrics = await async_client.get(f"/api/ab/experiments/{exp_id}/metrics", headers=headers)
    assert metrics.status_code == 200
    body = metrics.json()
    assert body["total_requests"] == 12
    assert body["variants"]["A"]["requests"] + body["variants"]["B"]["requests"] == 12
    if variants_seen == {"A", "B"}:
        assert body["leading_variant"] in {"A", "B"}

    # Pause experiment -> subsequent requests have NO X-Tomato-AB-Variant header
    paused = await async_client.post(
        f"/api/ab/experiments/{exp_id}/status",
        headers=headers,
        json={"status": "paused"},
    )
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    after = await async_client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "auto", "messages": [{"role": "user", "content": "After pause"}]},
    )
    assert after.status_code == 200
    assert "x-tomato-ab-variant" not in {k.lower() for k in after.headers.keys()}
