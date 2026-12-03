"""Household tables (hh_*), on their own metadata.

They are deliberately NOT on Securo's `Base.metadata`: Securo's drift and
workspace-boundary tests see only Securo's tables, and the household chain
(`household_migrations/`) owns these. References to Securo tables are declared
against Securo's own Column objects, so the two metadata objects resolve them
without being merged (proved by household_tests/test_metadata.py).

Rules every table keeps (docs/luxforge/adr/0001-household-module.md):
- `id`, `workspace_id`, `created_at`, `created_by`, and UNIQUE (workspace_id, id).
- A reference to another hh_ table is a composite foreign key on
  (workspace_id, x_id), so it cannot cross workspaces.
- A reference to a Securo row is a plain foreign key plus the constraint
  trigger `hh_check_workspace` (in the migration), which checks the Securo
  row belongs to the same workspace.
- Delete rules never block a Securo delete.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.models.account import Account
from app.models.group import GroupMember
from app.models.recurring_transaction import RecurringTransaction
from app.models.transaction import Transaction
from app.models.user import User
from app.models.workspace import Workspace


class HouseholdBase(DeclarativeBase):
    """Metadata for hh_ tables only."""


def _workspace_fk() -> ForeignKey:
    return ForeignKey(Workspace.__table__.c.id, ondelete="CASCADE")


def _ws_unique(table: str) -> UniqueConstraint:
    return UniqueConstraint("workspace_id", "id", name=f"uq_{table}_workspace_id_id")


class _Row:
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # No foreign key: deleting a user keeps workspace data (Securo ADR 0047).
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)


class HouseholdSettings(_Row, HouseholdBase):
    __tablename__ = "hh_settings"
    __table_args__ = (
        _ws_unique("hh_settings"),
        UniqueConstraint("workspace_id", name="uq_hh_settings_workspace_id"),
        CheckConstraint("approver_policy IN ('managers', 'all_contributors')", name="ck_hh_settings_approver_policy"),
        CheckConstraint("default_method IN ('A', 'B', 'C', 'D', 'E')", name="ck_hh_settings_default_method"),
        CheckConstraint("match_tolerance_days BETWEEN 0 AND 31", name="ck_hh_settings_tolerance_days"),
        CheckConstraint("match_tolerance_pence >= 0", name="ck_hh_settings_tolerance_pence"),
        CheckConstraint("row_version >= 1", name="ck_hh_settings_row_version"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'GBP'"))
    default_method: Mapped[str] = mapped_column(String(1), nullable=False, server_default=text("'A'"))
    # Method A's shares in basis points, per participant id; empty until set (G3: 55/45).
    default_method_params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    approver_policy: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'managers'"))
    match_tolerance_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    match_tolerance_pence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    # G4: the alternative that puts personal commitments into the basis (added in hh_0005).
    personal_in_basis: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class HouseholdParticipant(_Row, HouseholdBase):
    __tablename__ = "hh_participant"
    __table_args__ = (
        _ws_unique("hh_participant"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_hh_participant_name"),
        CheckConstraint("row_version >= 1", name="ck_hh_participant_row_version"),
        Index(
            "uq_hh_participant_user", "workspace_id", "user_id",
            unique=True, postgresql_where=text("user_id IS NOT NULL"),
        ),
        Index(
            "uq_hh_participant_group_member", "workspace_id", "group_member_id",
            unique=True, postgresql_where=text("group_member_id IS NOT NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(User.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    group_member_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(GroupMember.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    colour: Mapped[Optional[str]] = mapped_column(String(7), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class HouseholdOwnership(_Row, HouseholdBase):
    """Who owns an account, in basis points. An account's shares sum to 10000
    (checked at commit by a deferred trigger) or it has no rows."""

    __tablename__ = "hh_ownership"
    __table_args__ = (
        _ws_unique("hh_ownership"),
        UniqueConstraint("workspace_id", "account_id", "participant_id", name="uq_hh_ownership_account_participant"),
        ForeignKeyConstraint(
            ["workspace_id", "participant_id"],
            ["hh_participant.workspace_id", "hh_participant.id"],
            name="fk_hh_ownership_participant",
            ondelete="RESTRICT",
        ),
        CheckConstraint("share_bp BETWEEN 1 AND 10000", name="ck_hh_ownership_share_bp"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Account.__table__.c.id, ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    share_bp: Mapped[int] = mapped_column(Integer, nullable=False)


class HouseholdEvent(_Row, HouseholdBase):
    """Audit trail. Append-only: a trigger rejects every UPDATE."""

    __tablename__ = "hh_event"
    __table_args__ = (
        _ws_unique("hh_event"),
        CheckConstraint("actor_kind IN ('user', 'system', 'securo')", name="ck_hh_event_actor_kind"),
        Index("ix_hh_event_entity", "workspace_id", "entity_kind", "entity_id"),
        Index("ix_hh_event_workspace_created", "workspace_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    before: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    after: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)


class HouseholdIdempotency(_Row, HouseholdBase):
    __tablename__ = "hh_idempotency"
    __table_args__ = (
        _ws_unique("hh_idempotency"),
        UniqueConstraint("workspace_id", "key", name="uq_hh_idempotency_workspace_key"),
        Index("ix_hh_idempotency_expires_at", "expires_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response: Mapped[Any] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# --- Wave 3: periods and commitments (hh_0002) --------------------------------

class HouseholdPeriod(_Row, HouseholdBase):
    """One calendar month of the household plan (G8)."""

    __tablename__ = "hh_period"
    __table_args__ = (
        _ws_unique("hh_period"),
        UniqueConstraint("workspace_id", "month", name="uq_hh_period_workspace_month"),
        CheckConstraint("extract(day FROM month) = 1", name="ck_hh_period_month_start"),
        CheckConstraint("status IN ('draft', 'approved', 'revised', 'closed')", name="ck_hh_period_status"),
        CheckConstraint("row_version >= 1", name="ck_hh_period_row_version"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    month: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'draft'"))
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))


class HouseholdCommitment(_Row, HouseholdBase):
    """A commitment's identity. Its terms live in hh_commitment_version.

    `recurring_transaction_id` is the Securo recurring row it wraps (adopted
    bills), unique per workspace among commitments still in the plan.
    `mirror` is what the household last saw on, or wrote to, that row, so an
    edit made on Securo's own page can be told apart from a write-through.
    """

    __tablename__ = "hh_commitment"
    __table_args__ = (
        _ws_unique("hh_commitment"),
        CheckConstraint("kind IN ('bill', 'allocation', 'debt_payment')", name="ck_hh_commitment_kind"),
        CheckConstraint("source IN ('securo_recurring', 'household')", name="ck_hh_commitment_source"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_hh_commitment_name"),
        CheckConstraint("row_version >= 1", name="ck_hh_commitment_row_version"),
        Index(
            "uq_hh_commitment_recurring", "workspace_id", "recurring_transaction_id", unique=True,
            postgresql_where=text("recurring_transaction_id IS NOT NULL AND archived_at IS NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'bill'"))
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    recurring_transaction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(RecurringTransaction.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    pre_adoption_auto_generate: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    mirror: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class HouseholdCommitmentVersion(_Row, HouseholdBase):
    """Effective-dated terms. Append-only: a trigger rejects every UPDATE."""

    __tablename__ = "hh_commitment_version"
    __table_args__ = (
        _ws_unique("hh_commitment_version"),
        UniqueConstraint("commitment_id", "effective_from", "revision", name="uq_hh_commitment_version_rev"),
        ForeignKeyConstraint(
            ["workspace_id", "commitment_id"], ["hh_commitment.workspace_id", "hh_commitment.id"],
            name="fk_hh_commitment_version_commitment", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "responsible_participant_id"], ["hh_participant.workspace_id", "hh_participant.id"],
            name="fk_hh_commitment_version_responsible", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "payer_participant_id"], ["hh_participant.workspace_id", "hh_participant.id"],
            name="fk_hh_commitment_version_payer", ondelete="RESTRICT",
        ),
        CheckConstraint("extract(day FROM effective_from) = 1", name="ck_hh_commitment_version_month_start"),
        CheckConstraint("revision >= 1", name="ck_hh_commitment_version_revision"),
        CheckConstraint("kind IN ('start', 'change', 'pause', 'resume', 'cancel')",
                        name="ck_hh_commitment_version_kind"),
        CheckConstraint("source IN ('household', 'adoption', 'securo_edit', 'release')",
                        name="ck_hh_commitment_version_source"),
        CheckConstraint("amount_pence > 0", name="ck_hh_commitment_version_amount"),
        CheckConstraint("frequency IN ('weekly', 'biweekly', 'monthly', 'quarterly', 'semiannual', 'yearly')",
                        name="ck_hh_commitment_version_frequency"),
        CheckConstraint("due_day IS NULL OR due_day BETWEEN 1 AND 31", name="ck_hh_commitment_version_due_day"),
        CheckConstraint("responsibility IN ('household', 'personal')",
                        name="ck_hh_commitment_version_responsibility"),
        CheckConstraint("responsibility = 'household' OR responsible_participant_id IS NOT NULL",
                        name="ck_hh_commitment_version_personal_named"),
        CheckConstraint("funding IN ('pool', 'direct', 'pot')", name="ck_hh_commitment_version_funding"),
        CheckConstraint("(funding = 'pot') = (funding_pot_id IS NOT NULL)",
                        name="ck_hh_commitment_version_pot_named"),
        ForeignKeyConstraint(
            ["workspace_id", "funding_pot_id"], ["hh_pot.workspace_id", "hh_pot.id"],
            name="fk_hh_commitment_version_funding_pot",
        ),
        CheckConstraint("funding <> 'direct' OR payer_participant_id IS NOT NULL",
                        name="ck_hh_commitment_version_payer_named"),
        Index("ix_hh_commitment_version_commitment", "workspace_id", "commitment_id", "effective_from"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    commitment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    frequency: Mapped[str] = mapped_column(String(20), nullable=False)
    due_day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    anchor_date: Mapped[date] = mapped_column(Date, nullable=False)
    responsibility: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'household'"))
    responsible_participant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    funding: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'pool'"))
    payer_participant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    # Added in hh_0004: the pot a pot-funded commitment is paid from (section 5).
    funding_pot_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdCommitmentOverride(_Row, HouseholdBase):
    """A one-month change to a commitment (skip, or a different amount).
    Append-only; the highest revision for a month wins, `clear` undoes."""

    __tablename__ = "hh_commitment_override"
    __table_args__ = (
        _ws_unique("hh_commitment_override"),
        UniqueConstraint("commitment_id", "period_id", "revision", name="uq_hh_commitment_override_rev"),
        ForeignKeyConstraint(
            ["workspace_id", "commitment_id"], ["hh_commitment.workspace_id", "hh_commitment.id"],
            name="fk_hh_commitment_override_commitment", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "period_id"], ["hh_period.workspace_id", "hh_period.id"],
            name="fk_hh_commitment_override_period", ondelete="CASCADE",
        ),
        CheckConstraint("kind IN ('skip', 'amount', 'clear')", name="ck_hh_commitment_override_kind"),
        CheckConstraint("(kind = 'amount') = (amount_pence IS NOT NULL)", name="ck_hh_commitment_override_amount"),
        CheckConstraint("amount_pence IS NULL OR amount_pence >= 0", name="ck_hh_commitment_override_amount_sign"),
        CheckConstraint("revision >= 1", name="ck_hh_commitment_override_revision"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    commitment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    amount_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# --- Wave 4: income, payroll, pots and savings (hh_0003, hh_0004) -----------------

_VERSION_KINDS = "kind IN ('start', 'change', 'stop')"


def _composite(table: str, column: str, target: str, ondelete: Optional[str] = None) -> ForeignKeyConstraint:
    """A workspace-safe reference to another hh_ table. No ondelete means NO ACTION:
    checked at the end of the statement, so a workspace delete can cascade through."""
    return ForeignKeyConstraint(
        ["workspace_id", column], [f"{target}.workspace_id", f"{target}.id"],
        name=f"fk_{table}_{column.removesuffix('_id')}", ondelete=ondelete,
    )


class _Labels:
    """Label-only mutable columns (proposal 8.4) shared by income sources and pots."""

    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class HouseholdIncomeSource(_Row, _Labels, HouseholdBase):
    """A wage or other income for a participant. `included` puts it in the basis."""

    __tablename__ = "hh_income_source"
    __table_args__ = (
        _ws_unique("hh_income_source"),
        _composite("hh_income_source", "participant_id", "hh_participant"),
        CheckConstraint("kind IN ('wage', 'benefit', 'pension', 'other')", name="ck_hh_income_source_kind"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_hh_income_source_name"),
        CheckConstraint("row_version >= 1", name="ck_hh_income_source_row_version"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    participant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'wage'"))
    included: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    account_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Account.__table__.c.id, ondelete="SET NULL"), nullable=True
    )


class HouseholdIncomeVersion(_Row, HouseholdBase):
    """Effective-dated expected take-home pay. Append-only."""

    __tablename__ = "hh_income_version"
    __table_args__ = (
        _ws_unique("hh_income_version"),
        UniqueConstraint("source_id", "effective_from", "revision", name="uq_hh_income_version_rev"),
        _composite("hh_income_version", "source_id", "hh_income_source", "CASCADE"),
        CheckConstraint("extract(day FROM effective_from) = 1", name="ck_hh_income_version_month_start"),
        CheckConstraint("revision >= 1", name="ck_hh_income_version_revision"),
        CheckConstraint(_VERSION_KINDS, name="ck_hh_income_version_kind"),
        CheckConstraint("expected_net_pence >= 0", name="ck_hh_income_version_amount"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    expected_net_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdIncomeActual(_Row, HouseholdBase):
    """What arrived for a month (and the payroll deduction actually taken),
    optionally linked to the real transaction. Append-only; the highest
    revision for a source and month wins, `clear` undoes."""

    __tablename__ = "hh_income_actual"
    __table_args__ = (
        _ws_unique("hh_income_actual"),
        UniqueConstraint("source_id", "period_id", "revision", name="uq_hh_income_actual_rev"),
        _composite("hh_income_actual", "source_id", "hh_income_source", "CASCADE"),
        _composite("hh_income_actual", "period_id", "hh_period", "CASCADE"),
        CheckConstraint("kind IN ('actual', 'clear')", name="ck_hh_income_actual_kind"),
        CheckConstraint("(kind = 'actual') = (amount_pence IS NOT NULL)", name="ck_hh_income_actual_amount"),
        CheckConstraint("amount_pence IS NULL OR amount_pence >= 0", name="ck_hh_income_actual_amount_sign"),
        CheckConstraint("deducted_pence IS NULL OR deducted_pence >= 0", name="ck_hh_income_actual_deducted"),
        CheckConstraint("revision >= 1", name="ck_hh_income_actual_revision"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    amount_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    deducted_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    transaction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Transaction.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdPot(_Row, _Labels, HouseholdBase):
    """A virtual pot. Its figures are sums of hh_pot_entry (app/household/ledger.py)."""

    __tablename__ = "hh_pot"
    __table_args__ = (
        _ws_unique("hh_pot"),
        CheckConstraint("kind IN ('spending', 'savings', 'sinking')", name="ck_hh_pot_kind"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_hh_pot_name"),
        CheckConstraint("row_version >= 1", name="ck_hh_pot_row_version"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'sinking'"))
    linked_account_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Account.__table__.c.id, ondelete="SET NULL"), nullable=True
    )


class HouseholdPotTargetVersion(_Row, HouseholdBase):
    """Effective-dated savings target and monthly allocation. Append-only."""

    __tablename__ = "hh_pot_target_version"
    __table_args__ = (
        _ws_unique("hh_pot_target_version"),
        UniqueConstraint("pot_id", "effective_from", "revision", name="uq_hh_pot_target_version_rev"),
        _composite("hh_pot_target_version", "pot_id", "hh_pot", "CASCADE"),
        CheckConstraint("extract(day FROM effective_from) = 1", name="ck_hh_pot_target_version_month_start"),
        CheckConstraint("revision >= 1", name="ck_hh_pot_target_version_revision"),
        CheckConstraint(_VERSION_KINDS, name="ck_hh_pot_target_version_kind"),
        CheckConstraint("target_pence IS NULL OR target_pence >= 0", name="ck_hh_pot_target_version_target"),
        CheckConstraint("monthly_allocation_pence >= 0", name="ck_hh_pot_target_version_monthly"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    pot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    target_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    monthly_allocation_pence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdTxnClaim(_Row, HouseholdBase):
    """One lock row per claimed Securo transaction: what has been claimed of it.
    Writers lock it (SELECT ... FOR UPDATE), so two claims on one transaction
    serialise; a trigger on hh_pot_entry repeats the check at commit."""

    __tablename__ = "hh_txn_claim"
    __table_args__ = (
        _ws_unique("hh_txn_claim"),
        UniqueConstraint("workspace_id", "transaction_id", name="uq_hh_txn_claim_transaction"),
        CheckConstraint("claimed_pence >= 0 AND claimed_pence <= eligible_pence", name="ck_hh_txn_claim_range"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Transaction.__table__.c.id, ondelete="CASCADE"), nullable=False
    )
    eligible_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    claimed_pence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class HouseholdPotEntry(_Row, HouseholdBase):
    """The pot ledger. Append-only: a correction is a reversal (same kind, opposite sign)."""

    __tablename__ = "hh_pot_entry"
    __table_args__ = (
        _ws_unique("hh_pot_entry"),
        _composite("hh_pot_entry", "pot_id", "hh_pot"),
        _composite("hh_pot_entry", "period_id", "hh_period"),
        _composite("hh_pot_entry", "commitment_id", "hh_commitment"),
        _composite("hh_pot_entry", "related_entry_id", "hh_pot_entry", "SET NULL (related_entry_id)"),
        _composite("hh_pot_entry", "reverses_entry_id", "hh_pot_entry", "CASCADE"),
        UniqueConstraint("reverses_entry_id", name="uq_hh_pot_entry_reverses"),
        CheckConstraint(
            "kind IN ('allocation', 'release', 'transfer_in', 'transfer_out', 'debit_spend', 'card_spend', "
            "'card_repaid', 'refund', 'credit_consumed')", name="ck_hh_pot_entry_kind",
        ),
        CheckConstraint("amount_pence <> 0", name="ck_hh_pot_entry_amount"),
        CheckConstraint("(reverses_entry_id IS NULL) = (amount_pence > 0)", name="ck_hh_pot_entry_reversal_sign"),
        Index("ix_hh_pot_entry_pot", "workspace_id", "pot_id", "occurred_on"),
        Index("ix_hh_pot_entry_transaction", "workspace_id", "transaction_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    pot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    occurred_on: Mapped[date] = mapped_column(Date, nullable=False)
    period_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    card_account_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Account.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    transaction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Transaction.__table__.c.id, ondelete="CASCADE"), nullable=True
    )
    commitment_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    related_entry_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    reverses_entry_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdDeductionVersion(_Row, HouseholdBase):
    """Effective-dated payroll deduction that pays a commitment (for example a
    salary-sacrifice car). Append-only."""

    __tablename__ = "hh_deduction_version"
    __table_args__ = (
        _ws_unique("hh_deduction_version"),
        UniqueConstraint("source_id", "commitment_id", "effective_from", "revision",
                         name="uq_hh_deduction_version_rev"),
        _composite("hh_deduction_version", "source_id", "hh_income_source", "CASCADE"),
        _composite("hh_deduction_version", "commitment_id", "hh_commitment", "CASCADE"),
        CheckConstraint("extract(day FROM effective_from) = 1", name="ck_hh_deduction_version_month_start"),
        CheckConstraint("revision >= 1", name="ck_hh_deduction_version_revision"),
        CheckConstraint(_VERSION_KINDS, name="ck_hh_deduction_version_kind"),
        CheckConstraint("amount_pence >= 0", name="ck_hh_deduction_version_amount"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    commitment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    amount_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# --- Wave 5: engine policy (hh_0005) ------------------------------------------------

class HouseholdMethodPolicy(_Row, HouseholdBase):
    """A month's own contribution method, overriding the household default
    (G3). Append-only; the highest revision for a period wins, `clear` goes
    back to the default."""

    __tablename__ = "hh_method_policy"
    __table_args__ = (
        _ws_unique("hh_method_policy"),
        UniqueConstraint("period_id", "revision", name="uq_hh_method_policy_rev"),
        _composite("hh_method_policy", "period_id", "hh_period", "CASCADE"),
        CheckConstraint("kind IN ('set', 'clear')", name="ck_hh_method_policy_kind"),
        CheckConstraint("method IS NULL OR method IN ('A', 'B', 'C', 'D', 'E')", name="ck_hh_method_policy_method"),
        CheckConstraint("(kind = 'set') = (method IS NOT NULL)", name="ck_hh_method_policy_set"),
        CheckConstraint("revision >= 1", name="ck_hh_method_policy_revision"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    method: Mapped[Optional[str]] = mapped_column(String(1), nullable=True)
    # Shares (A, D) in basis points and fixed amounts (E) in pence, by participant id.
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    personal_in_basis: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# --- Wave 6: the planner (hh_0006) ------------------------------------------------------

class HouseholdPlanRevision(_Row, HouseholdBase):
    """A frozen calculation of one month: the first approval (`agreed`), each
    later approval (`revised`) and the close (`closing`). Append-only."""

    __tablename__ = "hh_plan_revision"
    __table_args__ = (
        _ws_unique("hh_plan_revision"),
        UniqueConstraint("period_id", "revision", name="uq_hh_plan_revision_rev"),
        _composite("hh_plan_revision", "period_id", "hh_period", "CASCADE"),
        CheckConstraint("kind IN ('agreed', 'revised', 'closing')", name="ck_hh_plan_revision_kind"),
        CheckConstraint("revision >= 1", name="ck_hh_plan_revision_revision"),
        CheckConstraint("funds_pence >= 0", name="ck_hh_plan_revision_funds"),
        Index("uq_hh_plan_revision_agreed", "period_id", unique=True, postgresql_where=text("kind = 'agreed'")),
        Index("uq_hh_plan_revision_closing", "period_id", unique=True, postgresql_where=text("kind = 'closing'")),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    inputs_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(20), nullable=False)
    method: Mapped[str] = mapped_column(String(1), nullable=False)
    funds_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    household_requirement_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    pool_requirement_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    difference_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # The whole calculation as shown when it was frozen (inputs, lines behind H, result).
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdPlanLine(_Row, HouseholdBase):
    """One person's figures in a plan revision. Append-only."""

    __tablename__ = "hh_plan_line"
    __table_args__ = (
        _ws_unique("hh_plan_line"),
        UniqueConstraint("plan_revision_id", "participant_id", name="uq_hh_plan_line_person"),
        _composite("hh_plan_line", "plan_revision_id", "hh_plan_revision", "CASCADE"),
        _composite("hh_plan_line", "participant_id", "hh_participant"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    plan_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    participant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    basis_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    responsibility_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    direct_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    transferred_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    pool_paid_personal_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    carry_forward_in_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remaining_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    carry_forward_out_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)


class HouseholdSettlement(_Row, HouseholdBase):
    """A real Securo transaction linked to what it settles. Append-only; a
    correction is a reversal (opposite amount, pointing at the original).
    One transaction settles one target at most once at a time: the service
    checks it under the transaction's claim lock (L0005)."""

    __tablename__ = "hh_settlement"
    __table_args__ = (
        _ws_unique("hh_settlement"),
        _composite("hh_settlement", "period_id", "hh_period", "CASCADE"),
        _composite("hh_settlement", "participant_id", "hh_participant"),
        _composite("hh_settlement", "commitment_id", "hh_commitment"),
        _composite("hh_settlement", "reverses_settlement_id", "hh_settlement", "CASCADE"),
        UniqueConstraint("reverses_settlement_id", name="uq_hh_settlement_reverses"),
        CheckConstraint("kind IN ('transfer', 'pool_paid_personal', 'commitment', 'reimbursement')",
                        name="ck_hh_settlement_kind"),
        CheckConstraint("amount_pence <> 0", name="ck_hh_settlement_amount"),
        CheckConstraint("(reverses_settlement_id IS NULL) = (amount_pence > 0)", name="ck_hh_settlement_reversal_sign"),
        CheckConstraint("(kind = 'commitment') = (commitment_id IS NOT NULL)", name="ck_hh_settlement_commitment"),
        CheckConstraint("(kind = 'commitment') <> (participant_id IS NOT NULL)", name="ck_hh_settlement_person"),
        Index("ix_hh_settlement_period", "workspace_id", "period_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Transaction.__table__.c.id, ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    participant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    commitment_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    amount_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reverses_settlement_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdApproval(_Row, HouseholdBase):
    """One user's approval of a month in one approval round. Append-only."""

    __tablename__ = "hh_approval"
    __table_args__ = (
        _ws_unique("hh_approval"),
        UniqueConstraint("period_id", "round", "user_id", name="uq_hh_approval_user"),
        _composite("hh_approval", "period_id", "hh_period", "CASCADE"),
        CheckConstraint("round >= 1", name="ck_hh_approval_round"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(User.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    inputs_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class HouseholdExceptionResolution(_Row, HouseholdBase):
    """A decision on a flagged exception, for the calculation it was made on. Append-only."""

    __tablename__ = "hh_exception_resolution"
    __table_args__ = (
        _ws_unique("hh_exception_resolution"),
        _composite("hh_exception_resolution", "period_id", "hh_period", "CASCADE"),
        _composite("hh_exception_resolution", "participant_id", "hh_participant"),
        CheckConstraint("decision IN ('accept', 'defer', 'adjust')", name="ck_hh_exception_resolution_decision"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    inputs_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    participant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# --- Wave 7: debt and interest (hh_0007) -------------------------------------------------

class HouseholdDebt(_Row, _Labels, HouseholdBase):
    """A card or loan the household tracks, optionally linked to its Securo account."""

    __tablename__ = "hh_debt"
    __table_args__ = (
        _ws_unique("hh_debt"),
        _composite("hh_debt", "participant_id", "hh_participant"),
        CheckConstraint("kind IN ('card', 'loan')", name="ck_hh_debt_kind"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_hh_debt_name"),
        CheckConstraint("row_version >= 1", name="ck_hh_debt_row_version"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    account_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Account.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    participant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)


class HouseholdDebtTermsVersion(_Row, HouseholdBase):
    """Effective-dated interest terms (7.4). Append-only."""

    __tablename__ = "hh_debt_terms_version"
    __table_args__ = (
        _ws_unique("hh_debt_terms_version"),
        UniqueConstraint("debt_id", "effective_from", "revision", name="uq_hh_debt_terms_version_rev"),
        _composite("hh_debt_terms_version", "debt_id", "hh_debt", "CASCADE"),
        CheckConstraint("revision >= 1", name="ck_hh_debt_terms_version_revision"),
        CheckConstraint(_VERSION_KINDS, name="ck_hh_debt_terms_version_kind"),
        CheckConstraint("accrual IN ('daily_365', 'daily_actual', 'daily_working', 'daily_effective', "
                        "'monthly_effective', 'monthly_nominal')", name="ck_hh_debt_terms_version_accrual"),
        CheckConstraint("posting IN ('statement', 'daily')", name="ck_hh_debt_terms_version_posting"),
        CheckConstraint("balance_basis IN ('end_of_day', 'average_daily')",
                        name="ck_hh_debt_terms_version_balance_basis"),
        CheckConstraint("rounding IN ('statement', 'daily')", name="ck_hh_debt_terms_version_rounding"),
        CheckConstraint("annual_fee_pence >= 0", name="ck_hh_debt_terms_version_annual_fee"),
        CheckConstraint("annual_fee_month IS NULL OR annual_fee_month BETWEEN 1 AND 12",
                        name="ck_hh_debt_terms_version_fee_month"),
        CheckConstraint("payment_day BETWEEN 1 AND 31", name="ck_hh_debt_terms_version_payment_day"),
        CheckConstraint("loan_payment_pence IS NULL OR loan_payment_pence > 0",
                        name="ck_hh_debt_terms_version_loan_payment"),
        CheckConstraint("loan_term_months IS NULL OR loan_term_months > 0", name="ck_hh_debt_terms_version_loan_term"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    debt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    accrual: Mapped[str] = mapped_column(String(20), nullable=False)
    posting: Mapped[str] = mapped_column(String(10), nullable=False)
    balance_basis: Mapped[str] = mapped_column(String(20), nullable=False)
    rounding: Mapped[str] = mapped_column(String(10), nullable=False)
    rates: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    minimum_rule: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    annual_fee_pence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    annual_fee_month: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    fees_bear_interest: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    interest_free: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    payment_day: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("25"))
    loan_payment_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    loan_term_months: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HouseholdDebtBucket(_Row, HouseholdBase):
    """An opening balance for one balance type, from a statement. Only archived_at
    and row_version change (8.4); new figures come with a new statement."""

    __tablename__ = "hh_debt_bucket"
    __table_args__ = (
        _ws_unique("hh_debt_bucket"),
        _composite("hh_debt_bucket", "debt_id", "hh_debt", "CASCADE"),
        CheckConstraint("kind IN ('purchase', 'balance_transfer', 'cash', 'promo')", name="ck_hh_debt_bucket_kind"),
        CheckConstraint("opening_pence >= 0", name="ck_hh_debt_bucket_opening"),
        CheckConstraint("row_version >= 1", name="ck_hh_debt_bucket_row_version"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    debt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    opening_pence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    opened_on: Mapped[date] = mapped_column(Date, nullable=False)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))


class HouseholdDebtStatement(_Row, HouseholdBase):
    """What the lender actually charged (7.5: "Charged"). Append-only; the highest
    revision for a statement date wins, `clear` undoes."""

    __tablename__ = "hh_debt_statement"
    __table_args__ = (
        _ws_unique("hh_debt_statement"),
        UniqueConstraint("debt_id", "statement_date", "revision", name="uq_hh_debt_statement_rev"),
        _composite("hh_debt_statement", "debt_id", "hh_debt", "CASCADE"),
        CheckConstraint("kind IN ('statement', 'clear')", name="ck_hh_debt_statement_kind"),
        CheckConstraint("(kind = 'statement') = (balance_pence IS NOT NULL)", name="ck_hh_debt_statement_balance"),
        CheckConstraint("interest_charged_pence IS NULL OR interest_charged_pence >= 0",
                        name="ck_hh_debt_statement_interest"),
        CheckConstraint("minimum_due_pence IS NULL OR minimum_due_pence >= 0", name="ck_hh_debt_statement_minimum"),
        CheckConstraint("revision >= 1", name="ck_hh_debt_statement_revision"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _workspace_fk(), nullable=False)
    debt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    statement_date: Mapped[date] = mapped_column(Date, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    balance_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    interest_charged_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    minimum_due_pence: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    payment_due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    transaction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey(Transaction.__table__.c.id, ondelete="SET NULL"), nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


HOUSEHOLD_TABLES = tuple(sorted(HouseholdBase.metadata.tables))
