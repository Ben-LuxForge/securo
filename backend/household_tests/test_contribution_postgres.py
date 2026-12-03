"""Wave 5 over HTTP: the proposal's base household (6.9) built from stored rows,
calculated by the engine to the penny; a month's own method; the inputs that
come from payroll actuals, pots and personal commitments. Synthetic data."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, update

from app.core.app_clock import app_today
from app.household import schedule
from app.household.models import HouseholdEvent, HouseholdMethodPolicy, HouseholdPeriod
from household_tests.household_helpers import as_

pytestmark = pytest.mark.asyncio(loop_scope="session")

THIS = schedule.month_start(app_today())
NEXT = schedule.add_months(THIS, 1)
TXT = lambda m: m.strftime("%Y-%m")  # noqa: E731


async def _post(api, h, path, body) -> dict:
    r = await api.post(path, headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def _commitment(api, h, name, pence, **extra) -> dict:
    return await _post(api, h, "/api/household/commitments", {
        "name": name, "start_month": TXT(THIS), "amount_pence": pence, "due_day": 25, **extra})


async def _base_household(api, side) -> tuple[dict, str, str]:
    """A: £2,600 net and a £400 car by payroll; B: £2,000. H = £3,000 (rent,
    bills, car). Personal: A £30, B £25."""
    h = as_(side.owner_id, side.workspace_id)
    a = (await _post(api, h, "/api/household/participants", {"name": "A"}))["id"]
    b = (await _post(api, h, "/api/household/participants", {"name": "B"}))["id"]
    src_a = await _post(api, h, "/api/household/income", {
        "participant_id": a, "name": "Salary A", "start_month": TXT(THIS), "expected_net_pence": 260000})
    await _post(api, h, "/api/household/income", {
        "participant_id": b, "name": "Salary B", "start_month": TXT(THIS), "expected_net_pence": 200000})
    await _commitment(api, h, "Rent", 200000)
    await _commitment(api, h, "Bills", 60000)
    car = await _commitment(api, h, "Car", 40000, funding="direct", payer_participant_id=a)
    await _post(api, h, f"/api/household/income/{src_a['id']}/deductions", {
        "commitment_id": car["id"], "kind": "start", "effective_month": TXT(THIS), "amount_pence": 40000})
    await _commitment(api, h, "Gym A", 3000, responsibility="personal", responsible_participant_id=a)
    await _commitment(api, h, "Phone B", 2500, responsibility="personal", responsible_participant_id=b,
                      funding="direct", payer_participant_id=b)
    return src_a, a, b


async def _calc(api, h, month=THIS, funds=0) -> dict:
    r = await api.get(f"/api/household/plan/{TXT(month)}/calculation?funds_pence={funds}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _people(calc) -> dict:
    return {p["name"]: p for p in calc["result"]["people"]}


async def test_v1_from_stored_rows(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    calc = await _calc(api, h)
    p = _people(calc)
    assert calc["policy"] == {"method": "A", "source": "household", "shares": calc["policy"]["shares"],
                              "fixed": {}, "personal_in_basis": False}
    assert sorted(calc["policy"]["shares"].values()) == [4500, 5500]  # G3 default, first added gets 55
    inputs = {x["name"]: x for x in calc["inputs"]["people"]}
    assert (inputs["A"]["basis_pence"], inputs["A"]["direct_pence"], inputs["A"]["personal_pence"]) == (300000, 40000, 3000)
    assert (inputs["B"]["basis_pence"], inputs["B"]["direct_pence"], inputs["B"]["personal_pence"]) == (200000, 0, 2500)
    assert calc["inputs"]["household_requirement_pence"] == 300000
    assert (p["A"]["responsibility"], p["B"]["responsibility"]) == (165000, 135000)
    assert (p["A"]["remaining"], p["B"]["remaining"]) == (125000, 135000)
    assert calc["result"]["pool_requirement"] == 260000
    assert all(calc["result"]["checks"].values()) and not calc["result"]["blocked"]
    # The calculation reads only: it opens no month.
    assert (await api.get("/api/household/periods", headers=h)).json() == []


async def test_v3_funds_and_the_unallocated_check(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    calc = await _calc(api, h, funds=25000)
    p = _people(calc)
    assert (p["A"]["responsibility"], p["B"]["responsibility"]) == (151250, 123750)
    # No household cash is recorded, so designating £250 is more than there is.
    codes = {e["code"] for e in calc["result"]["exceptions"]}
    assert "FUNDS_EXCEED_UNALLOCATED" in codes and calc["result"]["blocked"]
    bad = await api.get(f"/api/household/plan/{TXT(THIS)}/calculation?funds_pence=-1", headers=h)
    assert bad.status_code == 422


async def test_a_months_own_method_and_clearing_it(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    _, a, b = await _base_household(api, side)
    path = f"/api/household/plan/{TXT(THIS)}/method"
    body = {"method": "E", "params": {"fixed": {a: 150000, b: 100000}}}
    first = await api.put(path, headers=as_(side.owner_id, side.workspace_id, "k-method-1"), json=body)
    assert first.status_code == 201, first.text
    again = await api.put(path, headers=as_(side.owner_id, side.workspace_id, "k-method-1"), json=body)
    assert again.json() == first.json()  # replayed, not written twice
    calc = await _calc(api, h)
    p = _people(calc)
    assert calc["policy"]["method"] == "E" and calc["policy"]["source"] == "month"
    assert calc["result"]["difference"] == 50000 and calc["result"]["blocked"]  # V7
    assert (p["A"]["remaining"], p["B"]["remaining"]) == (110000, 100000)
    # Next month is not affected.
    assert (await _calc(api, h, NEXT))["policy"]["method"] == "A"
    cleared = await api.put(path, headers=h, json={"kind": "clear"})
    assert cleared.status_code == 201 and cleared.json()["policy"]["revision"] == 2
    assert (await _calc(api, h))["policy"]["source"] == "household"
    async with hh_sessions() as session:
        rows = await session.scalar(select(func.count()).select_from(HouseholdMethodPolicy)
                                    .where(HouseholdMethodPolicy.workspace_id == side.workspace_id))
        events = (await session.scalars(select(HouseholdEvent.action).where(
            HouseholdEvent.workspace_id == side.workspace_id, HouseholdEvent.action.like("period.method_%")))).all()
    assert rows == 2 and sorted(events) == ["period.method_clear", "period.method_set"]


async def test_policies_the_engine_cannot_use_are_refused(api, on, hh_sessions):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    _, a, b = await _base_household(api, side)
    path = f"/api/household/plan/{TXT(THIS)}/method"
    for body in ({"method": "A", "params": {"shares": {a: 5000, b: 4000}}},
                 {"method": "E", "params": {"fixed": {a: 100}}},
                 {"method": "A", "params": {"shares": {str(uuid.uuid4()): 10000}}},
                 {"kind": "set"}):
        r = await api.put(path, headers=h, json=body)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "HH_POLICY", (body, r.text)
    # An approved month is changed only through a revision.
    assert (await api.put(f"/api/household/periods/{TXT(THIS)}", headers=h)).status_code == 201
    async with hh_sessions() as session:
        await session.execute(update(HouseholdPeriod).where(HouseholdPeriod.workspace_id == side.workspace_id)
                              .values(status="approved"))
        await session.commit()
    locked = await api.put(path, headers=h, json={"method": "B"})
    assert locked.status_code == 409 and locked.json()["detail"]["code"] == "HH_PERIOD_LOCKED"


async def test_the_g4_setting_and_method_c(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _base_household(api, side)
    path = f"/api/household/plan/{TXT(THIS)}/method"
    assert (await api.put(path, headers=h, json={"method": "C"})).status_code == 201
    default = _people(await _calc(api, h))
    # C: A 300,000 - (500,000 - 300,000) / 2 = 200,000; B 100,000.
    assert (default["A"]["responsibility"], default["B"]["responsibility"]) == (200000, 100000)
    got = (await api.get("/api/household/settings", headers=h)).json()
    r = await api.put("/api/household/settings", headers=h,
                      json={"row_version": got["row_version"], "personal_in_basis": True})
    assert r.status_code == 200 and r.json()["personal_in_basis"] is True
    alt = _people(await _calc(api, h))
    # B - P: A 297,000, B 197,500; spare 194,500; A 297,000 - 97,250 = 199,750.
    assert (alt["A"]["responsibility"], alt["B"]["responsibility"]) == (199750, 100250)


async def test_payroll_actual_pots_and_pot_funded_spending(api, on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    src_a, a, _ = await _base_household(api, side)
    # A's payslip: £2,590 net and £410 deducted (V5's figures, recorded before approval).
    await _post(api, h, f"/api/household/income/{src_a['id']}/actuals",
                {"month": TXT(THIS), "amount_pence": 259000, "deducted_pence": 41000})
    pot = await _post(api, h, "/api/household/pots", {"name": "Holidays", "start_month": TXT(THIS),
                                                      "monthly_allocation_pence": 10000})
    await _commitment(api, h, "Insurance from pot", 5000, funding="pot", funding_pot_id=pot["id"])
    calc = await _calc(api, h)
    inputs = {x["name"]: x for x in calc["inputs"]["people"]}
    assert (inputs["A"]["basis_pence"], inputs["A"]["direct_pence"], inputs["A"]["payroll_pence"]) == (300000, 41000, 41000)
    assert calc["inputs"]["payroll_variances"][0]["variance_pence"] == 1000
    # H: £3,010 (the car costs what payroll took, V5) plus the £100 pot allocation;
    # the pot-funded bill is paid from the pot.
    assert calc["inputs"]["household_requirement_pence"] == 311000
    names = [line["name"] for line in calc["inputs"]["lines"]]
    assert "Holidays" in names and "Insurance from pot" not in names
    assert all(calc["result"]["checks"].values())


async def test_no_contributors_and_other_workspaces(api, on):
    one, two = on.one, on.two
    r = await api.get(f"/api/household/plan/{TXT(THIS)}/calculation", headers=as_(one.owner_id, one.workspace_id))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "HH_NO_CONTRIBUTORS"
    await _base_household(api, one)
    # Workspace two sees none of workspace one's people or money.
    r = await api.get(f"/api/household/plan/{TXT(THIS)}/calculation", headers=as_(two.owner_id, two.workspace_id))
    assert r.status_code == 422
