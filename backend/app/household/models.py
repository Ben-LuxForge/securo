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
        CheckConstraint("funding IN ('pool', 'direct')", name="ck_hh_commitment_version_funding"),
        CheckConstraint("funding = 'pool' OR payer_participant_id IS NOT NULL",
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


HOUSEHOLD_TABLES = tuple(sorted(HouseholdBase.metadata.tables))
