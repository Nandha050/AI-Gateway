from __future__ import annotations

import ast
import os
import ssl
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from redis.asyncio import from_url as redis_from_url

from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.db_url import (
    normalize_async_database_url,
    prepare_async_database_url,
    redact_database_url,
)
from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_respects_render_port_and_runs_migrations() -> None:
    content = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "${PORT:-8000}" in content
    assert "--host 0.0.0.0" in content
    assert "--reload" not in content
    assert "alembic upgrade head" in content
    assert "/health" in content
    assert "PORT" in content


def test_production_config_defaults_and_validators() -> None:
    s = Settings(_env_file=None)
    assert s.db_pool_size == 5
    assert s.db_max_overflow == 5
    assert s.trace_worker_block_ms == 30_000
    assert s.trace_worker_embedded is False
    assert s.admin_api_enabled is False
    assert s.tomato_chaos_enabled is False
    assert s.eval_api_enabled is False

    # ADMIN_API_ENABLED=true requires ADMIN_API_KEY
    with pytest.raises(ValidationError, match="ADMIN_API_KEY"):
        Settings(
            _env_file=None,
            ENVIRONMENT="development",
            ADMIN_API_ENABLED=True,
            ADMIN_API_KEY="",
        )

    # Production requires API_KEY_PEPPER and DEBUG=false
    with pytest.raises(ValidationError, match="API_KEY_PEPPER"):
        Settings(_env_file=None, ENVIRONMENT="production", DEBUG=False, API_KEY_PEPPER="")
    with pytest.raises(ValidationError, match="DEBUG"):
        Settings(_env_file=None, ENVIRONMENT="production", DEBUG=True, API_KEY_PEPPER="pep")

    # Accepts redis:// and rediss://
    prod = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        API_KEY_PEPPER="strong-pepper",
        REDIS_URL="rediss://default:secret@example.upstash.io:6379",
        DATABASE_URL="postgresql://u:p%40ss@ep-test.neon.tech/neondb?sslmode=require&channel_binding=require",
    )
    assert prod.database_url.startswith("postgresql+asyncpg://")
    assert prod.redis_url.startswith("rediss://")


def test_neon_url_normalization_ssl_and_percent_encoding() -> None:
    raw = (
        "postgresql://neondb_owner:my%40p%2Fss%251@ep-cool-pooler.us-east-2.aws.neon.tech"
        "/neondb?sslmode=require&channel_binding=require&application_name=tomato"
    )
    assert normalize_async_database_url(raw).startswith("postgresql+asyncpg://")

    clean_url, connect_args = prepare_async_database_url(raw)
    assert clean_url.startswith("postgresql+asyncpg://")
    assert "my%40p%2Fss%251" in clean_url
    assert "sslmode=" not in clean_url
    assert "channel_binding=" not in clean_url
    assert "application_name=tomato" in clean_url
    assert isinstance(connect_args["ssl"], ssl.SSLContext)
    assert connect_args["ssl"].check_hostname is True

    # postgres:// alias
    pg_alias, pg_args = prepare_async_database_url("postgres://u:p@host/db?sslmode=verify-ca")
    assert pg_alias == "postgresql+asyncpg://u:p@host/db"
    assert isinstance(pg_args["ssl"], ssl.SSLContext)
    assert pg_args["ssl"].check_hostname is False

    # sslmode=disable
    disabled_url, disabled_args = prepare_async_database_url(
        "postgresql://u:p@localhost:5432/db?sslmode=disable"
    )
    assert disabled_url == "postgresql+asyncpg://u:p@localhost:5432/db"
    assert disabled_args == {"ssl": False}

    # Redaction never exposes credentials
    redacted = redact_database_url(raw)
    assert "my%40p%2Fss%251" not in redacted
    assert "neondb_owner" not in redacted
    assert "***:***@ep-cool-pooler.us-east-2.aws.neon.tech" in redacted


def test_alembic_env_avoids_configparser_interpolation() -> None:
    env_py = (ROOT / "app" / "database" / "migrations" / "env.py").read_text(encoding="utf-8")
    assert "set_main_option" not in env_py
    assert "prepare_async_database_url" in env_py
    assert "create_async_engine" in env_py


async def test_admin_api_auth_in_production_and_chaos_guard() -> None:
    settings = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        API_KEY_PEPPER="test-pepper-123",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/0",
        ADMIN_API_ENABLED=True,
        ADMIN_API_KEY="super-secret-admin-key",
        TOMATO_CHAOS_ENABLED=False,
        EVAL_API_ENABLED=True,
        TRACE_STREAM_ENABLED=False,
    )
    app = create_app(settings=settings)
    from app.database.connection import Base

    async with app.router.lifespan_context(app):
        async with app.state.db_manager.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Missing admin key -> 401
            for path in ("/internal/overview", "/internal/teams", "/internal/providers", "/internal/audits", "/internal/traces"):
                assert (await client.get(path)).status_code == 401

            # Wrong admin key -> 401
            bad_headers = {"X-Tomato-Admin-Key": "wrong-key"}
            assert (await client.get("/internal/teams", headers=bad_headers)).status_code == 401
            assert (await client.post("/internal/teams", json={"name": "Nope"}, headers=bad_headers)).status_code == 401

            # Valid admin key -> 200 / 201
            ok_headers = {"X-Tomato-Admin-Key": "super-secret-admin-key"}
            assert (await client.get("/internal/overview", headers=ok_headers)).status_code == 200
            assert (await client.get("/internal/teams", headers=ok_headers)).status_code == 200
            assert (await client.get("/internal/providers", headers=ok_headers)).status_code == 200
            assert (await client.get("/internal/audits", headers=ok_headers)).status_code == 200
            assert (await client.get("/internal/traces", headers=ok_headers)).status_code == 200

            # Chaos controls blocked in production unless TOMATO_CHAOS_ENABLED=true
            chaos_get = await client.get("/internal/chaos", headers=ok_headers)
            assert chaos_get.status_code == 403
            chaos_put = await client.put("/internal/chaos", json={"enabled": True}, headers=ok_headers)
            assert chaos_put.status_code == 403

            # Evaluator endpoints stay independent of admin key
            eval_providers = await client.get("/api/eval/providers")
            assert eval_providers.status_code == 200
            eval_team = await client.post("/api/eval/team", json={"rpm": 30})
            assert eval_team.status_code == 200
            assert eval_team.json()["api_key"].startswith("tai_")


async def test_admin_api_disabled_in_production_returns_404() -> None:
    settings = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        API_KEY_PEPPER="test-pepper-123",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/0",
        ADMIN_API_ENABLED=False,
        TRACE_STREAM_ENABLED=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/internal/overview")).status_code == 404
            assert (await client.get("/internal/teams")).status_code == 404
            assert (await client.get("/internal/chaos")).status_code == 404


async def test_embedded_trace_worker_lifecycle() -> None:
    settings = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/0",
        TRACE_STREAM_ENABLED=True,
        TRACE_WORKER_EMBEDDED=True,
        TRACE_WORKER_BLOCK_MS=200,
    )
    fake_worker = AsyncMock()
    fake_worker.request_stop = lambda: None
    fake_worker.run_forever = AsyncMock(return_value=None)

    fake_redis = AsyncMock(spec=RedisManager)
    fake_redis.connect = AsyncMock(return_value=None)
    fake_redis.check_connectivity = AsyncMock(return_value=(True, None))
    fake_redis.close = AsyncMock(return_value=None)

    with (
        patch("app.main.RedisManager", return_value=fake_redis),
        patch("app.main.TraceWorker", return_value=fake_worker),
    ):
        app = create_app(settings=settings)
        async with app.router.lifespan_context(app):
            assert app.state.embedded_trace_worker is fake_worker
            assert app.state.embedded_trace_worker_task is not None
        fake_worker.run_forever.assert_awaited_once()
        fake_redis.close.assert_awaited()


def test_refund_agent_has_no_direct_provider_sdk_imports() -> None:
    forbidden = ("openai", "google", "groq", "app.providers")
    for py_file in (ROOT / "app" / "refund_agent").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden), f"{py_file}: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden), f"{py_file}: {node.module}"


def test_frontend_uses_vite_api_base_url_and_admin_key_header() -> None:
    api_ts = (ROOT / "frontend" / "src" / "services" / "controlPlaneApi.ts").read_text(encoding="utf-8")
    app_tsx = (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "import.meta.env.VITE_API_BASE_URL" in api_ts
    assert "X-Tomato-Admin-Key" in api_ts
    assert "localStorage." not in api_ts
    assert "sessionStorage." not in api_ts
    assert "getDefaultApiBaseUrl()" in app_tsx
    assert 'useState("http://localhost:8000")' not in app_tsx


@pytest.mark.asyncio
async def test_redis_streams_xadd_xreadgroup_xack_xautoclaim() -> None:
    redis_url = os.environ.get("TEST_REDIS_URL") or "redis://localhost:6379/0"
    client = redis_from_url(redis_url, encoding="utf-8", decode_responses=True, socket_connect_timeout=2)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis not reachable for live Streams test.")

    stream = "tomato:test:p8b:stream"
    group = "tomato-test-p8b-group"
    try:
        await client.delete(stream)
        await client.xgroup_create(stream, group, id="0", mkstream=True)

        # XADD
        msg_id = await client.xadd(stream, {"payload": '{"test": true}'})
        assert msg_id

        # XREADGROUP by consumer-1 (intentionally leave unacked)
        resp = await client.xreadgroup(group, "consumer-1", {stream: ">"}, count=1, block=500)
        assert len(resp) == 1
        assert resp[0][1][0][0] == msg_id

        # XAUTOCLAIM recovery by consumer-2 (min_idle_time=0 for deterministic test)
        claimed = await client.xautoclaim(stream, group, "consumer-2", min_idle_time=0, start_id="0-0", count=1)
        assert len(claimed[1]) == 1
        assert claimed[1][0][0] == msg_id

        # XACK
        acked = await client.xack(stream, group, msg_id)
        assert acked == 1
        pending = await client.xpending(stream, group)
        assert pending["pending"] == 0
    finally:
        await client.delete(stream)
        await client.aclose()
