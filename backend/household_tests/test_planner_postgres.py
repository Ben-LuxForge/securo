"""Wave 6 over HTTP and SQL: approving a month (one winner, stale figures
refused), revisions that keep the agreed plan, settlements with claims and
reversals, exception decisions, the close with V5b's carry-forward, and the
rules the database keeps. Synthetic data, round amounts."""
from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError

from app.core.app_clock import app_today
from app.household import schedule
from app.household.models import HouseholdPeriod, HouseholdPlanLine
from app.models.transaction import Transaction
from household_tests.household_helpers import as_
from household_tests.test_contribution_postgres import _base_household, _post

pytestmark = pytest.mark.asyncio(loop_scope="session")

THIS = schedule.month_start(app_today())
NEXT = schedule.add_months(THIS, 1)
TXT = lambda m: m.strftime("%Y-%m")  # noqa: E731


async def _txn(hh_sessions, side, amount, kind="credit", description="Synthetic transfer") -> str:
    async with hh_sessions() as session:
        t = Transaction(id=uuid.uuid4(), user_id=side.owner_id, workspace_id=side.workspace_id,
                        account_id=side.account_id, description=description, amount=Decimal(amount), currency="GBP",
                        date=app_today(), effective_date=app_today(), type=kind, source="manual")
        session.add(t)
        await session.commit()
        return str(t.id)


async def _plan(api, h, month=THIS, **query) -> dict:
    q = "&".join(f"{k}={v}" for k, v in query.items())
    r = await api.get(f"/api/household/plan/{TXT(month)}" + (f"?{q}" if q else ""), headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _approve(api, h, month=THIS, **body):
    plan = await _plan(api, h, month)
    return await api.post(f"/api/household/plan/{TXT(month)}/approve", headers=h,
                          json={"inputs_hash": plan["inputs_hash"], **body})


def _person(plan, name) -> dict:
    return next(p for p in plan["people"] if p["name"] == name)


async def test_approve_freezes_the_agreed_plan_and_refuses_stale_figures(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    plan = await _plan(api, h)
    assert plan["status"] == "draft" and plan["revisions"] == []
    stale = await api.post(f"/api/household/plan/{TXT(THIS)}/approve", headers=h, json={"inputs_hash": "0" * 64})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "HH_PLAN_CHANGED"
    r = await api.post(f"/api/household/plan/{TXT(THIS)}/approve", headers=h, json={"inputs_hash": plan["inputs_hash"]})
    assert r.status_code == 201, r.text
    done = r.json()
    assert done["status"] == "approved" and [x["kind"] for x in done["revisions"]] == ["agreed"]
    a = _person(done, "A")
    assert a["agreed"]["responsibility_pence"] == 165000 and a["current"]["remaining_pence"] == 125000
    assert done["revisions"][0]["inputs_hash"] == plan["inputs_hash"]
    again = await api.post(f"/api/household/plan/{TXT(THIS)}/approve", headers=h,
                           json={"inputs_hash": plan["inputs_hash"]})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "HH_ALREADY_APPROVED"
    assert again.json()["detail"]["plan"]["status"] == "approved"  # the second approver sees the plan
    # An editor cannot approve by default (G6: owner or manager).
    other = as_(side.editor_id, side.workspace_id)
    assert (await api.post(f"/api/household/plan/{TXT(NEXT)}/approve", headers=other,
                           json={"inputs_hash": "0" * 64})).json()["detail"]["code"] == "HH_NOT_APPROVER"


async def test_simultaneous_approvals_exactly_one_succeeds(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    assert (await api.put(f"/api/household/periods/{TXT(THIS)}", headers=h)).status_code == 201
    plan = await _plan(api, h)
    body = {"inputs_hash": plan["inputs_hash"]}
    results = await asyncio.gather(*[api.post(f"/api/household/plan/{TXT(THIS)}/approve", headers=h, json=body)
                                     for _ in range(5)])
    codes = sorted(r.status_code for r in results)
    assert codes == [201, 409, 409, 409, 409], [r.text for r in results]
    assert {r.json()["detail"]["code"] for r in results if r.status_code == 409} == {"HH_ALREADY_APPROVED"}
    assert len((await _plan(api, h))["revisions"]) == 1


async def test_a_revision_keeps_the_agreed_view(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    assert (await _approve(api, h)).status_code == 201
    locked = await api.put(f"/api/household/plan/{TXT(THIS)}/method", headers=h, json={"method": "B"})
    assert locked.status_code == 409 and locked.json()["detail"]["code"] == "HH_PERIOD_LOCKED"
    r = await api.post(f"/api/household/plan/{TXT(THIS)}/revise", headers=h, json={"reason": "Switch to weighted"})
    assert r.status_code == 200 and r.json()["status"] == "revised"
    assert (await api.put(f"/api/household/plan/{TXT(THIS)}/method", headers=h, json={"method": "B"})).status_code == 201
    draft = await _plan(api, h)
    assert draft["changed_since_agreed"] is True
    assert _person(draft, "A")["current"]["responsibility_pence"] == 180000  # 300k of 500k income
    r = await _approve(api, h, note="Switch to weighted")
    assert r.status_code == 201, r.text
    plan = r.json()
    assert [x["kind"] for x in plan["revisions"]] == ["agreed", "revised"]
    a = _person(plan, "A")
    assert a["agreed"]["responsibility_pence"] == 165000  # unchanged by the revision
    assert a["current"]["responsibility_pence"] == 180000 and a["variance"]["responsibility_pence"] == 15000
    assert plan["revisions"][1]["reason"] == "Switch to weighted"


async def test_transfers_already_made_count_before_approval(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    _, _, b = await _base_household(api, side)
    t = await _txn(hh_sessions, side, "500.00")
    await _post(api, h, f"/api/household/plan/{TXT(THIS)}/settlements",
                {"transaction_id": t, "kind": "transfer", "participant_id": b, "amount_pence": 50000})
    plan = await _plan(api, h)
    bp = _person(plan, "B")
    assert bp["current"]["transferred_pence"] == 50000 and bp["current"]["remaining_pence"] == 85000  # V4's K_B
    assert bp["outstanding"]["transfer_pence"] == 85000 and bp["actual"]["transferred"] == 50000


async def test_settlements_claim_once_and_reverse(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    _, a, b = await _base_household(api, side)
    t = await _txn(hh_sessions, side, "100.00")
    path = f"/api/household/plan/{TXT(THIS)}/settlements"
    first = await _post(api, h, path, {"transaction_id": t, "kind": "transfer", "participant_id": a, "amount_pence": 6000})
    twice = await api.post(path, headers=h, json={"transaction_id": t, "kind": "transfer", "participant_id": a,
                                                  "amount_pence": 1000})
    assert twice.status_code == 409 and twice.json()["detail"]["code"] == "HH_ALREADY_SETTLED"
    over = await api.post(path, headers=h, json={"transaction_id": t, "kind": "transfer", "participant_id": b,
                                                 "amount_pence": 5000})
    assert over.status_code == 409 and over.json()["detail"]["code"] == "HH_OVER_CLAIMED"
    await _post(api, h, path, {"transaction_id": t, "kind": "transfer", "participant_id": b, "amount_pence": 4000})
    bad = await api.post(path, headers=h, json={"transaction_id": t, "kind": "commitment", "participant_id": a,
                                                "amount_pence": 1})
    assert bad.status_code == 422
    rev = await api.post(f"/api/household/settlements/{first['id']}/reverse", headers=h, json={"note": "wrong amount"})
    assert rev.status_code == 201 and rev.json()["amount_pence"] == -6000
    again = await api.post(f"/api/household/settlements/{first['id']}/reverse", headers=h, json={})
    assert again.json()["detail"]["code"] == "HH_ALREADY_REVERSED"
    of_reversal = await api.post(f"/api/household/settlements/{rev.json()['id']}/reverse", headers=h, json={})
    assert of_reversal.status_code == 422
    # The claim was given back, so the right amount can now be recorded.
    await _post(api, h, path, {"transaction_id": t, "kind": "transfer", "participant_id": a, "amount_pence": 6000})
    plan = await _plan(api, h)
    assert _person(plan, "A")["actual"]["transferred"] == 6000 and len(plan["settlements"]) == 4
    # Another workspace cannot see or undo it.
    two = as_(on.two.owner_id, on.two.workspace_id)
    assert (await api.post(f"/api/household/settlements/{first['id']}/reverse", headers=two, json={})).status_code == 404


async def test_exceptions_need_a_decision_before_approval(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    _, a, b = await _base_household(api, side)
    r = await api.put(f"/api/household/plan/{TXT(THIS)}/method", headers=h,
                      json={"method": "E", "params": {"fixed": {a: 150000, b: 100000}}})
    assert r.status_code == 201
    plan = await _plan(api, h)
    short = next(e for e in plan["exceptions"] if e["code"] == "HOUSEHOLD_SHORTFALL")
    assert short["needs_decision"] and short["acceptable"]
    blocked = await _approve(api, h)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "HH_PLAN_BLOCKED"
    decide = f"/api/household/plan/{TXT(THIS)}/decisions"
    ok = await api.post(decide, headers=h, json={"inputs_hash": plan["inputs_hash"], "code": "HOUSEHOLD_SHORTFALL",
                                                 "decision": "accept", "note": "Funded later"})
    assert ok.status_code == 201, ok.text
    assert (await _approve(api, h)).status_code == 201


async def test_some_exceptions_cannot_be_accepted(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    plan = await _plan(api, h, funds_pence=100)
    assert any(e["code"] == "FUNDS_EXCEED_UNALLOCATED" for e in plan["exceptions"])
    r = await api.post(f"/api/household/plan/{TXT(THIS)}/decisions", headers=h, json={
        "inputs_hash": plan["inputs_hash"], "funds_pence": 100, "code": "FUNDS_EXCEED_UNALLOCATED",
        "decision": "accept"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "HH_NOT_ACCEPTABLE"
    stale = await api.post(f"/api/household/plan/{TXT(THIS)}/decisions", headers=h, json={
        "inputs_hash": "0" * 64, "code": "FUNDS_EXCEED_UNALLOCATED", "decision": "defer"})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "HH_PLAN_CHANGED"


async def test_v5b_close_carries_the_payroll_variance_forward(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    src_a, a, b = await _base_household(api, side)
    assert (await _approve(api, h)).status_code == 201
    # After approval: A's payslip shows the car at £410, and both transfers arrive.
    await _post(api, h, f"/api/household/income/{src_a['id']}/actuals",
                {"month": TXT(THIS), "amount_pence": 259000, "deducted_pence": 41000})
    path = f"/api/household/plan/{TXT(THIS)}/settlements"
    await _post(api, h, path, {"transaction_id": await _txn(hh_sessions, side, "1250.00"), "kind": "transfer",
                               "participant_id": a, "amount_pence": 125000})
    await _post(api, h, path, {"transaction_id": await _txn(hh_sessions, side, "1350.00"), "kind": "transfer",
                               "participant_id": b, "amount_pence": 135000})
    approved = await _plan(api, h)
    assert _person(approved, "A")["current"]["responsibility_pence"] == 165000  # not re-planned after approval
    r = await api.post(f"/api/household/plan/{TXT(THIS)}/close", headers=h, json={})
    assert r.status_code == 200, r.text
    closed = r.json()
    assert closed["status"] == "closed" and [x["kind"] for x in closed["revisions"]] == ["agreed", "closing"]
    ap, bp = _person(closed, "A"), _person(closed, "B")
    assert (ap["current"]["responsibility_pence"], bp["current"]["responsibility_pence"]) == (165550, 135450)
    assert (ap["current"]["carry_forward_out_pence"], bp["current"]["carry_forward_out_pence"]) == (-450, 450)
    assert ap["agreed"]["responsibility_pence"] == 165000  # the agreed view is kept
    # Next month starts with the carry-forward.
    nxt = await _plan(api, h, NEXT)
    assert (_person(nxt, "A")["current"]["carry_forward_in_pence"], _person(nxt, "B")["current"]
            ["carry_forward_in_pence"]) == (-450, 450)
    # A closed month takes no more settlements, and its status never goes back.
    late = await api.post(path, headers=h, json={"transaction_id": await _txn(hh_sessions, side, "5.00"),
                                                 "kind": "transfer", "participant_id": a, "amount_pence": 500})
    assert late.status_code == 409 and late.json()["detail"]["code"] == "HH_PERIOD_CLOSED"
    async with hh_sessions() as session:
        with pytest.raises(DBAPIError, match="HH_PERIOD_STATUS"):
            await session.execute(update(HouseholdPeriod).where(HouseholdPeriod.workspace_id == side.workspace_id,
                                                                HouseholdPeriod.month == THIS).values(status="draft"))
        await session.rollback()
        with pytest.raises(DBAPIError, match="HH_APPEND_ONLY"):
            await session.execute(update(HouseholdPlanLine).where(
                HouseholdPlanLine.workspace_id == side.workspace_id).values(remaining_pence=0))
        await session.rollback()


async def test_reserved_cash_is_the_approved_bills_not_yet_paid(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    assert (await api.get("/api/household/money", headers=h)).json()["reserved_pence"] == 0
    assert (await _approve(api, h)).status_code == 201
    assert (await api.get("/api/household/money", headers=h)).json()["reserved_pence"] == 260000  # rent + bills
    rent = next(c for c in (await api.get("/api/household/commitments", headers=h)).json() if c["name"] == "Rent")
    paid = await _txn(hh_sessions, side, "2000.00", kind="debit", description="Rent")
    await _post(api, h, f"/api/household/plan/{TXT(THIS)}/settlements",
                {"transaction_id": paid, "kind": "commitment", "commitment_id": rent["id"], "amount_pence": 200000})
    assert (await api.get("/api/household/money", headers=h)).json()["reserved_pence"] == 60000
    bills = {b["name"]: b for b in (await _plan(api, h))["bills"]}
    assert bills["Rent"]["outstanding_pence"] == 0 and bills["Bills"]["outstanding_pence"] == 60000


async def test_every_contributor_approves_when_the_setting_is_on(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    ed = as_(side.editor_id, side.workspace_id)
    a = (await _post(api, h, "/api/household/participants", {"name": "A", "user_id": str(side.owner_id)}))["id"]
    b = (await _post(api, h, "/api/household/participants", {"name": "B", "user_id": str(side.editor_id)}))["id"]
    for pid in (a, b):
        await _post(api, h, "/api/household/income", {"participant_id": pid, "name": "Salary",
                                                        "start_month": TXT(THIS), "expected_net_pence": 200000})
    await _post(api, h, "/api/household/commitments", {"name": "Rent", "start_month": TXT(THIS),
                                                      "amount_pence": 100000, "due_day": 1})
    got = (await api.get("/api/household/settings", headers=h)).json()
    assert (await api.put("/api/household/settings", headers=h, json={
        "row_version": got["row_version"], "approver_policy": "all_contributors"})).status_code == 200
    first = await _approve(api, h)
    assert first.status_code == 202 and first.json()["waiting_for"] == [str(side.editor_id)]
    viewer = await _approve(api, as_(side.viewer_id, side.workspace_id))
    assert viewer.status_code == 403
    second = await _approve(api, ed)
    assert second.status_code == 201 and second.json()["status"] == "approved"


async def test_no_plan_rows_cross_workspaces(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    assert (await _approve(api, h)).status_code == 201
    two = as_(on.two.owner_id, on.two.workspace_id)
    other = await api.get(f"/api/household/plan/{TXT(THIS)}", headers=two)
    assert other.status_code == 422  # workspace two has no contributors, and sees none of one's
    async with hh_sessions() as session:
        lines = (await session.execute(text(
            "SELECT count(*) FROM hh_plan_line WHERE workspace_id = :w"), {"w": on.two.workspace_id})).scalar()
    assert lines == 0
