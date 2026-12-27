from __future__ import annotations

import os
import socket
import time
import uuid
from urllib.parse import urlsplit

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import from_url as redis_from_url
from sqlalchemy import text

from app.core.config import Settings
from app.core.redis import RedisManager
from app.database.connection import Base, DatabaseManager
from app.database.db_url import prepare_async_database_url, redact_database_url
from app.main import create_app


def _neon_url() -> str | None:
    val = os.environ.get("NEON_DATABASE_URL", "").strip()
    return val or None


def _upstash_url() -> str | None:
    val = os.environ.get("UPSTASH_REDIS_URL", "").strip()
    return val or None


def _safe_host(raw_url: str) -> str:
    try:
        parsed = urlsplit(raw_url.strip())
        return f"{parsed.scheme}://{parsed.hostname or 'unknown'}"
    except Exception:
        return "<invalid-url>"


@pytest.mark.integration
@pytest.mark.live_infra
async def test_neon_connectivity_ssl_pooling_pgvector_and_rollback_tx() -> None:
    raw_url = _neon_url()
    if not raw_url:
        pytest.skip("NEON_DATABASE_URL is not set in environment.")

    clean_url, connect_args = prepare_async_database_url(raw_url)
    parsed = urlsplit(clean_url)
    assert parsed.hostname, f"Missing hostname in {redact_database_url(clean_url)}"

    # DNS resolution check (no credentials logged)
    infos = socket.getaddrinfo(parsed.hostname, parsed.port or 5432)
    assert infos, f"DNS resolution failed for {parsed.hostname}"

    # Verify SSL connect_args are configured for Neon URLs
    assert "ssl" in connect_args and connect_args["ssl"] is not False

    settings = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        API_KEY_PEPPER="p8c-verification-pepper",
        DATABASE_URL=raw_url,
        DB_POOL_SIZE=5,
        DB_MAX_OVERFLOW=5,
        REDIS_URL="redis://localhost:6379/0",
    )
    db = DatabaseManager(settings)
    try:
        ok, err = await db.check_connectivity()
        assert ok, f"Neon connectivity failed ({redact_database_url(clean_url)}): {err}"

        async with db.engine.connect() as conn:
            pg_version = (await conn.execute(text("SELECT version()"))).scalar_one()
            assert "PostgreSQL" in pg_version

            # Confirm pgvector extension and vector type
            ext = (
                await conn.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
            ).scalar_one_or_none()
            assert ext is not None, "pgvector extension is not installed on Neon database."

            # Verify vector cosine similarity query (<=>) works cleanly
            dist = (
                await conn.execute(
                    text("SELECT ('[1,0,0]'::vector <=> '[1,0,0]'::vector) AS cosine_dist")
                )
            ).scalar_one()
            assert float(dist) == pytest.approx(0.0, abs=1e-6)

            # Confirm expected tables exist after migrations
            expected_tables = set(Base.metadata.tables.keys())
            existing_rows = (
                await conn.execute(
                    text(
                        "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                    )
                )
            ).all()
            existing_tables = {r[0] for r in existing_rows}
            missing = expected_tables - existing_tables
            assert not missing, f"Missing migrated tables in Neon: {sorted(missing)}"

        # Rollback-safe temporary transaction check (zero changes persisted)
        temp_table = f"_p8c_tmp_{uuid.uuid4().hex[:8]}"
        async with db.engine.connect() as conn:
            tx = await conn.begin()
            try:
                await conn.execute(
                    text(f"CREATE TEMP TABLE {temp_table} (id INT, note TEXT) ON COMMIT DROP")
                )
                await conn.execute(
                    text(f"INSERT INTO {temp_table} (id, note) VALUES (1, 'neon-ok')")
                )
                row = (
                    await conn.execute(text(f"SELECT id, note FROM {temp_table}"))
                ).one()
                assert row == (1, "neon-ok")
            finally:
                await tx.rollback()
    finally:
        await db.close()


@pytest.mark.integration
@pytest.mark.live_infra
async def test_upstash_tls_crud_and_redis_streams_recovery() -> None:
    raw_url = _upstash_url()
    if not raw_url:
        pytest.skip("UPSTASH_REDIS_URL is not set in environment.")

    assert raw_url.startswith("rediss://"), f"Expected rediss:// TLS URL, got {_safe_host(raw_url)}"

    client = redis_from_url(
        raw_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=5.0,
        socket_timeout=10.0,
    )
    suffix = uuid.uuid4().hex[:10]
    kv_key = f"tomato:p8c:kv:{suffix}"
    stream = f"tomato:p8c:stream:{suffix}"
    group = f"tomato-p8c-group-{suffix}"
    try:
        assert await client.ping() is True

        # SET / GET / DEL
        await client.set(kv_key, "upstash-ok", ex=60)
        assert await client.get(kv_key) == "upstash-ok"
        assert await client.delete(kv_key) == 1

        # Consumer group + XADD + XREADGROUP + pending recovery via XAUTOCLAIM + XACK
        await client.xgroup_create(stream, group, id="0", mkstream=True)
        msg_id = await client.xadd(stream, {"payload": '{"phase":"8c"}'})
        assert msg_id

        entries = await client.xreadgroup(group, "worker-1", {stream: ">"}, count=1, block=2000)
        assert len(entries) == 1 and entries[0][1][0][0] == msg_id

        pending_before = await client.xpending(stream, group)
        assert pending_before["pending"] == 1

        claimed = await client.xautoclaim(
            stream, group, "worker-2", min_idle_time=0, start_id="0-0", count=1
        )
        assert len(claimed[1]) == 1 and claimed[1][0][0] == msg_id

        assert await client.xack(stream, group, msg_id) == 1
        pending_after = await client.xpending(stream, group)
        assert pending_after["pending"] == 0
    finally:
        await client.delete(kv_key, stream)
        await client.aclose()


@pytest.mark.integration
@pytest.mark.live_infra
async def test_upstash_long_blocking_read_30s() -> None:
    raw_url = _upstash_url()
    if not raw_url:
        pytest.skip("UPSTASH_REDIS_URL is not set in environment.")

    block_ms = 30_000
    client = redis_from_url(
        raw_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=5.0,
        socket_timeout=(block_ms / 1000.0) + 10.0,
    )
    suffix = uuid.uuid4().hex[:10]
    stream = f"tomato:p8c:block:{suffix}"
    group = f"tomato-p8c-block-{suffix}"
    try:
        await client.xgroup_create(stream, group, id="0", mkstream=True)
        start = time.monotonic()
        resp = await client.xreadgroup(group, "worker-long", {stream: ">"}, count=1, block=block_ms)
        elapsed_ms = (time.monotonic() - start) * 1000.0
        assert resp == [] or resp is None
        # Confirm Upstash held the blocking read close to 30s without premature disconnect.
        assert elapsed_ms >= 25_000.0, (
            f"Upstash returned early after {elapsed_ms:.0f}ms (expected ~{block_ms}ms)."
        )
    finally:
        await client.delete(stream)
        await client.aclose()


@pytest.mark.integration
@pytest.mark.live_infra
async def test_live_app_health_readiness_and_embedded_worker() -> None:
    neon_url = _neon_url()
    upstash_url = _upstash_url()
    if not neon_url or not upstash_url:
        pytest.skip("Both NEON_DATABASE_URL and UPSTASH_REDIS_URL must be set.")

    suffix = uuid.uuid4().hex[:8]
    stream = f"tomato:p8c:app:{suffix}"
    dlq = f"tomato:p8c:dlq:{suffix}"
    group = f"tomato-p8c-app-{suffix}"

    settings = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        API_KEY_PEPPER="p8c-app-pepper",
        DATABASE_URL=neon_url,
        DB_POOL_SIZE=5,
        DB_MAX_OVERFLOW=5,
        REDIS_URL=upstash_url,
        TRACE_STREAM_ENABLED=True,
        TRACE_STREAM_NAME=stream,
        TRACE_DLQ_STREAM_NAME=dlq,
        TRACE_CONSUMER_GROUP=group,
        TRACE_WORKER_EMBEDDED=True,
        TRACE_WORKER_BLOCK_MS=5_000,
        SEMANTIC_CACHE_ENABLED=True,
        EVAL_API_ENABLED=True,
        ADMIN_API_ENABLED=False,
    )
    app = create_app(settings=settings)
    cleanup_redis = RedisManager(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                live = await client.get("/health")
                assert live.status_code == 200
                assert live.json()["status"] == "ok"

                ready = await client.get("/health/ready")
                assert ready.status_code == 200, ready.text
                body = ready.json()
                assert body["status"] == "ready"
                assert body["checks"]["database"]["status"] == "ok"
                assert body["checks"]["redis"]["status"] == "ok"

                # Semantic cache table query works against live Neon pgvector
                async with app.state.db_manager.engine.connect() as conn:
                    cnt = (
                        await conn.execute(text("SELECT COUNT(*) FROM semantic_cache_entries"))
                    ).scalar_one()
                    assert int(cnt) >= 0

            assert app.state.embedded_trace_worker_task is not None
    finally:
        await cleanup_redis.connect()
        try:
            await cleanup_redis.client.delete(stream, dlq, f"{stream}:retries")
        finally:
            await cleanup_redis.close()
