"""Cards and loans: terms, opening balances, statements, calibration and forecasts
(Wave 7, proposal section 7). The interest rules live in app/household/debt.py
(pure); this module reads and records.

Forecasts are worked out on read and never stored, and never written as
transactions (7.5). Every forecast figure carries an "Estimate" label naming
its method; statement figures are what the lender charged and are labelled
"Charged". The two are returned side by side and never added together.
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.app_clock import app_today
from app.household import debt as rules
from app.household.commitments import to_pence
from app.household.errors import hh_error
from app.household.models import (
    HouseholdDebt,
    HouseholdDebtBucket,
    HouseholdDebtStatement,
    HouseholdDebtTermsVersion,
    HouseholdParticipant,
)
from app.household.money import _account, _check_version_kind, _one, _transaction, in_force
from app.household.services import WriteMeta, record_event
from app.models.transaction import Transaction

ESTIMATE, CHARGED = "Estimate", "Charged"


# --- rows to rules --------------------------------------------------------------------------

def to_terms(debt: HouseholdDebt, row: HouseholdDebtTermsVersion) -> rules.Terms:
    m = row.minimum_rule or {}
    try:
        terms = rules.Terms(
            kind=debt.kind, accrual=row.accrual, posting=row.posting, balance_basis=row.balance_basis,
            rounding=row.rounding,
            minimum=rules.MinimumRule(kind=m.get("kind", "interest_fees_percent"),
                                      percent=rules.rate(str(m.get("percent", "1"))),
                                      floor=int(m.get("floor_pence", 500)),
                                      percent_b=rules.rate(str(m.get("percent_b", "0")))),
            annual_fee=row.annual_fee_pence, annual_fee_month=row.annual_fee_month,
            interest_free=row.interest_free, payment_day=row.payment_day, loan_payment=row.loan_payment_pence,
        )
        terms.check()
    except rules.DebtError as error:
        raise hh_error(422, "HH_DEBT_TERMS", str(error)) from None
    return terms


def to_bucket(row: HouseholdDebtTermsVersion, kind: str, balance: int) -> rules.Bucket:
    spec = (row.rates or {}).get(kind)
    if spec is None:
        raise hh_error(422, "HH_DEBT_TERMS", f"The terms give no rate for the {kind.replace('_', ' ')} balance.")
    promo_end = date.fromisoformat(spec["promo_end"]) if spec.get("promo_end") else None
    post = rules.rate(spec["post_promo_rate"]) if spec.get("post_promo_rate") else None
    return rules.Bucket(kind, balance, rules.rate(spec["rate"]), promo_end=promo_end, post_promo_rate=post)


# --- reading ----------------------------------------------------------------------------------

async def _terms_rows(session, workspace_id, debt_id) -> list[HouseholdDebtTermsVersion]:
    return list((await session.scalars(select(HouseholdDebtTermsVersion).where(
        HouseholdDebtTermsVersion.workspace_id == workspace_id, HouseholdDebtTermsVersion.debt_id == debt_id)
        .order_by(HouseholdDebtTermsVersion.effective_from, HouseholdDebtTermsVersion.revision))).all())


async def _bucket_rows(session, workspace_id, debt_id) -> list[HouseholdDebtBucket]:
    return list((await session.scalars(select(HouseholdDebtBucket).where(
        HouseholdDebtBucket.workspace_id == workspace_id, HouseholdDebtBucket.debt_id == debt_id)
        .order_by(HouseholdDebtBucket.opened_on, HouseholdDebtBucket.created_at))).all())


async def _statements(session, workspace_id, debt_id) -> list[HouseholdDebtStatement]:
    """The statement in force for each date (highest revision; `clear` removes it)."""
    rows = (await session.scalars(select(HouseholdDebtStatement).where(
        HouseholdDebtStatement.workspace_id == workspace_id, HouseholdDebtStatement.debt_id == debt_id)
        .order_by(HouseholdDebtStatement.statement_date, HouseholdDebtStatement.revision))).all()
    latest: dict[date, HouseholdDebtStatement] = {}
    for r in rows:
        latest[r.statement_date] = r
    return [r for _, r in sorted(latest.items()) if r.kind == "statement"]


def _terms_on(rows: list[HouseholdDebtTermsVersion], on: date) -> HouseholdDebtTermsVersion:
    row = in_force(rows, on)
    if row is None:
        # Before the first terms: use the first, so an older statement can still be read.
        row = rows[0] if rows and rows[0].kind != "stop" else None
    if row is None:
        raise hh_error(422, "HH_DEBT_TERMS", "This debt has no terms in force.")
    return row


def _statement_json(s: HouseholdDebtStatement) -> dict[str, Any]:
    return {"statement_date": s.statement_date.isoformat(), "revision": s.revision, "label": CHARGED,
            "balance_pence": s.balance_pence, "interest_charged_pence": s.interest_charged_pence,
            "minimum_due_pence": s.minimum_due_pence,
            "payment_due_date": s.payment_due_date.isoformat() if s.payment_due_date else None,
            "transaction_id": str(s.transaction_id) if s.transaction_id else None, "note": s.note}


def _terms_json(row: HouseholdDebtTermsVersion) -> dict[str, Any]:
    return {"effective_from": row.effective_from.isoformat(), "revision": row.revision, "kind": row.kind,
            "accrual": row.accrual, "posting": row.posting, "balance_basis": row.balance_basis,
            "rounding": row.rounding, "rates": row.rates, "minimum_rule": row.minimum_rule,
            "annual_fee_pence": row.annual_fee_pence, "annual_fee_month": row.annual_fee_month,
            "fees_bear_interest": row.fees_bear_interest, "interest_free": row.interest_free,
            "payment_day": row.payment_day, "loan_payment_pence": row.loan_payment_pence,
            "loan_term_months": row.loan_term_months, "note": row.note}


async def debt_json(session: AsyncSession, d: HouseholdDebt) -> dict[str, Any]:
    terms_rows = await _terms_rows(session, d.workspace_id, d.id)
    current = in_force(terms_rows, app_today())
    buckets = [b for b in await _bucket_rows(session, d.workspace_id, d.id) if b.archived_at is None]
    statements = await _statements(session, d.workspace_id, d.id)
    return {
        "id": str(d.id), "name": d.name, "kind": d.kind, "account_id": str(d.account_id) if d.account_id else None,
        "participant_id": str(d.participant_id) if d.participant_id else None, "notes": d.notes,
        "sort_order": d.sort_order, "archived_at": d.archived_at.isoformat() if d.archived_at else None,
        "row_version": d.row_version,
        "terms": _terms_json(current) if current else None,
        "method_label": to_terms(d, current).label if current else None,
        "terms_history": [_terms_json(r) for r in terms_rows],
        "buckets": [{"id": str(b.id), "kind": b.kind, "opening_pence": b.opening_pence,
                     "opened_on": b.opened_on.isoformat()} for b in buckets],
        "statements": [_statement_json(s) for s in statements],
    }


async def list_debts(session: AsyncSession, workspace_id: uuid.UUID, include_archived: bool) -> list[dict[str, Any]]:
    query = select(HouseholdDebt).where(HouseholdDebt.workspace_id == workspace_id)
    if not include_archived:
        query = query.where(HouseholdDebt.archived_at.is_(None))
    rows = (await session.scalars(query.order_by(HouseholdDebt.sort_order, HouseholdDebt.created_at))).all()
    return [await debt_json(session, d) for d in rows]


async def get_debt(session: AsyncSession, workspace_id: uuid.UUID, debt_id: uuid.UUID) -> dict[str, Any]:
    return await debt_json(session, await _one(session, HouseholdDebt, workspace_id, debt_id, "Debt"))


# --- writing ------------------------------------------------------------------------------------

def _terms_row(meta: WriteMeta, debt_id: uuid.UUID, body, revision: int) -> HouseholdDebtTermsVersion:
    return HouseholdDebtTermsVersion(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, debt_id=debt_id, effective_from=body.effective_from,
        revision=revision, kind=body.kind, accrual=body.accrual, posting=body.posting,
        balance_basis=body.balance_basis, rounding=body.rounding,
        rates={k: v.model_dump(mode="json") for k, v in body.rates.items()},
        minimum_rule=body.minimum_rule.model_dump(mode="json"), annual_fee_pence=body.annual_fee_pence,
        annual_fee_month=body.annual_fee_month, fees_bear_interest=body.fees_bear_interest,
        interest_free=body.interest_free, payment_day=body.payment_day, loan_payment_pence=body.loan_payment_pence,
        loan_term_months=body.loan_term_months, note=body.note,
    )


def _check_buckets(terms: HouseholdDebtTermsVersion, buckets) -> None:
    kinds = [b.kind for b in buckets]
    if len(set(kinds)) != len(kinds):
        raise hh_error(422, "HH_DEBT_BUCKETS", "Give each balance type once.")
    for b in buckets:
        to_bucket(terms, b.kind, b.balance_pence)


async def create_debt(session: AsyncSession, meta: WriteMeta, body) -> tuple[int, Any]:
    if body.participant_id is not None:
        await _one(session, HouseholdParticipant, meta.ctx.id, body.participant_id, "Participant")
    await _account(session, meta.ctx.id, body.account_id)
    first_terms = body.terms.model_copy(update={"kind": "start"})
    d = HouseholdDebt(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, name=body.name, kind=body.kind,
                      account_id=body.account_id, participant_id=body.participant_id, notes=body.notes,
                      row_version=1)
    session.add(d)
    await session.flush()
    terms = _terms_row(meta, d.id, first_terms, 1)
    to_terms(d, terms)
    _check_buckets(terms, body.buckets)
    session.add(terms)
    for b in body.buckets:
        session.add(HouseholdDebtBucket(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, debt_id=d.id,
                                        kind=b.kind, opening_pence=b.balance_pence, opened_on=body.opened_on))
    await session.flush()
    await session.refresh(d)
    after = await debt_json(session, d)
    record_event(session, meta, "debt.created", "debt", d.id, None, after)
    return status.HTTP_201_CREATED, after


async def update_debt(session: AsyncSession, meta: WriteMeta, debt_id: uuid.UUID, body) -> tuple[int, Any]:
    d = await _one(session, HouseholdDebt, meta.ctx.id, debt_id, "Debt", lock=True)
    before = await debt_json(session, d)
    if body.row_version != d.row_version:
        raise hh_error(409, "HH_STALE", "The debt changed since it was read.", current=before)
    changes = body.model_dump(exclude_unset=True, exclude={"row_version", "archived"})
    if "account_id" in changes:
        await _account(session, meta.ctx.id, changes["account_id"])
    for name, value in changes.items():
        setattr(d, name, value)
    if body.archived is not None:
        d.archived_at = (d.archived_at or func.now()) if body.archived else None
    d.row_version += 1
    d.updated_at = func.now()
    await session.flush()
    await session.refresh(d)
    after = await debt_json(session, d)
    record_event(session, meta, "debt.updated", "debt", d.id, before, after)
    return status.HTTP_200_OK, after


async def add_terms(session: AsyncSession, meta: WriteMeta, debt_id: uuid.UUID, body) -> tuple[int, Any]:
    d = await _one(session, HouseholdDebt, meta.ctx.id, debt_id, "Debt", lock=True)
    rows = await _terms_rows(session, meta.ctx.id, d.id)
    _check_version_kind(rows, body.effective_from, body.kind)
    revision = 1 + max((r.revision for r in rows if r.effective_from == body.effective_from), default=0)
    row = _terms_row(meta, d.id, body, revision)
    if body.kind != "stop":
        to_terms(d, row)
    before = await debt_json(session, d)
    session.add(row)
    await session.flush()
    after = await debt_json(session, d)
    record_event(session, meta, f"debt.terms_{body.kind}", "debt", d.id, before["terms"], _terms_json(row))
    return status.HTTP_201_CREATED, after


async def add_statement(session: AsyncSession, meta: WriteMeta, debt_id: uuid.UUID, body) -> tuple[int, Any]:
    d = await _one(session, HouseholdDebt, meta.ctx.id, debt_id, "Debt", lock=True)
    if body.kind == "statement" and body.balance_pence is None:
        raise hh_error(422, "HH_DEBT_STATEMENT", "A statement needs its balance.")
    await _transaction(session, meta.ctx.id, body.transaction_id)
    revision = 1 + (await session.scalar(select(func.coalesce(func.max(HouseholdDebtStatement.revision), 0)).where(
        HouseholdDebtStatement.workspace_id == meta.ctx.id, HouseholdDebtStatement.debt_id == d.id,
        HouseholdDebtStatement.statement_date == body.statement_date)) or 0)
    row = HouseholdDebtStatement(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, debt_id=d.id, statement_date=body.statement_date,
        revision=revision, kind=body.kind, balance_pence=body.balance_pence if body.kind == "statement" else None,
        interest_charged_pence=body.interest_charged_pence, minimum_due_pence=body.minimum_due_pence,
        payment_due_date=body.payment_due_date, transaction_id=body.transaction_id, note=body.note)
    session.add(row)
    await session.flush()
    calibration = await calibrate(session, d, row) if body.kind == "statement" else None
    if body.buckets is not None and body.kind == "statement":
        if sum(b.balance_pence for b in body.buckets) != body.balance_pence:
            raise hh_error(422, "HH_DEBT_BUCKETS", "The balance types must add up to the statement balance.")
        terms = _terms_on(await _terms_rows(session, meta.ctx.id, d.id), body.statement_date)
        _check_buckets(terms, body.buckets)
        for old in await _bucket_rows(session, meta.ctx.id, d.id):
            if old.archived_at is None:
                old.archived_at = func.now()
                old.row_version += 1
        for b in body.buckets:
            session.add(HouseholdDebtBucket(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, debt_id=d.id,
                                            kind=b.kind, opening_pence=b.balance_pence, opened_on=body.statement_date))
        await session.flush()
    after = {"statement": _statement_json(row) if body.kind == "statement" else None,
             "calibration": calibration, "debt": await debt_json(session, d)}
    record_event(session, meta, f"debt.statement_{body.kind}", "debt", d.id, None,
                 {"statement_date": body.statement_date.isoformat(), "revision": revision,
                  "calibration": calibration})
    return status.HTTP_201_CREATED, after


# --- calibration and forecast ------------------------------------------------------------------

def _opening(d: HouseholdDebt, terms: HouseholdDebtTermsVersion, buckets: list[HouseholdDebtBucket], on: date,
             balance: Optional[int]) -> list[rules.Bucket]:
    """The balances by type as at a statement: the buckets recorded from it, else the
    whole balance at the purchase rate (or the only rate the terms give)."""
    mine = [b for b in buckets if b.opened_on == on]
    if mine:
        latest: dict[str, HouseholdDebtBucket] = {}
        for b in mine:
            latest[b.kind] = b
        return [to_bucket(terms, k, b.opening_pence) for k, b in latest.items()]
    kind = "purchase" if "purchase" in (terms.rates or {}) else next(iter(terms.rates or {"purchase": None}))
    return [to_bucket(terms, kind, balance or 0)]


async def _movements(session: AsyncSession, d: HouseholdDebt, after: date, until: date,
                     skip: Optional[uuid.UUID]) -> list[tuple[date, int]]:
    """Spending (+) and payments (-) on the linked Securo account in (after, until]."""
    if d.account_id is None:
        return []
    rows = (await session.scalars(select(Transaction).where(
        Transaction.workspace_id == d.workspace_id, Transaction.account_id == d.account_id,
        Transaction.date > after, Transaction.date <= until))).all()
    out = []
    for t in rows:
        if skip is not None and t.id == skip:
            continue
        amount = abs(to_pence(Decimal(t.amount)))
        out.append((t.date, amount if t.type == "debit" else -amount))
    return out


async def calibrate(session: AsyncSession, d: HouseholdDebt, statement: HouseholdDebtStatement
                    ) -> Optional[dict[str, Any]]:
    """7.4: work out the last cycle with the current settings and compare it with what
    the lender charged. Suggests checking the settings; never changes them."""
    if statement.interest_charged_pence is None:
        return None
    earlier = [s for s in await _statements(session, d.workspace_id, d.id) if s.statement_date < statement.statement_date]
    if not earlier:
        return None
    prev = earlier[-1]
    terms_row = _terms_on(await _terms_rows(session, d.workspace_id, d.id), statement.statement_date)
    terms = to_terms(d, terms_row)
    opening = _opening(d, terms_row, await _bucket_rows(session, d.workspace_id, d.id), prev.statement_date,
                       prev.balance_pence)
    moves = await _movements(session, d, prev.statement_date, statement.statement_date, statement.transaction_id)
    paid = -sum(a for day, a in moves if a < 0 and (prev.payment_due_date is None or day <= prev.payment_due_date))
    days = (statement.statement_date - prev.statement_date).days
    estimated, by = rules.cycle_with_movements(
        opening, prev.statement_date, days, terms,
        [((day - prev.statement_date).days, a) for day, a in moves],
        interest_free=paid >= (prev.balance_pence or 0))
    result = rules.calibrate(estimated, statement.interest_charged_pence, terms.label)
    return {"estimated_pence": result.estimated, "estimated_label": result.label,
            "charged_pence": result.charged, "charged_label": CHARGED, "difference_pence": result.difference,
            "check_settings": result.check_settings, "by_bucket": by,
            "message": ("The estimate is more than £1 or 2% away from what was charged: check the interest "
                        "settings against the statement.") if result.check_settings else None}


async def forecast(session: AsyncSession, workspace_id: uuid.UUID, debt_id: uuid.UUID,
                   payment_pence: Optional[int], months: int) -> dict[str, Any]:
    d = await _one(session, HouseholdDebt, workspace_id, debt_id, "Debt")
    statements = await _statements(session, workspace_id, d.id)
    buckets = [b for b in await _bucket_rows(session, workspace_id, d.id) if b.archived_at is None]
    terms_rows = await _terms_rows(session, workspace_id, d.id)
    if statements and (not buckets or statements[-1].statement_date >= max(b.opened_on for b in buckets)):
        start, balance = statements[-1].statement_date, statements[-1].balance_pence
    elif buckets:
        start, balance = max(b.opened_on for b in buckets), None
    else:
        raise hh_error(422, "HH_DEBT_BALANCE", "Record a statement or an opening balance first.")
    terms_row = _terms_on(terms_rows, start)
    terms = to_terms(d, terms_row)
    opening = _opening(d, terms_row, buckets, start, balance)
    if d.kind == "loan" and terms.loan_payment is None and payment_pence is None:
        if terms_row.loan_term_months is None:
            raise hh_error(422, "HH_DEBT_TERMS", "Give the loan's monthly payment or its term.")
        total = sum(b.balance for b in opening)
        terms = replace(terms, loan_payment=rules.loan_payment(total, opening[0].rate,
                                                               terms_row.loan_term_months, terms.accrual))
    try:
        result = rules.forecast(opening, terms, start, months=months, payment=payment_pence)
    except rules.DebtError as error:
        raise hh_error(422, "HH_DEBT_TERMS", str(error)) from None
    return {
        "debt_id": str(d.id), "name": d.name, "kind": d.kind, "from": start.isoformat(),
        "label": result.label, "estimate": True,
        "cycles": [{"statement_date": c.statement_date.isoformat(), "opening_pence": c.opening,
                    "interest_pence": c.interest, "fees_pence": c.fees, "payment_pence": c.payment,
                    "closing_pence": c.closing, "minimum_pence": c.minimum, "interest_by_bucket": c.by_bucket,
                    "label": c.label} for c in result.cycles],
        "total_interest_pence": result.total_interest, "total_interest_label": result.label,
        "cleared_on": result.cleared_on.isoformat() if result.cleared_on else None,
        "warnings": list(result.warnings),
        # What the lender really charged, shown beside the estimate and never added to it (7.5).
        "charged": [_statement_json(s) for s in statements],
    }
