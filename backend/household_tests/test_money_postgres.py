"""Wave 4 over HTTP and SQL: income and payroll deductions, pots and the pot
ledger with real Securo transactions, the claim limit under parallel requests,
reversals, and the rules the database keeps. Synthetic data, round amounts."""
from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.app_clock import app_today
from app.household import schedule
from app.household.models import HouseholdEvent, HouseholdPotEntry, HouseholdTxnClaim
from app.models.transaction import Transaction
from household_tests.household_helpers import as_

pytestmark = pytest.mark.asyncio(loop_scope="session")

THIS = schedule.month_start(app_today())
NEXT = schedule.add_months(THIS, 1)
TXT = lambda m: m.strftime("%Y-%m")  # noqa: E731


async def _txn(hh_sessions, side, account_id, amount, kind="debit", description="Synthetic") -> uuid.UUID:
    async with hh_sessions() as session:
        t = Transaction(id=uuid.uuid4(), user_id=side.owner_id, workspace_id=side.workspace_id, account_id=account_id,
                        description=description, amount=Decimal(amount), currency="GBP", date=app_today(),
                        effective_date=app_today(), type=kind, source="manual")
        session.add(t)
        await session.commit()
        return t.id


async def _events(hh_sessions, workspace_id) -> int:
    async with hh_sessions() as session:
        return await session.scalar(select(func.count()).select_from(HouseholdEvent)
                                    .where(HouseholdEvent.workspace_id == workspace_id))


async def _participant(api, side, name="A") -> str:
    r = await api.post("/api/household/participants", headers=as_(side.owner_id, side.workspace_id),
                       json={"name": f"{name} {uuid.uuid4().hex[:4]}"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _pot(api, side, name, **extra) -> dict:
    r = await api.post("/api/household/pots", headers=as_(side.owner_id, side.workspace_id),
                       json={"name": name, "start_month": TXT(THIS), **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def _entry(api, side, pot_id, key=None, **body):
    return await api.post(f"/api/household/pots/{pot_id}/entries", headers=as_(side.owner_id, side.workspace_id, key),
                          json=body)


# --- income ---------------------------------------------------------------------

async def test_income_expected_actual_and_payroll_variance(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    a = await _participant(api, side)
    before = await _events(hh_sessions, side.workspace_id)
    src = (await api.post("/api/household/income", headers=h, json={
        "participant_id": a, "name": "Salary A", "start_month": TXT(THIS), "expected_net_pence": 200000})).json()
    car = (await api.post("/api/household/commitments", headers=h, json={
        "name": "Salary sacrifice car", "start_month": TXT(THIS), "amount_pence": 30000, "due_day": 25})).json()
    r = await api.post(f"/api/household/income/{src['id']}/deductions", headers=h, json={
        "commitment_id": car["id"], "kind": "start", "effective_month": TXT(THIS), "amount_pence": 30000})
    assert r.status_code == 201, r.text
    r = await api.post(f"/api/household/income/{src['id']}/versions", headers=h, json={
        "kind": "change", "effective_month": TXT(NEXT), "expected_net_pence": 210000})
    assert r.status_code == 201
    pay = await _txn(hh_sessions, side, side.account_id, "1980.00", kind="credit", description="Salary A")
    r = await api.post(f"/api/household/income/{src['id']}/actuals", headers=h, json={
        "month": TXT(THIS), "amount_pence": 198000, "deducted_pence": 32000, "transaction_id": str(pay)})
    assert r.status_code == 201, r.text
    month = r.json()["month"]
    assert (month["expected_net_pence"], month["actual_net_pence"]) == (200000, 198000)
    assert month["payroll_variance_pence"] == 2000  # £20 more deducted than expected
    nxt = next(s for s in (await api.get(f"/api/household/income?month={TXT(NEXT)}", headers=h)).json()
               if s["id"] == src["id"])
    assert nxt["month"]["expected_net_pence"] == 210000 and nxt["month"]["actual_net_pence"] is None
    cleared = await api.post(f"/api/household/income/{src['id']}/actuals", headers=h,
                             json={"month": TXT(THIS), "kind": "clear"})
    assert cleared.json()["month"]["actual_net_pence"] is None
    assert await _events(hh_sessions, side.workspace_id) - before == 7  # every write is audited
    debit = await _txn(hh_sessions, side, side.account_id, "5.00")
    bad = await api.post(f"/api/household/income/{src['id']}/actuals", headers=h, json={
        "month": TXT(THIS), "amount_pence": 500, "transaction_id": str(debit)})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "HH_NOT_INCOME"


# --- pots: Ben's example (5.3) over the API -----------------------------------------

async def test_bens_example_over_the_api(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    pot = await _pot(api, side, "Car maintenance", target_pence=50000, monthly_allocation_pence=5000)
    assert (await _entry(api, side, pot["id"], kind="allocation", amount_pence=30000)).status_code == 201
    service = await _txn(hh_sessions, side, side.account2_id, "100.00", description="Car service")
    r = await _entry(api, side, pot["id"], kind="card_spend", amount_pence=10000, card_account_id=str(side.account2_id),
                     transaction_id=str(service))
    assert r.status_code == 201, r.text
    purchase = r.json()["entry"]["id"]
    p = r.json()["pot"]
    assert (p["available_pence"], p["committed_pence"], p["settled_pence"], p["backing_pence"]) == (20000, 10000, 0, 30000)
    repay = await _txn(hh_sessions, side, side.account2_id, "100.00", kind="credit", description="Card repayment")
    r = await _entry(api, side, pot["id"], kind="card_repaid", amount_pence=10000,
                     card_account_id=str(side.account2_id), transaction_id=str(repay), related_entry_id=purchase)
    p = r.json()["pot"]
    assert (p["available_pence"], p["committed_pence"], p["settled_pence"], p["backing_pence"]) == (20000, 0, 10000, 20000)
    assert p["target"]["target_pence"] == 50000
    state = (await api.get("/api/household/money", headers=h)).json()
    assert not [f for f in state["findings"] if f.startswith("POT_COMMITTED_EXCEEDS_CARD")]


# --- the claim limit (3.2, 5.4) ----------------------------------------------------------

async def test_a_split_purchase_cannot_be_claimed_past_its_amount(api, on, hh_sessions):
    side = on.one
    groc, gifts, extra = (await _pot(api, side, "Groceries"))["id"], (await _pot(api, side, "Gifts"))["id"], \
        (await _pot(api, side, "Extra"))["id"]
    t = await _txn(hh_sessions, side, side.account2_id, "120.00", description="Supermarket")
    card = str(side.account2_id)
    assert (await _entry(api, side, groc, kind="card_spend", amount_pence=8000, card_account_id=card,
                         transaction_id=str(t))).status_code == 201
    assert (await _entry(api, side, gifts, kind="card_spend", amount_pence=4000, card_account_id=card,
                         transaction_id=str(t))).status_code == 201
    third = await _entry(api, side, extra, kind="card_spend", amount_pence=1, card_account_id=card,
                         transaction_id=str(t))
    assert third.status_code == 409 and third.json()["detail"]["code"] == "HH_OVER_CLAIMED"


async def test_parallel_claims_on_one_transaction_never_exceed_its_amount(api, on, hh_sessions):
    """Ten simultaneous £30 claims on a £100 purchase: exactly three succeed."""
    side = on.one
    pots = [(await _pot(api, side, f"Parallel {i}"))["id"] for i in range(10)]
    t = await _txn(hh_sessions, side, side.account_id, "100.00", description="Shared purchase")
    answers = await asyncio.gather(*[
        _entry(api, side, pot, kind="debit_spend", amount_pence=3000, transaction_id=str(t)) for pot in pots])
    codes = sorted(r.status_code for r in answers)
    assert codes.count(201) == 3 and codes.count(409) == 7, codes
    async with hh_sessions() as session:
        claimed = await session.scalar(select(HouseholdTxnClaim.claimed_pence)
                                       .where(HouseholdTxnClaim.transaction_id == t))
        total = await session.scalar(select(func.sum(HouseholdPotEntry.amount_pence))
                                     .where(HouseholdPotEntry.transaction_id == t))
    assert claimed == total == 9000


async def test_the_database_backstop_refuses_an_over_claim(hh_sessions, on, api):
    side = on.one
    pot = (await _pot(api, side, "Backstop"))["id"]
    t = await _txn(hh_sessions, side, side.account_id, "10.00")
    async with hh_sessions() as session:
        with pytest.raises((IntegrityError, DBAPIError)) as caught:
            session.add(HouseholdPotEntry(workspace_id=side.workspace_id, pot_id=uuid.UUID(pot), kind="debit_spend",
                                          amount_pence=1001, occurred_on=app_today(), transaction_id=t))
            await session.commit()
        await session.rollback()
    assert "HH_OVER_CLAIMED" in str(caught.value)


# --- reversals, transfers, refunds -------------------------------------------------------

async def test_reversal_gives_the_claim_back_and_cannot_repeat(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    pot = (await _pot(api, side, "Reversals"))["id"]
    await _entry(api, side, pot, kind="allocation", amount_pence=5000)
    t = await _txn(hh_sessions, side, side.account_id, "20.00")
    e = (await _entry(api, side, pot, kind="debit_spend", amount_pence=2000, transaction_id=str(t))).json()["entry"]
    r = await api.post(f"/api/household/pot-entries/{e['id']}/reverse", headers=h, json={"note": "Wrong pot"})
    assert r.status_code == 201 and r.json()["pot"]["available_pence"] == 5000
    again = await api.post(f"/api/household/pot-entries/{e['id']}/reverse", headers=h, json={})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "HH_ALREADY_REVERSED"
    # The claim was given back: the whole £20 can be claimed again.
    assert (await _entry(api, side, pot, kind="debit_spend", amount_pence=2000,
                         transaction_id=str(t))).status_code == 201


async def test_transfer_and_refund_after_repayment(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    a, b = (await _pot(api, side, "From"))["id"], (await _pot(api, side, "To"))["id"]
    await _entry(api, side, a, kind="allocation", amount_pence=10000)
    r = await api.post("/api/household/pots/transfer", headers=h,
                       json={"from_pot_id": a, "to_pot_id": b, "amount_pence": 4000})
    assert r.status_code == 201
    assert (r.json()["from"]["available_pence"], r.json()["to"]["available_pence"]) == (6000, 4000)
    card = str(side.account2_id)
    buy = await _txn(hh_sessions, side, side.account2_id, "40.00")
    purchase = (await _entry(api, side, b, kind="card_spend", amount_pence=4000, card_account_id=card,
                             transaction_id=str(buy))).json()["entry"]["id"]
    pay = await _txn(hh_sessions, side, side.account2_id, "40.00", kind="credit")
    await _entry(api, side, b, kind="card_repaid", amount_pence=4000, card_account_id=card, transaction_id=str(pay),
                 related_entry_id=purchase)
    back = await _txn(hh_sessions, side, side.account2_id, "30.00", kind="credit", description="Refund")
    r = await _entry(api, side, b, kind="refund", amount_pence=3000, card_account_id=card, transaction_id=str(back),
                     related_entry_id=purchase)
    assert (r.json()["pot"]["available_pence"], r.json()["pot"]["committed_pence"]) == (3000, -3000)
    r = await _entry(api, side, b, kind="credit_consumed", amount_pence=3000, card_account_id=card)
    assert (r.json()["pot"]["committed_pence"], r.json()["pot"]["backing_pence"]) == (0, 3000)


async def test_entry_rules(api, on, hh_sessions, world):
    side = on.one
    pot = (await _pot(api, side, "Rules"))["id"]
    no_card = await _entry(api, side, pot, kind="card_spend", amount_pence=100)
    assert no_card.status_code == 422
    not_a_card = await _entry(api, side, pot, kind="card_spend", amount_pence=100,
                              card_account_id=str(side.account_id))
    assert not_a_card.json()["detail"]["code"] == "HH_NOT_A_CARD"
    other_ws = await _txn(hh_sessions, world.two, world.two.account_id, "5.00")
    foreign = await _entry(api, side, pot, kind="debit_spend", amount_pence=100, transaction_id=str(other_ws))
    assert foreign.json()["detail"]["code"] == "HH_WORKSPACE_MISMATCH"


async def test_pot_funded_commitment(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    pot = (await _pot(api, side, "Insurance"))["id"]
    ok = await api.post("/api/household/commitments", headers=h, json={
        "name": "Car insurance", "start_month": TXT(THIS), "amount_pence": 48000, "frequency": "yearly",
        "due_day": 3, "funding": "pot", "funding_pot_id": pot})
    assert ok.status_code == 201 and ok.json()["current"]["funding_pot_id"] == pot
    missing = await api.post("/api/household/commitments", headers=h, json={
        "name": "No pot", "start_month": TXT(THIS), "amount_pence": 100, "due_day": 3, "funding": "pot"})
    assert missing.status_code == 422


# --- rules the database keeps ------------------------------------------------------------

async def test_ledger_rows_cannot_be_updated_and_securo_deletes_still_work(hh_sessions, api, on):
    side = on.one
    pot = (await _pot(api, side, "Ledger rules"))["id"]
    await _entry(api, side, pot, kind="allocation", amount_pence=1000)
    t = await _txn(hh_sessions, side, side.account_id, "5.00")
    e = (await _entry(api, side, pot, kind="debit_spend", amount_pence=500, transaction_id=str(t))).json()["entry"]
    async with hh_sessions() as session:
        with pytest.raises((DBAPIError, IntegrityError)) as caught:
            await session.execute(update(HouseholdPotEntry).where(HouseholdPotEntry.id == uuid.UUID(e["id"]))
                                  .values(amount_pence=1))
        await session.rollback()
    assert "HH_APPEND_ONLY" in str(caught.value)
    # Deleting the Securo transaction removes the entry and its claim, and records it.
    async with hh_sessions() as session:
        await session.execute(delete(Transaction).where(Transaction.id == t))
        await session.commit()
        gone = await session.scalar(select(func.count()).select_from(HouseholdPotEntry)
                                    .where(HouseholdPotEntry.id == uuid.UUID(e["id"])))
        recorded = await session.scalar(select(func.count()).select_from(HouseholdEvent).where(
            HouseholdEvent.entity_id == uuid.UUID(e["id"]), HouseholdEvent.action == "pot_entry.removed_with_transaction"))
    assert gone == 0 and recorded == 1
