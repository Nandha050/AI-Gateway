from __future__ import annotations

import httpx

from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.connection import DatabaseManager
from app.main import create_app
from app.providers.registry import ProviderRegistry
from tests.conftest import FakeRedisManager


async def test_health_endpoint(async_client: httpx.AsyncClient) -> None:
    response = await async_client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "Tomato AI Platform Test"
    assert body["environment"] == "development"


async def test_readiness_endpoint_ready(async_client: httpx.AsyncClient) -> None:
    response = await async_client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["redis"]["status"] == "ok"


async def test_readiness_endpoint_reports_redis_failure(
    test_settings: Settings,
    db_manager: DatabaseManager,
) -> None:
    app = create_app(
        settings=test_settings,
        db_manager=db_manager,
        redis_manager=FakeRedisManager(healthy=False, error="Redis connection refused"),
        provider_registry=ProviderRegistry(),
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["redis"]["status"] == "error"


async def test_database_connectivity_helper(db_manager: DatabaseManager) -> None:
    ok, err = await db_manager.check_connectivity()
    assert ok is True
    assert err is None


async def test_redis_manager_uninitialized_check(test_settings: Settings) -> None:
    manager = RedisManager(test_settings)
    ok, err = await manager.check_connectivity()
    assert ok is False
    assert err is not None
