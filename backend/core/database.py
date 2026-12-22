"""Async database engine and sessions: one engine per process, opened in the app lifespan."""

from __future__ import annotations

from collections.abc import AsyncIterator

import structlog
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from core.config import settings

logger = structlog.get_logger(__name__)


def to_psycopg_url(database_url: str) -> str:
    """postgresql://... -> postgresql+psycopg://... (psycopg 3: both sync and async engines)."""
    return database_url.replace("postgresql://", "postgresql+psycopg://", 1)


class DatabaseManager:
    def __init__(self) -> None:
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    async def initialize(self) -> None:
        self._engine = create_async_engine(
            to_psycopg_url(settings.DATABASE_URL),
            # Transaction-mode poolers (Supabase :6543, PgBouncer) can't keep prepared statements.
            connect_args={"prepare_threshold": None},
            pool_pre_ping=True,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
        )
        self._session_factory = async_sessionmaker(self._engine, expire_on_commit=False)
        logger.info("database_initialized")

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None
            logger.info("database_closed")

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._session_factory is None:
            raise RuntimeError("Database not initialized")
        return self._session_factory


db_manager = DatabaseManager()


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a request-scoped session."""
    async with db_manager.session_factory() as session:
        yield session
