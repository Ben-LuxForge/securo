"""Wave 9 load test: five years of synthetic months, through the API.

One household of three people with wages, payroll, a dozen commitments
(monthly, quarterly, yearly, personal, direct, from a pot), a pot and a card.
Sixty months, each opened, wages confirmed, approved against the figures
shown, transfers recorded and closed, with a card statement each month. At
the end every closed month still recalculates to what was frozen and the
integrity checks find nothing.

Every request is timed. HOUSEHOLD_LOAD_REPORT names a file to write the
timings to. HOUSEHOLD_KEEP_DB keeps the database for the restore drill.
"""
from __future__ import annotations

import json
import os
import time
from statistics import quantiles

import pytest

from app.core.app_clock import app_today
from app.household import integrity, schedule
from household_tests.household_helpers import as_
from household_tests.test_contribution_postgres import _post
from household_tests.test_planner_postgres import _txn

pytestmark = pytest.mark.asyncio(loop_scope="session")

MONTHS = 60
TXT = lambda m: m.strftime("%Y-%m")  # noqa: E731
LIMITS = {"plan": 2.0, "approve": 3.0, "close": 3.0, "settle": 1.0}  # seconds, at the 95th percentile


class Timer:
    def __init__(self) -> None:
        self.samples: dict[str, list[float]] = {}

    async def __call__(self, name: str, call):
        start = time.perf_counter()
        result = await call
        self.samples.setdefault(name, []).append(time.perf_counter() - start)
        return result

    def p95(self, name: str) -> float:
        values = sorted(self.samples[name])
        return quantiles(values, n=20)[-1] if len(values) > 1 else values[0]


async def _household(api, side, start) -> dict:
    h = as_(side.owner_id, side.workspace_id)
    first = TXT(start)
    people = {n: (await _post(api, h, "/api/household/participants", {"name": n}))["id"] for n in "ABC"}
    got = (await api.get("/api/household/settings", headers=h)).json()
    r = await api.put("/api/household/settings", headers=h,
                      json={"row_version": got["row_version"], "default_method": "B"})  # split by income
    assert r.status_code == 200, r.text
    wage = {}
    for name, net in (("A", 260000), ("B", 200000), ("C", 90000)):
        wage[name] = await _post(api, h, "/api/household/income", {
            "participant_id": people[name], "name": f"Wage {name}", "start_month": first, "expected_net_pence": net})
    pot = await _post(api, h, "/api/household/pots", {"name": "Holidays", "start_month": first,
                                                      "monthly_allocation_pence": 15000})

    async def bill(name, pence, **extra):
        return await _post(api, h, "/api/household/commitments", {
            "name": name, "start_month": first, "amount_pence": pence, "due_day": 5, **extra})

    for name, pence in (("Rent", 180000), ("Council tax", 21000), ("Energy", 14000), ("Water", 4500),
                        ("Broadband", 3500), ("Food", 60000)):
        await bill(name, pence)
    await bill("Car insurance", 48000, frequency="yearly", anchor_date=f"{first}-05")
    await bill("Boiler service", 9000, frequency="quarterly", anchor_date=f"{first}-05")
    await bill("Streaming", 1800, funding="direct", payer_participant_id=people["B"])
    await bill("Gym A", 3000, responsibility="personal", responsible_participant_id=people["A"])
    await bill("Phone C", 1500, responsibility="personal", responsible_participant_id=people["C"],
               funding="direct", payer_participant_id=people["C"])
    await bill("Travel insurance", 2500, funding="pot", funding_pot_id=pot["id"])
    car = await bill("Car lease", 40000, funding="direct", payer_participant_id=people["A"])
    await _post(api, h, f"/api/household/income/{wage['A']['id']}/deductions", {
        "commitment_id": car["id"], "kind": "start", "effective_month": first, "amount_pence": 40000})
    card = await _post(api, h, "/api/household/debts", {
        "name": "Card A", "kind": "card", "opened_on": f"{first}-01",
        "terms": {"effective_from": f"{first}-01", "rates": {"purchase": {"rate": "24.9"}}},
        "buckets": [{"kind": "purchase", "balance_pence": 150000}]})
    return {"h": h, "people": people, "wage": wage, "card": card}


async def test_five_years_of_months(api, on, hh_sessions):
    side = on.one
    last = schedule.month_start(app_today())
    start = schedule.add_months(last, -(MONTHS - 1))
    hh = await _household(api, side, start)
    h, timer = hh["h"], Timer()
    balance = 150000
    for i in range(MONTHS):
        month = schedule.add_months(start, i)
        m = TXT(month)
        assert (await api.put(f"/api/household/periods/{m}", headers=h)).status_code in (200, 201)
        # Wages: A's pay moves a little each month; one payslip in twelve has a different deduction.
        await _post(api, h, f"/api/household/income/{hh['wage']['A']['id']}/actuals",
                    {"month": m, "amount_pence": 260000 + (i % 7) * 500,
                     **({"deducted_pence": 41000} if i % 12 == 5 else {})})
        r = await timer("plan", api.get(f"/api/household/plan/{m}", headers=h))
        assert r.status_code == 200, r.text
        plan = r.json()
        assert all(plan["calculation"]["result"]["checks"].values())
        r = await timer("approve", api.post(f"/api/household/plan/{m}/approve", headers=h,
                                            json={"inputs_hash": plan["inputs_hash"]}))
        assert r.status_code == 201, r.text
        for person in r.json()["people"]:
            due = person["outstanding"]["transfer_pence"]
            if due > 0:
                t = await _txn(hh_sessions, side, f"{due / 100:.2f}")
                await timer("settle", api.post(f"/api/household/plan/{m}/settlements", headers=h, json={
                    "transaction_id": t, "kind": "transfer", "participant_id": person["id"], "amount_pence": due}))
        interest = balance * 249 // 120000  # a round synthetic charge, not a rule
        balance = balance + interest - 10000 if balance > 10000 else 0
        await _post(api, h, f"/api/household/debts/{hh['card']['id']}/statements", {
            "statement_date": f"{m}-01", "balance_pence": balance, "interest_charged_pence": interest})
        r = await timer("close", api.post(f"/api/household/plan/{m}/close", headers=h, json={}))
        assert r.status_code == 200, r.text
        # Everything was recorded before approval and the transfers matched it: nothing carries over.
        carried = {p["name"]: p["current"]["carry_forward_out_pence"] for p in r.json()["people"]}
        assert carried == {"A": 0, "B": 0, "C": 0}, (m, carried)

    async with hh_sessions() as session:
        findings = await integrity.check_workspace(session, side.workspace_id, deep=True)
    assert findings == [], integrity.as_json(findings)
    report = {name: {"count": len(v), "p95_s": round(timer.p95(name), 3), "max_s": round(max(v), 3),
                     "total_s": round(sum(v), 2)} for name, v in timer.samples.items()}
    if path := os.environ.get("HOUSEHOLD_LOAD_REPORT"):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"months": MONTHS, "requests": report}, f, indent=2)
    for name, limit in LIMITS.items():
        assert timer.p95(name) < limit, (name, report[name])
