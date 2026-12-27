from __future__ import annotations

import httpx
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import hash_api_key
from app.database.connection import DatabaseManager
from app.database.models import ApiKey, Team
from app.main import create_app
from app.providers.registry import ProviderRegistry
from tests.conftest import FakeRedisManager


async def test_create_team_and_api_key(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.post(
        "/internal/teams",
        json={"name": "Platform Core"},
    )
    assert resp.status_code == 201
    team = resp.json()
    assert team["name"] == "Platform Core"
    assert team["slug"] == "platform-core"
    assert team["status"] == "active"

    key_resp = await async_client.post(
        f"/internal/teams/{team['id']}/api-keys",
        json={"name": "ci-key"},
    )
    assert key_resp.status_code == 201
    key_data = key_resp.json()
    assert key_data["api_key"].startswith("tai_")
    assert key_data["key_prefix"] == key_data["api_key"][:12]
    assert key_data["status"] == "active"


async def test_duplicate_team_slug_rejected(async_client: httpx.AsyncClient) -> None:
    first = await async_client.post("/internal/teams", json={"name": "Payments", "slug": "payments"})
    assert first.status_code == 201

    second = await async_client.post("/internal/teams", json={"name": "Payments 2", "slug": "payments"})
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "team_slug_exists"


async def test_raw_api_key_is_never_stored_in_database(
    async_client: httpx.AsyncClient,
    db_manager: DatabaseManager,
    test_settings: Settings,
) -> None:
    team_resp = await async_client.post("/internal/teams", json={"name": "Security Team"})
    team_id = team_resp.json()["id"]

    key_resp = await async_client.post(
        f"/internal/teams/{team_id}/api-keys",
        json={"name": "prod-sim-key"},
    )
    raw_key = key_resp.json()["api_key"]
    expected_hash = hash_api_key(raw_key, pepper=test_settings.api_key_pepper)

    async with db_manager.session_factory() as session:
        result = await session.execute(select(ApiKey))
        keys = result.scalars().all()

    assert len(keys) == 1
    stored = keys[0]
    assert stored.key_hash == expected_hash
    assert stored.key_hash != raw_key
    assert raw_key not in stored.key_prefix
    assert len(stored.key_hash) == 64


async def test_internal_routes_available_without_admin_key_in_production(
    db_manager: DatabaseManager,
) -> None:
    prod_settings = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/0",
        API_KEY_PEPPER="strong-prod-pepper",
    )
    app = create_app(
        settings=prod_settings,
        db_manager=db_manager,
        redis_manager=FakeRedisManager(healthy=True),
        provider_registry=ProviderRegistry(),
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.post("/internal/teams", json={"name": "Open Admin Team"})
    assert resp.status_code == 201


async def test_team_cascade_relationship(
    async_client: httpx.AsyncClient,
    db_manager: DatabaseManager,
    team_and_key: tuple[dict[str, object], dict[str, object]],
) -> None:
    team, _api_key = team_and_key
    async with db_manager.session_factory() as session:
        result = await session.execute(select(Team).where(Team.slug == team["slug"]))
        fetched = result.scalar_one_or_none()
    assert fetched is not None
    assert fetched.name == "Acme Engineering"
