"""Household test fixtures (LuxForge fork).

These tests live outside `tests/` so Securo's own suite (testpaths = tests) is
untouched. Database tests run on a real PostgreSQL with pgvector: one fresh
database per run, migrated by `python -m app.household.migrate upgrade`
(Securo's chain, then the household chain), exactly as a deploy does.

Set HOUSEHOLD_TEST_URL (or POSTGRES_TEST_URL) to a server URL whose role may
create databases, e.g. postgresql+asyncpg://securo_test:...@127.0.0.1:55432/securo_test.
All data is synthetic: people A, B and C, round amounts.
"""
from __future__ import annotations

import os
import uuid

# As Securo's tests/conftest.py: a synthetic key, so importing the app never
# reaches for a database to load the stored one.
os.environ["SECRET_KEY"] = "synthetic-test-signing-key-not-for-production"
os.environ["CREDENTIALS_DIRECTORY"] = ""

import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from household_tests.household_helpers import World, _make_side, create_database, drop_database, migrate, requires_postgres


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def hh_db_url():
    """A fresh database with Securo head and household head applied."""
    server = requires_postgres()
    # HOUSEHOLD_KEEP_DB names a database to leave behind (the restore drill's source).
    keep = os.environ.get("HOUSEHOLD_KEEP_DB")
    name = keep or f"hh_test_{uuid.uuid4().hex[:12]}"
    if keep:
        await drop_database(server, name)
    url = await create_database(server, name)
    try:
        done = migrate(url, "upgrade")
        assert done.returncode == 0, f"migrate upgrade failed:\n{done.stdout}\n{done.stderr}"
        yield url
    finally:
        if not keep:
            await drop_database(server, name)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def hh_engine(hh_db_url):
    engine = create_async_engine(hh_db_url)
    yield engine
    await engine.dispose()


@pytest.fixture
def hh_sessions(hh_engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(hh_engine, expire_on_commit=False)



@pytest.fixture
def make_side():
    return _make_side


@pytest_asyncio.fixture(loop_scope="session")
async def world(hh_sessions) -> World:
    async with hh_sessions() as session:
        one = await _make_side(session, "one")
        two = await _make_side(session, "two")
        await session.commit()
    return World(one, two)


@pytest_asyncio.fixture(loop_scope="session")
async def api(hh_sessions):
    """The household router on a bare app, with Securo's session and user
    dependencies pointed at the test database and the x-test-user header."""
    from app.core.auth import current_active_user
    from app.core.database import get_async_session
    from app.household.api import router
    from app.models.user import User

    app = FastAPI()
    app.include_router(router)

    async def session_override():
        async with hh_sessions() as session:
            yield session

    async def user_override(request: Request):
        async with hh_sessions() as session:
            return await session.get(User, uuid.UUID(request.headers["x-test-user"]))

    app.dependency_overrides[get_async_session] = session_override
    app.dependency_overrides[current_active_user] = user_override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest_asyncio.fixture(loop_scope="session")
async def on(api, world):
    """The synthetic world with the module turned on in both workspaces."""
    from household_tests.household_helpers import enable

    for side in (world.one, world.two):
        await enable(api, side)
    return world
