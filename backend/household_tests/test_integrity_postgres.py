"""Wave 9: the integrity checks (proposal 3.5). Clean data gives no findings;
each seeded fault is caught by its own check; a blocking finding stops
approval; the scheduled jobs open the month once and record what they found.
Synthetic data, round amounts."""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update

from app.core.app_clock import app_today
from app.household import integrity, schedule
from app.household.models import HouseholdEvent, HouseholdPeriod, HouseholdTxnClaim
from app.models.account import Account
from app.models.transaction import Transaction
from app.models.workspace import WorkspaceMember
from household_tests.household_helpers import as_
from household_tests.test_commitments_postgres import _recurring
from household_tests.test_contribution_postgres import _base_household, _post
from household_tests.test_planner_postgres import _approve, _txn

pytestmark = pytest.mark.asyncio(loop_scope="session")

THIS = schedule.month_start(app_today())
NEXT = schedule.add_months(THIS, 1)
TXT = lambda m: m.strftime("%Y-%m")  # noqa: E731


async def _findings(hh_sessions, side, deep=True) -> list[integrity.Finding]:
    async with hh_sessions() as session:
        return await integrity.check_workspace(session, side.workspace_id, deep=deep)


def _codes(findings) -> list[str]:
    return sorted(f.code for f in findings)


async def _closed_month(api, hh_sessions, side):
    """The base household, approved, both transfers settled, closed."""
    h = as_(side.owner_id, side.workspace_id)
    src_a, a, b = await _base_household(api, side)
    assert (await _approve(api, h)).status_code == 201
    path = f"/api/household/plan/{TXT(THIS)}/settlements"
    t = await _txn(hh_sessions, side, "1250.00")
    await _post(api, h, path, {"transaction_id": t, "kind": "transfer", "participant_id": a, "amount_pence": 125000})
    await _post(api, h, path, {"transaction_id": await _txn(hh_sessions, side, "1350.00"), "kind": "transfer",
                               "participant_id": b, "amount_pence": 135000})
    assert (await api.post(f"/api/household/plan/{TXT(THIS)}/close", headers=h, json={})).status_code == 200
    return src_a, a, b, t


async def test_clean_data_has_no_findings(api, on, hh_sessions):
    await _closed_month(api, hh_sessions, on.one)
    assert await _findings(hh_sessions, on.one) == []


async def test_a_securo_account_moved_to_another_workspace(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    a = (await _post(api, h, "/api/household/participants", {"name": "A"}))["id"]
    await _post(api, h, "/api/household/income", {"participant_id": a, "name": "Salary", "start_month": TXT(THIS),
                                                  "expected_net_pence": 100000, "account_id": str(side.account2_id)})
    assert await _findings(hh_sessions, side) == []
    async with hh_sessions() as session:  # what a bank sync can do on Securo's side
        await session.execute(update(Account).where(Account.id == side.account2_id)
                              .values(workspace_id=on.two.workspace_id))
        await session.commit()
    found = await _findings(hh_sessions, side)
    assert _codes(found) == ["HH_LINK_WORKSPACE_DRIFT"] and found[0].table == "hh_income_source"


async def test_a_transaction_reduced_below_what_is_claimed(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    _, a, _ = await _base_household(api, side)
    t = await _txn(hh_sessions, side, "100.00")
    await _post(api, h, f"/api/household/plan/{TXT(THIS)}/settlements",
                {"transaction_id": t, "kind": "transfer", "participant_id": a, "amount_pence": 10000})
    async with hh_sessions() as session:
        await session.execute(update(Transaction).where(Transaction.id == uuid.UUID(t)).values(amount=Decimal("50.00")))
        await session.commit()
    found = await _findings(hh_sessions, side)
    assert _codes(found) == ["HH_OVER_ALLOCATED"]
    assert found[0].detail == {"claimed_pence": 10000, "amount_pence": 5000}
    # A blocking finding stops approval until it is fixed.
    blocked = await _approve(api, h)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "HH_PLAN_BLOCKED"
    assert blocked.json()["detail"]["integrity"][0]["code"] == "HH_OVER_ALLOCATED"
    plan = (await api.get(f"/api/household/plan/{TXT(THIS)}", headers=h)).json()
    assert [f["code"] for f in plan["integrity"]] == ["HH_OVER_ALLOCATED"]


async def test_a_claim_record_out_of_step_with_its_entries(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    _, a, _ = await _base_household(api, side)
    t = await _txn(hh_sessions, side, "100.00")
    await _post(api, h, f"/api/household/plan/{TXT(THIS)}/settlements",
                {"transaction_id": t, "kind": "transfer", "participant_id": a, "amount_pence": 6000})
    async with hh_sessions() as session:
        await session.execute(update(HouseholdTxnClaim).where(HouseholdTxnClaim.transaction_id == uuid.UUID(t))
                              .values(claimed_pence=6001))
        await session.commit()
    assert _codes(await _findings(hh_sessions, side)) == ["HH_CLAIM_CACHE_DRIFT"]


async def test_a_recurring_bill_deleted_in_securo(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    rid = await _recurring(hh_sessions, side)
    await _post(api, h, "/api/household/commitments/adopt", {"recurring_transaction_id": str(rid)})
    assert await _findings(hh_sessions, side) == []
    from app.models.recurring_transaction import RecurringTransaction

    async with hh_sessions() as session:
        await session.execute(delete(RecurringTransaction).where(RecurringTransaction.id == rid))
        await session.commit()
    found = await _findings(hh_sessions, side)
    assert _codes(found) == ["HH_LINK_LOST"] and found[0].severity == integrity.WARNING


async def test_a_member_who_left_the_workspace(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _post(api, h, "/api/household/participants", {"name": "B", "user_id": str(side.editor_id)})
    async with hh_sessions() as session:
        await session.execute(delete(WorkspaceMember).where(WorkspaceMember.workspace_id == side.workspace_id,
                                                            WorkspaceMember.user_id == side.editor_id))
        await session.commit()
    found = await _findings(hh_sessions, side)
    assert _codes(found) == ["HH_LINK_WORKSPACE_DRIFT"] and found[0].table == "hh_participant"


async def test_a_closed_month_changed_afterwards(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    src_a, *_ = await _closed_month(api, hh_sessions, side)
    assert await _findings(hh_sessions, side) == []
    # A's pay for the closed month is corrected after the close.
    await _post(api, h, f"/api/household/income/{src_a['id']}/actuals",
                {"month": TXT(THIS), "amount_pence": 250000, "deducted_pence": 40000})
    found = await _findings(hh_sessions, side)
    assert _codes(found) == ["HH_CLOSED_PERIOD_CHANGED"] and found[0].month == TXT(THIS)
    assert _codes(await _findings(hh_sessions, side, deep=False)) == []  # approval skips the slow check


async def test_the_scheduled_jobs(api, on, hh_sessions):
    from app.household import tasks

    side = on.one
    async with hh_sessions() as session:
        assert await tasks.open_month(session, side.workspace_id) is True
        await session.commit()
    async with hh_sessions() as session:
        assert await tasks.open_month(session, side.workspace_id) is False  # once only
        await session.commit()
        periods = await session.scalar(select(func.count()).select_from(HouseholdPeriod)
                                       .where(HouseholdPeriod.workspace_id == side.workspace_id))
        assert periods == 1
    async with hh_sessions() as session:
        assert await tasks.check(session, side.workspace_id) == []
        await session.commit()
        events = (await session.scalars(select(HouseholdEvent).where(
            HouseholdEvent.workspace_id == side.workspace_id, HouseholdEvent.actor_kind == "system")
            .order_by(HouseholdEvent.created_at))).all()
    assert [e.action for e in events] == ["period.opened", "integrity.checked"]
    assert events[1].after["findings"] == 0
