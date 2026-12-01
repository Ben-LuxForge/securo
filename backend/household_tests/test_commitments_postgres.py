"""Wave 3 over HTTP and SQL: adopting Securo recurring rows, write-through,
capture of Securo-side edits, release, overrides, periods and the rules the
database keeps. Synthetic data: people A and B, round amounts."""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.app_clock import app_today
from app.household import schedule
from app.household.models import HouseholdCommitment, HouseholdCommitmentVersion, HouseholdEvent
from app.models.recurring_transaction import RecurringTransaction
from app.models.transaction import Transaction
from household_tests.household_helpers import as_

pytestmark = pytest.mark.asyncio(loop_scope="session")

THIS = schedule.month_start(app_today())
NEXT = schedule.add_months(THIS, 1)
TXT = lambda m: m.strftime("%Y-%m")  # noqa: E731


async def _recurring(hh_sessions, side, amount="100.00", day=5, frequency="monthly", **kw) -> uuid.UUID:
    async with hh_sessions() as session:
        start = THIS.replace(day=day)
        r = RecurringTransaction(
            id=uuid.uuid4(), user_id=side.owner_id, workspace_id=side.workspace_id, account_id=side.account_id,
            description=kw.pop("description", f"Bill {uuid.uuid4().hex[:6]}"), amount=Decimal(amount),
            currency=kw.pop("currency", "GBP"), type=kw.pop("type", "debit"), frequency=frequency,
            day_of_month=day, start_date=start, next_occurrence=start, is_active=True,
            auto_generate=True, **kw,
        )
        session.add(r)
        await session.commit()
        return r.id


async def _row(hh_sessions, rid) -> RecurringTransaction:
    async with hh_sessions() as session:
        return await session.get(RecurringTransaction, rid)


async def _adopt(api, side, rid, **body):
    r = await api.post("/api/household/commitments/adopt", headers=as_(side.owner_id, side.workspace_id),
                       json={"recurring_transaction_id": str(rid), **body})
    return r


# --- adoption ------------------------------------------------------------------

async def test_adopting_twice_is_refused_and_auto_generate_is_turned_off(api, on, hh_sessions):
    side = on.one
    rid = await _recurring(hh_sessions, side, description="Council tax")
    first = await _adopt(api, side, rid)
    assert first.status_code == 201, first.text
    c = first.json()
    assert c["source"] == "securo_recurring" and c["name"] == "Council tax"
    assert c["current"]["source"] == "adoption" and c["current"]["amount_pence"] == 10000
    assert (await _row(hh_sessions, rid)).auto_generate is False

    again = await _adopt(api, side, rid)
    assert again.status_code == 409 and again.json()["detail"]["code"] == "HH_ALREADY_ADOPTED"
    cands = (await api.get("/api/household/commitments/candidates",
                           headers=as_(side.owner_id, side.workspace_id))).json()
    assert str(rid) not in {x["id"] for x in cands}


async def test_adopted_items_create_no_placeholders_over_three_generated_months(api, on, hh_sessions):
    from app.services.recurring_transaction_service import generate_pending

    side = on.one
    rid = await _recurring(hh_sessions, side, description="Broadband")
    assert (await _adopt(api, side, rid)).status_code == 201
    up_to = schedule.add_months(THIS, 3) - timedelta(days=1)
    async with hh_sessions() as session:
        await generate_pending(session, side.owner_id, up_to=up_to, workspace_id=side.workspace_id)
        await session.commit()
        made = await session.scalar(select(func.count()).select_from(Transaction)
                                    .where(Transaction.recurring_transaction_id == rid))
    assert made == 0


async def test_adoption_refuses_income_foreign_currency_and_fractions_of_a_penny(api, on, hh_sessions):
    side = on.one
    income = await _recurring(hh_sessions, side, type="credit")
    assert (await _adopt(api, side, income)).json()["detail"]["code"] == "HH_NOT_A_BILL"
    euro = await _recurring(hh_sessions, side, currency="EUR")
    assert (await _adopt(api, side, euro)).json()["detail"]["code"] == "HH_CURRENCY"
    # Securo stores two decimals, so a fraction of a penny can only reach the
    # household through a conversion; it is refused there, never rounded.
    from fastapi import HTTPException

    from app.household.commitments import to_pence

    assert to_pence(Decimal("10.50")) == 1050
    with pytest.raises(HTTPException) as caught:
        to_pence(Decimal("10.005"))
    detail = caught.value.detail
    assert isinstance(detail, dict) and detail["code"] == "HH_FRACTIONAL_PENNY"


# --- write-through and Securo-side edits ------------------------------------------

async def test_household_edits_are_written_through_to_the_recurring_row(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    rid = await _recurring(hh_sessions, side, amount="50.00")
    cid = (await _adopt(api, side, rid)).json()["id"]

    r = await api.post(f"/api/household/commitments/{cid}/versions", headers=h,
                       json={"kind": "change", "effective_month": TXT(THIS), "amount_pence": 6000, "due_day": 10})
    assert r.status_code == 201, r.text
    row = await _row(hh_sessions, rid)
    assert row.amount == Decimal("60.00") and row.day_of_month == 10

    r = await api.post(f"/api/household/commitments/{cid}/versions", headers=h,
                       json={"kind": "pause", "effective_month": TXT(NEXT)})
    assert r.status_code == 201 and r.json()["month"]["status"] == "paused"
    # A pause next month leaves this month's bill in place.
    assert (await _row(hh_sessions, rid)).is_active is True

    r = await api.post(f"/api/household/commitments/{cid}/versions", headers=h,
                       json={"kind": "resume", "effective_month": TXT(schedule.add_months(THIS, 2))})
    assert r.status_code == 201
    r = await api.post(f"/api/household/commitments/{cid}/versions", headers=h,
                       json={"kind": "cancel", "effective_month": TXT(schedule.add_months(THIS, 3))})
    assert r.status_code == 201
    row = await _row(hh_sessions, rid)
    assert row.end_date == schedule.add_months(THIS, 3) - timedelta(days=1)

    bad = await api.post(f"/api/household/commitments/{cid}/versions", headers=h,
                         json={"kind": "change", "effective_month": TXT(schedule.add_months(THIS, 4)),
                               "amount_pence": 1})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "HH_SCHEDULE"


async def test_an_edit_on_securos_page_becomes_a_securo_edit_version(api, on, hh_sessions):
    from app.schemas.recurring_transaction import RecurringTransactionUpdate
    from app.services.recurring_transaction_service import update_recurring_transaction

    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    rid = await _recurring(hh_sessions, side, amount="80.00")
    cid = (await _adopt(api, side, rid)).json()["id"]
    async with hh_sessions() as session:
        await update_recurring_transaction(session, rid, side.workspace_id,
                                           RecurringTransactionUpdate(amount=Decimal("95.00")))
    listed = (await api.get("/api/household/commitments", headers=h)).json()
    mine = next(c for c in listed if c["id"] == cid)
    assert mine["current"]["source"] == "securo_edit" and mine["current"]["amount_pence"] == 9500
    # Quiet afterwards: no second capture and Securo's figure left as it is.
    again = next(c for c in (await api.get("/api/household/commitments", headers=h)).json() if c["id"] == cid)
    assert len(again["versions"]) == len(mine["versions"])
    assert (await _row(hh_sessions, rid)).amount == Decimal("95.00")
    async with hh_sessions() as session:
        captured = await session.scalar(select(func.count()).select_from(HouseholdEvent).where(
            HouseholdEvent.entity_id == uuid.UUID(cid), HouseholdEvent.action == "commitment.securo_edit_captured"))
    assert captured == 1


# --- release ----------------------------------------------------------------------

async def test_release_restores_auto_generate_keeps_history_and_allows_readoption(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    rid = await _recurring(hh_sessions, side)
    c = (await _adopt(api, side, rid)).json()
    r = await api.post(f"/api/household/commitments/{c['id']}/release", headers=h, json={"row_version": 9})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "HH_STALE"
    r = await api.post(f"/api/household/commitments/{c['id']}/release", headers=h,
                       json={"row_version": c["row_version"]})
    assert r.status_code == 200, r.text
    released = r.json()
    assert released["archived_at"] and released["versions"][-1]["source"] == "release"
    assert (await _row(hh_sessions, rid)).auto_generate is True
    assert (await _adopt(api, side, rid)).status_code == 201


# --- periods and overrides --------------------------------------------------------

async def test_overrides_change_one_month_and_open_the_period(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    made = await api.post("/api/household/commitments", headers=h, json={
        "name": "Savings to pot", "kind": "allocation", "start_month": TXT(THIS), "amount_pence": 20000,
        "due_day": 28})
    assert made.status_code == 201, made.text
    cid = made.json()["id"]
    skip = await api.post(f"/api/household/commitments/{cid}/overrides", headers=h,
                          json={"month": TXT(NEXT), "kind": "skip", "reason": "Holiday month"})
    assert skip.status_code == 201 and skip.json()["month"]["amount_pence"] == 0
    amount = await api.post(f"/api/household/commitments/{cid}/overrides", headers=h,
                            json={"month": TXT(NEXT), "kind": "amount", "amount_pence": 5000})
    assert amount.json()["month"]["amount_pence"] == 5000
    cleared = await api.post(f"/api/household/commitments/{cid}/overrides", headers=h,
                             json={"month": TXT(NEXT), "kind": "clear"})
    assert cleared.json()["month"]["amount_pence"] == 20000 and not cleared.json()["month"]["overridden"]
    periods = (await api.get("/api/household/periods", headers=h)).json()
    assert TXT(NEXT) in {p["month"] for p in periods}
    again = await api.put(f"/api/household/periods/{TXT(NEXT)}", headers=h)
    assert again.status_code == 200 and again.json()["status"] == "draft"


async def test_personal_and_direct_terms_name_an_active_participant(api, on, world):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    a = (await api.post("/api/household/participants", headers=h, json={"name": "A"})).json()
    other = (await api.post("/api/household/participants",
                            headers=as_(world.two.owner_id, world.two.workspace_id), json={"name": "B"})).json()
    ok = await api.post("/api/household/commitments", headers=h, json={
        "name": "Gym", "start_month": TXT(THIS), "amount_pence": 3000, "due_day": 1,
        "responsibility": "personal", "responsible_participant_id": a["id"],
        "funding": "direct", "payer_participant_id": a["id"]})
    assert ok.status_code == 201, ok.text
    bad = await api.post("/api/household/commitments", headers=h, json={
        "name": "Gym B", "start_month": TXT(THIS), "amount_pence": 3000, "due_day": 1,
        "responsibility": "personal", "responsible_participant_id": other["id"]})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "HH_WORKSPACE_MISMATCH"
    used = await api.delete(f"/api/household/participants/{a['id']}?row_version=1", headers=h)
    assert used.status_code == 409 and used.json()["detail"]["code"] == "HH_IN_USE"


# --- rules the database keeps -------------------------------------------------------

async def test_version_rows_cannot_be_updated(hh_sessions, api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    cid = (await api.post("/api/household/commitments", headers=h, json={
        "name": "Water", "start_month": TXT(THIS), "amount_pence": 4000, "due_day": 3})).json()["id"]
    async with hh_sessions() as session:
        with pytest.raises((DBAPIError, IntegrityError)) as caught:
            await session.execute(update(HouseholdCommitmentVersion)
                                  .where(HouseholdCommitmentVersion.commitment_id == uuid.UUID(cid))
                                  .values(amount_pence=1))
        await session.rollback()
    assert "HH_APPEND_ONLY" in str(caught.value)


async def test_a_commitment_cannot_wrap_another_workspaces_recurring_row(hh_sessions, on):
    rid = await _recurring(hh_sessions, on.two)
    async with hh_sessions() as session:
        with pytest.raises((DBAPIError, IntegrityError)) as caught:
            session.add(HouseholdCommitment(workspace_id=on.one.workspace_id, name="Other", source="securo_recurring",
                                            recurring_transaction_id=rid))
            await session.flush()
        await session.rollback()
    assert "HH_WORKSPACE_MISMATCH" in str(caught.value)


async def test_deleting_the_recurring_row_keeps_the_commitment_and_records_it(api, on, hh_sessions):
    side = on.one
    rid = await _recurring(hh_sessions, side)
    cid = uuid.UUID((await _adopt(api, side, rid)).json()["id"])
    async with hh_sessions() as session:
        await session.execute(delete(RecurringTransaction).where(RecurringTransaction.id == rid))
        await session.commit()
        c = await session.get(HouseholdCommitment, cid)
        events = await session.scalar(select(func.count()).select_from(HouseholdEvent).where(
            HouseholdEvent.entity_id == cid,
            HouseholdEvent.action == "commitment.recurring_removed_with_recurring"))
        versions = await session.scalar(select(func.count()).select_from(HouseholdCommitmentVersion)
                                        .where(HouseholdCommitmentVersion.commitment_id == cid))
    assert c is not None and c.recurring_transaction_id is None
    assert events == 1 and versions >= 1
