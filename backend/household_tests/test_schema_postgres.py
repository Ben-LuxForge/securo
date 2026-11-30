"""The migrated household schema matches its metadata and keeps the rules."""
from __future__ import annotations

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text

from app.household.models import HOUSEHOLD_TABLES, HouseholdBase

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _include(obj, name, type_, reflected, compare_to):
    if type_ == "table":
        return bool(name) and name.startswith("hh_") and name != "hh_alembic_version"
    return True


async def test_household_head_matches_household_metadata(hh_engine):
    """Drift test: Securo head + household head, compared with the household
    metadata only. Securo's own drift test runs unchanged in tests/."""

    def diff(sync_conn):
        ctx = MigrationContext.configure(
            sync_conn,
            opts={"include_object": _include, "compare_type": True, "compare_server_default": True},
        )
        return compare_metadata(ctx, HouseholdBase.metadata)

    async with hh_engine.connect() as conn:
        problems = await conn.run_sync(diff)
    assert problems == [], problems


async def test_both_chains_are_at_head(hh_engine):
    async with hh_engine.connect() as conn:
        securo = await conn.scalar(text("SELECT version_num FROM alembic_version"))
        household = await conn.scalar(text("SELECT version_num FROM hh_alembic_version"))
    assert securo == "135"
    assert household == "hh_0001"


async def test_every_table_has_row_security_and_a_workspace_policy(hh_engine):
    async with hh_engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT c.relname, c.relrowsecurity, "
            "  (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid AND p.polname = 'hh_workspace') "
            "FROM pg_class c WHERE c.relname = ANY(:t) AND c.relkind = 'r'"
        ), {"t": list(HOUSEHOLD_TABLES)})).all()
    assert {r[0] for r in rows} == set(HOUSEHOLD_TABLES)
    for name, rls, policies in rows:
        assert rls and policies == 1, name


async def test_every_reference_is_composite_or_checked_by_a_workspace_trigger(hh_engine):
    async with hh_engine.connect() as conn:
        fks = (await conn.execute(text(
            "SELECT cl.relname, ref.relname, "
            "  (SELECT array_agg(a.attname ORDER BY k.ord) FROM unnest(con.conkey) WITH ORDINALITY k(attnum, ord) "
            "   JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum) "
            "FROM pg_constraint con JOIN pg_class cl ON cl.oid = con.conrelid "
            "JOIN pg_class ref ON ref.oid = con.confrelid "
            "WHERE con.contype = 'f' AND cl.relname LIKE 'hh\\_%'"
        ))).all()
        triggers = {r[0] for r in (await conn.execute(text(
            "SELECT tgname FROM pg_trigger WHERE tgname LIKE 'hh_ws_%'"
        ))).all()}
        uniques = (await conn.execute(text(
            "SELECT cl.relname FROM pg_constraint con JOIN pg_class cl ON cl.oid = con.conrelid "
            "WHERE con.contype = 'u' AND con.conname = 'uq_' || cl.relname || '_workspace_id_id'"
        ))).all()
    assert {r[0] for r in uniques} == set(HOUSEHOLD_TABLES)
    for table, target, columns in fks:
        if target == "workspaces":
            assert columns == ["workspace_id"]
        elif target.startswith("hh_"):
            assert columns[0] == "workspace_id" and len(columns) == 2, (table, target, columns)
        else:
            assert f"hh_ws_{table}_{columns[0]}" in triggers, (table, target, columns)
