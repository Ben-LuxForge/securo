"""/api/household: settings, participants and account ownership (Wave 2).

Securo's own auth, workspace resolution and write gates (ADR 0003): reads use
`current_workspace`, writes `current_writable_workspace`, and settings need the
owner or manager role. Every route but settings answers 404 while the
workspace has not turned the module on, like Securo's module gate.

Every write accepts an `Idempotency-Key` header, and every update of a mutable
row carries the `row_version` it read (409 HH_STALE when it changed).
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.core.workspace_context import WorkspaceContext, current_workspace, current_writable_workspace
from app.household import commitments, contribution, debts, money, planner, services
from app.household.errors import hh_error
from app.household.schemas import (
    DebtCreate,
    DebtStatementCreate,
    DebtTermsBody,
    DebtUpdate,
    DeductionVersionCreate,
    EntryReversal,
    IncomeActualCreate,
    IncomeSourceCreate,
    IncomeSourceUpdate,
    IncomeVersionCreate,
    ExceptionDecision,
    MethodPolicySet,
    PlanApprove,
    PlanClose,
    PlanRevise,
    SettlementCreate,
    PotCreate,
    PotEntryCreate,
    PotTargetCreate,
    PotTransfer,
    PotUpdate,
    CommitmentAdopt,
    CommitmentCreate,
    CommitmentLabels,
    CommitmentOverrideCreate,
    CommitmentVersionCreate,
    OwnershipRead,
    OwnershipSet,
    ParticipantCreate,
    ParticipantRead,
    ParticipantUpdate,
    ReleaseRequest,
    SettingsRead,
    SettingsUpdate,
)

router = APIRouter(prefix="/api/household", tags=["household"])


def _meta(request: Request, ctx: WorkspaceContext, key: Optional[str]) -> services.WriteMeta:
    if key is not None and not (1 <= len(key) <= 200):
        raise hh_error(422, "HH_IDEMPOTENCY_KEY", "Idempotency-Key must be 1 to 200 characters.")
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    return services.WriteMeta(ctx=ctx, request_id=request_id[:100], idempotency_key=key)


async def _write(request: Request, session: AsyncSession, meta: services.WriteMeta, body: Any, write) -> JSONResponse:
    digest = services.request_hash(request.method, request.url.path, body)
    status_code, payload = await services.run_write(session, meta, digest, write)
    return JSONResponse(status_code=status_code, content=payload)


async def _require_enabled(session: AsyncSession, ctx: WorkspaceContext) -> None:
    if not await services.is_enabled(session, ctx.id):
        # 404, as Securo's module gate: a workspace without the module can't tell it exists.
        raise hh_error(404, "HH_MODULE_OFF", "Not found")


async def household_reader(
    ctx: WorkspaceContext = Depends(current_workspace),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceContext:
    await _require_enabled(session, ctx)
    return ctx


async def household_writer(
    ctx: WorkspaceContext = Depends(current_writable_workspace),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceContext:
    await _require_enabled(session, ctx)
    return ctx


async def settings_writer(
    ctx: WorkspaceContext = Depends(current_writable_workspace),
) -> WorkspaceContext:
    ctx.require_owner()
    return ctx


# --- settings -------------------------------------------------------------------

@router.get("/settings", response_model=SettingsRead)
async def get_settings(
    ctx: WorkspaceContext = Depends(current_workspace),
    session: AsyncSession = Depends(get_async_session),
):
    return services.settings_read(await services.get_settings_row(session, ctx.id))


@router.put("/settings", response_model=SettingsRead)
async def put_settings(
    body: SettingsUpdate,
    request: Request,
    ctx: WorkspaceContext = Depends(settings_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.update_settings(session, meta, body))


# --- participants ---------------------------------------------------------------

@router.get("/participants", response_model=list[ParticipantRead])
async def list_participants(
    include_archived: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await services.list_participants(session, ctx.id, include_archived)


@router.post("/participants", response_model=ParticipantRead, status_code=201)
async def create_participant(
    body: ParticipantCreate,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.create_participant(session, meta, body))


@router.patch("/participants/{participant_id}", response_model=ParticipantRead)
async def update_participant(
    participant_id: uuid.UUID,
    body: ParticipantUpdate,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.update_participant(session, meta, participant_id, body))


@router.delete("/participants/{participant_id}")
async def delete_participant(
    participant_id: uuid.UUID,
    request: Request,
    row_version: int = Query(ge=1),
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"row_version": row_version},
                        lambda: services.delete_participant(session, meta, participant_id, row_version))


# --- ownership ------------------------------------------------------------------

@router.get("/accounts/{account_id}/ownership", response_model=OwnershipRead)
async def get_ownership(
    account_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await services.get_ownership(session, ctx.id, account_id)


@router.put("/accounts/{account_id}/ownership", response_model=OwnershipRead)
async def set_ownership(
    account_id: uuid.UUID,
    body: OwnershipSet,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: services.set_ownership(session, meta, account_id, body))


# --- periods and commitments (Wave 3) --------------------------------------------

@router.get("/periods")
async def list_periods(
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await commitments.list_periods(session, ctx.id)


@router.put("/periods/{month}")
async def open_period(
    month: str,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Open a month as a draft; opening it again changes nothing."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"month": month},
                        lambda: commitments.open_period(session, meta, month))


@router.get("/commitments")
async def list_commitments(
    request: Request,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    include_archived: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """Every commitment with its terms for `month` (default: this month).

    Reading also notices edits made on Securo's recurring page and writes the
    household's current terms through, so it may record events."""
    meta = _meta(request, ctx, None)
    target = commitments.parse_month(month) if month else commitments.this_month()
    return await commitments.list_commitments(session, meta, target, include_archived)


@router.get("/commitments/candidates")
async def commitment_candidates(
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """Securo recurring bills not yet in the plan."""
    return await commitments.candidates(session, ctx.id)


@router.post("/commitments", status_code=201)
async def create_commitment(
    body: CommitmentCreate,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: commitments.create_commitment(session, meta, body))


@router.post("/commitments/adopt", status_code=201)
async def adopt_commitment(
    body: CommitmentAdopt,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: commitments.adopt(session, meta, body))


@router.patch("/commitments/{commitment_id}")
async def update_commitment(
    commitment_id: uuid.UUID,
    body: CommitmentLabels,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: commitments.update_labels(session, meta, commitment_id, body))


@router.post("/commitments/{commitment_id}/versions", status_code=201)
async def add_commitment_version(
    commitment_id: uuid.UUID,
    body: CommitmentVersionCreate,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: commitments.add_version(session, meta, commitment_id, body))


@router.post("/commitments/{commitment_id}/overrides", status_code=201)
async def add_commitment_override(
    commitment_id: uuid.UUID,
    body: CommitmentOverrideCreate,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: commitments.add_override(session, meta, commitment_id, body))


@router.post("/commitments/{commitment_id}/release")
async def release_commitment(
    commitment_id: uuid.UUID,
    body: ReleaseRequest,
    request: Request,
    ctx: WorkspaceContext = Depends(household_writer),
    session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: commitments.release(session, meta, commitment_id, body.row_version))


# --- income, payroll, pots (Wave 4) ---------------------------------------------------

_MONTH_Q = r"^\d{4}-(0[1-9]|1[0-2])$"


def _month_or_now(month: Optional[str]):
    return commitments.parse_month(month) if month else commitments.this_month()


@router.get("/income")
async def list_income(
    month: Optional[str] = Query(default=None, pattern=_MONTH_Q),
    include_archived: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """Each income source with its expected and actual take-home pay for `month`."""
    return await money.list_income(session, ctx.id, _month_or_now(month), include_archived)


@router.post("/income", status_code=201)
async def create_income_source(
    body: IncomeSourceCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.create_income_source(session, meta, body))


@router.patch("/income/{source_id}")
async def update_income_source(
    source_id: uuid.UUID, body: IncomeSourceUpdate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.update_income_source(session, meta, source_id, body))


@router.post("/income/{source_id}/versions", status_code=201)
async def add_income_version(
    source_id: uuid.UUID, body: IncomeVersionCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.add_income_version(session, meta, source_id, body))


@router.post("/income/{source_id}/actuals", status_code=201)
async def record_income_actual(
    source_id: uuid.UUID, body: IncomeActualCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.record_income_actual(session, meta, source_id, body))


@router.post("/income/{source_id}/deductions", status_code=201)
async def add_deduction_version(
    source_id: uuid.UUID, body: DeductionVersionCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.add_deduction_version(session, meta, source_id, body))


@router.get("/pots")
async def list_pots(
    month: Optional[str] = Query(default=None, pattern=_MONTH_Q),
    include_archived: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """Every pot with its allocated, settled, committed and available figures."""
    return await money.list_pots(session, ctx.id, _month_or_now(month), include_archived)


@router.get("/money")
async def money_state(
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """Cash backing, unallocated cash and the section 5.5 checks."""
    return await money.money_state(session, ctx.id)


@router.post("/pots", status_code=201)
async def create_pot(
    body: PotCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.create_pot(session, meta, body))


@router.post("/pots/transfer", status_code=201)
async def transfer_between_pots(
    body: PotTransfer, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.transfer(session, meta, body))


@router.get("/pots/{pot_id}")
async def get_pot(
    pot_id: uuid.UUID,
    month: Optional[str] = Query(default=None, pattern=_MONTH_Q),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await money.get_pot(session, ctx.id, pot_id, _month_or_now(month))


@router.patch("/pots/{pot_id}")
async def update_pot(
    pot_id: uuid.UUID, body: PotUpdate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.update_pot(session, meta, pot_id, body))


@router.post("/pots/{pot_id}/targets", status_code=201)
async def add_pot_target(
    pot_id: uuid.UUID, body: PotTargetCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.add_pot_target(session, meta, pot_id, body))


@router.post("/pots/{pot_id}/entries", status_code=201)
async def add_pot_entry(
    pot_id: uuid.UUID, body: PotEntryCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.add_entry(session, meta, pot_id, body))


@router.post("/pot-entries/{entry_id}/reverse", status_code=201)
async def reverse_pot_entry(
    entry_id: uuid.UUID, body: EntryReversal, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: money.reverse_entry(session, meta, entry_id, body.note))


# --- the contribution engine (Wave 5) -------------------------------------------------

@router.get("/plan/{month}/calculation")
async def calculate_month(
    month: str,
    funds_pence: int = Query(default=0, ge=0, le=10**13),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """Each person's responsibility and remaining transfer for the month, from the
    stored inputs, with the exceptions and the conservation checks. Reads only."""
    return await contribution.calculate_month(session, ctx.id, month, funds_pence)


@router.put("/plan/{month}/method", status_code=201)
async def set_month_method(
    month: str, body: MethodPolicySet, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Use a different method for one draft month (G3), or clear it back to the default."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"month": month, **body.model_dump(mode="json")},
                        lambda: contribution.set_method_policy(session, meta, month, body))


# --- the planner (Wave 6) --------------------------------------------------------------

@router.get("/plan/{month}")
async def get_plan(
    month: str,
    funds_pence: Optional[int] = Query(default=None, ge=0, le=10**13),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """The month's five views: agreed, current, actual, outstanding and variance."""
    return await planner.plan_view(session, ctx.id, commitments.parse_month(month), funds_pence)


@router.post("/plan/{month}/approve", status_code=201)
async def approve_plan(
    month: str, body: PlanApprove, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Approve the calculation the user saw; 409 if someone approved first or the figures changed."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"month": month, **body.model_dump(mode="json")},
                        lambda: planner.approve(session, meta, month, body))


@router.post("/plan/{month}/revise")
async def revise_plan(
    month: str, body: PlanRevise, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Reopen an approved month for changes; the agreed plan is kept."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"month": month, **body.model_dump(mode="json")},
                        lambda: planner.revise(session, meta, month, body))


@router.post("/plan/{month}/close")
async def close_plan(
    month: str, body: PlanClose, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Close the month on actual figures and carry each person's difference forward."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"month": month, **body.model_dump(mode="json")},
                        lambda: planner.close(session, meta, month, body))


@router.post("/plan/{month}/decisions", status_code=201)
async def decide_exception(
    month: str, body: ExceptionDecision, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Accept, defer or adjust one exception on the current calculation."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"month": month, **body.model_dump(mode="json")},
                        lambda: planner.resolve_exception(session, meta, month, body))


@router.post("/plan/{month}/settlements", status_code=201)
async def add_settlement(
    month: str, body: SettlementCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Link a real transaction to what it settles this month."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, {"month": month, **body.model_dump(mode="json")},
                        lambda: planner.add_settlement(session, meta, month, body))


@router.post("/settlements/{settlement_id}/reverse", status_code=201)
async def reverse_settlement(
    settlement_id: uuid.UUID, body: EntryReversal, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: planner.reverse_settlement(session, meta, settlement_id, body.note))


# --- debt and interest (Wave 7) ----------------------------------------------------------

@router.get("/debts")
async def list_debts(
    include_archived: bool = Query(default=False),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await debts.list_debts(session, ctx.id, include_archived)


@router.post("/debts", status_code=201)
async def create_debt(
    body: DebtCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """A card or loan with its first terms and its opening balances from a statement."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: debts.create_debt(session, meta, body))


@router.get("/debts/{debt_id}")
async def get_debt(
    debt_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    return await debts.get_debt(session, ctx.id, debt_id)


@router.patch("/debts/{debt_id}")
async def update_debt(
    debt_id: uuid.UUID, body: DebtUpdate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: debts.update_debt(session, meta, debt_id, body))


@router.post("/debts/{debt_id}/terms", status_code=201)
async def add_debt_terms(
    debt_id: uuid.UUID, body: DebtTermsBody, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """New interest terms from a date (append-only; a correction is a higher revision)."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: debts.add_terms(session, meta, debt_id, body))


@router.post("/debts/{debt_id}/statements", status_code=201)
async def add_debt_statement(
    debt_id: uuid.UUID, body: DebtStatementCreate, request: Request,
    ctx: WorkspaceContext = Depends(household_writer), session: AsyncSession = Depends(get_async_session),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """What the lender charged, with the calibration of the last cycle against it."""
    meta = _meta(request, ctx, idempotency_key)
    return await _write(request, session, meta, body.model_dump(mode="json"),
                        lambda: debts.add_statement(session, meta, debt_id, body))


@router.get("/debts/{debt_id}/forecast")
async def debt_forecast(
    debt_id: uuid.UUID,
    payment_pence: Optional[int] = Query(default=None, gt=0, le=10**13),
    months: int = Query(default=120, ge=1, le=600),
    ctx: WorkspaceContext = Depends(household_reader),
    session: AsyncSession = Depends(get_async_session),
):
    """A labelled estimate, worked out now and never stored."""
    return await debts.forecast(session, ctx.id, debt_id, payment_pence, months)
