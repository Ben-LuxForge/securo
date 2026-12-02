"""household planner: plan revisions, settlements, approvals and exception decisions

hh_plan_revision and hh_plan_line freeze a month's calculation when it is
approved, revised or closed. hh_settlement links a real Securo transaction to
what it settles (a transfer into the pool, a personal cost the pool paid, a
household bill, a reimbursement); its claims share hh_txn_claim with the pot
ledger, and the commit-time backstop now counts both. hh_approval and
hh_exception_resolution record who approved and what they decided. A period's
status only moves forward. Everything here is append-only. Never alters a
Securo table.

Revision ID: hh_0006
Revises: hh_0005
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "hh_0006"
down_revision: Union[str, None] = "hh_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

requires_securo: str = "135"

TABLES = ("hh_plan_revision", "hh_plan_line", "hh_settlement", "hh_approval", "hh_exception_resolution")


def _row_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
    ]


def _composite(table: str, column: str, target: str, ondelete: str | None = None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["workspace_id", column], [f"{target}.workspace_id", f"{target}.id"],
        name=f"fk_{table}_{column.removesuffix('_id')}", ondelete=ondelete,
    )


def claim_limit_function(s: str, with_settlements: bool) -> str:
    settled = (f"""
    SELECT claimed + COALESCE(SUM(x.amount_pence), 0) INTO claimed FROM {s}.hh_settlement x
     WHERE x.workspace_id = NEW.workspace_id AND x.transaction_id = NEW.transaction_id;"""
               if with_settlements else "")
    return f"""
CREATE OR REPLACE FUNCTION {s}.hh_pot_entry_claim_limit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $f$
DECLARE
    claimed bigint;
    eligible bigint;
BEGIN
    IF NEW.transaction_id IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT COALESCE(SUM(e.amount_pence), 0) INTO claimed FROM {s}.hh_pot_entry e
     WHERE e.workspace_id = NEW.workspace_id AND e.transaction_id = NEW.transaction_id
       AND e.kind <> 'credit_consumed';{settled}
    SELECT (abs(t.amount) * 100)::bigint INTO eligible FROM {s}.transactions t WHERE t.id = NEW.transaction_id;
    IF eligible IS NOT NULL AND claimed > eligible THEN
        RAISE EXCEPTION 'HH_OVER_CLAIMED: household entries claim % of transaction %, which is % pence',
            claimed, NEW.transaction_id, eligible USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END $f$"""


def upgrade() -> None:
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'

    op.create_table(
        "hh_plan_revision",
        *_row_columns(),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("inputs_hash", sa.String(64), nullable=False),
        sa.Column("engine_version", sa.String(20), nullable=False),
        sa.Column("method", sa.String(1), nullable=False),
        sa.Column("funds_pence", sa.BigInteger(), nullable=False),
        sa.Column("household_requirement_pence", sa.BigInteger(), nullable=False),
        sa.Column("target_pence", sa.BigInteger(), nullable=False),
        sa.Column("pool_requirement_pence", sa.BigInteger(), nullable=False),
        sa.Column("difference_pence", sa.BigInteger(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_plan_revision_workspace_id_id"),
        sa.UniqueConstraint("period_id", "revision", name="uq_hh_plan_revision_rev"),
        _composite("hh_plan_revision", "period_id", "hh_period", "CASCADE"),
        sa.CheckConstraint("kind IN ('agreed', 'revised', 'closing')", name="ck_hh_plan_revision_kind"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_plan_revision_revision"),
        sa.CheckConstraint("funds_pence >= 0", name="ck_hh_plan_revision_funds"),
    )
    # Exactly one agreed revision per month: the first approval (8.1).
    op.create_index("uq_hh_plan_revision_agreed", "hh_plan_revision", ["period_id"], unique=True,
                    postgresql_where=sa.text("kind = 'agreed'"))
    op.create_index("uq_hh_plan_revision_closing", "hh_plan_revision", ["period_id"], unique=True,
                    postgresql_where=sa.text("kind = 'closing'"))

    op.create_table(
        "hh_plan_line",
        *_row_columns(),
        sa.Column("plan_revision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("basis_pence", sa.BigInteger(), nullable=True),
        sa.Column("responsibility_pence", sa.BigInteger(), nullable=False),
        sa.Column("direct_pence", sa.BigInteger(), nullable=False),
        sa.Column("transferred_pence", sa.BigInteger(), nullable=False),
        sa.Column("pool_paid_personal_pence", sa.BigInteger(), nullable=False),
        sa.Column("carry_forward_in_pence", sa.BigInteger(), nullable=False),
        sa.Column("remaining_pence", sa.BigInteger(), nullable=False),
        # Closing revisions only: what this person carries into next month (V5b).
        sa.Column("carry_forward_out_pence", sa.BigInteger(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_plan_line_workspace_id_id"),
        sa.UniqueConstraint("plan_revision_id", "participant_id", name="uq_hh_plan_line_person"),
        _composite("hh_plan_line", "plan_revision_id", "hh_plan_revision", "CASCADE"),
        _composite("hh_plan_line", "participant_id", "hh_participant"),
    )

    op.create_table(
        "hh_settlement",
        *_row_columns(),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("commitment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("amount_pence", sa.BigInteger(), nullable=False),
        sa.Column("reverses_settlement_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_settlement_workspace_id_id"),
        _composite("hh_settlement", "period_id", "hh_period", "CASCADE"),
        _composite("hh_settlement", "participant_id", "hh_participant"),
        _composite("hh_settlement", "commitment_id", "hh_commitment"),
        _composite("hh_settlement", "reverses_settlement_id", "hh_settlement", "CASCADE"),
        sa.UniqueConstraint("reverses_settlement_id", name="uq_hh_settlement_reverses"),
        sa.CheckConstraint("kind IN ('transfer', 'pool_paid_personal', 'commitment', 'reimbursement')",
                           name="ck_hh_settlement_kind"),
        sa.CheckConstraint("amount_pence <> 0", name="ck_hh_settlement_amount"),
        sa.CheckConstraint("(reverses_settlement_id IS NULL) = (amount_pence > 0)",
                           name="ck_hh_settlement_reversal_sign"),
        sa.CheckConstraint("(kind = 'commitment') = (commitment_id IS NOT NULL)", name="ck_hh_settlement_commitment"),
        sa.CheckConstraint("(kind = 'commitment') <> (participant_id IS NOT NULL)", name="ck_hh_settlement_person"),
    )
    # 3.2's "one transaction settles one target once" is kept by the service under
    # the transaction's claim lock, counting reversals, so a reversed settlement can
    # be recorded again with the right amount (L0005).
    op.create_index("ix_hh_settlement_period", "hh_settlement", ["workspace_id", "period_id"])

    op.create_table(
        "hh_approval",
        *_row_columns(),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        # Which approval round: 1 for the first approval, then one more per revision.
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("inputs_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_approval_workspace_id_id"),
        sa.UniqueConstraint("period_id", "round", "user_id", name="uq_hh_approval_user"),
        _composite("hh_approval", "period_id", "hh_period", "CASCADE"),
        sa.CheckConstraint("round >= 1", name="ck_hh_approval_round"),
    )

    op.create_table(
        "hh_exception_resolution",
        *_row_columns(),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("inputs_hash", sa.String(64), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_exception_resolution_workspace_id_id"),
        _composite("hh_exception_resolution", "period_id", "hh_period", "CASCADE"),
        _composite("hh_exception_resolution", "participant_id", "hh_participant"),
        sa.CheckConstraint("decision IN ('accept', 'defer', 'adjust')", name="ck_hh_exception_resolution_decision"),
    )

    # Securo references: same workspace, and losses audited.
    op.execute(f"CREATE CONSTRAINT TRIGGER hh_ws_hh_settlement_transaction_id "
               f"AFTER INSERT OR UPDATE OF transaction_id, workspace_id ON {s}.hh_settlement "
               f"DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW "
               f"EXECUTE FUNCTION {s}.hh_check_workspace('transaction_id', 'transaction')")
    op.execute(f"CREATE CONSTRAINT TRIGGER hh_ws_hh_approval_user_id "
               f"AFTER INSERT OR UPDATE OF user_id, workspace_id ON {s}.hh_approval "
               f"DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW "
               f"EXECUTE FUNCTION {s}.hh_check_workspace('user_id', 'user')")
    op.execute(f"CREATE TRIGGER hh_lost_transaction_id AFTER DELETE ON {s}.hh_settlement "
               f"FOR EACH ROW EXECUTE FUNCTION "
               f"{s}.hh_audit_link_lost('transaction_id', 'transactions', 'settlement.removed_with_transaction')")
    op.execute(f"CREATE TRIGGER hh_lost_user_id AFTER UPDATE OF user_id ON {s}.hh_approval "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_audit_link_lost('user_id', 'users', 'approval.user_removed')")

    # The claims backstop now counts settlements as well as pot entries.
    op.execute(claim_limit_function(s, with_settlements=True))
    op.execute(f"CREATE CONSTRAINT TRIGGER hh_settlement_claim_limit AFTER INSERT ON {s}.hh_settlement "
               f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {s}.hh_pot_entry_claim_limit()")

    # Append-only, except the approval's user link a Securo user delete clears.
    for table in TABLES:
        op.execute(f"CREATE TRIGGER hh_keep_workspace BEFORE UPDATE OF workspace_id ON {s}.{table} "
                   f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_keep_workspace()")
    for table in ("hh_plan_revision", "hh_plan_line", "hh_settlement", "hh_exception_resolution"):
        op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.{table} "
                   f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_reject_update()")
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_approval_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
BEGIN
    IF (to_jsonb(NEW) - 'user_id') = (to_jsonb(OLD) - 'user_id') AND NEW.user_id IS NULL THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'HH_APPEND_ONLY: % rows are never updated', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
END $f$""")
    op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_approval "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_approval_append_only()")

    # 8.4: a month's status only moves forward (draft, approved, revised, approved, closed).
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_period_forward() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
BEGIN
    IF NEW.status = OLD.status OR (OLD.status, NEW.status) IN
       (('draft', 'approved'), ('approved', 'revised'), ('revised', 'approved'), ('approved', 'closed')) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'HH_PERIOD_STATUS: a month cannot go from % to %', OLD.status, NEW.status
        USING ERRCODE = 'restrict_violation';
END $f$""")
    op.execute(f"CREATE TRIGGER hh_period_forward BEFORE UPDATE OF status ON {s}.hh_period "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_period_forward()")

    current = "NULLIF(current_setting('app.workspace_id', true), '')::uuid"
    for table in TABLES:
        op.execute(f"ALTER TABLE {s}.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY hh_workspace ON {s}.{table} "
                   f"USING (workspace_id = {current}) WITH CHECK (workspace_id = {current})")


def downgrade() -> None:
    """Development only: the normal rollback is forward-only (proposal 10.2)."""
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'
    op.execute(f"DROP TRIGGER IF EXISTS hh_period_forward ON {s}.hh_period")
    for table in ("hh_exception_resolution", "hh_approval", "hh_settlement", "hh_plan_line", "hh_plan_revision"):
        op.drop_table(table)
    op.execute(claim_limit_function(s, with_settlements=False))
    for fn in ("hh_period_forward()", "hh_approval_append_only()"):
        op.execute(f"DROP FUNCTION IF EXISTS {s}.{fn}")
