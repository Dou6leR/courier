import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from core.debug_clock import set_override
from core.helpers.db_helper import db_helper
from main import app

DEFAULT_TEST_DB_URL = (
    "postgresql+asyncpg://postgres:postgres@localhost:5434/courier_test"
)
TEST_DB_URL = os.getenv("TEST_DATABASE_URL", DEFAULT_TEST_DB_URL)
SYNC_TEST_DB_URL = TEST_DB_URL.replace("+asyncpg", "")
ADMIN_DB_URL = SYNC_TEST_DB_URL.rsplit("/", 1)[0] + "/postgres"
TEST_DB_NAME = SYNC_TEST_DB_URL.rsplit("/", 1)[1]
BACKEND_DIR = Path(__file__).resolve().parent.parent


def _ensure_test_db_and_migrate() -> None:
    with psycopg.connect(ADMIN_DB_URL, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s",
            (TEST_DB_NAME,),
        ).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')

    env = os.environ.copy()
    env["APP_CONFIG__DB__URL"] = TEST_DB_URL
    env.setdefault("APP_CONFIG__AUTH__SECRET_KEY", "test-secret-key-at-least-32-bytes")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
    )


@pytest.fixture(scope="session", autouse=True)
def setup_test_database() -> None:
    _ensure_test_db_and_migrate()


@pytest.fixture(autouse=True)
def reset_debug_clock():
    set_override(None)
    yield
    set_override(None)


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    async with session_factory() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE "
                "courier_route_stops, reviews, payments, order_logistics, "
                "order_cargos, orders, addresses, admins, couriers, clients, "
                "transports, users "
                "RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()
        yield session
    await engine.dispose()


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    async def _override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[db_helper.session_getter] = _override_session
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac
    app.dependency_overrides.clear()
