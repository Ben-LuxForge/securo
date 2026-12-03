"""Calculate a month's contributions from what is stored (Wave 5, proposal section 6).

This module only gathers the engine's inputs from the household tables and
hands them to app/household/engine.py, which does all the arithmetic. It reads
and never writes, except `set_method_policy`, which records a month's own
method (G3) as an append-only row with an hh_event.

Where each input comes from (6.1):
- people: active participants in the order they were added (then id).
- B: included income for the month (the recorded actual, else the expected
  amount in force) plus payroll deductions that pay household commitments.
  A recorded actual deduction replaces the expected total for its source
  before approval (6.4).
- E: income from sources not included in the basis.
- P: personal commitments the person is responsible for.
- H: household commitments due this month (overrides applied) that are not
  paid from a pot, plus each pot's planned monthly allocation.
- X: the person's payroll deductions for household commitments, and household
  commitments they pay directly from their own accounts.
- K, Q: transfers into the pool and personal costs the pool paid, from this
  month's settlements. CF: what the previous month's close carried forward.
- F: the funds the caller designates; checked against unallocated cash.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.household import engine, schedule
from app.household.commitments import _open_period, month_text, parse_month, to_terms
from app.household.errors import hh_error
from app.household.models import (
    HouseholdCommitment,
    HouseholdCommitmentOverride,
    HouseholdCommitmentVersion,
    HouseholdDeductionVersion,
    HouseholdIncomeActual,
    HouseholdIncomeSource,
    HouseholdIncomeVersion,
    HouseholdMethodPolicy,
    HouseholdParticipant,
    HouseholdPlanLine,
    HouseholdPlanRevision,
    HouseholdPeriod,
    HouseholdPot,
    HouseholdPotTargetVersion,
    HouseholdSettings,
    HouseholdSettlement,
)
from app.household.money import in_force, money_state
from app.household.services import WriteMeta, record_event

DEFAULT_TWO_PERSON_SHARES = (5500, 4500)  # G3: 55/45 for a two-person household


# --- policy ------------------------------------------------------------------------

def _int_map(value: Any, ids: list[str], what: str) -> dict[str, int]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise hh_error(422, "HH_POLICY", f"{what} must be an object keyed by participant id.")
    out: dict[str, int] = {}
    for key, amount in value.items():
        if key not in ids:
            raise hh_error(422, "HH_POLICY", f"{what} names someone who is not a contributor this month.")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise hh_error(422, "HH_POLICY", f"{what} must be whole, non-negative numbers.")
        out[key] = amount
    return out


def equal_shares(ids: list[str]) -> dict[str, int]:
    """10000 basis points shared as evenly as whole points allow, extra to the earliest."""
    if len(ids) == 2:
        return dict(zip(ids, DEFAULT_TWO_PERSON_SHARES))
    points = engine.largest_remainder([engine.Fraction(10000, len(ids))] * len(ids), 10000)
    return dict(zip(ids, points))


def build_policy(method: str, params: dict[str, Any], personal_in_basis: bool, ids: list[str]) -> engine.Policy:
    """Engine policy from stored params. Settings written before Wave 5 held method A's
    shares directly ({id: points}); later ones use {"shares": {...}, "fixed": {...}}."""
    params = params or {}
    if "shares" in params or "fixed" in params:
        shares = _int_map(params.get("shares"), ids, "shares")
        fixed = _int_map(params.get("fixed"), ids, "fixed")
    else:
        shares, fixed = _int_map(params, ids, "shares"), {}
    if method in ("A", "D") and ids and not shares:
        shares = equal_shares(ids) if method == "A" else dict(zip(ids, engine.largest_remainder(
            [engine.Fraction(10000, len(ids))] * len(ids), 10000)))
    return engine.Policy(method=method, shares=shares, fixed=fixed, personal_in_basis=personal_in_basis)


async def _latest_policy_row(session: AsyncSession, workspace_id: uuid.UUID, period_id: Optional[uuid.UUID]
                             ) -> Optional[HouseholdMethodPolicy]:
    if period_id is None:
        return None
    row = await session.scalar(select(HouseholdMethodPolicy).where(
        HouseholdMethodPolicy.workspace_id == workspace_id, HouseholdMethodPolicy.period_id == period_id)
        .order_by(HouseholdMethodPolicy.revision.desc()).limit(1))
    return row if row is not None and row.kind == "set" else None


async def policy_for(session: AsyncSession, workspace_id: uuid.UUID, period_id: Optional[uuid.UUID],
                     ids: list[str]) -> tuple[engine.Policy, str]:
    settings = await session.scalar(select(HouseholdSettings).where(HouseholdSettings.workspace_id == workspace_id))
    default_method = settings.default_method if settings else "A"
    default_params = settings.default_method_params if settings else {}
    default_pib = bool(settings.personal_in_basis) if settings else False
    row = await _latest_policy_row(session, workspace_id, period_id)
    if row is None or row.method is None:
        return build_policy(default_method, default_params, default_pib, ids), "household"
    pib = default_pib if row.personal_in_basis is None else row.personal_in_basis
    return build_policy(row.method, row.params, pib, ids), "month"


# --- gathering the inputs ---------------------------------------------------------------

def _all(rows) -> dict[uuid.UUID, list]:
    out: dict[uuid.UUID, list] = {}
    for key, row in rows:
        out.setdefault(key, []).append(row)
    return out


async def gather(session: AsyncSession, workspace_id: uuid.UUID, month: date,
                 period_id: Optional[uuid.UUID]) -> dict[str, Any]:
    """Every figure the engine needs for `month`, with the lines behind H."""
    ws = workspace_id
    participants = list((await session.scalars(select(HouseholdParticipant).where(
        HouseholdParticipant.workspace_id == ws, HouseholdParticipant.archived_at.is_(None))
        .order_by(HouseholdParticipant.created_at, HouseholdParticipant.id))).all())
    ids = [str(p.id) for p in participants]
    figures: dict[str, dict[str, Any]] = {pid: {"basis": None, "excluded": 0, "personal": 0, "direct": 0, "payroll": 0,
                                                "transferred": 0, "pool_paid_personal": 0, "carry_forward": 0}
                                          for pid in ids}

    # Commitments due this month.
    commitments = list((await session.scalars(select(HouseholdCommitment).where(
        HouseholdCommitment.workspace_id == ws, HouseholdCommitment.archived_at.is_(None))
        .order_by(HouseholdCommitment.sort_order, HouseholdCommitment.created_at, HouseholdCommitment.id))).all())
    versions = _all((r.commitment_id, r) for r in (await session.scalars(select(HouseholdCommitmentVersion).where(
        HouseholdCommitmentVersion.workspace_id == ws)
        .order_by(HouseholdCommitmentVersion.effective_from, HouseholdCommitmentVersion.revision))).all())
    overrides = _all((r.commitment_id, r) for r in (await session.scalars(select(HouseholdCommitmentOverride).where(
        HouseholdCommitmentOverride.workspace_id == ws, HouseholdCommitmentOverride.period_id == period_id))).all()
    ) if period_id else {}
    plans: dict[uuid.UUID, schedule.MonthPlan] = {}
    for c in commitments:
        timeline = schedule.resolve(to_terms(r) for r in versions.get(c.id, []))
        override = schedule.latest_override(schedule.Override(revision=o.revision, kind=o.kind,
                                                              amount_pence=o.amount_pence)
                                            for o in overrides.get(c.id, []))
        plans[c.id] = schedule.plan_month(timeline, month, override)

    def household(cid: uuid.UUID) -> bool:
        plan = plans.get(cid)
        return plan is not None and plan.terms is not None and plan.terms.responsibility == "household"

    # Income and payroll deductions.
    sources = list((await session.scalars(select(HouseholdIncomeSource).where(
        HouseholdIncomeSource.workspace_id == ws))).all())
    income_versions = _all((r.source_id, r) for r in (await session.scalars(select(HouseholdIncomeVersion).where(
        HouseholdIncomeVersion.workspace_id == ws))).all())
    deductions = _all((r.source_id, r) for r in (await session.scalars(select(HouseholdDeductionVersion).where(
        HouseholdDeductionVersion.workspace_id == ws))).all())
    actuals = _all((r.source_id, r) for r in (await session.scalars(select(HouseholdIncomeActual).where(
        HouseholdIncomeActual.workspace_id == ws, HouseholdIncomeActual.period_id == period_id))).all()
    ) if period_id else {}
    # Household commitments paid by payroll, at what payroll takes for them (6.4, V5).
    covered: dict[uuid.UUID, int] = {}
    variances: list[dict[str, Any]] = []
    for src in sources:
        pid = str(src.participant_id)
        if pid not in figures:
            continue
        mine = sorted(actuals.get(src.id, []), key=lambda a: a.revision)
        actual = mine[-1] if mine and mine[-1].kind == "actual" else None
        expected = in_force(income_versions.get(src.id, []), month)
        net = actual.amount_pence if actual else (expected.expected_net_pence if expected else None)
        by_commitment = _all((d.commitment_id, d) for d in deductions.get(src.id, []))
        expected_household = expected_other = 0
        mine_covered: list[uuid.UUID] = []
        for cid, rows in by_commitment.items():
            row = in_force(rows, month)
            if row is None:
                continue
            if household(cid):
                expected_household += int(row.amount_pence)
                covered[cid] = covered.get(cid, 0) + int(row.amount_pence)
                mine_covered.append(cid)
            else:
                expected_other += int(row.amount_pence)
        payroll = expected_household
        if actual is not None and actual.deducted_pence is not None:
            # 6.4: before approval the deduction actually taken replaces the expected one.
            variance = actual.deducted_pence - (expected_household + expected_other)
            if variance:
                variances.append({"source_id": str(src.id), "participant_id": pid, "variance_pence": variance})
            payroll = max(expected_household + variance, 0)
            if mine_covered:  # the difference is what the first household deduction really cost
                covered[mine_covered[0]] = max(covered[mine_covered[0]] + payroll - expected_household, 0)
        f = figures[pid]
        if src.included:
            if net is not None or payroll:
                f["basis"] = (f["basis"] or 0) + (net or 0) + payroll
        else:
            f["excluded"] += net or 0
            if payroll:
                f["basis"] = (f["basis"] or 0) + payroll
        f["payroll"] += payroll
        f["direct"] += payroll

    # H, P and the direct payments.
    lines: list[dict[str, Any]] = []
    h = 0
    for c in commitments:
        plan = plans[c.id]
        if plan.terms is None or plan.amount_pence <= 0:
            continue
        terms = plan.terms
        if terms.responsibility == "personal":
            if terms.responsible_participant_id in figures:
                figures[terms.responsible_participant_id]["personal"] += plan.amount_pence
            continue
        if terms.funding == "pot":
            continue  # paid from the pot's backing (section 5), never from the requirement
        amount = covered.get(c.id, plan.amount_pence)
        h += amount
        paid_by = None
        if c.id in covered:
            paid_by = "payroll"
        elif terms.funding == "direct" and terms.payer_participant_id in figures:
            figures[terms.payer_participant_id]["direct"] += plan.amount_pence
            paid_by = terms.payer_participant_id
        lines.append({"kind": "commitment", "id": str(c.id), "name": c.name, "amount_pence": amount,
                      "funding": terms.funding, "paid_directly_by": paid_by})
    pots = list((await session.scalars(select(HouseholdPot).where(
        HouseholdPot.workspace_id == ws, HouseholdPot.archived_at.is_(None))
        .order_by(HouseholdPot.sort_order, HouseholdPot.created_at, HouseholdPot.id))).all())
    targets = _all((r.pot_id, r) for r in (await session.scalars(select(HouseholdPotTargetVersion).where(
        HouseholdPotTargetVersion.workspace_id == ws))).all())
    for pot in pots:
        target = in_force(targets.get(pot.id, []), month)
        if target is not None and target.monthly_allocation_pence > 0:
            h += int(target.monthly_allocation_pence)
            lines.append({"kind": "pot_allocation", "id": str(pot.id), "name": pot.name,
                          "amount_pence": int(target.monthly_allocation_pence), "funding": "pool",
                          "paid_directly_by": None})

    # Settlements recorded for this month (K, Q) and last month's carry-forward (CF).
    if period_id is not None:
        for row in (await session.scalars(select(HouseholdSettlement).where(
                HouseholdSettlement.workspace_id == ws, HouseholdSettlement.period_id == period_id,
                HouseholdSettlement.kind.in_(("transfer", "pool_paid_personal"))))).all():
            pid = str(row.participant_id)
            if pid in figures:
                key = "transferred" if row.kind == "transfer" else "pool_paid_personal"
                figures[pid][key] += int(row.amount_pence)
    previous = await session.scalar(select(HouseholdPlanRevision).join(
        HouseholdPeriod, (HouseholdPeriod.id == HouseholdPlanRevision.period_id)
        & (HouseholdPeriod.workspace_id == HouseholdPlanRevision.workspace_id))
        .where(HouseholdPlanRevision.workspace_id == ws, HouseholdPlanRevision.kind == "closing",
               HouseholdPeriod.month == schedule.add_months(month, -1)))
    if previous is not None:
        for line in (await session.scalars(select(HouseholdPlanLine).where(
                HouseholdPlanLine.workspace_id == ws, HouseholdPlanLine.plan_revision_id == previous.id))).all():
            pid = str(line.participant_id)
            if pid in figures and line.carry_forward_out_pence:
                figures[pid]["carry_forward"] += int(line.carry_forward_out_pence)
    return {"participants": participants, "ids": ids, "figures": figures, "h": h, "lines": lines,
            "payroll_variances": variances}


# --- the calculation ------------------------------------------------------------------

@dataclass(frozen=True)
class Computed:
    period: Optional[HouseholdPeriod]
    policy: engine.Policy
    inputs: engine.Inputs
    result: engine.Result
    view: dict[str, Any]  # the JSON answer: month, period, policy, inputs, result


async def compute(session: AsyncSession, workspace_id: uuid.UUID, month: date, funds_pence: int,
                  check_unallocated: bool = True) -> Computed:
    period = await session.scalar(select(HouseholdPeriod).where(
        HouseholdPeriod.workspace_id == workspace_id, HouseholdPeriod.month == month))
    period_id = period.id if period else None
    data = await gather(session, workspace_id, month, period_id)
    ids, figures = data["ids"], data["figures"]
    if not ids:
        raise hh_error(422, "HH_NO_CONTRIBUTORS", "Add the people who contribute first.")
    policy, source = await policy_for(session, workspace_id, period_id, ids)
    unallocated = (await money_state(session, workspace_id))["unallocated_pence"] if check_unallocated else None
    people = tuple(engine.Person(id=pid, basis=f["basis"], excluded=f["excluded"], personal=f["personal"],
                                 direct=f["direct"], transferred=f["transferred"],
                                 pool_paid_personal=f["pool_paid_personal"], carry_forward=f["carry_forward"],
                                 payroll=f["payroll"]) for pid, f in figures.items())
    inputs = engine.Inputs(people, data["h"], funds=funds_pence, unallocated=unallocated, policy=policy)
    try:
        result = engine.calculate(inputs)
    except engine.EngineError as error:
        raise hh_error(422, "HH_POLICY", str(error)) from None
    names = {str(p.id): p.name for p in data["participants"]}
    out = engine.as_dict(result)
    for person in out["people"]:
        person["name"] = names.get(person["id"])
    view = {
        "month": month_text(month),
        "period": None if period is None else {"id": str(period.id), "status": period.status},
        "policy": {"method": policy.method, "source": source, "shares": policy.shares, "fixed": policy.fixed,
                   "personal_in_basis": policy.personal_in_basis},
        "inputs": {
            "household_requirement_pence": data["h"], "lines": data["lines"], "funds_pence": funds_pence,
            "unallocated_pence": unallocated,
            "people": [{"id": pid, "name": names.get(pid), "basis_pence": f["basis"], "excluded_pence": f["excluded"],
                        "personal_pence": f["personal"], "direct_pence": f["direct"], "payroll_pence": f["payroll"],
                        "transferred_pence": f["transferred"], "pool_paid_personal_pence": f["pool_paid_personal"],
                        "carry_forward_pence": f["carry_forward"]}
                       for pid, f in figures.items()],
            "payroll_variances": data["payroll_variances"],
        },
        "result": out,
    }
    return Computed(period, policy, inputs, result, view)


async def calculate_month(session: AsyncSession, workspace_id: uuid.UUID, month_value: str, funds_pence: int
                          ) -> dict[str, Any]:
    return (await compute(session, workspace_id, parse_month(month_value), funds_pence)).view



# --- a month's own method -------------------------------------------------------------

def _policy_json(row: Optional[HouseholdMethodPolicy]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    return {"revision": row.revision, "kind": row.kind, "method": row.method, "params": row.params,
            "personal_in_basis": row.personal_in_basis, "note": row.note}


async def set_method_policy(session: AsyncSession, meta: WriteMeta, month_value: str, body) -> tuple[int, Any]:
    month = parse_month(month_value)
    if body.kind == "set" and body.method is None:
        raise hh_error(422, "HH_POLICY", "Name the method for this month, or clear it.")
    period, _ = await _open_period(session, meta, month)
    period = await session.scalar(select(HouseholdPeriod).where(HouseholdPeriod.id == period.id).with_for_update())
    if period is None or period.status not in ("draft", "revised"):
        raise hh_error(409, "HH_PERIOD_LOCKED", "This month is approved; change it through a revision.")
    data = await gather(session, meta.ctx.id, month, period.id)
    if body.kind == "set":
        try:  # refuse a policy the engine could never use, now rather than at approval
            policy = build_policy(body.method, body.params, bool(body.personal_in_basis), data["ids"])
            people = tuple(engine.Person(pid, basis=0) for pid in data["ids"])
            engine.responsibilities(engine.Inputs(people, 0, policy=policy), 0)
        except engine.EngineError as error:
            raise hh_error(422, "HH_POLICY", str(error)) from None
    before_row = await session.scalar(select(HouseholdMethodPolicy).where(
        HouseholdMethodPolicy.workspace_id == meta.ctx.id, HouseholdMethodPolicy.period_id == period.id)
        .order_by(HouseholdMethodPolicy.revision.desc()).limit(1))
    revision = 1 + (await session.scalar(select(func.coalesce(func.max(HouseholdMethodPolicy.revision), 0)).where(
        HouseholdMethodPolicy.workspace_id == meta.ctx.id, HouseholdMethodPolicy.period_id == period.id)) or 0)
    row = HouseholdMethodPolicy(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, period_id=period.id, revision=revision,
        kind=body.kind, method=body.method if body.kind == "set" else None,
        params=body.params if body.kind == "set" else {},
        personal_in_basis=body.personal_in_basis if body.kind == "set" else None, note=body.note,
    )
    session.add(row)
    await session.flush()
    after = _policy_json(row)
    record_event(session, meta, f"period.method_{body.kind}", "period", period.id, _policy_json(before_row), after)
    return status.HTTP_201_CREATED, {"month": month_text(month), "policy": after}
