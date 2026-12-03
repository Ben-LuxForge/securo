"""Income, payroll deductions, pots and the pot ledger (Wave 4, proposal section 5).

Services only: the arithmetic lives in app/household/ledger.py (pure). Every
write records an hh_event; every figure is integer pence; ledger entries and
versions are append-only (a correction is a reversal or a higher revision).

A ledger entry that names a Securo transaction claims part of it. Claims are
made under a lock on that transaction's hh_txn_claim row, so two requests can
never claim more than the transaction's amount between them (proposal 3.2); a
deferred trigger checks the same at commit.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Optional

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.app_clock import app_today
from app.household import ledger
from app.household.commitments import _open_period, month_text, parse_month, this_month, to_pence
from app.household.errors import hh_error
from app.household.models import (
    HouseholdCommitment,
    HouseholdDeductionVersion,
    HouseholdIncomeActual,
    HouseholdIncomeSource,
    HouseholdIncomeVersion,
    HouseholdOwnership,
    HouseholdParticipant,
    HouseholdPot,
    HouseholdPotEntry,
    HouseholdPotTargetVersion,
    HouseholdTxnClaim,
)
from app.household.services import WriteMeta, record_event
from app.models.account import Account
from app.models.transaction import Transaction

# --- effective-dated rows (income, deductions, pot targets) ------------------------


def in_force(rows: Iterable[Any], month: date) -> Optional[Any]:
    """The row for `month`: latest start month on or before it, highest
    revision within that month; None before the first or after a stop."""
    best: dict[date, Any] = {}
    for row in rows:
        if row.effective_from <= month and (row.effective_from not in best
                                            or row.revision > best[row.effective_from].revision):
            best[row.effective_from] = row
    if not best:
        return None
    row = best[max(best)]
    return None if row.kind == "stop" else row


def _next_revision(rows: Iterable[Any], month: date) -> int:
    return 1 + max((r.revision for r in rows if r.effective_from == month), default=0)


def _check_version_kind(rows: list[Any], month: date, kind: str) -> None:
    """start only first; change and stop need something to change."""
    earlier = [r for r in rows if r.effective_from < month]
    same = [r for r in rows if r.effective_from == month]
    if kind == "start":
        if earlier or (same and same[0].kind != "start"):
            raise hh_error(422, "HH_SCHEDULE", "This already started; use a change.")
    elif not rows or (not earlier and not same):
        raise hh_error(422, "HH_SCHEDULE", "Start it first.")


# --- lookups -----------------------------------------------------------------------

async def _one(session: AsyncSession, model, workspace_id: uuid.UUID, row_id: uuid.UUID, what: str,
               lock: bool = False):
    query = select(model).where(model.workspace_id == workspace_id, model.id == row_id)
    row = await session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise hh_error(404, "HH_NOT_FOUND", f"{what} not found.")
    return row


async def _account(session: AsyncSession, workspace_id: uuid.UUID, account_id: Optional[uuid.UUID],
                   card: bool = False) -> Optional[Account]:
    if account_id is None:
        return None
    acc = await session.scalar(select(Account).where(Account.id == account_id, Account.workspace_id == workspace_id))
    if acc is None:
        raise hh_error(422, "HH_WORKSPACE_MISMATCH", "That account is not in this workspace.")
    if card and acc.type != "credit_card":
        raise hh_error(422, "HH_NOT_A_CARD", "Card entries name a credit card account.")
    return acc


async def _transaction(session: AsyncSession, workspace_id: uuid.UUID, txn_id: Optional[uuid.UUID]
                       ) -> Optional[Transaction]:
    if txn_id is None:
        return None
    txn = await session.scalar(select(Transaction).where(Transaction.id == txn_id,
                                                         Transaction.workspace_id == workspace_id))
    if txn is None:
        raise hh_error(422, "HH_WORKSPACE_MISMATCH", "That transaction is not in this workspace.")
    return txn


# --- income --------------------------------------------------------------------------

def _source_json(src: HouseholdIncomeSource, versions: list[HouseholdIncomeVersion],
                 actuals: list[HouseholdIncomeActual], deductions: list[HouseholdDeductionVersion],
                 month: date, period_id: Optional[uuid.UUID]) -> dict[str, Any]:
    expected = in_force(versions, month)
    mine = [a for a in actuals if a.period_id == period_id] if period_id else []
    actual = max(mine, key=lambda a: a.revision) if mine else None
    if actual is not None and actual.kind == "clear":
        actual = None
    by_commitment: dict[uuid.UUID, list[HouseholdDeductionVersion]] = {}
    for d in deductions:
        by_commitment.setdefault(d.commitment_id, []).append(d)
    deduction_rows: list[dict[str, Any]] = []
    expected_deductions = 0
    for commitment_id, rows in by_commitment.items():
        row = in_force(rows, month)
        if row is not None:
            deduction_rows.append({"commitment_id": str(commitment_id), "amount_pence": row.amount_pence})
            expected_deductions += int(row.amount_pence)
    return {
        "id": str(src.id), "participant_id": str(src.participant_id), "name": src.name, "kind": src.kind,
        "included": src.included, "account_id": str(src.account_id) if src.account_id else None,
        "notes": src.notes, "sort_order": src.sort_order,
        "archived_at": src.archived_at.isoformat() if src.archived_at else None, "row_version": src.row_version,
        "month": {
            "month": month_text(month),
            "expected_net_pence": expected.expected_net_pence if expected else None,
            "actual_net_pence": actual.amount_pence if actual else None,
            "actual_transaction_id": str(actual.transaction_id) if actual and actual.transaction_id else None,
            "expected_deductions_pence": expected_deductions,
            "actual_deducted_pence": actual.deducted_pence if actual else None,
            # Proposal 6.4: a deduction that differs from what was expected is flagged.
            "payroll_variance_pence": (actual.deducted_pence - expected_deductions)
            if actual and actual.deducted_pence is not None else None,
            "deductions": deduction_rows,
        },
        "versions": [{"effective_from": month_text(v.effective_from), "revision": v.revision, "kind": v.kind,
                      "expected_net_pence": v.expected_net_pence} for v in versions],
    }


async def _income_rows(session, workspace_id, source_id):
    versions = list((await session.scalars(select(HouseholdIncomeVersion).where(
        HouseholdIncomeVersion.workspace_id == workspace_id, HouseholdIncomeVersion.source_id == source_id)
        .order_by(HouseholdIncomeVersion.effective_from, HouseholdIncomeVersion.revision))).all())
    actuals = list((await session.scalars(select(HouseholdIncomeActual).where(
        HouseholdIncomeActual.workspace_id == workspace_id, HouseholdIncomeActual.source_id == source_id))).all())
    deductions = list((await session.scalars(select(HouseholdDeductionVersion).where(
        HouseholdDeductionVersion.workspace_id == workspace_id, HouseholdDeductionVersion.source_id == source_id)
        .order_by(HouseholdDeductionVersion.effective_from, HouseholdDeductionVersion.revision))).all())
    return versions, actuals, deductions


async def _period_id(session, workspace_id, month) -> Optional[uuid.UUID]:
    from app.household.models import HouseholdPeriod

    return await session.scalar(select(HouseholdPeriod.id).where(HouseholdPeriod.workspace_id == workspace_id,
                                                                 HouseholdPeriod.month == month))


async def source_json(session, src: HouseholdIncomeSource, month: date) -> dict[str, Any]:
    versions, actuals, deductions = await _income_rows(session, src.workspace_id, src.id)
    return _source_json(src, versions, actuals, deductions, month,
                        await _period_id(session, src.workspace_id, month))


async def list_income(session: AsyncSession, workspace_id: uuid.UUID, month: date, include_archived: bool
                      ) -> list[dict[str, Any]]:
    query = select(HouseholdIncomeSource).where(HouseholdIncomeSource.workspace_id == workspace_id)
    if not include_archived:
        query = query.where(HouseholdIncomeSource.archived_at.is_(None))
    rows = (await session.scalars(query.order_by(HouseholdIncomeSource.sort_order, HouseholdIncomeSource.name))).all()
    return [await source_json(session, s, month) for s in rows]


async def create_income_source(session: AsyncSession, meta: WriteMeta, body) -> tuple[int, Any]:
    await _one(session, HouseholdParticipant, meta.ctx.id, body.participant_id, "Participant")
    await _account(session, meta.ctx.id, body.account_id)
    start = parse_month(body.start_month)
    src = HouseholdIncomeSource(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id,
                                participant_id=body.participant_id, name=body.name, kind=body.kind,
                                included=body.included, account_id=body.account_id, notes=body.notes, row_version=1)
    session.add(src)
    await session.flush()
    session.add(HouseholdIncomeVersion(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, source_id=src.id,
                                       effective_from=start, revision=1, kind="start",
                                       expected_net_pence=body.expected_net_pence))
    await session.flush()
    await session.refresh(src)
    after = await source_json(session, src, start)
    record_event(session, meta, "income_source.created", "income_source", src.id, None, after)
    return status.HTTP_201_CREATED, after


async def update_income_source(session: AsyncSession, meta: WriteMeta, source_id: uuid.UUID, body
                               ) -> tuple[int, Any]:
    src = await _one(session, HouseholdIncomeSource, meta.ctx.id, source_id, "Income source", lock=True)
    before = await source_json(session, src, this_month())
    if body.row_version != src.row_version:
        raise hh_error(409, "HH_STALE", "The income source changed since it was read.", current=before)
    for name, value in body.model_dump(exclude_unset=True, exclude={"row_version", "archived"}).items():
        setattr(src, name, value)
    if body.archived is not None:
        src.archived_at = (src.archived_at or func.now()) if body.archived else None
    src.row_version += 1
    src.updated_at = func.now()
    await session.flush()
    await session.refresh(src)
    after = await source_json(session, src, this_month())
    record_event(session, meta, "income_source.updated", "income_source", src.id, before, after)
    return status.HTTP_200_OK, after


async def add_income_version(session: AsyncSession, meta: WriteMeta, source_id: uuid.UUID, body
                             ) -> tuple[int, Any]:
    src = await _one(session, HouseholdIncomeSource, meta.ctx.id, source_id, "Income source", lock=True)
    month = parse_month(body.effective_month)
    versions, _, _ = await _income_rows(session, meta.ctx.id, src.id)
    _check_version_kind(versions, month, body.kind)
    if body.kind != "stop" and body.expected_net_pence is None:
        raise hh_error(422, "HH_SCHEDULE", "Say the expected take-home pay.")
    before = await source_json(session, src, month)
    session.add(HouseholdIncomeVersion(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, source_id=src.id, effective_from=month,
        revision=_next_revision(versions, month), kind=body.kind,
        expected_net_pence=body.expected_net_pence if body.expected_net_pence is not None else 0, note=body.note,
    ))
    await session.flush()
    after = await source_json(session, src, month)
    record_event(session, meta, f"income.version_{body.kind}", "income_source", src.id, before["month"],
                 after["month"])
    return status.HTTP_201_CREATED, after


async def record_income_actual(session: AsyncSession, meta: WriteMeta, source_id: uuid.UUID, body
                               ) -> tuple[int, Any]:
    src = await _one(session, HouseholdIncomeSource, meta.ctx.id, source_id, "Income source", lock=True)
    month = parse_month(body.month)
    txn = await _transaction(session, meta.ctx.id, body.transaction_id)
    if txn is not None and txn.type != "credit":
        raise hh_error(422, "HH_NOT_INCOME", "Income is linked to money coming in (a credit).")
    if body.kind == "actual" and body.amount_pence is None:
        raise hh_error(422, "HH_INCOME", "Say how much arrived.")
    period, _ = await _open_period(session, meta, month)
    revision = 1 + (await session.scalar(select(func.coalesce(func.max(HouseholdIncomeActual.revision), 0)).where(
        HouseholdIncomeActual.workspace_id == meta.ctx.id, HouseholdIncomeActual.source_id == src.id,
        HouseholdIncomeActual.period_id == period.id)) or 0)
    before = await source_json(session, src, month)
    session.add(HouseholdIncomeActual(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, source_id=src.id, period_id=period.id,
        revision=revision, kind=body.kind, amount_pence=body.amount_pence if body.kind == "actual" else None,
        deducted_pence=body.deducted_pence if body.kind == "actual" else None,
        transaction_id=body.transaction_id if body.kind == "actual" else None, note=body.note,
    ))
    await session.flush()
    after = await source_json(session, src, month)
    record_event(session, meta, f"income.actual_{body.kind}", "income_source", src.id, before["month"],
                 after["month"])
    return status.HTTP_201_CREATED, after


async def add_deduction_version(session: AsyncSession, meta: WriteMeta, source_id: uuid.UUID, body
                                ) -> tuple[int, Any]:
    src = await _one(session, HouseholdIncomeSource, meta.ctx.id, source_id, "Income source", lock=True)
    await _one(session, HouseholdCommitment, meta.ctx.id, body.commitment_id, "Commitment")
    month = parse_month(body.effective_month)
    rows = list((await session.scalars(select(HouseholdDeductionVersion).where(
        HouseholdDeductionVersion.workspace_id == meta.ctx.id, HouseholdDeductionVersion.source_id == src.id,
        HouseholdDeductionVersion.commitment_id == body.commitment_id))).all())
    _check_version_kind(rows, month, body.kind)
    if body.kind != "stop" and body.amount_pence is None:
        raise hh_error(422, "HH_SCHEDULE", "Say how much is deducted.")
    before = await source_json(session, src, month)
    session.add(HouseholdDeductionVersion(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, source_id=src.id, commitment_id=body.commitment_id,
        effective_from=month, revision=_next_revision(rows, month), kind=body.kind,
        amount_pence=body.amount_pence if body.amount_pence is not None else 0, note=body.note,
    ))
    await session.flush()
    after = await source_json(session, src, month)
    record_event(session, meta, f"deduction.version_{body.kind}", "income_source", src.id, before["month"],
                 after["month"])
    return status.HTTP_201_CREATED, after


# --- pots and the ledger -----------------------------------------------------------------

async def _entries(session, workspace_id, pot_ids: Optional[list[uuid.UUID]] = None) -> list[HouseholdPotEntry]:
    query = select(HouseholdPotEntry).where(HouseholdPotEntry.workspace_id == workspace_id)
    if pot_ids is not None:
        query = query.where(HouseholdPotEntry.pot_id.in_(pot_ids))
    return list((await session.scalars(query.order_by(HouseholdPotEntry.occurred_on,
                                                      HouseholdPotEntry.created_at))).all())


def _as_ledger(rows: Iterable[HouseholdPotEntry]) -> list[ledger.Entry]:
    return [ledger.Entry(pot=str(r.pot_id), kind=r.kind, amount_pence=r.amount_pence,
                         card=str(r.card_account_id) if r.card_account_id else None,
                         transaction=str(r.transaction_id) if r.transaction_id else None) for r in rows]


def _entry_json(r: HouseholdPotEntry) -> dict[str, Any]:
    return {
        "id": str(r.id), "pot_id": str(r.pot_id), "kind": r.kind, "amount_pence": r.amount_pence,
        "occurred_on": r.occurred_on.isoformat(),
        "card_account_id": str(r.card_account_id) if r.card_account_id else None,
        "transaction_id": str(r.transaction_id) if r.transaction_id else None,
        "commitment_id": str(r.commitment_id) if r.commitment_id else None,
        "related_entry_id": str(r.related_entry_id) if r.related_entry_id else None,
        "reverses_entry_id": str(r.reverses_entry_id) if r.reverses_entry_id else None,
        "note": r.note,
    }


async def pot_json(session, pot: HouseholdPot, month: date, with_entries: bool = False) -> dict[str, Any]:
    rows = await _entries(session, pot.workspace_id, [pot.id])
    state = ledger.pot_states(_as_ledger(rows)).get(str(pot.id), ledger.PotState())
    targets = list((await session.scalars(select(HouseholdPotTargetVersion).where(
        HouseholdPotTargetVersion.workspace_id == pot.workspace_id, HouseholdPotTargetVersion.pot_id == pot.id))).all())
    target = in_force(targets, month)
    out = {
        "id": str(pot.id), "name": pot.name, "kind": pot.kind,
        "linked_account_id": str(pot.linked_account_id) if pot.linked_account_id else None,
        "notes": pot.notes, "sort_order": pot.sort_order,
        "archived_at": pot.archived_at.isoformat() if pot.archived_at else None, "row_version": pot.row_version,
        "allocated_pence": state.allocated, "settled_pence": state.settled, "committed_pence": state.committed,
        "available_pence": state.available, "backing_pence": state.backing,
        "target": None if target is None else {"target_pence": target.target_pence,
                                               "monthly_allocation_pence": target.monthly_allocation_pence,
                                               "effective_from": month_text(target.effective_from)},
        "month": month_text(month),
    }
    if with_entries:
        out["entries"] = [_entry_json(r) for r in rows]
    return out


async def list_pots(session: AsyncSession, workspace_id: uuid.UUID, month: date, include_archived: bool
                    ) -> list[dict[str, Any]]:
    query = select(HouseholdPot).where(HouseholdPot.workspace_id == workspace_id)
    if not include_archived:
        query = query.where(HouseholdPot.archived_at.is_(None))
    pots = (await session.scalars(query.order_by(HouseholdPot.sort_order, HouseholdPot.name))).all()
    return [await pot_json(session, p, month) for p in pots]


async def get_pot(session: AsyncSession, workspace_id: uuid.UUID, pot_id: uuid.UUID, month: date) -> dict:
    return await pot_json(session, await _one(session, HouseholdPot, workspace_id, pot_id, "Pot"), month, True)


async def create_pot(session: AsyncSession, meta: WriteMeta, body) -> tuple[int, Any]:
    await _account(session, meta.ctx.id, body.linked_account_id)
    start = parse_month(body.start_month)
    pot = HouseholdPot(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, name=body.name, kind=body.kind,
                       linked_account_id=body.linked_account_id, notes=body.notes, row_version=1)
    session.add(pot)
    await session.flush()
    if body.target_pence is not None or body.monthly_allocation_pence:
        session.add(HouseholdPotTargetVersion(
            workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, pot_id=pot.id, effective_from=start, revision=1,
            kind="start", target_pence=body.target_pence, monthly_allocation_pence=body.monthly_allocation_pence or 0,
        ))
    await session.flush()
    await session.refresh(pot)
    after = await pot_json(session, pot, start)
    record_event(session, meta, "pot.created", "pot", pot.id, None, after)
    return status.HTTP_201_CREATED, after


async def update_pot(session: AsyncSession, meta: WriteMeta, pot_id: uuid.UUID, body) -> tuple[int, Any]:
    pot = await _one(session, HouseholdPot, meta.ctx.id, pot_id, "Pot", lock=True)
    before = await pot_json(session, pot, this_month())
    if body.row_version != pot.row_version:
        raise hh_error(409, "HH_STALE", "The pot changed since it was read.", current=before)
    if body.archived and before["available_pence"] != 0:
        raise hh_error(409, "HH_POT_NOT_EMPTY", "Release or transfer what is in the pot before archiving it.")
    for name, value in body.model_dump(exclude_unset=True, exclude={"row_version", "archived"}).items():
        setattr(pot, name, value)
    if body.archived is not None:
        pot.archived_at = (pot.archived_at or func.now()) if body.archived else None
    pot.row_version += 1
    pot.updated_at = func.now()
    await session.flush()
    await session.refresh(pot)
    after = await pot_json(session, pot, this_month())
    record_event(session, meta, "pot.updated", "pot", pot.id, before, after)
    return status.HTTP_200_OK, after


async def add_pot_target(session: AsyncSession, meta: WriteMeta, pot_id: uuid.UUID, body) -> tuple[int, Any]:
    pot = await _one(session, HouseholdPot, meta.ctx.id, pot_id, "Pot", lock=True)
    month = parse_month(body.effective_month)
    rows = list((await session.scalars(select(HouseholdPotTargetVersion).where(
        HouseholdPotTargetVersion.workspace_id == meta.ctx.id, HouseholdPotTargetVersion.pot_id == pot.id))).all())
    _check_version_kind(rows, month, body.kind)
    before = await pot_json(session, pot, month)
    session.add(HouseholdPotTargetVersion(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, pot_id=pot.id, effective_from=month,
        revision=_next_revision(rows, month), kind=body.kind, target_pence=body.target_pence,
        monthly_allocation_pence=body.monthly_allocation_pence or 0, note=body.note,
    ))
    await session.flush()
    after = await pot_json(session, pot, month)
    record_event(session, meta, f"pot.target_{body.kind}", "pot", pot.id, before["target"], after["target"])
    return status.HTTP_201_CREATED, after


# --- claims (proposal 3.2) -----------------------------------------------------------------

async def _claim(session: AsyncSession, meta: WriteMeta, txn: Transaction, pence: int) -> None:
    """Claim `pence` of a transaction (negative gives a claim back), under its lock row."""
    eligible = abs(to_pence(Decimal(txn.amount)))
    row = await session.scalar(select(HouseholdTxnClaim).where(
        HouseholdTxnClaim.workspace_id == meta.ctx.id, HouseholdTxnClaim.transaction_id == txn.id).with_for_update())
    if row is None:
        try:
            async with session.begin_nested():
                session.add(HouseholdTxnClaim(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id,
                                              transaction_id=txn.id, eligible_pence=eligible, claimed_pence=0))
        except IntegrityError:
            pass  # created by a request running at the same time: lock that one below
        row = await session.scalar(select(HouseholdTxnClaim).where(
            HouseholdTxnClaim.workspace_id == meta.ctx.id, HouseholdTxnClaim.transaction_id == txn.id)
            .with_for_update())
    assert row is not None
    row.eligible_pence = eligible
    try:
        ledger.check_claim(eligible, row.claimed_pence, pence)
    except ledger.LedgerError as error:
        raise hh_error(409, "HH_OVER_CLAIMED", str(error).split(": ", 1)[-1],
                       eligible_pence=eligible, claimed_pence=row.claimed_pence) from None
    row.claimed_pence += pence
    row.updated_at = func.now()


CLAIMING = {"allocation", "release", "debit_spend", "card_spend", "card_repaid", "refund"}


async def add_entry(session: AsyncSession, meta: WriteMeta, pot_id: uuid.UUID, body) -> tuple[int, Any]:
    pot = await _one(session, HouseholdPot, meta.ctx.id, pot_id, "Pot", lock=True)
    if pot.archived_at is not None:
        raise hh_error(409, "HH_ARCHIVED", "This pot is archived.")
    card = await _account(session, meta.ctx.id, body.card_account_id, card=True) if body.card_account_id else None
    if body.kind in ledger.CARD_KINDS and card is None:
        raise hh_error(422, "HH_ENTRY", f"A {body.kind} entry names the credit card it is on.")
    if body.kind not in ledger.CARD_KINDS and card is not None:
        raise hh_error(422, "HH_ENTRY", f"A {body.kind} entry is not on a card.")
    txn = await _transaction(session, meta.ctx.id, body.transaction_id)
    if txn is not None and card is not None and txn.account_id != card.id and body.kind in ("card_spend", "refund"):
        raise hh_error(422, "HH_ENTRY", "A card purchase or refund is a transaction on that card.")
    if body.commitment_id is not None:
        await _one(session, HouseholdCommitment, meta.ctx.id, body.commitment_id, "Commitment")
    if body.related_entry_id is not None:
        related = await _one(session, HouseholdPotEntry, meta.ctx.id, body.related_entry_id, "Related entry")
        if body.kind in ("refund", "card_repaid") and related.kind != "card_spend":
            raise hh_error(422, "HH_ENTRY", "A refund or repayment relates to a card purchase.")
    try:
        ledger.validate(ledger.Entry(str(pot.id), body.kind, body.amount_pence, card=str(card.id) if card else None))
    except ledger.LedgerError as error:
        raise hh_error(422, "HH_ENTRY", str(error)) from None
    if txn is not None and body.kind in CLAIMING:
        await _claim(session, meta, txn, body.amount_pence)
    occurred = body.occurred_on or (txn.date if txn is not None else app_today())
    period = await _period_id(session, meta.ctx.id, occurred.replace(day=1))
    before = await pot_json(session, pot, this_month())
    entry = HouseholdPotEntry(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, pot_id=pot.id, kind=body.kind,
        amount_pence=body.amount_pence, occurred_on=occurred, period_id=period,
        card_account_id=card.id if card else None, transaction_id=body.transaction_id,
        commitment_id=body.commitment_id, related_entry_id=body.related_entry_id, note=body.note,
    )
    session.add(entry)
    await session.flush()
    after = await pot_json(session, pot, this_month())
    record_event(session, meta, f"pot_entry.{body.kind}", "pot_entry", entry.id,
                 {k: before[k] for k in ("available_pence", "committed_pence", "settled_pence", "allocated_pence")},
                 {**_entry_json(entry), **{k: after[k] for k in ("available_pence", "committed_pence",
                                                                 "settled_pence", "allocated_pence")}})
    return status.HTTP_201_CREATED, {"entry": _entry_json(entry), "pot": after}


async def transfer(session: AsyncSession, meta: WriteMeta, body) -> tuple[int, Any]:
    """Move money from one pot to another: a transfer_out and a transfer_in that point at each other."""
    if body.from_pot_id == body.to_pot_id:
        raise hh_error(422, "HH_ENTRY", "Choose two different pots.")
    source = await _one(session, HouseholdPot, meta.ctx.id, body.from_pot_id, "Pot", lock=True)
    target = await _one(session, HouseholdPot, meta.ctx.id, body.to_pot_id, "Pot", lock=True)
    if source.archived_at or target.archived_at:
        raise hh_error(409, "HH_ARCHIVED", "One of these pots is archived.")
    occurred = body.occurred_on or app_today()
    out = HouseholdPotEntry(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, pot_id=source.id,
                            kind="transfer_out", amount_pence=body.amount_pence, occurred_on=occurred, note=body.note)
    session.add(out)
    await session.flush()
    into = HouseholdPotEntry(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, pot_id=target.id,
                             kind="transfer_in", amount_pence=body.amount_pence, occurred_on=occurred,
                             related_entry_id=out.id, note=body.note)
    session.add(into)
    await session.flush()
    payload = {"from": await pot_json(session, source, this_month()), "to": await pot_json(session, target, this_month()),
               "entries": [_entry_json(out), _entry_json(into)]}
    record_event(session, meta, "pot.transfer", "pot_entry", out.id, None, payload["entries"])
    return status.HTTP_201_CREATED, payload


async def reverse_entry(session: AsyncSession, meta: WriteMeta, entry_id: uuid.UUID, note: Optional[str]
                        ) -> tuple[int, Any]:
    """Undo an entry with its opposite (entries are never edited). A claim it made is given back."""
    entry = await _one(session, HouseholdPotEntry, meta.ctx.id, entry_id, "Pot entry", lock=True)
    if entry.reverses_entry_id is not None:
        raise hh_error(409, "HH_ENTRY", "A reversal cannot itself be reversed; record the entry again.")
    already = await session.scalar(select(HouseholdPotEntry.id).where(HouseholdPotEntry.reverses_entry_id == entry.id))
    if already is not None:
        raise hh_error(409, "HH_ALREADY_REVERSED", "This entry has already been reversed.")
    pot = await _one(session, HouseholdPot, meta.ctx.id, entry.pot_id, "Pot", lock=True)
    if entry.transaction_id is not None and entry.kind in CLAIMING:
        txn = await _transaction(session, meta.ctx.id, entry.transaction_id)
        assert txn is not None
        await _claim(session, meta, txn, -entry.amount_pence)
    reversal = HouseholdPotEntry(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, pot_id=entry.pot_id, kind=entry.kind,
        amount_pence=-entry.amount_pence, occurred_on=app_today(), period_id=entry.period_id,
        card_account_id=entry.card_account_id, transaction_id=entry.transaction_id,
        commitment_id=entry.commitment_id, reverses_entry_id=entry.id, note=note,
    )
    session.add(reversal)
    await session.flush()
    after = await pot_json(session, pot, this_month())
    record_event(session, meta, "pot_entry.reversed", "pot_entry", entry.id, _entry_json(entry),
                 _entry_json(reversal))
    return status.HTTP_201_CREATED, {"entry": _entry_json(reversal), "pot": after}


# --- the household's money (5.1 and 5.5) ------------------------------------------------------

async def money_state(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, Any]:
    """Pot figures, cash backing, unallocated cash and the section 5.5 findings.

    Household cash is the current balance of the accounts the household owns
    (hh_ownership) or that a pot is linked to, other than cards and loans;
    card liability is what each household card owes."""
    from app.household.planner import reserved_pence
    from app.services.account_service import get_accounts

    owned = set((await session.scalars(select(HouseholdOwnership.account_id).where(
        HouseholdOwnership.workspace_id == workspace_id))).all())
    linked = set((await session.scalars(select(HouseholdPot.linked_account_id).where(
        HouseholdPot.workspace_id == workspace_id, HouseholdPot.linked_account_id.is_not(None)))).all())
    rows = await _entries(session, workspace_id)
    cards_with_entries = {r.card_account_id for r in rows if r.card_account_id}
    cash = 0
    liabilities: dict[str, int] = {}
    for acc in await get_accounts(session, workspace_id):
        acc_id = uuid.UUID(str(acc["id"]))
        balance = to_pence(Decimal(str(acc.get("current_balance") or 0)))
        if acc["type"] == "credit_card":
            if acc_id in owned or acc_id in cards_with_entries:
                liabilities[str(acc_id)] = -balance
        elif acc["type"] != "loan" and (acc_id in owned or acc_id in linked):
            cash += balance
    reserved = await reserved_pence(session, workspace_id, this_month())
    state = ledger.money_state(_as_ledger(rows), ledger.Money(actual_cash=cash, card_liability=liabilities,
                                                              reserved=reserved))
    pots = {str(p.id): p.name for p in (await session.scalars(select(HouseholdPot).where(
        HouseholdPot.workspace_id == workspace_id))).all()}
    return {
        "actual_cash_pence": cash, "card_liability_pence": liabilities, "reserved_pence": reserved,
        "total_backing_pence": state.total_backing, "total_available_pence": state.total_available,
        "total_committed_pence": state.total_committed, "unallocated_pence": state.unallocated,
        "pots": [{"id": pid, "name": pots.get(pid), "available_pence": s.available, "backing_pence": s.backing,
                  "committed_pence": s.committed} for pid, s in state.pots.items()],
        "findings": list(state.findings),
    }
