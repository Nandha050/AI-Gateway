from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.connection import Base, DatabaseManager
from app.main import create_app
from app.providers.registry import ProviderRegistry


class FakeRedisManager(RedisManager):
    """In-memory fake RedisManager for isolated unit/API tests."""

    def __init__(self, healthy: bool = True, error: str | None = None) -> None:
        self._healthy = healthy
        self._error = error or ("Redis connection failed" if not healthy else None)
        self._url = "redis://fake:6379/0"
        self._client = None

    async def connect(self) -> None:
        return None

    async def check_connectivity(self) -> tuple[bool, str | None]:
        return self._healthy, self._error

    async def close(self) -> None:
        return None


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        APP_NAME="Tomato AI Platform Test",
        ENVIRONMENT="development",
        DEBUG=False,
        LOG_LEVEL="WARNING",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/0",
        OPENAI_API_KEY="sk-test-openai-key",
        OPENAI_MODEL="gpt-4o-mini",
        GEMINI_API_KEY="AIzaTestGeminiKey123456",
        GEMINI_MODEL="gemini-2.5-flash",
        API_KEY_PEPPER="test-pepper-secret",
        REQUEST_TIMEOUT_SECONDS=10.0,
        SEMANTIC_CACHE_ENABLED=False,
    )


@pytest_asyncio.fixture
async def db_manager(test_settings: Settings) -> AsyncIterator[DatabaseManager]:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    manager = object.__new__(DatabaseManager)
    manager._engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    manager._session_factory = async_sessionmaker(
        bind=manager._engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    async with manager.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield manager
    await manager.close()


@pytest.fixture
def fake_redis() -> FakeRedisManager:
    return FakeRedisManager(healthy=True)


@pytest.fixture
def provider_registry() -> ProviderRegistry:
    return ProviderRegistry()


@pytest_asyncio.fixture
async def async_client(
    test_settings: Settings,
    db_manager: DatabaseManager,
    fake_redis: FakeRedisManager,
    provider_registry: ProviderRegistry,
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        settings=test_settings,
        db_manager=db_manager,
        redis_manager=fake_redis,
        provider_registry=provider_registry,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            yield client


@pytest_asyncio.fixture
async def team_and_key(
    async_client: httpx.AsyncClient,
) -> tuple[dict[str, object], dict[str, object]]:
    team_resp = await async_client.post(
        "/internal/teams",
        json={"name": "Acme Engineering"},
    )
    assert team_resp.status_code == 201
    team = team_resp.json()

    key_resp = await async_client.post(
        f"/internal/teams/{team['id']}/api-keys",
        json={"name": "primary-test-key"},
    )
    assert key_resp.status_code == 201
    api_key = key_resp.json()
    return team, api_key
