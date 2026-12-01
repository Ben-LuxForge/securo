"""Helpers shared by the household tests ."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

BACKEND = Path(__file__).resolve().parents[1]
def _server_url() -> str | None:
    return os.environ.get("HOUSEHOLD_TEST_URL") or os.environ.get("POSTGRES_TEST_URL")


def requires_postgres() -> str:
    url = _server_url()
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI must supply HOUSEHOLD_TEST_URL or POSTGRES_TEST_URL")
        pytest.skip("PostgreSQL for household tests not configured")
    return url


def migrate(db_url: str, *args: str, household: bool = True) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": db_url, "HOUSEHOLD_ENABLED": "true" if household else "false"}
    return subprocess.run(
        [sys.executable, "-m", "app.household.migrate", *args],
        cwd=BACKEND, env=env, capture_output=True, text=True, timeout=600,
    )


async def create_database(server_url: str, name: str) -> str:
    admin = create_async_engine(server_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await admin.dispose()
    return make_url(server_url).set(database=name).render_as_string(hide_password=False)


async def drop_database(server_url: str, name: str) -> None:
    admin = create_async_engine(server_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        await admin.dispose()


# --- a synthetic world: two workspaces that must never see each other ---------

@dataclass
class Side:
    workspace_id: uuid.UUID
    owner_id: uuid.UUID
    editor_id: uuid.UUID
    viewer_id: uuid.UUID
    account_id: uuid.UUID
    account2_id: uuid.UUID
    group_member_id: uuid.UUID


@dataclass
class World:
    one: Side
    two: Side


async def _make_side(session: AsyncSession, tag: str) -> Side:
    from app.models.account import Account
    from app.models.group import Group, GroupMember
    from app.models.user import User
    from app.models.workspace import Workspace, WorkspaceMember

    def user(name: str) -> User:
        return User(id=uuid.uuid4(), email=f"{name}-{tag}-{uuid.uuid4().hex[:8]}@example.com",
                    hashed_password="synthetic", is_active=True, is_superuser=False, is_verified=True)

    owner, editor, viewer = user("a"), user("b"), user("c")
    session.add_all([owner, editor, viewer])
    await session.flush()
    ws = Workspace(id=uuid.uuid4(), name=f"Household {tag}", kind="personal",
                   created_by_user_id=owner.id, default_currency="GBP")
    session.add(ws)
    await session.flush()
    session.add_all([
        WorkspaceMember(workspace_id=ws.id, user_id=owner.id, role="owner"),
        WorkspaceMember(workspace_id=ws.id, user_id=editor.id, role="editor"),
        WorkspaceMember(workspace_id=ws.id, user_id=viewer.id, role="viewer"),
    ])
    acc = Account(id=uuid.uuid4(), user_id=owner.id, workspace_id=ws.id, name=f"Joint current {tag}",
                  type="checking", currency="GBP")
    acc2 = Account(id=uuid.uuid4(), user_id=owner.id, workspace_id=ws.id, name=f"Card {tag}",
                   type="credit_card", currency="GBP")
    group = Group(id=uuid.uuid4(), user_id=owner.id, workspace_id=ws.id, name=f"Group {tag}")
    session.add_all([acc, acc2, group])
    await session.flush()
    member = GroupMember(id=uuid.uuid4(), group_id=group.id, workspace_id=ws.id, name="C")
    session.add(member)
    await session.flush()
    return Side(ws.id, owner.id, editor.id, viewer.id, acc.id, acc2.id, member.id)




def as_(user_id, workspace_id, key: str | None = None) -> dict:
    """Request headers for a test user in a workspace (the test app reads x-test-user)."""
    headers = {"x-test-user": str(user_id), "X-Workspace-Id": str(workspace_id)}
    if key:
        headers["Idempotency-Key"] = key
    return headers


async def enable(api, side):
    got = (await api.get("/api/household/settings", headers=as_(side.owner_id, side.workspace_id))).json()
    r = await api.put("/api/household/settings", headers=as_(side.owner_id, side.workspace_id),
                      json={"row_version": got["row_version"], "enabled": True})
    assert r.status_code == 200, r.text
    return r.json()
