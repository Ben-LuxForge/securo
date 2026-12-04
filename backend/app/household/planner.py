"""The month planner (Wave 6, proposal 3.6, 6.3, 6.4, 8.1 and 8.3).

A month moves forward only: draft, approved, revised, approved again, closed
(a trigger refuses anything else). Approving freezes the calculation as a plan
revision; the first is the agreed plan and stays as it was whatever happens
later. Closing re-runs the month on what really happened and writes each
person's carry-forward into next month (V5b).

Settlements link real Securo transactions to what they settle: a person's
transfer into the pool (K), a personal cost the pool paid (Q), a household bill,
or a reimbursement from the pool. They claim the transaction under its lock row,
shared with the pot ledger, so a transaction is never over-settled (3.2). A
correction is a reversal row, in every month.

The engine (app/household/engine.py) does every sum; this module reads, locks
and records.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Optional

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.household import engine, integrity
from app.household.commitments import _open_period, month_text, parse_month
from app.household.contribution import Computed, compute
from app.household.errors import hh_error
from app.household.models import (
    HouseholdApproval,
    HouseholdCommitment,
    HouseholdExceptionResolution,
    HouseholdParticipant,
    HouseholdPeriod,
    HouseholdPlanLine,
    HouseholdPlanRevision,
    HouseholdSettings,
    HouseholdSettlement,
)
from app.household.money import _claim, _one, _transaction
from app.household.services import WriteMeta, record_event

# Exceptions a person may accept (6.7); every other blocking one must be fixed.
ACCEPTABLE = {"METHOD_NEGATIVE_RESPONSIBILITY", "HOUSEHOLD_SHORTFALL", "MEMBER_SHORTFALL"}
APPROVED_KINDS = ("agreed", "revised")


# --- reading -------------------------------------------------------------------------

async def _period(session: AsyncSession, workspace_id: uuid.UUID, month: date, lock: bool = False
                  ) -> Optional[HouseholdPeriod]:
    query = select(HouseholdPeriod).where(HouseholdPeriod.workspace_id == workspace_id,
                                          HouseholdPeriod.month == month)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await session.scalar(query)


async def _revisions(session: AsyncSession, workspace_id: uuid.UUID, period_id: uuid.UUID
                     ) -> list[HouseholdPlanRevision]:
    return list((await session.scalars(select(HouseholdPlanRevision).where(
        HouseholdPlanRevision.workspace_id == workspace_id, HouseholdPlanRevision.period_id == period_id)
        .order_by(HouseholdPlanRevision.revision))).all())


async def _lines(session: AsyncSession, workspace_id: uuid.UUID, revision_id: uuid.UUID) -> list[HouseholdPlanLine]:
    return list((await session.scalars(select(HouseholdPlanLine).where(
        HouseholdPlanLine.workspace_id == workspace_id, HouseholdPlanLine.plan_revision_id == revision_id)
        .order_by(HouseholdPlanLine.position))).all())


async def _settlements(session: AsyncSession, workspace_id: uuid.UUID, period_id: uuid.UUID
                       ) -> list[HouseholdSettlement]:
    return list((await session.scalars(select(HouseholdSettlement).where(
        HouseholdSettlement.workspace_id == workspace_id, HouseholdSettlement.period_id == period_id)
        .order_by(HouseholdSettlement.created_at, HouseholdSettlement.id))).all())


def settlement_json(row: HouseholdSettlement) -> dict[str, Any]:
    return {"id": str(row.id), "kind": row.kind, "transaction_id": str(row.transaction_id),
            "participant_id": str(row.participant_id) if row.participant_id else None,
            "commitment_id": str(row.commitment_id) if row.commitment_id else None,
            "amount_pence": row.amount_pence,
            "reverses_settlement_id": str(row.reverses_settlement_id) if row.reverses_settlement_id else None,
            "note": row.note, "created_at": row.created_at.isoformat() if row.created_at else None}


def _line_json(line: HouseholdPlanLine) -> dict[str, Any]:
    return {"participant_id": str(line.participant_id), "basis_pence": line.basis_pence,
            "responsibility_pence": line.responsibility_pence, "direct_pence": line.direct_pence,
            "transferred_pence": line.transferred_pence, "pool_paid_personal_pence": line.pool_paid_personal_pence,
            "carry_forward_in_pence": line.carry_forward_in_pence, "remaining_pence": line.remaining_pence,
            "carry_forward_out_pence": line.carry_forward_out_pence}


def _revision_json(rev: HouseholdPlanRevision) -> dict[str, Any]:
    return {"id": str(rev.id), "revision": rev.revision, "kind": rev.kind, "inputs_hash": rev.inputs_hash,
            "engine_version": rev.engine_version, "method": rev.method, "funds_pence": rev.funds_pence,
            "household_requirement_pence": rev.household_requirement_pence, "target_pence": rev.target_pence,
            "pool_requirement_pence": rev.pool_requirement_pence, "difference_pence": rev.difference_pence,
            "reason": rev.reason, "created_at": rev.created_at.isoformat() if rev.created_at else None,
            "created_by": str(rev.created_by) if rev.created_by else None}


def _computed_lines(c: Computed) -> list[dict[str, Any]]:
    """Plan lines (as stored) for a live calculation."""
    by_id = {p.id: p for p in c.inputs.people}
    return [{"participant_id": r.id, "basis_pence": by_id[r.id].basis, "responsibility_pence": r.responsibility,
             "direct_pence": by_id[r.id].direct, "transferred_pence": by_id[r.id].transferred,
             "pool_paid_personal_pence": by_id[r.id].pool_paid_personal,
             "carry_forward_in_pence": by_id[r.id].carry_forward, "remaining_pence": r.remaining,
             "carry_forward_out_pence": None} for r in c.result.people]


def actuals(rows: list[HouseholdSettlement]) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    """What really happened, from settlements: per person and per commitment."""
    people: dict[str, dict[str, int]] = {}
    bills: dict[str, int] = {}
    for row in rows:
        if row.kind == "commitment":
            key = str(row.commitment_id)
            bills[key] = bills.get(key, 0) + int(row.amount_pence)
            continue
        person = people.setdefault(str(row.participant_id),
                                   {"transferred": 0, "pool_paid_personal": 0, "reimbursed": 0})
        field = {"transfer": "transferred", "pool_paid_personal": "pool_paid_personal",
                 "reimbursement": "reimbursed"}[row.kind]
        person[field] += int(row.amount_pence)
    return people, bills


def _exceptions(c: Computed, resolutions: list[HouseholdExceptionResolution]) -> list[dict[str, Any]]:
    """The calculation's exceptions, each with whether it still needs a decision."""
    accepted = {(r.code, str(r.participant_id) if r.participant_id else None) for r in resolutions
                if r.inputs_hash == c.result.hash and r.decision == "accept"}
    out = []
    for e in c.result.exceptions:
        needs = e.severity in (engine.BLOCKS, engine.WARNING)
        ok = (e.code, e.person) in accepted and e.code in ACCEPTABLE
        out.append({"code": e.code, "severity": e.severity, "message": e.message, "person": e.person,
                    "amount": e.amount, "acceptable": e.code in ACCEPTABLE, "accepted": ok,
                    "needs_decision": needs and not ok})
    return out


async def _resolutions(session, workspace_id, period_id) -> list[HouseholdExceptionResolution]:
    if period_id is None:
        return []
    return list((await session.scalars(select(HouseholdExceptionResolution).where(
        HouseholdExceptionResolution.workspace_id == workspace_id,
        HouseholdExceptionResolution.period_id == period_id))).all())


async def plan_view(session: AsyncSession, workspace_id: uuid.UUID, month: date,
                    funds_pence: Optional[int] = None) -> dict[str, Any]:
    """The five views of a month (8.1): agreed, current, actual, outstanding, variance."""
    period = await _period(session, workspace_id, month)
    revisions = await _revisions(session, workspace_id, period.id) if period else []
    approved = [r for r in revisions if r.kind in APPROVED_KINDS]
    agreed = next((r for r in revisions if r.kind == "agreed"), None)
    closing = next((r for r in revisions if r.kind == "closing"), None)
    status_now = period.status if period else "draft"
    live: Optional[Computed] = None
    if status_now in ("draft", "revised"):
        funds = funds_pence if funds_pence is not None else (approved[-1].funds_pence if approved else 0)
        live = await compute(session, workspace_id, month, funds)
        current_lines = _computed_lines(live)
        current_snapshot = live.view
    else:
        frozen = closing if status_now == "closed" and closing else approved[-1]
        current_lines = [_line_json(x) for x in await _lines(session, workspace_id, frozen.id)]
        current_snapshot = frozen.snapshot
    agreed_lines = [_line_json(x) for x in await _lines(session, workspace_id, agreed.id)] if agreed else None
    rows = await _settlements(session, workspace_id, period.id) if period else []
    people_actual, bills_paid = actuals(rows)
    names = {str(p.id): p.name for p in (await session.scalars(select(HouseholdParticipant).where(
        HouseholdParticipant.workspace_id == workspace_id))).all()}

    agreed_by = {x["participant_id"]: x for x in agreed_lines or []}
    persons = []
    for line in current_lines:
        pid = line["participant_id"]
        act = people_actual.get(pid, {"transferred": 0, "pool_paid_personal": 0, "reimbursed": 0})
        # Outstanding (6.3 with what has really happened): R - X - K + Q + CF, less reimbursements paid.
        outstanding = (line["responsibility_pence"] - line["direct_pence"] - act["transferred"]
                       + act["pool_paid_personal"] + line["carry_forward_in_pence"] + act["reimbursed"])
        first = agreed_by.get(pid)
        persons.append({
            "id": pid, "name": names.get(pid),
            "current": line,
            "agreed": first,
            "actual": act,
            "outstanding": {"transfer_pence": max(outstanding, 0), "reimbursement_pence": max(-outstanding, 0),
                            "remaining_pence": outstanding},
            "variance": None if first is None else {
                "responsibility_pence": line["responsibility_pence"] - first["responsibility_pence"],
                "direct_pence": line["direct_pence"] - first["direct_pence"],
                "transferred_pence": act["transferred"] - first["transferred_pence"] - max(first["remaining_pence"], 0),
            },
        })
    bills = []
    for item in current_snapshot["inputs"]["lines"]:
        if item["kind"] != "commitment" or item["paid_directly_by"] is not None:
            continue
        paid = bills_paid.get(item["id"], 0)
        bills.append({"id": item["id"], "name": item["name"], "due_pence": item["amount_pence"],
                      "paid_pence": paid, "outstanding_pence": max(item["amount_pence"] - paid, 0)})
    view: dict[str, Any] = {
        "month": month_text(month), "status": status_now,
        "period": None if period is None else {"id": str(period.id), "status": period.status,
                                               "row_version": period.row_version},
        "changed_since_agreed": bool(agreed and approved and approved[-1].id != agreed.id) or (
            bool(agreed) and live is not None and live.result.hash != agreed.inputs_hash),
        "revisions": [_revision_json(r) for r in revisions],
        "people": persons, "bills": bills, "settlements": [settlement_json(r) for r in rows],
        "calculation": current_snapshot,
    }
    if live is not None:
        view["inputs_hash"] = live.result.hash
        view["exceptions"] = _exceptions(live, await _resolutions(session, workspace_id,
                                                                  period.id if period else None))
        view["integrity"] = integrity.as_json(await integrity.check_workspace(session, workspace_id, deep=False))
        if period is not None:
            view["approvals"] = await _round_approvals(session, workspace_id, period.id, len(approved) + 1,
                                                       live.result.hash)
    return view


async def _round_approvals(session, workspace_id, period_id, round_no: int, inputs_hash: str) -> list[str]:
    rows = (await session.scalars(select(HouseholdApproval.user_id).where(
        HouseholdApproval.workspace_id == workspace_id, HouseholdApproval.period_id == period_id,
        HouseholdApproval.round == round_no, HouseholdApproval.inputs_hash == inputs_hash))).all()
    return sorted(str(u) for u in rows if u is not None)


# --- writing a revision ----------------------------------------------------------------

async def _write_revision(session: AsyncSession, meta: WriteMeta, period: HouseholdPeriod, kind: str,
                          c: Computed, reason: Optional[str], carry_out: Optional[dict[str, int]] = None
                          ) -> HouseholdPlanRevision:
    number = 1 + (await session.scalar(select(func.coalesce(func.max(HouseholdPlanRevision.revision), 0)).where(
        HouseholdPlanRevision.workspace_id == meta.ctx.id, HouseholdPlanRevision.period_id == period.id)) or 0)
    r = c.result
    rev = HouseholdPlanRevision(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, period_id=period.id, revision=number, kind=kind,
        inputs_hash=r.hash, engine_version=engine.VERSION, method=r.method, funds_pence=c.inputs.funds,
        household_requirement_pence=c.inputs.household_requirement, target_pence=r.target,
        pool_requirement_pence=r.pool_requirement, difference_pence=r.difference, snapshot=c.view, reason=reason,
    )
    session.add(rev)
    await session.flush()
    for position, line in enumerate(_computed_lines(c)):
        session.add(HouseholdPlanLine(
            workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, plan_revision_id=rev.id,
            participant_id=uuid.UUID(line["participant_id"]), position=position,
            basis_pence=line["basis_pence"], responsibility_pence=line["responsibility_pence"],
            direct_pence=line["direct_pence"], transferred_pence=line["transferred_pence"],
            pool_paid_personal_pence=line["pool_paid_personal_pence"],
            carry_forward_in_pence=line["carry_forward_in_pence"], remaining_pence=line["remaining_pence"],
            carry_forward_out_pence=None if carry_out is None else carry_out.get(line["participant_id"], 0),
        ))
    await session.flush()
    return rev


def _move(period: HouseholdPeriod, new_status: str) -> None:
    period.status = new_status
    period.row_version += 1


# --- approve, revise, close --------------------------------------------------------------

async def _required_approvers(session: AsyncSession, meta: WriteMeta) -> Optional[set[uuid.UUID]]:
    """None: one approval by an owner or manager is enough (G6 default). Otherwise
    the users who must each approve: every active participant with a sign-in."""
    settings = await session.scalar(select(HouseholdSettings).where(HouseholdSettings.workspace_id == meta.ctx.id))
    if settings is None or settings.approver_policy != "all_contributors":
        return None
    users = set((await session.scalars(select(HouseholdParticipant.user_id).where(
        HouseholdParticipant.workspace_id == meta.ctx.id, HouseholdParticipant.archived_at.is_(None),
        HouseholdParticipant.user_id.is_not(None)))).all())
    return {u for u in users if u is not None} or None


async def _check_approver(session: AsyncSession, meta: WriteMeta) -> Optional[set[uuid.UUID]]:
    """Who may approve, revise and close a month (3.6, G6): an owner or manager by
    default; with "all contributors" on, each contributor with a sign-in."""
    required = await _required_approvers(session, meta)
    if required is None and not meta.ctx.is_owner:
        raise hh_error(403, "HH_NOT_APPROVER", "Only the workspace owner or a manager can approve the month.")
    if required is not None and meta.ctx.user_id not in required:
        raise hh_error(403, "HH_NOT_APPROVER", "Every contributor approves this household's months; "
                                               "you are not one of them.")
    return required


async def approve(session: AsyncSession, meta: WriteMeta, month_value: str, body) -> tuple[int, Any]:
    month = parse_month(month_value)
    await _open_period(session, meta, month)
    period = await _period(session, meta.ctx.id, month, lock=True)
    assert period is not None
    if period.status not in ("draft", "revised"):
        raise hh_error(409, "HH_ALREADY_APPROVED", "This month is already approved.",
                       plan=await plan_view(session, meta.ctx.id, month))
    required = await _check_approver(session, meta)
    c = await compute(session, meta.ctx.id, month, body.funds_pence)
    if body.inputs_hash != c.result.hash:
        raise hh_error(409, "HH_PLAN_CHANGED", "The figures changed since you looked; check them and approve again.",
                       current=c.view, inputs_hash=c.result.hash)
    exceptions = _exceptions(c, await _resolutions(session, meta.ctx.id, period.id))
    open_items = [e for e in exceptions if e["needs_decision"]]
    if open_items:
        raise hh_error(409, "HH_PLAN_BLOCKED", "Some exceptions need a decision before the month can be approved.",
                       exceptions=open_items)
    problems = integrity.blocking(await integrity.check_workspace(session, meta.ctx.id, deep=False))
    if problems:
        raise hh_error(409, "HH_PLAN_BLOCKED", "Some links need fixing before the month can be approved (3.5).",
                       integrity=integrity.as_json(problems))
    revisions = await _revisions(session, meta.ctx.id, period.id)
    round_no = 1 + len([r for r in revisions if r.kind in APPROVED_KINDS])
    already = await session.scalar(select(HouseholdApproval).where(
        HouseholdApproval.workspace_id == meta.ctx.id, HouseholdApproval.period_id == period.id,
        HouseholdApproval.round == round_no, HouseholdApproval.user_id == meta.ctx.user_id))
    if already is None:
        session.add(HouseholdApproval(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, period_id=period.id,
                                      round=round_no, user_id=meta.ctx.user_id, inputs_hash=c.result.hash))
        await session.flush()
        record_event(session, meta, "period.approval_given", "period", period.id, None,
                     {"round": round_no, "inputs_hash": c.result.hash})
    if required is not None:
        given = {uuid.UUID(u) for u in await _round_approvals(session, meta.ctx.id, period.id, round_no,
                                                              c.result.hash)}
        waiting = required - given
        if waiting:
            return status.HTTP_202_ACCEPTED, {"month": month_text(month), "status": period.status,
                                              "approved_by": sorted(str(u) for u in given),
                                              "waiting_for": sorted(str(u) for u in waiting)}
    kind = "agreed" if not any(r.kind == "agreed" for r in revisions) else "revised"
    before = {"status": period.status}
    rev = await _write_revision(session, meta, period, kind, c, body.note)
    _move(period, "approved")
    await session.flush()
    record_event(session, meta, "period.approved", "period", period.id, before,
                 {"status": "approved", "revision": rev.revision, "kind": kind, "inputs_hash": rev.inputs_hash})
    return status.HTTP_201_CREATED, await plan_view(session, meta.ctx.id, month)


async def revise(session: AsyncSession, meta: WriteMeta, month_value: str, body) -> tuple[int, Any]:
    """Reopen an approved month for changes (8.3). The agreed plan is kept as it was."""
    month = parse_month(month_value)
    period = await _period(session, meta.ctx.id, month, lock=True)
    if period is None or period.status != "approved":
        raise hh_error(409, "HH_NOT_APPROVED", "Only an approved month can be revised.")
    await _check_approver(session, meta)
    _move(period, "revised")
    await session.flush()
    record_event(session, meta, "period.revised", "period", period.id, {"status": "approved"},
                 {"status": "revised", "reason": body.reason})
    return status.HTTP_200_OK, await plan_view(session, meta.ctx.id, month)


async def close(session: AsyncSession, meta: WriteMeta, month_value: str, body) -> tuple[int, Any]:
    """Re-run the month on what really happened and carry the difference forward (6.4, V5b).

    Each person's carry-forward is what they still owe (positive) or are owed
    (negative) once actual payroll, transfers, pool-paid costs and
    reimbursements are counted: Rem on actual figures, less reimbursements paid."""
    month = parse_month(month_value)
    period = await _period(session, meta.ctx.id, month, lock=True)
    if period is None or period.status != "approved":
        raise hh_error(409, "HH_NOT_APPROVED", "Only an approved month can be closed.")
    await _check_approver(session, meta)
    approved = [r for r in await _revisions(session, meta.ctx.id, period.id) if r.kind in APPROVED_KINDS]
    c = await compute(session, meta.ctx.id, month, approved[-1].funds_pence, check_unallocated=False)
    if not all(c.result.checks.values()):
        raise hh_error(409, "HH_PLAN_BLOCKED", "An internal check failed; the month cannot be closed.",
                       exceptions=[e for e in _exceptions(c, []) if e["code"] == "CONSERVATION_FAILED"])
    people_actual, _ = actuals(await _settlements(session, meta.ctx.id, period.id))
    carry = {p.id: p.remaining + people_actual.get(p.id, {}).get("reimbursed", 0) for p in c.result.people}
    rev = await _write_revision(session, meta, period, "closing", c, body.note, carry_out=carry)
    _move(period, "closed")
    await session.flush()
    record_event(session, meta, "period.closed", "period", period.id, {"status": "approved"},
                 {"status": "closed", "revision": rev.revision, "carry_forward": carry})
    return status.HTTP_200_OK, await plan_view(session, meta.ctx.id, month)


async def resolve_exception(session: AsyncSession, meta: WriteMeta, month_value: str, body) -> tuple[int, Any]:
    """Record a decision on one exception, for the calculation it was made on."""
    month = parse_month(month_value)
    await _open_period(session, meta, month)
    period = await _period(session, meta.ctx.id, month, lock=True)
    assert period is not None
    if period.status not in ("draft", "revised"):
        raise hh_error(409, "HH_PERIOD_LOCKED", "This month is approved; revise it first.")
    c = await compute(session, meta.ctx.id, month, body.funds_pence)
    if body.inputs_hash != c.result.hash:
        raise hh_error(409, "HH_PLAN_CHANGED", "The figures changed since you looked.", inputs_hash=c.result.hash)
    person = str(body.participant_id) if body.participant_id else None
    if not any(e.code == body.code and e.person == person for e in c.result.exceptions):
        raise hh_error(422, "HH_NO_SUCH_EXCEPTION", "That exception is not on this month's calculation.")
    if body.decision == "accept" and body.code not in ACCEPTABLE:
        raise hh_error(422, "HH_NOT_ACCEPTABLE", "This exception has to be fixed; it cannot be accepted.")
    row = HouseholdExceptionResolution(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, period_id=period.id, inputs_hash=c.result.hash,
        code=body.code, participant_id=body.participant_id, decision=body.decision, note=body.note)
    session.add(row)
    await session.flush()
    after = {"code": row.code, "participant_id": person, "decision": row.decision, "inputs_hash": row.inputs_hash,
             "note": row.note}
    record_event(session, meta, f"exception.{body.decision}", "period", period.id, None, after)
    return status.HTTP_201_CREATED, after


# --- settlements -------------------------------------------------------------------------

async def add_settlement(session: AsyncSession, meta: WriteMeta, month_value: str, body) -> tuple[int, Any]:
    month = parse_month(month_value)
    period, _ = await _open_period(session, meta, month)
    if period.status == "closed":
        raise hh_error(409, "HH_PERIOD_CLOSED", "This month is closed.")
    if (body.kind == "commitment") != (body.commitment_id is not None) or \
            (body.kind != "commitment") != (body.participant_id is not None):
        raise hh_error(422, "HH_SETTLEMENT", "A bill payment names the commitment; anything else names the person.")
    if body.participant_id is not None:
        await _one(session, HouseholdParticipant, meta.ctx.id, body.participant_id, "Participant")
    if body.commitment_id is not None:
        await _one(session, HouseholdCommitment, meta.ctx.id, body.commitment_id, "Commitment")
    txn = await _transaction(session, meta.ctx.id, body.transaction_id)
    assert txn is not None
    # Locks the transaction's claim row first, so the check below cannot race (3.2).
    await _claim(session, meta, txn, body.amount_pence)
    target = HouseholdSettlement.commitment_id if body.kind == "commitment" else HouseholdSettlement.participant_id
    target_id = body.commitment_id if body.kind == "commitment" else body.participant_id
    active = await session.scalar(select(func.coalesce(func.sum(HouseholdSettlement.amount_pence), 0)).where(
        HouseholdSettlement.workspace_id == meta.ctx.id, HouseholdSettlement.transaction_id == txn.id,
        HouseholdSettlement.kind == body.kind, target == target_id))
    if active:
        raise hh_error(409, "HH_ALREADY_SETTLED", "This transaction already settles that; undo it first.")
    row = HouseholdSettlement(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, period_id=period.id, transaction_id=txn.id,
        kind=body.kind, participant_id=body.participant_id, commitment_id=body.commitment_id,
        amount_pence=body.amount_pence, note=body.note)
    session.add(row)
    await session.flush()
    await session.refresh(row)
    after = settlement_json(row)
    record_event(session, meta, "settlement.recorded", "settlement", row.id, None, after)
    return status.HTTP_201_CREATED, after


async def reverse_settlement(session: AsyncSession, meta: WriteMeta, settlement_id: uuid.UUID, note: Optional[str]
                             ) -> tuple[int, Any]:
    """Undo (8.3): a reversal row with the opposite amount, in any month that is not closed."""
    row = await _one(session, HouseholdSettlement, meta.ctx.id, settlement_id, "Settlement")
    if row.reverses_settlement_id is not None:
        raise hh_error(422, "HH_SETTLEMENT", "A reversal cannot itself be reversed.")
    period = await session.scalar(select(HouseholdPeriod).where(HouseholdPeriod.id == row.period_id))
    if period is not None and period.status == "closed":
        raise hh_error(409, "HH_PERIOD_CLOSED", "This month is closed; the difference was carried forward.")
    txn = await _transaction(session, meta.ctx.id, row.transaction_id)
    assert txn is not None
    await _claim(session, meta, txn, 0)  # lock the transaction first, then check
    done = await session.scalar(select(HouseholdSettlement.id).where(
        HouseholdSettlement.workspace_id == meta.ctx.id, HouseholdSettlement.reverses_settlement_id == row.id))
    if done is not None:
        raise hh_error(409, "HH_ALREADY_REVERSED", "This settlement was already undone.")
    await _claim(session, meta, txn, -row.amount_pence)
    reversal = HouseholdSettlement(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, period_id=row.period_id,
        transaction_id=row.transaction_id, kind=row.kind, participant_id=row.participant_id,
        commitment_id=row.commitment_id, amount_pence=-row.amount_pence, reverses_settlement_id=row.id, note=note)
    session.add(reversal)
    await session.flush()
    await session.refresh(reversal)
    record_event(session, meta, "settlement.reversed", "settlement", row.id, settlement_json(row),
                 settlement_json(reversal))
    return status.HTTP_201_CREATED, settlement_json(reversal)


# --- reserved cash (5.1) ---------------------------------------------------------------------

async def reserved_pence(session: AsyncSession, workspace_id: uuid.UUID, month: date) -> int:
    """Approved household-pool bills for `month` not yet paid: the approved plan less settlements."""
    period = await _period(session, workspace_id, month)
    if period is None or period.status != "approved":
        return 0
    approved = [r for r in await _revisions(session, workspace_id, period.id) if r.kind in APPROVED_KINDS]
    if not approved:
        return 0
    _, paid = actuals(await _settlements(session, workspace_id, period.id))
    total = 0
    for item in approved[-1].snapshot.get("inputs", {}).get("lines", []):
        if item.get("kind") == "commitment" and item.get("paid_directly_by") is None:
            total += max(int(item["amount_pence"]) - paid.get(item["id"], 0), 0)
    return total
