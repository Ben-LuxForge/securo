"""Household services: settings, participants, ownership, audit, idempotency.

All logic lives here (Securo ADR 0011); the router only parses and calls. Every
write records an hh_event with before and after values in the same transaction.
No figure is ever produced by a model or an outside service.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional

from fastapi import status
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workspace_context import WorkspaceContext
from app.household.errors import from_database, hh_error
from app.household.models import (
    HouseholdEvent,
    HouseholdIdempotency,
    HouseholdOwnership,
    HouseholdParticipant,
    HouseholdSettings,
)
from app.household.schemas import (
    OwnershipRead,
    OwnershipSet,
    OwnershipShare,
    ParticipantCreate,
    ParticipantRead,
    ParticipantUpdate,
    SettingsRead,
    SettingsUpdate,
)
from app.models.account import Account
from app.models.group import GroupMember
from app.models.workspace import Workspace, WorkspaceMember

IDEMPOTENCY_TTL = timedelta(days=7)


@dataclass
class WriteMeta:
    """Who is writing, and how the request is identified."""

    ctx: WorkspaceContext
    request_id: str
    idempotency_key: Optional[str]


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- audit ---------------------------------------------------------------------

def record_event(
    session: AsyncSession,
    meta: WriteMeta,
    action: str,
    entity_kind: str,
    entity_id: Optional[uuid.UUID],
    before: Any,
    after: Any,
    actor_kind: str = "user",
) -> None:
    session.add(
        HouseholdEvent(
            workspace_id=meta.ctx.id,
            created_by=meta.ctx.user_id,
            actor_kind=actor_kind,
            action=action,
            entity_kind=entity_kind,
            entity_id=entity_id,
            before=before,
            after=after,
            request_id=meta.request_id,
            idempotency_key=meta.idempotency_key,
        )
    )


# --- idempotency ----------------------------------------------------------------

def request_hash(method: str, path: str, body: Any) -> str:
    canonical = json.dumps({"method": method, "path": path, "body": body}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def _stored(session: AsyncSession, workspace_id: uuid.UUID, key: str) -> Optional[HouseholdIdempotency]:
    return await session.scalar(
        select(HouseholdIdempotency).where(
            HouseholdIdempotency.workspace_id == workspace_id, HouseholdIdempotency.key == key
        )
    )


def _replay_or_conflict(stored: HouseholdIdempotency, digest: str) -> tuple[int, Any]:
    if stored.request_hash != digest:
        raise hh_error(
            status.HTTP_409_CONFLICT,
            "HH_IDEMPOTENCY_CONFLICT",
            "This Idempotency-Key was already used for a different request.",
        )
    return stored.status_code, stored.response


async def run_write(
    session: AsyncSession,
    meta: WriteMeta,
    digest: str,
    write: Callable[[], Awaitable[tuple[int, Any]]],
) -> tuple[int, Any]:
    """Run one write in one transaction, at most once per Idempotency-Key.

    A repeat with the same key and body gets the stored answer and changes
    nothing; the same key with another body gets 409. Two requests racing on
    one key meet at the unique key: the loser's work is rolled back and it
    gets the winner's answer.
    """
    key = meta.idempotency_key
    if key is not None:
        stored = await _stored(session, meta.ctx.id, key)
        if stored is not None:
            if stored.expires_at > _now():
                return _replay_or_conflict(stored, digest)
            await session.delete(stored)
            await session.flush()
    try:
        status_code, payload = await write()
        if key is not None:
            session.add(
                HouseholdIdempotency(
                    workspace_id=meta.ctx.id,
                    created_by=meta.ctx.user_id,
                    key=key,
                    request_hash=digest,
                    status_code=status_code,
                    response=payload,
                    expires_at=_now() + IDEMPOTENCY_TTL,
                )
            )
        await session.commit()
        return status_code, payload
    except IntegrityError as error:
        await session.rollback()
        translated = from_database(error)
        if translated is not None:
            raise translated from error
        if key is not None:
            stored = await _stored(session, meta.ctx.id, key)
            if stored is not None:
                return _replay_or_conflict(stored, digest)
        raise
    except DBAPIError as error:
        await session.rollback()
        translated = from_database(error)
        if translated is not None:
            raise translated from error
        raise
    except BaseException:
        await session.rollback()
        raise


# --- settings -------------------------------------------------------------------

async def get_settings_row(session: AsyncSession, workspace_id: uuid.UUID) -> Optional[HouseholdSettings]:
    return await session.scalar(select(HouseholdSettings).where(HouseholdSettings.workspace_id == workspace_id))


async def is_enabled(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    row = await get_settings_row(session, workspace_id)
    return bool(row and row.enabled)


def settings_read(row: Optional[HouseholdSettings]) -> SettingsRead:
    if row is None:
        return SettingsRead(exists=False)
    return SettingsRead.model_validate(row)


async def update_settings(session: AsyncSession, meta: WriteMeta, body: SettingsUpdate) -> tuple[int, Any]:
    changes = body.model_dump(exclude_unset=True, exclude={"row_version"})
    row = await session.scalar(
        select(HouseholdSettings).where(HouseholdSettings.workspace_id == meta.ctx.id).with_for_update()
    )
    if row is None:
        if body.row_version not in (0,):
            raise hh_error(409, "HH_STALE", "The settings were removed or never existed.", current=None)
        row = HouseholdSettings(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, row_version=1, **changes)
        session.add(row)
        await session.flush()
        await session.refresh(row)
        after = settings_read(row).model_dump(mode="json")
        record_event(session, meta, "settings.created", "settings", row.id, None, after)
        return status.HTTP_200_OK, after
    if body.row_version != row.row_version:
        raise hh_error(
            409, "HH_STALE", "The settings changed since they were read.",
            current=settings_read(row).model_dump(mode="json"),
        )
    before = settings_read(row).model_dump(mode="json")
    for name, value in changes.items():
        setattr(row, name, value)
    row.row_version += 1
    row.updated_at = func.now()
    await session.flush()
    await session.refresh(row)
    after = settings_read(row).model_dump(mode="json")
    record_event(session, meta, "settings.updated", "settings", row.id, before, after)
    return status.HTTP_200_OK, after


# --- participants ---------------------------------------------------------------

async def _check_user_in_workspace(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    member = await session.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id
        )
    )
    managed = await session.scalar(
        select(Workspace.id).where(Workspace.id == workspace_id, Workspace.managed_by_user_id == user_id)
    )
    if member is None and managed is None:
        raise hh_error(422, "HH_WORKSPACE_MISMATCH", "That user is not a member of this workspace.")


async def _check_group_member_in_workspace(
    session: AsyncSession, workspace_id: uuid.UUID, group_member_id: uuid.UUID
) -> None:
    found = await session.scalar(
        select(GroupMember.id).where(GroupMember.id == group_member_id, GroupMember.workspace_id == workspace_id)
    )
    if found is None:
        raise hh_error(422, "HH_WORKSPACE_MISMATCH", "That group member is not in this workspace.")


async def list_participants(
    session: AsyncSession, workspace_id: uuid.UUID, include_archived: bool
) -> list[ParticipantRead]:
    query = select(HouseholdParticipant).where(HouseholdParticipant.workspace_id == workspace_id)
    if not include_archived:
        query = query.where(HouseholdParticipant.archived_at.is_(None))
    rows = (await session.scalars(query.order_by(HouseholdParticipant.sort_order, HouseholdParticipant.name))).all()
    return [ParticipantRead.model_validate(r) for r in rows]


async def _participant_for_update(
    session: AsyncSession, workspace_id: uuid.UUID, participant_id: uuid.UUID
) -> HouseholdParticipant:
    row = await session.scalar(
        select(HouseholdParticipant)
        .where(HouseholdParticipant.workspace_id == workspace_id, HouseholdParticipant.id == participant_id)
        .with_for_update()
    )
    if row is None:
        raise hh_error(404, "HH_NOT_FOUND", "Participant not found.")
    return row


async def create_participant(session: AsyncSession, meta: WriteMeta, body: ParticipantCreate) -> tuple[int, Any]:
    if body.user_id is not None:
        await _check_user_in_workspace(session, meta.ctx.id, body.user_id)
    if body.group_member_id is not None:
        await _check_group_member_in_workspace(session, meta.ctx.id, body.group_member_id)
    for column, value, what in (
        (HouseholdParticipant.user_id, body.user_id, "user"),
        (HouseholdParticipant.group_member_id, body.group_member_id, "group member"),
    ):
        if value is not None and await session.scalar(
            select(HouseholdParticipant.id).where(HouseholdParticipant.workspace_id == meta.ctx.id, column == value)
        ):
            raise hh_error(409, "HH_DUPLICATE_LINK", f"That {what} is already linked to a participant.")
    row = HouseholdParticipant(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, row_version=1,
                               **body.model_dump())
    session.add(row)
    await session.flush()
    await session.refresh(row)
    after = ParticipantRead.model_validate(row).model_dump(mode="json")
    record_event(session, meta, "participant.created", "participant", row.id, None, after)
    return status.HTTP_201_CREATED, after


async def update_participant(
    session: AsyncSession, meta: WriteMeta, participant_id: uuid.UUID, body: ParticipantUpdate
) -> tuple[int, Any]:
    row = await _participant_for_update(session, meta.ctx.id, participant_id)
    before = ParticipantRead.model_validate(row).model_dump(mode="json")
    if body.row_version != row.row_version:
        raise hh_error(409, "HH_STALE", "The participant changed since it was read.", current=before)
    changes = body.model_dump(exclude_unset=True, exclude={"row_version", "archived", "clear_user_link",
                                                           "clear_group_member_link"})
    for name, value in changes.items():
        setattr(row, name, value)
    if body.archived is not None:
        row.archived_at = (row.archived_at or func.now()) if body.archived else None
    if body.clear_user_link:
        row.user_id = None
    if body.clear_group_member_link:
        row.group_member_id = None
    row.row_version += 1
    row.updated_at = func.now()
    await session.flush()
    await session.refresh(row)
    after = ParticipantRead.model_validate(row).model_dump(mode="json")
    record_event(session, meta, "participant.updated", "participant", row.id, before, after)
    return status.HTTP_200_OK, after


async def delete_participant(
    session: AsyncSession, meta: WriteMeta, participant_id: uuid.UUID, row_version: int
) -> tuple[int, Any]:
    """Allowed only while nothing references the participant; archive otherwise."""
    row = await _participant_for_update(session, meta.ctx.id, participant_id)
    before = ParticipantRead.model_validate(row).model_dump(mode="json")
    if row_version != row.row_version:
        raise hh_error(409, "HH_STALE", "The participant changed since it was read.", current=before)
    from app.household.models import HouseholdCommitmentVersion

    used = await session.scalar(
        select(func.count()).select_from(HouseholdOwnership).where(
            HouseholdOwnership.workspace_id == meta.ctx.id, HouseholdOwnership.participant_id == row.id
        )
    ) or await session.scalar(
        select(func.count()).select_from(HouseholdCommitmentVersion).where(
            HouseholdCommitmentVersion.workspace_id == meta.ctx.id,
            (HouseholdCommitmentVersion.responsible_participant_id == row.id)
            | (HouseholdCommitmentVersion.payer_participant_id == row.id),
        )
    )
    if used:
        raise hh_error(409, "HH_IN_USE", "This participant owns accounts or appears in commitments. Archive it instead.")
    await session.delete(row)
    record_event(session, meta, "participant.deleted", "participant", participant_id, before, None)
    return status.HTTP_200_OK, {"deleted": str(participant_id)}


# --- ownership ------------------------------------------------------------------

async def _account_in_workspace(session: AsyncSession, workspace_id: uuid.UUID, account_id: uuid.UUID) -> None:
    found = await session.scalar(
        select(Account.id).where(Account.id == account_id, Account.workspace_id == workspace_id)
    )
    if found is None:
        raise hh_error(404, "HH_NOT_FOUND", "Account not found in this workspace.")


async def _shares(session: AsyncSession, workspace_id: uuid.UUID, account_id: uuid.UUID) -> list[OwnershipShare]:
    rows = (await session.scalars(
        select(HouseholdOwnership)
        .where(HouseholdOwnership.workspace_id == workspace_id, HouseholdOwnership.account_id == account_id)
        .order_by(HouseholdOwnership.share_bp.desc(), HouseholdOwnership.participant_id)
    )).all()
    return [OwnershipShare(participant_id=r.participant_id, share_bp=r.share_bp) for r in rows]


async def get_ownership(session: AsyncSession, workspace_id: uuid.UUID, account_id: uuid.UUID) -> OwnershipRead:
    await _account_in_workspace(session, workspace_id, account_id)
    return OwnershipRead(account_id=account_id, shares=await _shares(session, workspace_id, account_id))


async def set_ownership(
    session: AsyncSession, meta: WriteMeta, account_id: uuid.UUID, body: OwnershipSet
) -> tuple[int, Any]:
    """Replace an account's owners. Shares total 10000 basis points, or none."""
    await _account_in_workspace(session, meta.ctx.id, account_id)
    ids = [s.participant_id for s in body.shares]
    if len(set(ids)) != len(ids):
        raise hh_error(422, "HH_OWNERSHIP_DUPLICATE", "A participant is listed more than once.")
    total = sum(s.share_bp for s in body.shares)
    if body.shares and total != 10000:
        raise hh_error(422, "HH_OWNERSHIP_TOTAL", f"Shares total {total} basis points, not 10000.")
    if ids:
        found = (await session.scalars(
            select(HouseholdParticipant.id).where(
                HouseholdParticipant.workspace_id == meta.ctx.id,
                HouseholdParticipant.id.in_(ids),
                HouseholdParticipant.archived_at.is_(None),
            )
        )).all()
        if set(found) != set(ids):
            raise hh_error(422, "HH_WORKSPACE_MISMATCH",
                           "Every owner must be an active participant of this workspace.")
    # Serialise writers of one account without locking Securo's row.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"hh_ownership:{account_id}"}
    )
    before = [s.model_dump(mode="json") for s in await _shares(session, meta.ctx.id, account_id)]
    await session.execute(
        delete(HouseholdOwnership).where(
            HouseholdOwnership.workspace_id == meta.ctx.id, HouseholdOwnership.account_id == account_id
        )
    )
    for share in body.shares:
        session.add(HouseholdOwnership(
            workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, account_id=account_id,
            participant_id=share.participant_id, share_bp=share.share_bp,
        ))
    await session.flush()
    after = OwnershipRead(account_id=account_id, shares=await _shares(session, meta.ctx.id, account_id))
    payload = after.model_dump(mode="json")
    record_event(session, meta, "ownership.set", "account_ownership", account_id, before, payload["shares"])
    return status.HTTP_200_OK, payload
