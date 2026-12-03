"""The migrate wrapper and the household chain's order guard, on a real database."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from household_tests.household_helpers import BACKEND, create_database, drop_database, migrate, requires_postgres

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _alembic(db_url: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": db_url, "HOUSEHOLD_ENABLED": "true"}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=600)


async def _scalar(url: str, sql: str):
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return await conn.scalar(text(sql))
    finally:
        await engine.dispose()


async def test_securo_first_household_second_and_off_means_untouched():
    server = requires_postgres()
    name = f"hh_order_{uuid.uuid4().hex[:12]}"
    url = await create_database(server, name)
    try:
        # Securo one revision behind what hh_0001 needs.
        done = _alembic(url, "upgrade", "134")
        assert done.returncode == 0, done.stderr

        guard = _alembic(url, "-c", "household_alembic.ini", "upgrade", "head")
        assert guard.returncode != 0
        assert "needs Securo revision 135" in guard.stderr + guard.stdout
        assert await _scalar(url, "SELECT to_regclass('hh_participant') IS NULL")

        assert migrate(url, "check-heads", household=False).returncode != 0  # Securo behind

        # Module off: exactly Securo's own migrate, no household tables.
        off = migrate(url, "upgrade", household=False)
        assert off.returncode == 0, off.stderr
        assert await _scalar(url, "SELECT version_num FROM alembic_version") == "135"
        assert await _scalar(url, "SELECT to_regclass('hh_alembic_version') IS NULL")
        assert migrate(url, "check-heads", household=False).returncode == 0
        assert migrate(url, "check-heads", household=True).returncode != 0  # household not applied yet

        on = migrate(url, "upgrade", household=True)
        assert on.returncode == 0, on.stderr
        assert await _scalar(url, "SELECT version_num FROM hh_alembic_version") == "hh_0006"
        assert migrate(url, "check-heads", household=True).returncode == 0

        # Turning the module off again leaves the household data where it is.
        assert migrate(url, "upgrade", household=False).returncode == 0
        assert await _scalar(url, "SELECT to_regclass('hh_participant') IS NOT NULL")
    finally:
        await drop_database(server, name)
