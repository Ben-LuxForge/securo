"""/api/household: settings, participants and account ownership (Wave 2).

Securo's own auth, workspace resolution and write gates (ADR 0003): reads use
`current_workspace`, writes `current_writable_workspace`, and settings need the
owner or manager role. Every route but settings answers 404 while the
workspace has not turned the module on, like Securo's module gate.

Every write accepts an `Idempotency-Key` header, and every update of a mutable
row carries the `row_version` it read (409 HH_STALE when it changed).
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.core.workspace_context import WorkspaceContext, current_workspace, current_writable_workspace
from app.household import services
from app.household.errors import hh_error
from app.household.schemas import (
    OwnershipRead,
    OwnershipSet,
    ParticipantCreate,
    ParticipantRead,
    ParticipantUpdate,
    SettingsRead,
    SettingsUpdate,
)

router = APIRouter(prefix="/api/household", tags=["household"])


def _meta(request: Request, ctx: WorkspaceContext, key: Optional[str]) -> services.WriteMeta:
    if key is not None and not (1 <= len(key) <= 200):
        raise hh_error(422, "HH_IDEMPOTENCY_KEY", "Idempotency-Key must be 1 to 200 characters.")
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    return services.WriteMeta(ctx=ctx, request_id=request_id[:100], idempotency_key=key)


async def _write(request: Request, session: AsyncSession, meta: services.WriteMeta, body: Any, write) -> JSONResponse:
    digest = services.request_hash(request.method, request.url.path, body)
    status_code, payload = await services.run_write(session, meta, digest, write)
    return JSONResponse(status_code=status_code, content=payload)


async def _require_enabled(session: AsyncSession, ctx: WorkspaceContext) -> None:
    if not await services.is_enabled(session, ctx.id):
        # 404, as Securo's module gate: a workspace without the module can't tell it exists.
        raise hh_error(404, "HH_MODULE_OFF", "Not found")


async def household_reader(
    ctx: WorkspaceContext = Depends(current_workspace),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceContext:
    await _require_enabled(session, ctx)
    return ctx


async def household_writer(
    ctx: WorkspaceContext = Depends(current_writable_workspace),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceContext:
    await _require_enabled(session, ctx)
    return ctx


async def settings_writer(
    ctx: WorkspaceContext = Depends(current_writable_workspace),
) -> WorkspaceContext:
    ctx.require_owner()
    return ctx


# --- settings -------------------------------------------------------------------

@router.get("/settings", response_model=SettingsRead)
async def get_settings(
    ctx: WorkspaceContext = Depends(current_workspace),
    session: AsyncSession = Depends(get_async_session),
):
    return services.settings_read(await services.get_settings_row(session, ctx.id))


@router.put("/settings", response_model=SettingsRead)
async def put_settings(
    body: SettingsUpdate,
    request: Request,
    ctx: WorkspaceContext = Depends(settings_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.update_settings(session, meta, body))


# --- participants ---------------------------------------------------------------

@router.get("/participants", response_model=list[ParticipantRead])
async def list_participants(
    include_archived: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await services.list_participants(session, ctx.id, include_archived)


@router.post("/participants", response_model=ParticipantRead, status_code=201)
async def create_participant(
    body: ParticipantCreate,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.create_participant(session, meta, body))


@router.patch("/participants/{participant_id}", response_model=ParticipantRead)
async def update_participant(
    participant_id: uuid.UUID,
    body: ParticipantUpdate,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.update_participant(session, meta, participant_id, body))


@router.delete("/participants/{participant_id}")
async def delete_participant(
    participant_id: uuid.UUID,
    request: Request,
    row_version: int = Query(ge=1),
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"row_version": row_version},
                        lambda: services.delete_participant(session, meta, participant_id, row_version))


# --- ownership ------------------------------------------------------------------

@router.get("/accounts/{account_id}/ownership", response_model=OwnershipRead)
async def get_ownership(
    account_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await services.get_ownership(session, ctx.id, account_id)


@router.put("/accounts/{account_id}/ownership", response_model=OwnershipRead)
async def set_ownership(
    account_id: uuid.UUID,
    body: OwnershipSet,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.set_ownership(session, meta, account_id, body))
