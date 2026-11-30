"""Row security on hh_ tables (Securo ADR 0043) under a real restricted role."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.household.cli import grant_statements

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_a_restricted_role_sees_and_writes_only_its_workspace(hh_engine, hh_db_url, world):
    role = f"hh_rls_{uuid.uuid4().hex[:10]}"
    password = uuid.uuid4().hex
    async with hh_engine.begin() as conn:
        await conn.execute(text(f'CREATE ROLE "{role}" LOGIN PASSWORD \'{password}\''))
        schema = await conn.scalar(text("SELECT current_schema()"))
        await conn.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
        quote = conn.dialect.identifier_preparer.quote
        for statement in grant_statements(schema, role, quote):
            await conn.exec_driver_sql(statement)
        for side, name in ((world.one, "A"), (world.two, "B")):
            await conn.execute(text(
                "INSERT INTO hh_participant (id, workspace_id, name) VALUES (gen_random_uuid(), :w, :n)"
            ), {"w": side.workspace_id, "n": name})

    url = make_url(hh_db_url).set(username=role, password=password)
    restricted = create_async_engine(url)
    try:
        async with restricted.begin() as conn:
            assert await conn.scalar(text("SELECT count(*) FROM hh_participant")) == 0  # no workspace, nothing
            await conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"),
                               {"w": str(world.one.workspace_id)})
            seen = {r[0] for r in await conn.execute(text("SELECT workspace_id FROM hh_participant"))}
            assert seen == {world.one.workspace_id}
            # The workspace trigger still sees Securo rows the role cannot read.
            await conn.execute(text(
                "INSERT INTO hh_participant (id, workspace_id, name, user_id) VALUES (gen_random_uuid(), :w, 'C', :u)"
            ), {"w": world.one.workspace_id, "u": world.one.viewer_id})
            # The enabled-workspaces lookup works for the role.
            await conn.execute(text("SELECT hh_enabled_workspaces()"))

        with pytest.raises(DBAPIError) as caught:
            async with restricted.begin() as conn:
                await conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"),
                                   {"w": str(world.one.workspace_id)})
                await conn.execute(text(
                    "INSERT INTO hh_participant (id, workspace_id, name) VALUES (gen_random_uuid(), :w, 'B')"
                ), {"w": world.two.workspace_id})
        assert "row-level security" in str(caught.value)
    finally:
        await restricted.dispose()
        async with hh_engine.begin() as conn:
            await conn.execute(text(f'DROP OWNED BY "{role}"'))
            await conn.execute(text(f'DROP ROLE "{role}"'))
