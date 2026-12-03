"""Wave 7 over HTTP and SQL: a card and a loan with their terms and opening
balances, statements and calibration (with real spending on the linked
account), labelled forecasts that are never stored, and the rules the database
keeps. Synthetic data, round amounts."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError

from app.household.models import HouseholdDebtBucket, HouseholdDebtTermsVersion
from app.models.transaction import Transaction
from household_tests.household_helpers import as_

pytestmark = pytest.mark.asyncio(loop_scope="session")

TERMS = {"effective_from": "2025-01-01", "kind": "start", "accrual": "daily_365",
         "rates": {"purchase": {"rate": "24.9"}, "cash": {"rate": "29.9"}}}


async def _card(api, h, side, **extra) -> dict:
    r = await api.post("/api/household/debts", headers=h, json={
        "name": "Card A", "kind": "card", "account_id": str(side.account2_id), "terms": TERMS,
        "opened_on": "2025-01-01", "buckets": [{"kind": "purchase", "balance_pence": 70000}], **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def _statement(api, h, debt_id, **body):
    return await api.post(f"/api/household/debts/{debt_id}/statements", headers=h, json=body)


async def _txn_count(hh_sessions, workspace_id) -> int:
    async with hh_sessions() as session:
        return await session.scalar(select(func.count()).select_from(Transaction)
                                    .where(Transaction.workspace_id == workspace_id))


async def test_card_forecast_is_an_estimate_and_never_stored(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    card = await _card(api, h, side)
    assert card["method_label"] == "Estimate: daily, 365 days, at statement"
    before = await _txn_count(hh_sessions, side.workspace_id)
    r = await api.get(f"/api/household/debts/{card['id']}/forecast?payment_pence=10000", headers=h)
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["estimate"] is True and f["label"].startswith("Estimate:")
    assert all(c["label"] == f["label"] for c in f["cycles"]) and f["cleared_on"]
    assert f["cycles"][0]["opening_pence"] == 70000 and f["charged"] == []
    assert await _txn_count(hh_sessions, side.workspace_id) == before  # 7.5: never written as transactions
    again = (await api.get(f"/api/household/debts/{card['id']}/forecast?payment_pence=10000", headers=h)).json()
    assert again == f  # worked out on read, the same each time


async def test_statements_calibrate_against_the_terms(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    card = await _card(api, h, side)
    first = await _statement(api, h, card["id"], statement_date="2025-01-01", balance_pence=70000)
    assert first.status_code == 201 and first.json()["calibration"] is None  # nothing to compare yet
    # HH-I1: 28 days, no payments, £13.37 charged.
    r = await _statement(api, h, card["id"], statement_date="2025-01-29", balance_pence=71337,
                         interest_charged_pence=1337, minimum_due_pence=2037)
    cal = r.json()["calibration"]
    assert (cal["estimated_pence"], cal["difference_pence"], cal["check_settings"]) == (1337, 0, False)
    assert cal["charged_label"] == "Charged" and cal["estimated_label"].startswith("Estimate")
    # Switch to rate / 12: the next statement's charge no longer matches, and it says so.
    t = await api.post(f"/api/household/debts/{card['id']}/terms", headers=h, json={
        **TERMS, "effective_from": "2025-02-01", "kind": "change", "accrual": "monthly_nominal"})
    assert t.status_code == 201, t.text
    r = await _statement(api, h, card["id"], statement_date="2025-02-26", balance_pence=72727,
                         interest_charged_pence=1390)
    cal = r.json()["calibration"]
    assert cal["check_settings"] and cal["message"]
    assert r.json()["debt"]["terms"]["accrual"] == "monthly_nominal"  # suggested, never changed by itself
    # Charged figures are listed as charged, beside the forecast, never added into it.
    f = (await api.get(f"/api/household/debts/{card['id']}/forecast", headers=h)).json()
    assert [s["label"] for s in f["charged"]] == ["Charged"] * 3 and f["cycles"][0]["opening_pence"] == 72727


async def test_calibration_counts_spending_on_the_linked_card(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    card = await _card(api, h, side)
    async with hh_sessions() as session:
        session.add(Transaction(id=uuid.uuid4(), user_id=side.owner_id, workspace_id=side.workspace_id,
                                account_id=side.account2_id, description="Synthetic shop", amount=Decimal("100.00"),
                                currency="GBP", date=date(2025, 1, 15), effective_date=date(2025, 1, 15),
                                type="debit", source="manual"))
        await session.commit()
    await _statement(api, h, card["id"], statement_date="2025-01-01", balance_pence=70000)
    r = await _statement(api, h, card["id"], statement_date="2025-01-29", balance_pence=81439,
                         interest_charged_pence=1439)
    exact = (Decimal(70000) * 28 + Decimal(10000) * 15) * Decimal("0.249") / 365  # £100 from 15 January
    assert r.json()["calibration"]["estimated_pence"] == int(exact.quantize(Decimal(1))) == 1439


async def test_statement_buckets_and_a_promo(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    card = await _card(api, h, side)
    bad = await _statement(api, h, card["id"], statement_date="2025-02-01", balance_pence=90000,
                           buckets=[{"kind": "purchase", "balance_pence": 70000}])
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "HH_DEBT_BUCKETS"
    no_rate = await _statement(api, h, card["id"], statement_date="2025-02-01", balance_pence=90000,
                               buckets=[{"kind": "purchase", "balance_pence": 70000},
                                        {"kind": "balance_transfer", "balance_pence": 20000}])
    assert no_rate.status_code == 422 and no_rate.json()["detail"]["code"] == "HH_DEBT_TERMS"
    ok = await _statement(api, h, card["id"], statement_date="2025-02-01", balance_pence=90000,
                          buckets=[{"kind": "purchase", "balance_pence": 70000},
                                   {"kind": "cash", "balance_pence": 20000}])
    assert ok.status_code == 201
    debt = ok.json()["debt"]
    assert sorted((b["kind"], b["opening_pence"]) for b in debt["buckets"]) == [("cash", 20000), ("purchase", 70000)]
    f = (await api.get(f"/api/household/debts/{card['id']}/forecast?months=2&payment_pence=30000", headers=h)).json()
    assert set(f["cycles"][0]["interest_by_bucket"]) == {"cash", "purchase"}


async def test_loan_forecast_from_its_term(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    r = await api.post("/api/household/debts", headers=h, json={
        "name": "Car loan", "kind": "loan", "opened_on": "2025-01-01",
        "terms": {"effective_from": "2025-01-01", "accrual": "monthly_effective", "loan_term_months": 36,
                  "rates": {"purchase": {"rate": "6.9"}}},
        "buckets": [{"kind": "purchase", "balance_pence": 1000000}]})
    assert r.status_code == 201, r.text
    f = (await api.get(f"/api/household/debts/{r.json()['id']}/forecast", headers=h)).json()
    assert f["cycles"][0]["payment_pence"] == 30736  # 7.3: £307.36 with the effective monthly rate
    assert len(f["cycles"]) == 36 and f["label"] == "Estimate: monthly, effective rate"


async def test_debt_rules_in_the_database(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    card = await _card(api, h, side)
    other = await api.post("/api/household/debts", headers=h, json={
        "name": "Wrong card", "account_id": str(on.two.account_id), "terms": TERMS, "opened_on": "2025-01-01",
        "buckets": [{"kind": "purchase", "balance_pence": 1}]})
    assert other.status_code == 422 and other.json()["detail"]["code"] == "HH_WORKSPACE_MISMATCH"
    two = as_(on.two.owner_id, on.two.workspace_id)
    assert (await api.get(f"/api/household/debts/{card['id']}", headers=two)).status_code == 404
    stale = await api.patch(f"/api/household/debts/{card['id']}", headers=h, json={"row_version": 9, "name": "X"})
    assert stale.status_code == 409
    renamed = await api.patch(f"/api/household/debts/{card['id']}", headers=h, json={"row_version": 1, "name": "Card B"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Card B"
    async with hh_sessions() as session:
        with pytest.raises(DBAPIError, match="HH_APPEND_ONLY"):
            await session.execute(update(HouseholdDebtTermsVersion).where(
                HouseholdDebtTermsVersion.workspace_id == side.workspace_id).values(accrual="monthly_nominal"))
        await session.rollback()
        with pytest.raises(DBAPIError, match="HH_APPEND_ONLY"):
            await session.execute(update(HouseholdDebtBucket).where(
                HouseholdDebtBucket.workspace_id == side.workspace_id).values(opening_pence=1))
        await session.rollback()
        await session.execute(update(HouseholdDebtBucket).where(
            HouseholdDebtBucket.workspace_id == side.workspace_id).values(row_version=2))  # allowed (8.4)
        await session.rollback()
