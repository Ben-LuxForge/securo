"""Wave 9 access review, as tests: every /api/household route, whatever it is,
is guarded the same way (Securo ADR 0002, 0003; proposal 3.7).

- Every route depends on Securo's workspace resolution; every write on the
  writable-workspace gate (owner, manager or editor).
- A viewer is refused every write (403), before the body is even read.
- A user of another workspace gets nothing from this one.
- With the module off, every route but settings answers 404, like Securo's
  module gate.
- Signed out, every route answers 401.

The routes are found by walking the router, so a new one is covered without
editing this file.
"""
from __future__ import annotations

import re
import uuid

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from app.core.workspace_context import current_workspace, current_writable_workspace
from app.household import api as household_api
from household_tests.household_helpers import as_

ASYNC = pytest.mark.asyncio(loop_scope="session")

WRITES = {"POST", "PUT", "PATCH", "DELETE"}
SETTINGS = "/api/household/settings"


def _routes() -> list[tuple[str, str]]:
    out = []
    for route in household_api.router.routes:
        assert isinstance(route, APIRoute)
        for method in route.methods or ():
            out.append((method, route.path))
    return sorted(out)


def _url(path: str) -> str:
    path = path.replace("{month}", "2026-12")
    return re.sub(r"\{[a-z_]+\}", str(uuid.uuid4()), path)


def _calls(dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


ROUTES = _routes()


def test_the_review_covers_every_route():
    assert len(ROUTES) >= 40 and all(path.startswith("/api/household") for _, path in ROUTES)


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_route_resolves_the_workspace_and_every_write_is_gated(method, path):
    route = next(r for r in household_api.router.routes
                 if isinstance(r, APIRoute) and r.path == path and method in (r.methods or ()))
    calls = _calls(route.dependant)
    assert current_workspace in calls or current_writable_workspace in calls, (method, path)
    if method in WRITES:
        assert current_writable_workspace in calls, (method, path)
    assert route.include_in_schema is False or path.startswith("/api/household")


@ASYNC
async def test_a_viewer_is_refused_every_write(api, on):
    side = on.one
    viewer = as_(side.viewer_id, side.workspace_id)
    for method, path in ROUTES:
        if method not in WRITES:
            continue
        r = await api.request(method, _url(path), headers=viewer, json={})
        assert r.status_code == 403, (method, path, r.status_code, r.text)


@ASYNC
async def test_another_workspace_gets_nothing(api, on):
    outsider = as_(on.two.owner_id, on.one.workspace_id)  # a real user, not a member of workspace one
    for method, path in ROUTES:
        r = await api.request(method, _url(path), headers=outsider, json={})
        assert r.status_code in (403, 404), (method, path, r.status_code, r.text)


@ASYNC
async def test_with_the_module_off_only_settings_answer(api, world):
    side = world.one  # module never turned on
    owner = as_(side.owner_id, side.workspace_id)
    for method, path in ROUTES:
        r = await api.request(method, _url(path), headers=owner, json={})
        if path == SETTINGS:
            assert r.status_code in (200, 422), (method, path, r.status_code)
        else:
            assert r.status_code == 404 and r.json()["detail"]["code"] == "HH_MODULE_OFF", (method, path, r.text)


@ASYNC
async def test_signed_out_every_route_answers_401(hh_sessions):
    from app.core.database import get_async_session

    app = FastAPI()
    app.include_router(household_api.router)

    async def session_override():
        async with hh_sessions() as session:
            yield session

    app.dependency_overrides[get_async_session] = session_override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for method, path in ROUTES:
            r = await client.request(method, _url(path), json={})
            assert r.status_code == 401, (method, path, r.status_code)
