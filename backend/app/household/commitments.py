"""Periods and commitments (Wave 3): one commitments experience over Securo's
recurring rows and household-only items (proposal 2.4).

- Adopting a Securo recurring row makes a commitment whose first version copies
  the row's current terms, and turns the row's auto_generate off, so Securo
  stops creating placeholder transactions. Adopting a row twice is refused.
- Household edits are new versions (append-only); the terms in force for the
  current month are written through to the recurring row so Securo's own views
  stay right.
- An edit made on Securo's recurring page is noticed the next time the
  commitments are read (the row no longer matches what the household last
  saw or wrote) and captured as a version with source `securo_edit`.
- Release ends the plan's last version and gives the row back to Securo with
  auto_generate as it was before adoption. Nothing is deleted.

Amounts are integer pence; Securo's Numeric amounts are converted exactly, and
a fraction of a penny is refused, never rounded.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.app_clock import app_today
from app.household import schedule
from app.household.errors import hh_error
from app.household.models import (
    HouseholdCommitment,
    HouseholdCommitmentOverride,
    HouseholdCommitmentVersion,
    HouseholdParticipant,
    HouseholdPeriod,
)
from app.household.services import WriteMeta, get_settings_row, record_event
from app.models.recurring_transaction import RecurringTransaction

# --- conversions --------------------------------------------------------------


def to_pence(amount: Decimal) -> int:
    pence = Decimal(amount) * 100
    if pence != pence.to_integral_value():
        raise hh_error(422, "HH_FRACTIONAL_PENNY", f"{amount} is not a whole number of pence.")
    return int(pence)


def from_pence(pence: int) -> Decimal:
    return (Decimal(pence) / 100).quantize(Decimal("0.01"))


def parse_month(value: str) -> date:
    try:
        year, month = value.split("-")
        return date(int(year), int(month), 1)
    except (ValueError, TypeError):
        raise hh_error(422, "HH_BAD_MONTH", "Months are written YYYY-MM.") from None


def month_text(month: date) -> str:
    return month.strftime("%Y-%m")


def this_month() -> date:
    return schedule.month_start(app_today())


def to_terms(row: HouseholdCommitmentVersion) -> schedule.Terms:
    return schedule.Terms(
        effective_from=row.effective_from, revision=row.revision, kind=row.kind,
        amount_pence=row.amount_pence, frequency=row.frequency, due_day=row.due_day,
        anchor_date=row.anchor_date, responsibility=row.responsibility,
        responsible_participant_id=str(row.responsible_participant_id) if row.responsible_participant_id else None,
        funding=row.funding,
        payer_participant_id=str(row.payer_participant_id) if row.payer_participant_id else None,
        funding_pot_id=str(row.funding_pot_id) if row.funding_pot_id else None,
    )


# --- reading ------------------------------------------------------------------

async def _versions(session: AsyncSession, workspace_id: uuid.UUID, commitment_id: uuid.UUID
                    ) -> list[HouseholdCommitmentVersion]:
    return list((await session.scalars(
        select(HouseholdCommitmentVersion)
        .where(HouseholdCommitmentVersion.workspace_id == workspace_id,
               HouseholdCommitmentVersion.commitment_id == commitment_id)
        .order_by(HouseholdCommitmentVersion.effective_from, HouseholdCommitmentVersion.revision)
    )).all())


async def _override_for(session: AsyncSession, workspace_id: uuid.UUID, commitment_id: uuid.UUID,
                        month: date) -> Optional[schedule.Override]:
    rows = (await session.scalars(
        select(HouseholdCommitmentOverride)
        .join(HouseholdPeriod, (HouseholdPeriod.id == HouseholdCommitmentOverride.period_id)
              & (HouseholdPeriod.workspace_id == HouseholdCommitmentOverride.workspace_id))
        .where(HouseholdCommitmentOverride.workspace_id == workspace_id,
               HouseholdCommitmentOverride.commitment_id == commitment_id,
               HouseholdPeriod.month == month)
    )).all()
    return schedule.latest_override(
        schedule.Override(revision=r.revision, kind=r.kind, amount_pence=r.amount_pence) for r in rows
    )


def _version_json(row: HouseholdCommitmentVersion, until: Optional[date], in_force: bool) -> dict[str, Any]:
    return {
        "id": str(row.id), "effective_from": month_text(row.effective_from),
        "until": month_text(until) if until else None, "revision": row.revision, "kind": row.kind,
        "source": row.source, "amount_pence": row.amount_pence, "frequency": row.frequency,
        "due_day": row.due_day, "anchor_date": row.anchor_date.isoformat(),
        "responsibility": row.responsibility,
        "responsible_participant_id": str(row.responsible_participant_id) if row.responsible_participant_id else None,
        "funding": row.funding,
        "payer_participant_id": str(row.payer_participant_id) if row.payer_participant_id else None,
        "funding_pot_id": str(row.funding_pot_id) if row.funding_pot_id else None,
        "note": row.note, "in_timeline": in_force, "created_at": row.created_at.isoformat(),
    }


async def commitment_json(session: AsyncSession, commitment: HouseholdCommitment, month: date) -> dict[str, Any]:
    rows = await _versions(session, commitment.workspace_id, commitment.id)
    timeline = schedule.resolve(to_terms(r) for r in rows)
    in_timeline = {(t.effective_from, t.revision) for t in timeline}
    until = {t.effective_from: u for _, u, t in schedule.ranges(timeline)}
    override = await _override_for(session, commitment.workspace_id, commitment.id, month)
    plan = schedule.plan_month(timeline, month, override)
    return {
        "id": str(commitment.id), "name": commitment.name, "kind": commitment.kind, "source": commitment.source,
        "recurring_transaction_id": str(commitment.recurring_transaction_id)
        if commitment.recurring_transaction_id else None,
        "notes": commitment.notes, "sort_order": commitment.sort_order,
        "archived_at": commitment.archived_at.isoformat() if commitment.archived_at else None,
        "row_version": commitment.row_version,
        "month": {
            "month": month_text(month), "status": plan.status, "amount_pence": plan.amount_pence,
            "due_dates": [d.isoformat() for d in plan.due_dates], "overridden": plan.overridden,
            "override": None if override is None else {"kind": override.kind, "amount_pence": override.amount_pence},
        },
        "current": _version_json(next(r for r in rows if (r.effective_from, r.revision) ==
                                      (plan.terms.effective_from, plan.terms.revision)),
                                 until.get(plan.terms.effective_from), True) if plan.terms else None,
        "versions": [
            _version_json(r, until.get(r.effective_from) if (r.effective_from, r.revision) in in_timeline else None,
                          (r.effective_from, r.revision) in in_timeline)
            for r in rows
        ],
    }


# --- Securo's recurring row: mirror, capture, write-through -----------------------

@dataclass(frozen=True)
class RowTerms:
    amount: str
    frequency: str
    day_of_month: Optional[int]
    end_date: Optional[str]
    is_active: bool

    @classmethod
    def of(cls, r: RecurringTransaction) -> "RowTerms":
        return cls(str(Decimal(r.amount).quantize(Decimal("0.01"))), r.frequency, r.day_of_month,
                   r.end_date.isoformat() if r.end_date else None, bool(r.is_active))

    def as_json(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "RowTerms":
        return cls(**data)


def _desired(rows: list[HouseholdCommitmentVersion], month: date, current: RowTerms) -> RowTerms:
    """What the recurring row should say for `month`."""
    timeline = schedule.resolve(to_terms(r) for r in rows)
    in_force = schedule.terms_at(timeline, month) or timeline[0]
    status_now = schedule.status_at(timeline, month)
    cancel = next((t for t in timeline if t.kind == "cancel"), None)
    end_date: Optional[str] = None
    if cancel is not None:
        source = next(r.source for r in rows
                      if (r.effective_from, r.revision) == (cancel.effective_from, cancel.revision))
        # A cancel Securo made (or the row already had) keeps Securo's own end
        # date; one the household made ends the month before it takes effect.
        end_date = current.end_date if source in ("securo_edit", "adoption") else (
            cancel.effective_from - timedelta(days=1)).isoformat()
    return RowTerms(
        amount=str(from_pence(in_force.amount_pence)), frequency=in_force.frequency,
        day_of_month=in_force.due_day, end_date=end_date, is_active=status_now != "paused",
    )


async def _write_row(session: AsyncSession, r: RecurringTransaction, want: RowTerms) -> None:
    """Securo's own update rules for the fields the household writes, without
    committing (recurring_transaction_service.update_recurring_transaction
    commits mid-way, which would split the household's transaction)."""
    from app.services import category_line_service
    from app.services.fx_rate_service import stamp_primary_amount
    from app.services.recurring_transaction_service import _first_occurrence_on_or_after

    old_amount = r.amount
    schedule_changed = (r.frequency, r.day_of_month) != (want.frequency, want.day_of_month)
    previous_next = r.next_occurrence
    r.amount = Decimal(want.amount)
    r.frequency = want.frequency
    r.day_of_month = want.day_of_month
    r.end_date = date.fromisoformat(want.end_date) if want.end_date else None
    r.is_active = want.is_active
    if Decimal(old_amount) != Decimal(want.amount):
        await category_line_service.rescale_template_lines(session, r, old_amount)
        r.amount_primary = None
        r.fx_rate_used = None
        await stamp_primary_amount(session, r.user_id, r, date_field="start_date", allow_fetch=False)
    if schedule_changed:
        r.next_occurrence = _first_occurrence_on_or_after(
            r.start_date, r.frequency, intended_day=r.day_of_month or r.start_date.day, floor=previous_next,
        )
    await session.flush()


def _captured_version(rows: list[HouseholdCommitmentVersion], seen: RowTerms, month: date
                      ) -> tuple[str, date, schedule.Terms]:
    """The version that records what Securo's page changed."""
    timeline = schedule.resolve(to_terms(r) for r in rows)
    previous = schedule.terms_at(timeline, month) or timeline[-1]
    status_now = schedule.status_at(timeline, month)
    effective = month
    if seen.end_date and status_now != "ended":
        kind = "cancel"
        effective = schedule.add_months(schedule.month_start(date.fromisoformat(seen.end_date)), 1)
    elif not seen.is_active and status_now == "active":
        kind = "pause"
    elif seen.is_active and status_now == "paused":
        kind = "resume"
    else:
        kind = "change"
    due_day = seen.day_of_month or previous.due_day
    anchor = schedule.derive_anchor(previous, effective, seen.frequency, due_day,
                                    previous.anchor_date if seen.frequency in ("weekly", "biweekly") else None)
    terms = schedule.Terms(
        effective_from=effective, revision=schedule.next_revision(timeline_all(rows), effective),
        kind=schedule.correction_kind(timeline, effective, kind),
        amount_pence=to_pence(Decimal(seen.amount)), frequency=seen.frequency, due_day=due_day,
        anchor_date=anchor, responsibility=previous.responsibility,
        responsible_participant_id=previous.responsible_participant_id, funding=previous.funding,
        payer_participant_id=previous.payer_participant_id,
        funding_pot_id=previous.funding_pot_id,
    )
    return kind, effective, terms


def timeline_all(rows: list[HouseholdCommitmentVersion]) -> list[schedule.Terms]:
    return [to_terms(r) for r in rows]


def _version_row(meta: WriteMeta, commitment: HouseholdCommitment, terms: schedule.Terms, source: str,
                 note: Optional[str] = None) -> HouseholdCommitmentVersion:
    return HouseholdCommitmentVersion(
        workspace_id=commitment.workspace_id, created_by=meta.ctx.user_id if meta.ctx else None,
        commitment_id=commitment.id, effective_from=terms.effective_from, revision=terms.revision,
        kind=terms.kind, source=source, amount_pence=terms.amount_pence, frequency=terms.frequency,
        due_day=terms.due_day, anchor_date=terms.anchor_date, responsibility=terms.responsibility,
        responsible_participant_id=uuid.UUID(terms.responsible_participant_id)
        if terms.responsible_participant_id else None,
        funding=terms.funding,
        payer_participant_id=uuid.UUID(terms.payer_participant_id) if terms.payer_participant_id else None,
        funding_pot_id=uuid.UUID(terms.funding_pot_id) if terms.funding_pot_id else None,
        note=note,
    )


async def sync_commitment(session: AsyncSession, meta: WriteMeta, commitment: HouseholdCommitment,
                          month: date) -> bool:
    """Capture a Securo-side edit, then write the household's terms through.
    Returns True when anything changed. Released and unlinked commitments are left alone."""
    if commitment.archived_at is not None or commitment.recurring_transaction_id is None:
        return False
    r = await session.scalar(
        select(RecurringTransaction).where(
            RecurringTransaction.id == commitment.recurring_transaction_id,
            RecurringTransaction.workspace_id == commitment.workspace_id,
        ).with_for_update()
    )
    if r is None:
        return False
    changed = False
    seen = RowTerms.of(r)
    rows = await _versions(session, commitment.workspace_id, commitment.id)
    mirror = RowTerms.from_json(commitment.mirror) if commitment.mirror else None
    if mirror is not None and seen != mirror:
        try:
            _, _, terms = _captured_version(rows, seen, month)
            schedule.check_next(timeline_all(rows), terms)
            to_pence(Decimal(seen.amount))
        except Exception as error:  # noqa: BLE001 - a read never fails on this
            # Securo's row changed in a way the plan cannot follow (for example
            # a new amount on an ended commitment). Record it for the planner's
            # exceptions and stop comparing against the old snapshot.
            record_event(session, meta, "commitment.securo_edit_unplaceable", "commitment", commitment.id,
                         mirror.as_json(), {**seen.as_json(), "reason": str(getattr(error, "detail", error))},
                         actor_kind="securo")
            commitment.mirror = seen.as_json()
            return True
        session.add(_version_row(meta, commitment, terms, "securo_edit"))
        await session.flush()
        record_event(session, meta, "commitment.securo_edit_captured", "commitment", commitment.id,
                     mirror.as_json(), seen.as_json(), actor_kind="securo")
        commitment.mirror = seen.as_json()
        rows = await _versions(session, commitment.workspace_id, commitment.id)
        changed = True
    want = _desired(rows, month, seen)
    if want != seen:
        await _write_row(session, r, want)
        record_event(session, meta, "commitment.written_through", "commitment", commitment.id,
                     seen.as_json(), want.as_json(), actor_kind="system")
        changed = True
    if commitment.mirror != want.as_json():
        commitment.mirror = want.as_json()
        changed = True
    return changed


# --- listing --------------------------------------------------------------------

async def list_commitments(session: AsyncSession, meta: WriteMeta, month: date, include_archived: bool
                           ) -> list[dict[str, Any]]:
    query = select(HouseholdCommitment).where(HouseholdCommitment.workspace_id == meta.ctx.id)
    if not include_archived:
        query = query.where(HouseholdCommitment.archived_at.is_(None))
    commitments = list((await session.scalars(
        query.order_by(HouseholdCommitment.sort_order, HouseholdCommitment.name)
    )).all())
    # Reading is when Securo-side edits are noticed and current terms written
    # through; the result is committed so the next read is quiet.
    today = this_month()
    changed = False
    for commitment in commitments:
        changed |= await sync_commitment(session, meta, commitment, today)
    if changed:
        await session.commit()
    return [await commitment_json(session, c, month) for c in commitments]


async def candidates(session: AsyncSession, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    """Securo recurring bills not yet in the plan ("Add to plan")."""
    adopted = select(HouseholdCommitment.recurring_transaction_id).where(
        HouseholdCommitment.workspace_id == workspace_id,
        HouseholdCommitment.recurring_transaction_id.is_not(None),
        HouseholdCommitment.archived_at.is_(None),
    )
    rows = (await session.scalars(
        select(RecurringTransaction).where(
            RecurringTransaction.workspace_id == workspace_id,
            RecurringTransaction.type == "debit",
            RecurringTransaction.is_active.is_(True),
            RecurringTransaction.id.not_in(adopted),
        ).order_by(RecurringTransaction.description)
    )).all()
    return [{
        "id": str(r.id), "description": r.description, "amount": str(r.amount), "currency": r.currency,
        "frequency": r.frequency, "day_of_month": r.day_of_month,
        "next_occurrence": r.next_occurrence.isoformat(), "account_id": str(r.account_id) if r.account_id else None,
        "auto_generate": r.auto_generate,
    } for r in rows]


# --- writes ---------------------------------------------------------------------

async def _participant_ok(session: AsyncSession, workspace_id: uuid.UUID, participant_id: Optional[str]) -> None:
    if participant_id is None:
        return
    found = await session.scalar(select(HouseholdParticipant.id).where(
        HouseholdParticipant.workspace_id == workspace_id,
        HouseholdParticipant.id == uuid.UUID(participant_id),
        HouseholdParticipant.archived_at.is_(None),
    ))
    if found is None:
        raise hh_error(422, "HH_WORKSPACE_MISMATCH", "That participant is not an active participant here.")


async def _check_terms(session: AsyncSession, workspace_id: uuid.UUID, terms: schedule.Terms) -> None:
    await _participant_ok(session, workspace_id, terms.responsible_participant_id)
    await _participant_ok(session, workspace_id, terms.payer_participant_id)
    if terms.funding_pot_id:
        from app.household.models import HouseholdPot

        found = await session.scalar(select(HouseholdPot.id).where(
            HouseholdPot.workspace_id == workspace_id, HouseholdPot.id == uuid.UUID(terms.funding_pot_id),
            HouseholdPot.archived_at.is_(None)))
        if found is None:
            raise hh_error(422, "HH_WORKSPACE_MISMATCH", "That pot is not an active pot here.")


def _schedule_or_422(existing: list[schedule.Terms], new: schedule.Terms) -> None:
    try:
        schedule.check_next(existing, new)
    except schedule.ScheduleError as error:
        raise hh_error(422, "HH_SCHEDULE", str(error)) from None


async def _commitment_for_update(session: AsyncSession, workspace_id: uuid.UUID, commitment_id: uuid.UUID
                                 ) -> HouseholdCommitment:
    row = await session.scalar(select(HouseholdCommitment).where(
        HouseholdCommitment.workspace_id == workspace_id, HouseholdCommitment.id == commitment_id,
    ).with_for_update())
    if row is None:
        raise hh_error(404, "HH_NOT_FOUND", "Commitment not found.")
    return row


async def create_commitment(session: AsyncSession, meta: WriteMeta, body) -> tuple[int, Any]:
    """A household-only commitment (pot allocation, debt repayment, a bill Securo doesn't track)."""
    start = parse_month(body.start_month)
    anchor = _anchor_or_422(None, start, body.frequency, body.due_day, body.anchor_date)
    terms = schedule.Terms(
        effective_from=start, revision=1, kind="start", amount_pence=body.amount_pence,
        frequency=body.frequency, due_day=body.due_day, anchor_date=anchor,
        responsibility=body.responsibility,
        responsible_participant_id=str(body.responsible_participant_id) if body.responsible_participant_id else None,
        funding=body.funding,
        payer_participant_id=str(body.payer_participant_id) if body.payer_participant_id else None,
        funding_pot_id=str(body.funding_pot_id) if body.funding_pot_id else None,
    )
    _schedule_or_422([], terms)
    await _check_terms(session, meta.ctx.id, terms)
    commitment = HouseholdCommitment(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, name=body.name,
                                     kind=body.kind, source="household", notes=body.notes, row_version=1)
    session.add(commitment)
    await session.flush()
    session.add(_version_row(meta, commitment, terms, "household", body.note))
    await session.flush()
    await session.refresh(commitment)
    after = await commitment_json(session, commitment, start)
    record_event(session, meta, "commitment.created", "commitment", commitment.id, None, after)
    return status.HTTP_201_CREATED, after


def _anchor_or_422(previous, effective, frequency, due_day, anchor) -> date:
    try:
        return schedule.derive_anchor(previous, effective, frequency, due_day, anchor)
    except schedule.ScheduleError as error:
        raise hh_error(422, "HH_SCHEDULE", str(error)) from None


async def adopt(session: AsyncSession, meta: WriteMeta, body) -> tuple[int, Any]:
    r = await session.scalar(select(RecurringTransaction).where(
        RecurringTransaction.id == body.recurring_transaction_id,
        RecurringTransaction.workspace_id == meta.ctx.id,
    ).with_for_update())
    if r is None:
        raise hh_error(404, "HH_NOT_FOUND", "Recurring transaction not found in this workspace.")
    if r.type != "debit":
        raise hh_error(422, "HH_NOT_A_BILL", "Only outgoing recurring transactions can become commitments.")
    settings = await get_settings_row(session, meta.ctx.id)
    currency = settings.currency if settings else "GBP"
    if r.currency != currency:
        raise hh_error(422, "HH_CURRENCY", f"The household plans in {currency}; this item is in {r.currency}.")
    already = await session.scalar(select(HouseholdCommitment.id).where(
        HouseholdCommitment.workspace_id == meta.ctx.id,
        HouseholdCommitment.recurring_transaction_id == r.id,
        HouseholdCommitment.archived_at.is_(None),
    ))
    if already is not None:
        raise hh_error(409, "HH_ALREADY_ADOPTED", "This recurring transaction is already in the plan.",
                       commitment_id=str(already))
    if not r.is_active:
        raise hh_error(422, "HH_INACTIVE", "This recurring transaction is paused in Securo; resume it first.")
    start = parse_month(body.start_month) if body.start_month else max(
        this_month(), schedule.month_start(r.next_occurrence))
    if r.frequency in schedule.MONTHLY_FAMILY:
        anchor = schedule.clamp_day(schedule.month_start(r.next_occurrence), r.day_of_month or r.start_date.day)
    else:
        anchor = r.next_occurrence
    terms = schedule.Terms(
        effective_from=start, revision=1, kind="start", amount_pence=to_pence(r.amount),
        frequency=r.frequency, due_day=r.day_of_month if r.frequency in schedule.MONTHLY_FAMILY else None,
        anchor_date=anchor, responsibility=body.responsibility,
        responsible_participant_id=str(body.responsible_participant_id) if body.responsible_participant_id else None,
        funding=body.funding,
        payer_participant_id=str(body.payer_participant_id) if body.payer_participant_id else None,
        funding_pot_id=str(body.funding_pot_id) if body.funding_pot_id else None,
    )
    _schedule_or_422([], terms)
    await _check_terms(session, meta.ctx.id, terms)
    before_row = RowTerms.of(r)
    commitment = HouseholdCommitment(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, name=body.name or r.description,
        kind=body.kind, source="securo_recurring", recurring_transaction_id=r.id,
        pre_adoption_auto_generate=r.auto_generate, mirror=before_row.as_json(), row_version=1,
    )
    session.add(commitment)
    await session.flush()
    session.add(_version_row(meta, commitment, terms, "adoption"))
    if r.end_date is not None:
        # The row already ends: the plan ends with it, keeping Securo's own date.
        ends = schedule.add_months(schedule.month_start(r.end_date), 1)
        if ends > start:
            cancel = schedule.with_kind(terms, "cancel", ends, 1)
            _schedule_or_422([terms], cancel)
            session.add(_version_row(meta, commitment, cancel, "adoption"))
    # Securo stops creating placeholders: the only transactions are real ones.
    r.auto_generate = False
    await session.flush()
    await sync_commitment(session, meta, commitment, this_month())
    await session.refresh(commitment)
    after = await commitment_json(session, commitment, start)
    record_event(session, meta, "commitment.adopted", "commitment", commitment.id,
                 {"recurring": before_row.as_json(), "auto_generate": commitment.pre_adoption_auto_generate},
                 after)
    return status.HTTP_201_CREATED, after


async def add_version(session: AsyncSession, meta: WriteMeta, commitment_id: uuid.UUID, body
                      ) -> tuple[int, Any]:
    """Edit, pause, resume or cancel: always a new version (or a higher revision
    of the same start month); the version in force is written through."""
    commitment = await _commitment_for_update(session, meta.ctx.id, commitment_id)
    if commitment.archived_at is not None:
        raise hh_error(409, "HH_ARCHIVED", "This commitment has been released or archived.")
    effective = parse_month(body.effective_month)
    rows = await _versions(session, meta.ctx.id, commitment.id)
    existing = timeline_all(rows)
    timeline = schedule.resolve(existing)
    previous = schedule.terms_at(timeline, effective) or timeline[0]
    fields = body.model_dump(exclude_unset=True)
    frequency = fields.get("frequency", previous.frequency)
    due_day = fields.get("due_day", previous.due_day)
    anchor = _anchor_or_422(previous, effective, frequency, due_day, fields.get("anchor_date"))
    pick = lambda name, old: (str(fields[name]) if fields.get(name) else None) if name in fields else old  # noqa: E731
    terms = schedule.Terms(
        effective_from=effective, revision=schedule.next_revision(existing, effective),
        kind=schedule.correction_kind(timeline, effective, body.kind),
        amount_pence=fields.get("amount_pence", previous.amount_pence), frequency=frequency, due_day=due_day,
        anchor_date=anchor, responsibility=fields.get("responsibility", previous.responsibility),
        responsible_participant_id=pick("responsible_participant_id", previous.responsible_participant_id),
        funding=fields.get("funding", previous.funding),
        payer_participant_id=pick("payer_participant_id", previous.payer_participant_id),
        funding_pot_id=pick("funding_pot_id", previous.funding_pot_id),
    )
    if terms.responsibility == "household":
        terms = replace(terms, responsible_participant_id=None)
    if terms.funding != "direct":
        terms = replace(terms, payer_participant_id=None)
    if terms.funding != "pot":
        terms = replace(terms, funding_pot_id=None)
    _schedule_or_422(existing, terms)
    await _check_terms(session, meta.ctx.id, terms)
    before = await commitment_json(session, commitment, effective)
    session.add(_version_row(meta, commitment, terms, "household", body.note))
    await session.flush()
    await sync_commitment(session, meta, commitment, this_month())
    after = await commitment_json(session, commitment, effective)
    record_event(session, meta, f"commitment.version_{body.kind}", "commitment", commitment.id,
                 before["current"], after["current"])
    return status.HTTP_201_CREATED, after


async def update_labels(session: AsyncSession, meta: WriteMeta, commitment_id: uuid.UUID, body
                        ) -> tuple[int, Any]:
    commitment = await _commitment_for_update(session, meta.ctx.id, commitment_id)
    before = {"name": commitment.name, "notes": commitment.notes, "sort_order": commitment.sort_order,
              "row_version": commitment.row_version}
    if body.row_version != commitment.row_version:
        raise hh_error(409, "HH_STALE", "The commitment changed since it was read.",
                       current=await commitment_json(session, commitment, this_month()))
    for name, value in body.model_dump(exclude_unset=True, exclude={"row_version"}).items():
        setattr(commitment, name, value)
    commitment.row_version += 1
    commitment.updated_at = func.now()
    await session.flush()
    await session.refresh(commitment)
    after = await commitment_json(session, commitment, this_month())
    record_event(session, meta, "commitment.labels_updated", "commitment", commitment.id, before,
                 {k: after[k] for k in ("name", "notes", "sort_order", "row_version")})
    return status.HTTP_200_OK, after


async def release(session: AsyncSession, meta: WriteMeta, commitment_id: uuid.UUID, row_version: int
                  ) -> tuple[int, Any]:
    """Take a commitment out of the plan. An adopted row goes back to Securo
    with auto_generate as it was; history and versions stay."""
    commitment = await _commitment_for_update(session, meta.ctx.id, commitment_id)
    if commitment.row_version != row_version:
        raise hh_error(409, "HH_STALE", "The commitment changed since it was read.",
                       current=await commitment_json(session, commitment, this_month()))
    if commitment.archived_at is not None:
        raise hh_error(409, "HH_ARCHIVED", "This commitment is already out of the plan.")
    month = this_month()
    before = await commitment_json(session, commitment, month)
    rows = await _versions(session, meta.ctx.id, commitment.id)
    timeline = schedule.resolve(timeline_all(rows))
    if schedule.status_at(timeline, month) != "ended" and not any(t.kind == "cancel" for t in timeline):
        last = schedule.terms_at(timeline, month) or timeline[0]
        # Out of the plan from next month: this month's bill was already planned.
        effective = max(schedule.add_months(month, 1), schedule.add_months(timeline[0].effective_from, 1))
        cancel = schedule.with_kind(last, "cancel", effective, schedule.next_revision(timeline_all(rows), effective))
        _schedule_or_422(timeline_all(rows), cancel)
        session.add(_version_row(meta, commitment, cancel, "release"))
    if commitment.recurring_transaction_id is not None and commitment.pre_adoption_auto_generate is not None:
        r = await session.scalar(select(RecurringTransaction).where(
            RecurringTransaction.id == commitment.recurring_transaction_id,
            RecurringTransaction.workspace_id == meta.ctx.id,
        ).with_for_update())
        if r is not None:
            r.auto_generate = commitment.pre_adoption_auto_generate
    commitment.archived_at = func.now()
    commitment.row_version += 1
    commitment.updated_at = func.now()
    await session.flush()
    await session.refresh(commitment)
    after = await commitment_json(session, commitment, month)
    record_event(session, meta, "commitment.released", "commitment", commitment.id, before, after)
    return status.HTTP_200_OK, after


# --- periods and overrides ------------------------------------------------------------

def period_json(p: HouseholdPeriod) -> dict[str, Any]:
    return {"id": str(p.id), "month": month_text(p.month), "status": p.status, "row_version": p.row_version}


async def _open_period(session: AsyncSession, meta: WriteMeta, month: date) -> tuple[HouseholdPeriod, bool]:
    period = await session.scalar(select(HouseholdPeriod).where(
        HouseholdPeriod.workspace_id == meta.ctx.id, HouseholdPeriod.month == month))
    if period is not None:
        return period, False
    period = HouseholdPeriod(workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, month=month,
                             status="draft", row_version=1)
    session.add(period)
    await session.flush()
    await session.refresh(period)
    record_event(session, meta, "period.opened", "period", period.id, None, period_json(period))
    return period, True


async def open_period(session: AsyncSession, meta: WriteMeta, month_value: str) -> tuple[int, Any]:
    period, created = await _open_period(session, meta, parse_month(month_value))
    return (status.HTTP_201_CREATED if created else status.HTTP_200_OK), period_json(period)


async def list_periods(session: AsyncSession, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (await session.scalars(select(HouseholdPeriod).where(HouseholdPeriod.workspace_id == workspace_id)
                                  .order_by(HouseholdPeriod.month.desc()))).all()
    return [period_json(p) for p in rows]


async def add_override(session: AsyncSession, meta: WriteMeta, commitment_id: uuid.UUID, body
                       ) -> tuple[int, Any]:
    commitment = await _commitment_for_update(session, meta.ctx.id, commitment_id)
    month = parse_month(body.month)
    period, _ = await _open_period(session, meta, month)
    if period.status not in ("draft", "revised"):
        raise hh_error(409, "HH_PERIOD_LOCKED", "This month is approved; change it through a revision.")
    if body.kind == "amount" and body.amount_pence is None:
        raise hh_error(422, "HH_OVERRIDE", "An amount override needs amount_pence.")
    revision = 1 + (await session.scalar(select(func.coalesce(func.max(HouseholdCommitmentOverride.revision), 0))
                                         .where(HouseholdCommitmentOverride.workspace_id == meta.ctx.id,
                                                HouseholdCommitmentOverride.commitment_id == commitment.id,
                                                HouseholdCommitmentOverride.period_id == period.id)) or 0)
    before = (await commitment_json(session, commitment, month))["month"]
    session.add(HouseholdCommitmentOverride(
        workspace_id=meta.ctx.id, created_by=meta.ctx.user_id, commitment_id=commitment.id,
        period_id=period.id, revision=revision, kind=body.kind,
        amount_pence=body.amount_pence if body.kind == "amount" else None, reason=body.reason,
    ))
    await session.flush()
    after = await commitment_json(session, commitment, month)
    record_event(session, meta, f"commitment.override_{body.kind}", "commitment", commitment.id,
                 before, after["month"])
    return status.HTTP_201_CREATED, after
