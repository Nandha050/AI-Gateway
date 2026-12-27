from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings
from app.database.db_url import prepare_async_database_url, redact_database_url

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy ORM models."""


class DatabaseManager:
    """Manages async SQLAlchemy engine and session lifecycle."""

    def __init__(self, settings: Settings) -> None:
        clean_url, connect_args = prepare_async_database_url(settings.database_url)
        engine_kwargs: dict[str, Any] = {
            "echo": settings.debug,
            "pool_pre_ping": True,
        }
        if clean_url.startswith("postgresql+asyncpg://"):
            engine_kwargs["pool_size"] = settings.db_pool_size
            engine_kwargs["max_overflow"] = settings.db_max_overflow
        if connect_args:
            engine_kwargs["connect_args"] = connect_args

        self._redacted_url = redact_database_url(clean_url)
        self._engine: AsyncEngine = create_async_engine(
            clean_url,
            **engine_kwargs,
        )
        self._session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory

    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        async with self._session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    async def check_connectivity(self) -> tuple[bool, str | None]:
        """Execute a lightweight query to verify database readiness."""
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True, None
        except Exception as exc:
            logger.error("Database connectivity check failed: %s", exc)
            return False, "Database connection failed"

    async def close(self) -> None:
        """Dispose of the connection pool cleanly."""
        await self._engine.dispose()
