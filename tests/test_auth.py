from __future__ import annotations

import httpx
from sqlalchemy import select

from app.core.logging import redact_secrets
from app.core.security import generate_api_key, verify_api_key_hash
from app.database.connection import DatabaseManager
from app.database.models import ApiKey, TeamStatus
from app.providers.registry import ProviderRegistry
from app.services.team_service import TeamService
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionResponse,
    ChatCompletionResponseMessage,
    UsageInfo,
)
from app.providers.base import BaseLLMProvider, ProviderMetadata
import uuid


class DummyOpenAIProvider(BaseLLMProvider):
    @property
    def metadata(self) -> ProviderMetadata:
        return ProviderMetadata(name="openai", default_model="gpt-4o-mini")

    def supports_model(self, model: str) -> bool:
        return model.startswith("gpt-")

    async def chat_completion(self, request):
        return ChatCompletionResponse(
            id="chatcmpl-test",
            created=1700000000,
            model=request.model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionResponseMessage(content="ok"),
                    finish_reason="stop",
                )
            ],
            usage=UsageInfo(prompt_tokens=3, completion_tokens=1, total_tokens=4),
        )

    async def stream_chat_completion(self, request):
        raise NotImplementedError

    async def close(self) -> None:
        return None


def test_api_key_generation_and_verification() -> None:
    generated = generate_api_key(pepper="pepper-123")
    assert generated.raw_key.startswith("tai_")
    assert len(generated.key_hash) == 64
    assert verify_api_key_hash(generated.raw_key, generated.key_hash, pepper="pepper-123")
    assert not verify_api_key_hash(generated.raw_key, generated.key_hash, pepper="wrong-pepper")
    assert not verify_api_key_hash("tai_invalid", generated.key_hash, pepper="pepper-123")


def test_secret_redaction_filter() -> None:
    sample = "Authorization: Bearer tai_supersecretvalue123 and sk-proj1234567890"
    redacted = redact_secrets(sample)
    assert "tai_supersecretvalue123" not in redacted
    assert "sk-proj1234567890" not in redacted
    assert "[REDACTED]" in redacted


async def test_valid_api_key_authenticates_and_updates_last_used(
    async_client: httpx.AsyncClient,
    db_manager: DatabaseManager,
    provider_registry: ProviderRegistry,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    provider_registry.register(DummyOpenAIProvider())
    _team, api_key = team_and_key

    response = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key['api_key']}"},
        json={
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "Hello"}],
        },
    )
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == "ok"

    async with db_manager.session_factory() as session:
        record = (
            await session.execute(select(ApiKey).where(ApiKey.id == uuid.UUID(str(api_key["id"]))))
        ).scalar_one()
    assert record.last_used_at is not None


async def test_missing_api_key_rejected(async_client: httpx.AsyncClient) -> None:
    response = await async_client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
    )
    assert response.status_code == 401
    assert response.json()["error"]["type"] == "authentication_error"
    assert response.json()["error"]["code"] == "missing_api_key"


async def test_invalid_api_key_rejected(async_client: httpx.AsyncClient) -> None:
    response = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer tai_does_not_exist_123456789"},
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


async def test_revoked_api_key_rejected(
    async_client: httpx.AsyncClient,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    _team, api_key = team_and_key
    revoke_resp = await async_client.post(f"/internal/api-keys/{api_key['id']}/revoke")
    assert revoke_resp.status_code == 200
    assert revoke_resp.json()["status"] == "revoked"

    response = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key['api_key']}"},
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "revoked_api_key"


async def test_inactive_team_api_key_rejected(
    async_client: httpx.AsyncClient,
    db_manager: DatabaseManager,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    team, api_key = team_and_key
    async with db_manager.session_factory() as session:
        service = TeamService(session)
        await service.set_team_status(uuid.UUID(str(team["id"])), TeamStatus.INACTIVE)

    response = await async_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key['api_key']}"},
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "team_inactive"
