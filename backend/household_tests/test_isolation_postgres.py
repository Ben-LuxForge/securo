"""Cross-workspace references fail for every reference type; Securo deletes
are never blocked and what they take away is written to hh_event."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.household.models import (
    HouseholdEvent,
    HouseholdOwnership,
    HouseholdParticipant,
    HouseholdSettings,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _participant(session, workspace_id, **kw) -> HouseholdParticipant:
    row = HouseholdParticipant(workspace_id=workspace_id, name=kw.pop("name", "A"), **kw)
    session.add(row)
    await session.flush()
    return row


async def _refused(sessions, build, code: str | None) -> str:
    async with sessions() as session:
        with pytest.raises((IntegrityError, DBAPIError)) as caught:
            await build(session)
            await session.commit()
        await session.rollback()
    message = str(caught.value)
    if code:
        assert code in message, message
    return message


# --- inserts --------------------------------------------------------------------

async def test_participant_cannot_link_a_user_of_another_workspace(hh_sessions, world):
    await _refused(hh_sessions, lambda s: _participant(s, world.one.workspace_id, user_id=world.two.owner_id),
                   "HH_WORKSPACE_MISMATCH")


async def test_participant_cannot_link_a_group_member_of_another_workspace(hh_sessions, world):
    await _refused(
        hh_sessions,
        lambda s: _participant(s, world.one.workspace_id, group_member_id=world.two.group_member_id),
        "HH_WORKSPACE_MISMATCH",
    )


async def test_ownership_cannot_name_an_account_of_another_workspace(hh_sessions, world):
    async def build(session):
        p = await _participant(session, world.one.workspace_id)
        session.add(HouseholdOwnership(workspace_id=world.one.workspace_id, account_id=world.two.account_id,
                                       participant_id=p.id, share_bp=10000))
        await session.flush()

    await _refused(hh_sessions, build, "HH_WORKSPACE_MISMATCH")


async def test_ownership_cannot_name_a_participant_of_another_workspace(hh_sessions, world):
    async with hh_sessions() as session:
        other = await _participant(session, world.two.workspace_id, name="B")
        await session.commit()

    async def build(session):
        session.add(HouseholdOwnership(workspace_id=world.one.workspace_id, account_id=world.one.account_id,
                                       participant_id=other.id, share_bp=10000))
        await session.flush()

    message = await _refused(hh_sessions, build, None)
    assert "fk_hh_ownership_participant" in message


async def test_same_workspace_references_are_accepted(hh_sessions, world):
    async with hh_sessions() as session:
        p = await _participant(session, world.one.workspace_id, user_id=world.one.editor_id,
                               group_member_id=world.one.group_member_id)
        session.add(HouseholdOwnership(workspace_id=world.one.workspace_id, account_id=world.one.account_id,
                                       participant_id=p.id, share_bp=10000))
        await session.commit()


# --- updates --------------------------------------------------------------------

async def test_updates_cannot_repoint_a_reference_across_workspaces(hh_sessions, world):
    async with hh_sessions() as session:
        p = await _participant(session, world.one.workspace_id)
        owned = HouseholdOwnership(workspace_id=world.one.workspace_id, account_id=world.one.account2_id,
                                   participant_id=p.id, share_bp=10000)
        session.add(owned)
        await session.commit()

    await _refused(hh_sessions, lambda s: s.execute(
        update(HouseholdParticipant).where(HouseholdParticipant.id == p.id).values(user_id=world.two.owner_id)
    ), "HH_WORKSPACE_MISMATCH")
    await _refused(hh_sessions, lambda s: s.execute(
        update(HouseholdParticipant).where(HouseholdParticipant.id == p.id)
        .values(group_member_id=world.two.group_member_id)
    ), "HH_WORKSPACE_MISMATCH")
    await _refused(hh_sessions, lambda s: s.execute(
        update(HouseholdOwnership).where(HouseholdOwnership.id == owned.id).values(account_id=world.two.account_id)
    ), "HH_WORKSPACE_MISMATCH")
    await _refused(hh_sessions, lambda s: s.execute(
        update(HouseholdParticipant).where(HouseholdParticipant.id == p.id)
        .values(workspace_id=world.two.workspace_id)
    ), "HH_WORKSPACE_IMMUTABLE")


async def test_ownership_must_total_one_hundred_percent_at_commit(hh_sessions, world):
    async def build(session):
        a = await _participant(session, world.one.workspace_id, name="A")
        b = await _participant(session, world.one.workspace_id, name="B")
        acc = world.one.account2_id
        await session.execute(delete(HouseholdOwnership).where(HouseholdOwnership.account_id == acc))
        session.add_all([
            HouseholdOwnership(workspace_id=world.one.workspace_id, account_id=acc, participant_id=a.id,
                               share_bp=5500),
            HouseholdOwnership(workspace_id=world.one.workspace_id, account_id=acc, participant_id=b.id,
                               share_bp=4000),
        ])
        await session.flush()

    await _refused(hh_sessions, build, "HH_OWNERSHIP_TOTAL")


async def test_events_are_append_only(hh_sessions, world):
    async with hh_sessions() as session:
        event = HouseholdEvent(workspace_id=world.one.workspace_id, actor_kind="system", action="test.created",
                               entity_kind="test", after={"amount_pence": 10000})
        session.add(event)
        await session.commit()
    await _refused(hh_sessions, lambda s: s.execute(
        update(HouseholdEvent).where(HouseholdEvent.id == event.id).values(action="test.changed")
    ), "HH_APPEND_ONLY")


# --- Securo deletes are never blocked -------------------------------------------

async def _events(session, workspace_id, action):
    return (await session.scalars(select(HouseholdEvent).where(
        HouseholdEvent.workspace_id == workspace_id, HouseholdEvent.action == action
    ))).all()


async def test_deleting_an_account_removes_its_ownership_and_records_it(hh_sessions, world):
    from app.models.account import Account

    side = world.one
    async with hh_sessions() as session:
        acc = Account(id=uuid.uuid4(), user_id=side.owner_id, workspace_id=side.workspace_id,
                      name="Savings A", type="savings", currency="GBP")
        session.add(acc)
        await session.flush()
        p = await _participant(session, side.workspace_id, name="A")
        session.add(HouseholdOwnership(workspace_id=side.workspace_id, account_id=acc.id, participant_id=p.id,
                                       share_bp=10000))
        await session.commit()
    async with hh_sessions() as session:
        await session.execute(delete(Account).where(Account.id == acc.id))
        await session.commit()
        left = await session.scalar(select(HouseholdOwnership.id).where(HouseholdOwnership.account_id == acc.id))
        events = await _events(session, side.workspace_id, "ownership.removed_with_account")
    assert left is None
    assert any(e.before["account_id"] == str(acc.id) for e in events)


async def test_deleting_a_user_or_group_member_clears_the_link_and_records_it(hh_sessions, world):
    from app.models.group import GroupMember
    from app.models.user import User
    from app.models.workspace import WorkspaceMember

    side = world.one
    async with hh_sessions() as session:
        user = User(id=uuid.uuid4(), email=f"d-{uuid.uuid4().hex[:8]}@example.com", hashed_password="synthetic",
                    is_active=True, is_superuser=False, is_verified=True)
        session.add(user)
        await session.flush()
        session.add(WorkspaceMember(workspace_id=side.workspace_id, user_id=user.id, role="editor"))
        gm = GroupMember(id=uuid.uuid4(), group_id=(await session.get(GroupMember, side.group_member_id)).group_id,
                         workspace_id=side.workspace_id, name="D")
        session.add(gm)
        await session.flush()
        p = await _participant(session, side.workspace_id, name="D", user_id=user.id, group_member_id=gm.id)
        await session.commit()
    async with hh_sessions() as session:
        await session.execute(delete(User).where(User.id == user.id))
        await session.execute(delete(GroupMember).where(GroupMember.id == gm.id))
        await session.commit()
        row = await session.get(HouseholdParticipant, p.id)
        await session.refresh(row)
        user_events = await _events(session, side.workspace_id, "participant.user_link_removed_with_user")
        gm_events = await _events(session, side.workspace_id,
                                  "participant.group_member_link_removed_with_group_member")
    assert row.user_id is None and row.group_member_id is None
    assert any(e.entity_id == p.id for e in user_events)
    assert any(e.entity_id == p.id for e in gm_events)


async def test_deleting_a_workspace_takes_every_household_row_with_it(hh_sessions, make_side):
    from app.models.workspace import Workspace

    async with hh_sessions() as session:
        side = await make_side(session, "gone")
        session.add(HouseholdSettings(workspace_id=side.workspace_id, enabled=True))
        p = await _participant(session, side.workspace_id, name="A", user_id=side.owner_id)
        session.add(HouseholdOwnership(workspace_id=side.workspace_id, account_id=side.account_id,
                                       participant_id=p.id, share_bp=10000))
        session.add(HouseholdEvent(workspace_id=side.workspace_id, actor_kind="system", action="test",
                                   entity_kind="test"))
        await session.commit()
    async with hh_sessions() as session:
        await session.execute(delete(Workspace).where(Workspace.id == side.workspace_id))
        await session.commit()
        counts = [
            await session.scalar(text(f"SELECT count(*) FROM {t} WHERE workspace_id = :w"),
                                 {"w": side.workspace_id})
            for t in ("hh_settings", "hh_participant", "hh_ownership", "hh_event", "hh_idempotency")
        ]
    assert counts == [0, 0, 0, 0, 0]
