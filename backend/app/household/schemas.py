"""Request and response bodies for /api/household."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

Method = Literal["A", "B", "C", "D", "E"]
ApproverPolicy = Literal["managers", "all_contributors"]


class SettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    exists: bool = True
    enabled: bool = False
    currency: str = "GBP"
    default_method: Method = "A"
    default_method_params: dict[str, Any] = Field(default_factory=dict)
    approver_policy: ApproverPolicy = "managers"
    match_tolerance_days: int = 3
    match_tolerance_pence: int = 0
    personal_in_basis: bool = False
    row_version: int = 0
    updated_at: Optional[datetime] = None


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The version the client read; 0 (or omitted) when no settings exist yet.
    row_version: int = Field(default=0, ge=0)
    enabled: Optional[bool] = None
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    default_method: Optional[Method] = None
    default_method_params: Optional[dict[str, Any]] = None
    approver_policy: Optional[ApproverPolicy] = None
    match_tolerance_days: Optional[int] = Field(default=None, ge=0, le=31)
    match_tolerance_pence: Optional[int] = Field(default=None, ge=0)
    personal_in_basis: Optional[bool] = None

    @field_validator("currency")
    @classmethod
    def _upper(cls, value: Optional[str]) -> Optional[str]:
        return value.upper() if value else value


class ParticipantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    user_id: Optional[uuid.UUID]
    group_member_id: Optional[uuid.UUID]
    colour: Optional[str]
    notes: Optional[str]
    sort_order: int
    archived_at: Optional[datetime]
    row_version: int
    created_at: datetime
    updated_at: datetime


class ParticipantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    user_id: Optional[uuid.UUID] = None
    group_member_id: Optional[uuid.UUID] = None
    colour: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: int = 0

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class ParticipantUpdate(BaseModel):
    """Labels only (proposal 8.4). Links can only be cleared, never repointed."""

    model_config = ConfigDict(extra="forbid")

    row_version: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    colour: Optional[str] = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: Optional[int] = None
    archived: Optional[bool] = None
    clear_user_link: bool = False
    clear_group_member_link: bool = False

    @field_validator("name")
    @classmethod
    def _strip(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class OwnershipShare(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    participant_id: uuid.UUID
    share_bp: int = Field(ge=1, le=10000, description="Basis points: 10000 is 100%")


class OwnershipSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shares: list[OwnershipShare] = Field(default_factory=list, max_length=50)


class OwnershipRead(BaseModel):
    account_id: uuid.UUID
    shares: list[OwnershipShare]


# --- Wave 3: periods and commitments --------------------------------------------

Frequency = Literal["weekly", "biweekly", "monthly", "quarterly", "semiannual", "yearly"]
CommitmentKind = Literal["bill", "allocation", "debt_payment"]
Responsibility = Literal["household", "personal"]
Funding = Literal["pool", "direct", "pot"]
_MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


class CommitmentCreate(BaseModel):
    """A household-only commitment (Securo has no recurring row for it)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    kind: CommitmentKind = "bill"
    start_month: str = Field(pattern=_MONTH)
    amount_pence: int = Field(gt=0, le=10**13)
    frequency: Frequency = "monthly"
    due_day: Optional[int] = Field(default=None, ge=1, le=31)
    anchor_date: Optional[date] = None
    responsibility: Responsibility = "household"
    responsible_participant_id: Optional[uuid.UUID] = None
    funding: Funding = "pool"
    payer_participant_id: Optional[uuid.UUID] = None
    funding_pot_id: Optional[uuid.UUID] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    note: Optional[str] = Field(default=None, max_length=2000)


class CommitmentAdopt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recurring_transaction_id: uuid.UUID
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    kind: CommitmentKind = "bill"
    start_month: Optional[str] = Field(default=None, pattern=_MONTH)
    responsibility: Responsibility = "household"
    responsible_participant_id: Optional[uuid.UUID] = None
    funding: Funding = "pool"
    payer_participant_id: Optional[uuid.UUID] = None
    funding_pot_id: Optional[uuid.UUID] = None


class CommitmentVersionCreate(BaseModel):
    """Edit (change), pause, resume or cancel from a month. Omitted terms carry over."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["change", "pause", "resume", "cancel"]
    effective_month: str = Field(pattern=_MONTH)
    amount_pence: Optional[int] = Field(default=None, gt=0, le=10**13)
    frequency: Optional[Frequency] = None
    due_day: Optional[int] = Field(default=None, ge=1, le=31)
    anchor_date: Optional[date] = None
    responsibility: Optional[Responsibility] = None
    responsible_participant_id: Optional[uuid.UUID] = None
    funding: Optional[Funding] = None
    payer_participant_id: Optional[uuid.UUID] = None
    funding_pot_id: Optional[uuid.UUID] = None
    note: Optional[str] = Field(default=None, max_length=2000)


class CommitmentLabels(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_version: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: Optional[int] = None


class CommitmentOverrideCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: str = Field(pattern=_MONTH)
    kind: Literal["skip", "amount", "clear"]
    amount_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    reason: Optional[str] = Field(default=None, max_length=2000)


class MethodPolicySet(BaseModel):
    """A month's own method (G3), or `clear` to go back to the household default.
    `params` holds `shares` (basis points, A and D) and `fixed` (pence, E) by participant id."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["set", "clear"] = "set"
    method: Optional[Method] = None
    params: dict[str, Any] = Field(default_factory=dict)
    personal_in_basis: Optional[bool] = None
    note: Optional[str] = Field(default=None, max_length=2000)


class PlanApprove(BaseModel):
    """Approve the calculation the user saw: `inputs_hash` is the hash shown with it."""

    model_config = ConfigDict(extra="forbid")

    inputs_hash: str = Field(min_length=64, max_length=64)
    funds_pence: int = Field(default=0, ge=0, le=10**13)
    note: Optional[str] = Field(default=None, max_length=2000)


class PlanRevise(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


class PlanClose(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: Optional[str] = Field(default=None, max_length=2000)


class ExceptionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs_hash: str = Field(min_length=64, max_length=64)
    funds_pence: int = Field(default=0, ge=0, le=10**13)
    code: str = Field(min_length=1, max_length=40)
    participant_id: Optional[uuid.UUID] = None
    decision: Literal["accept", "defer", "adjust"]
    note: Optional[str] = Field(default=None, max_length=2000)


class SettlementCreate(BaseModel):
    """A real transaction linked to what it settles: a transfer into the pool,
    a personal cost the pool paid, a household bill, or a reimbursement."""

    model_config = ConfigDict(extra="forbid")

    transaction_id: uuid.UUID
    kind: Literal["transfer", "pool_paid_personal", "commitment", "reimbursement"]
    participant_id: Optional[uuid.UUID] = None
    commitment_id: Optional[uuid.UUID] = None
    amount_pence: int = Field(gt=0, le=10**13)
    note: Optional[str] = Field(default=None, max_length=2000)


_RATE = r"^\d{1,3}(\.\d{1,4})?$"
BucketKind = Literal["purchase", "balance_transfer", "cash", "promo"]


class BucketRate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rate: str = Field(pattern=_RATE)                       # annual %, the contractual rate (not the APR)
    promo_end: Optional[date] = None
    post_promo_rate: Optional[str] = Field(default=None, pattern=_RATE)


class MinimumRuleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["percent", "interest_fees_percent", "highest_of", "interest_fees_annual_share"] = \
        "interest_fees_percent"
    percent: str = Field(default="1", pattern=_RATE)
    percent_b: str = Field(default="0", pattern=_RATE)
    floor_pence: int = Field(default=500, ge=0, le=10**9)


class DebtTermsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_from: date
    kind: Literal["start", "change", "stop"] = "change"
    accrual: Literal["daily_365", "daily_actual", "daily_working", "daily_effective", "monthly_effective",
                     "monthly_nominal"] = "daily_365"
    posting: Literal["statement", "daily"] = "statement"
    balance_basis: Literal["end_of_day", "average_daily"] = "end_of_day"
    rounding: Literal["statement", "daily"] = "statement"
    rates: dict[BucketKind, BucketRate]
    minimum_rule: MinimumRuleBody = Field(default_factory=MinimumRuleBody)
    annual_fee_pence: int = Field(default=0, ge=0, le=10**9)
    annual_fee_month: Optional[int] = Field(default=None, ge=1, le=12)
    fees_bear_interest: bool = False
    interest_free: bool = True
    payment_day: int = Field(default=25, ge=1, le=31)
    loan_payment_pence: Optional[int] = Field(default=None, gt=0, le=10**13)
    loan_term_months: Optional[int] = Field(default=None, gt=0, le=600)
    note: Optional[str] = Field(default=None, max_length=2000)


class BucketOpening(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: BucketKind
    balance_pence: int = Field(ge=0, le=10**13)


class DebtCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    kind: Literal["card", "loan"] = "card"
    account_id: Optional[uuid.UUID] = None
    participant_id: Optional[uuid.UUID] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    terms: DebtTermsBody
    opened_on: date                                       # the statement the opening balances come from
    buckets: list[BucketOpening] = Field(min_length=1, max_length=8)


class DebtUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_version: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: Optional[int] = None
    archived: Optional[bool] = None
    account_id: Optional[uuid.UUID] = None


class DebtStatementCreate(BaseModel):
    """What the lender charged. `buckets`, when given, become the new opening balances."""

    model_config = ConfigDict(extra="forbid")

    statement_date: date
    kind: Literal["statement", "clear"] = "statement"
    balance_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    interest_charged_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    minimum_due_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    payment_due_date: Optional[date] = None
    transaction_id: Optional[uuid.UUID] = None
    buckets: Optional[list[BucketOpening]] = Field(default=None, max_length=8)
    note: Optional[str] = Field(default=None, max_length=2000)


class ReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_version: int = Field(ge=1)


# --- Wave 4: income, payroll, pots ---------------------------------------------------

VersionKind = Literal["start", "change", "stop"]


class IncomeSourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participant_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["wage", "benefit", "pension", "other"] = "wage"
    included: bool = True
    account_id: Optional[uuid.UUID] = None
    start_month: str = Field(pattern=_MONTH)
    expected_net_pence: int = Field(ge=0, le=10**13)
    notes: Optional[str] = Field(default=None, max_length=2000)


class IncomeSourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_version: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    included: Optional[bool] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: Optional[int] = None
    archived: Optional[bool] = None


class IncomeVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["change", "stop"]
    effective_month: str = Field(pattern=_MONTH)
    expected_net_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    note: Optional[str] = Field(default=None, max_length=2000)


class IncomeActualCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: str = Field(pattern=_MONTH)
    kind: Literal["actual", "clear"] = "actual"
    amount_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    deducted_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    transaction_id: Optional[uuid.UUID] = None
    note: Optional[str] = Field(default=None, max_length=2000)


class DeductionVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    commitment_id: uuid.UUID
    kind: VersionKind
    effective_month: str = Field(pattern=_MONTH)
    amount_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    note: Optional[str] = Field(default=None, max_length=2000)


class PotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    kind: Literal["spending", "savings", "sinking"] = "sinking"
    linked_account_id: Optional[uuid.UUID] = None
    start_month: str = Field(pattern=_MONTH)
    target_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    monthly_allocation_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    notes: Optional[str] = Field(default=None, max_length=2000)


class PotUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_version: int = Field(ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    notes: Optional[str] = Field(default=None, max_length=2000)
    sort_order: Optional[int] = None
    archived: Optional[bool] = None


class PotTargetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: VersionKind
    effective_month: str = Field(pattern=_MONTH)
    target_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    monthly_allocation_pence: Optional[int] = Field(default=None, ge=0, le=10**13)
    note: Optional[str] = Field(default=None, max_length=2000)


class PotEntryCreate(BaseModel):
    """One ledger entry. Transfers between pots use /pots/transfer."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["allocation", "release", "debit_spend", "card_spend", "card_repaid", "refund",
                  "credit_consumed"]
    amount_pence: int = Field(gt=0, le=10**13)
    occurred_on: Optional[date] = None
    card_account_id: Optional[uuid.UUID] = None
    transaction_id: Optional[uuid.UUID] = None
    commitment_id: Optional[uuid.UUID] = None
    related_entry_id: Optional[uuid.UUID] = None
    note: Optional[str] = Field(default=None, max_length=2000)


class PotTransfer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_pot_id: uuid.UUID
    to_pot_id: uuid.UUID
    amount_pence: int = Field(gt=0, le=10**13)
    occurred_on: Optional[date] = None
    note: Optional[str] = Field(default=None, max_length=2000)


class EntryReversal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: Optional[str] = Field(default=None, max_length=2000)
