"""Shared test setup.

Settings are built at import time, so test-only values are set before any app import. Every test
run starts its own throwaway Postgres 18 container (testcontainers, needs Docker), migrates it
once, and points DATABASE_URL at it: tests never reach the database in backend/.env. Each test
then runs inside a transaction that is always rolled back.
"""

import os
from pathlib import Path

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer

os.environ.setdefault("HUBSPOT_SERVICE_KEY", "test-token")
os.environ["SUPPORT_PIPELINE_ID"] = "0"

_postgres = PostgresContainer("postgres:18", driver=None).start()
# Environment beats .env, so the app, the migrations and every engine in tests use this database.
os.environ["DATABASE_URL"] = _postgres.get_connection_url()

# App imports read settings, so they come after DATABASE_URL is set.
from core.config import settings  # noqa: E402
from core.database import to_psycopg_url  # noqa: E402
from core.orm import KnowledgeBaseSnapshot  # noqa: E402
from services import insights  # noqa: E402


def _migrate_test_database() -> None:
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")


_migrate_test_database()


def pytest_unconfigure(config):
    _postgres.stop()


@pytest.fixture
async def session_factory():
    """Sessions whose commits become savepoints of one outer transaction that is rolled back."""
    engine = create_async_engine(to_psycopg_url(settings.DATABASE_URL), poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        # Start every test from an empty knowledge base; undone by the rollback.
        await connection.execute(delete(KnowledgeBaseSnapshot))
        try:
            yield async_sessionmaker(
                bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
            )
        finally:
            await transaction.rollback()
    await engine.dispose()


@pytest.fixture(autouse=True)
def fresh_overview_cache():
    """The overview is cached for a few seconds; a test must not see another test's numbers."""
    insights.forget_overviews()
