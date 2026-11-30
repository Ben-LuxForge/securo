"""/api/household over HTTP: Securo's auth, workspace and write gates, an
hh_event for every write, idempotency replay and conflict, stale row_version."""
from __future__ import annotations

import asyncio
import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.auth import current_active_user
from app.core.database import get_async_session
from app.household.api import router
from app.household.models import HouseholdEvent, HouseholdParticipant
from app.models.user import User

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest_asyncio.fixture(loop_scope="session")
async def api(hh_sessions):
    app = FastAPI()
    app.include_router(router)

    async def session_override():
        async with hh_sessions() as session:
            yield session

    async def user_override(request: Request) -> User:
        async with hh_sessions() as session:
            return await session.get(User, uuid.UUID(request.headers["x-test-user"]))

    app.dependency_overrides[get_async_session] = session_override
    app.dependency_overrides[current_active_user] = user_override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


def as_(user_id, workspace_id, key: str | None = None) -> dict:
    headers = {"x-test-user": str(user_id), "X-Workspace-Id": str(workspace_id)}
    if key:
        headers["Idempotency-Key"] = key
    return headers


async def _events(hh_sessions, workspace_id) -> int:
    async with hh_sessions() as session:
        return await session.scalar(
            select(func.count()).select_from(HouseholdEvent).where(HouseholdEvent.workspace_id == workspace_id)
        )


async def _enable(api, side):
    got = (await api.get("/api/household/settings", headers=as_(side.owner_id, side.workspace_id))).json()
    r = await api.put("/api/household/settings", headers=as_(side.owner_id, side.workspace_id),
                      json={"row_version": got["row_version"], "enabled": True})
    assert r.status_code == 200, r.text
    return r.json()


@pytest_asyncio.fixture(loop_scope="session")
async def on(api, world):
    """The synthetic world with the module turned on in both workspaces."""
    for side in (world.one, world.two):
        await _enable(api, side)
    return world


# --- settings and gates ---------------------------------------------------------

async def test_settings_need_the_owner_and_every_write_is_audited(api, hh_sessions, make_side):
    async with hh_sessions() as session:
        side = await make_side(session, "settings")
        await session.commit()
    got = await api.get("/api/household/settings", headers=as_(side.viewer_id, side.workspace_id))
    assert got.status_code == 200 and got.json()["exists"] is False and got.json()["currency"] == "GBP"
    for who in (side.viewer_id, side.editor_id):
        r = await api.put("/api/household/settings", headers=as_(who, side.workspace_id), json={"enabled": True})
        assert r.status_code == 403
    before = await _events(hh_sessions, side.workspace_id)
    created = await _enable(api, side)
    assert created["enabled"] and created["row_version"] == 1
    r = await api.put("/api/household/settings", headers=as_(side.owner_id, side.workspace_id),
                      json={"row_version": 1, "default_method_params": {"A": 5500, "B": 4500}})
    assert r.status_code == 200 and r.json()["row_version"] == 2
    assert await _events(hh_sessions, side.workspace_id) == before + 2


async def test_stale_row_version_is_409(api, on):
    side = on.two
    current = (await api.get("/api/household/settings", headers=as_(side.owner_id, side.workspace_id))).json()
    r = await api.put("/api/household/settings", headers=as_(side.owner_id, side.workspace_id),
                      json={"row_version": current["row_version"] - 1, "approver_policy": "all_contributors"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "HH_STALE"
    assert r.json()["detail"]["current"]["row_version"] == current["row_version"]


async def test_routes_are_404_until_the_workspace_turns_the_module_on(api, hh_sessions, make_side):
    async with hh_sessions() as session:
        side = await make_side(session, "off")
        await session.commit()
    r = await api.get("/api/household/participants", headers=as_(side.owner_id, side.workspace_id))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "HH_MODULE_OFF"
    r = await api.post("/api/household/participants", headers=as_(side.owner_id, side.workspace_id),
                       json={"name": "A"})
    assert r.status_code == 404


async def test_a_member_of_another_workspace_gets_nothing(api, world):
    r = await api.get("/api/household/settings", headers=as_(world.one.owner_id, world.two.workspace_id))
    assert r.status_code == 404


# --- participants ---------------------------------------------------------------

async def test_participant_lifecycle_with_an_event_per_write(api, on, world, hh_sessions):
    side = world.one
    h = as_(side.editor_id, side.workspace_id)
    start = await _events(hh_sessions, side.workspace_id)

    r = await api.post("/api/household/participants", headers=h, json={"name": "B", "colour": "#336699"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["row_version"] == 1

    stale = await api.patch(f"/api/household/participants/{p['id']}", headers=h,
                            json={"row_version": 2, "name": "B2"})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "HH_STALE"

    r = await api.patch(f"/api/household/participants/{p['id']}", headers=h,
                        json={"row_version": 1, "name": "B renamed", "archived": True})
    assert r.status_code == 200 and r.json()["row_version"] == 2 and r.json()["archived_at"]

    repoint = await api.patch(f"/api/household/participants/{p['id']}", headers=h,
                              json={"row_version": 2, "user_id": str(side.owner_id)})
    assert repoint.status_code == 422  # links can only be cleared (proposal 8.4)

    r = await api.delete(f"/api/household/participants/{p['id']}?row_version=2", headers=h)
    assert r.status_code == 200
    assert await _events(hh_sessions, side.workspace_id) == start + 3


async def test_viewers_cannot_write(api, on, world):
    r = await api.post("/api/household/participants", headers=as_(world.one.viewer_id, world.one.workspace_id),
                       json={"name": "C"})
    assert r.status_code == 403


async def test_a_participant_cannot_link_someone_from_another_workspace(api, on, world):
    side = world.one
    r = await api.post("/api/household/participants", headers=as_(side.owner_id, side.workspace_id),
                       json={"name": "X", "user_id": str(world.two.owner_id)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "HH_WORKSPACE_MISMATCH"
    r = await api.post("/api/household/participants", headers=as_(side.owner_id, side.workspace_id),
                       json={"name": "X", "group_member_id": str(world.two.group_member_id)})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "HH_WORKSPACE_MISMATCH"


# --- idempotency ----------------------------------------------------------------

async def test_a_repeated_idempotency_key_replays_the_same_answer(api, on, world, hh_sessions):
    side = world.one
    key = f"create-a-{uuid.uuid4()}"
    h = as_(side.owner_id, side.workspace_id, key)
    first = await api.post("/api/household/participants", headers=h, json={"name": "A twice"})
    second = await api.post("/api/household/participants", headers=h, json={"name": "A twice"})
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    async with hh_sessions() as session:
        made = await session.scalar(select(func.count()).select_from(HouseholdParticipant).where(
            HouseholdParticipant.workspace_id == side.workspace_id, HouseholdParticipant.name == "A twice"))
        events = await session.scalar(select(func.count()).select_from(HouseholdEvent).where(
            HouseholdEvent.idempotency_key == key))
    assert made == 1 and events == 1


async def test_the_same_key_with_another_body_is_a_conflict(api, on, world):
    side = world.one
    h = as_(side.owner_id, side.workspace_id, f"k-{uuid.uuid4()}")
    assert (await api.post("/api/household/participants", headers=h, json={"name": "A one"})).status_code == 201
    r = await api.post("/api/household/participants", headers=h, json={"name": "A two"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "HH_IDEMPOTENCY_CONFLICT"


async def test_simultaneous_requests_with_one_key_create_one_row(api, on, world, hh_sessions):
    side = world.one
    key = f"race-{uuid.uuid4()}"
    h = as_(side.owner_id, side.workspace_id, key)
    answers = await asyncio.gather(*[
        api.post("/api/household/participants", headers=h, json={"name": "Racer"}) for _ in range(5)
    ])
    assert {r.status_code for r in answers} == {201}
    assert len({r.json()["id"] for r in answers}) == 1
    async with hh_sessions() as session:
        made = await session.scalar(select(func.count()).select_from(HouseholdParticipant).where(
            HouseholdParticipant.workspace_id == side.workspace_id, HouseholdParticipant.name == "Racer"))
    assert made == 1


# --- ownership ------------------------------------------------------------------

async def test_ownership_is_set_whole_and_totals_one_hundred_percent(api, on, world, hh_sessions):
    side = world.one
    h = as_(side.owner_id, side.workspace_id)
    a = (await api.post("/api/household/participants", headers=h, json={"name": "Owner A"})).json()
    b = (await api.post("/api/household/participants", headers=h, json={"name": "Owner B"})).json()
    url = f"/api/household/accounts/{side.account2_id}/ownership"

    bad = await api.put(url, headers=h, json={"shares": [
        {"participant_id": a["id"], "share_bp": 5500}, {"participant_id": b["id"], "share_bp": 3500}]})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "HH_OWNERSHIP_TOTAL"

    before = await _events(hh_sessions, side.workspace_id)
    ok = await api.put(url, headers=h, json={"shares": [
        {"participant_id": a["id"], "share_bp": 5500}, {"participant_id": b["id"], "share_bp": 4500}]})
    assert ok.status_code == 200, ok.text
    assert {s["share_bp"] for s in ok.json()["shares"]} == {5500, 4500}
    assert (await api.get(url, headers=h)).json() == ok.json()
    assert await _events(hh_sessions, side.workspace_id) == before + 1

    used = await api.delete(f"/api/household/participants/{a['id']}?row_version=1", headers=h)
    assert used.status_code == 409 and used.json()["detail"]["code"] == "HH_IN_USE"

    cleared = await api.put(url, headers=h, json={"shares": []})
    assert cleared.status_code == 200 and cleared.json()["shares"] == []


async def test_ownership_refuses_other_workspaces(api, on, world):
    side = world.one
    h = as_(side.owner_id, side.workspace_id)
    a = (await api.post("/api/household/participants", headers=h, json={"name": "Solo A"})).json()
    r = await api.put(f"/api/household/accounts/{world.two.account_id}/ownership", headers=h,
                      json={"shares": [{"participant_id": a["id"], "share_bp": 10000}]})
    assert r.status_code == 404
    other = (await api.post("/api/household/participants", headers=as_(world.two.owner_id, world.two.workspace_id),
                            json={"name": "Other B"})).json()
    r = await api.put(f"/api/household/accounts/{side.account_id}/ownership", headers=h,
                      json={"shares": [{"participant_id": other["id"], "share_bp": 10000}]})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "HH_WORKSPACE_MISMATCH"
