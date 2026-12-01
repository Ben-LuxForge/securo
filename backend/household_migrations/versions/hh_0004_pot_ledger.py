"""household pot ledger, payroll deductions and pot-funded commitments

The pot ledger (append-only; section 5), payroll deductions that pay a
commitment, and a nullable funding_pot_id on commitment versions, added after
pots exist. A deferred trigger repeats the claim limit at commit: entries
against one Securo transaction never claim more than its amount. Never alters a
Securo table.

Revision ID: hh_0004
Revises: hh_0003
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "hh_0004"
down_revision: Union[str, None] = "hh_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

requires_securo: str = "135"

TABLES = ("hh_pot_entry", "hh_deduction_version")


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


def upgrade() -> None:
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'

    op.create_table(
        "hh_pot_entry",
        *_row_columns(),
        sa.Column("pot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("amount_pence", sa.BigInteger(), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("card_account_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("transactions.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commitment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("related_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reverses_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_pot_entry_workspace_id_id"),
        _composite("hh_pot_entry", "pot_id", "hh_pot"),
        _composite("hh_pot_entry", "period_id", "hh_period"),
        _composite("hh_pot_entry", "commitment_id", "hh_commitment"),
        _composite("hh_pot_entry", "related_entry_id", "hh_pot_entry", "SET NULL (related_entry_id)"),
        _composite("hh_pot_entry", "reverses_entry_id", "hh_pot_entry", "CASCADE"),
        sa.UniqueConstraint("reverses_entry_id", name="uq_hh_pot_entry_reverses"),
        sa.CheckConstraint(
            "kind IN ('allocation', 'release', 'transfer_in', 'transfer_out', 'debit_spend', 'card_spend', "
            "'card_repaid', 'refund', 'credit_consumed')", name="ck_hh_pot_entry_kind",
        ),
        sa.CheckConstraint("amount_pence <> 0", name="ck_hh_pot_entry_amount"),
        sa.CheckConstraint("(reverses_entry_id IS NULL) = (amount_pence > 0)",
                           name="ck_hh_pot_entry_reversal_sign"),
    )
    op.create_index("ix_hh_pot_entry_pot", "hh_pot_entry", ["workspace_id", "pot_id", "occurred_on"])
    op.create_index("ix_hh_pot_entry_transaction", "hh_pot_entry", ["workspace_id", "transaction_id"])

    op.create_table(
        "hh_deduction_version",
        *_row_columns(),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("commitment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount_pence", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_deduction_version_workspace_id_id"),
        sa.UniqueConstraint("source_id", "commitment_id", "effective_from", "revision",
                            name="uq_hh_deduction_version_rev"),
        _composite("hh_deduction_version", "source_id", "hh_income_source", "CASCADE"),
        _composite("hh_deduction_version", "commitment_id", "hh_commitment", "CASCADE"),
        sa.CheckConstraint("extract(day FROM effective_from) = 1", name="ck_hh_deduction_version_month_start"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_deduction_version_revision"),
        sa.CheckConstraint("kind IN ('start', 'change', 'stop')", name="ck_hh_deduction_version_kind"),
        sa.CheckConstraint("amount_pence >= 0", name="ck_hh_deduction_version_amount"),
    )

    # Pot-funded commitments: an additive, nullable column (proposal 4.3).
    op.add_column("hh_commitment_version",
                  sa.Column("funding_pot_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_hh_commitment_version_funding_pot", "hh_commitment_version", "hh_pot",
                          ["workspace_id", "funding_pot_id"], ["workspace_id", "id"])
    op.drop_constraint("ck_hh_commitment_version_funding", "hh_commitment_version", type_="check")
    op.create_check_constraint("ck_hh_commitment_version_funding", "hh_commitment_version",
                               "funding IN ('pool', 'direct', 'pot')")
    op.create_check_constraint("ck_hh_commitment_version_pot_named", "hh_commitment_version",
                               "(funding = 'pot') = (funding_pot_id IS NOT NULL)")
    # Only a directly paid commitment names a payer (pot-funded ones name a pot).
    op.drop_constraint("ck_hh_commitment_version_payer_named", "hh_commitment_version", type_="check")
    op.create_check_constraint("ck_hh_commitment_version_payer_named", "hh_commitment_version",
                               "funding <> 'direct' OR payer_participant_id IS NOT NULL")

    # Claims backstop (proposal 3.2): checked at commit, after the service's own check under lock.
    op.execute(f"""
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
       AND e.kind <> 'credit_consumed';
    SELECT (abs(t.amount) * 100)::bigint INTO eligible FROM {s}.transactions t WHERE t.id = NEW.transaction_id;
    IF eligible IS NOT NULL AND claimed > eligible THEN
        RAISE EXCEPTION 'HH_OVER_CLAIMED: pot entries claim % of transaction %, which is % pence',
            claimed, NEW.transaction_id, eligible USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END $f$""")
    op.execute(f"CREATE CONSTRAINT TRIGGER hh_pot_entry_claim_limit AFTER INSERT ON {s}.hh_pot_entry "
               f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {s}.hh_pot_entry_claim_limit()")
    op.execute(f"REVOKE ALL ON FUNCTION {s}.hh_pot_entry_claim_limit() FROM PUBLIC")

    for column, kind in (("card_account_id", "account"), ("transaction_id", "transaction")):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER hh_ws_hh_pot_entry_{column} "
            f"AFTER INSERT OR UPDATE OF {column}, workspace_id ON {s}.hh_pot_entry "
            f"DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW "
            f"EXECUTE FUNCTION {s}.hh_check_workspace('{column}', '{kind}')"
        )
    # A Securo transaction deleted under a pot entry takes the entry with it
    # (cascade, proposal 3.1); the loss is written to hh_event.
    op.execute(f"CREATE TRIGGER hh_lost_transaction_id AFTER DELETE ON {s}.hh_pot_entry "
               f"FOR EACH ROW EXECUTE FUNCTION "
               f"{s}.hh_audit_link_lost('transaction_id', 'transactions', 'pot_entry.removed_with_transaction')")
    op.execute(f"CREATE TRIGGER hh_lost_card_account_id AFTER UPDATE OF card_account_id ON {s}.hh_pot_entry "
               f"FOR EACH ROW EXECUTE FUNCTION "
               f"{s}.hh_audit_link_lost('card_account_id', 'accounts', 'pot_entry.card_link_removed')")
    for table in TABLES:
        op.execute(f"CREATE TRIGGER hh_keep_workspace BEFORE UPDATE OF workspace_id ON {s}.{table} "
                   f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_keep_workspace()")
    # The ledger and deductions are append-only, except the SET NULLs a delete
    # makes on card_account_id (audited above) and related_entry_id.
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_pot_entry_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
BEGIN
    -- Only the links Securo deletes clear (card account) or a deleted related entry
    -- clears (related_entry_id) may change, and only to NULL.
    IF (to_jsonb(NEW) - 'card_account_id' - 'related_entry_id') = (to_jsonb(OLD) - 'card_account_id' - 'related_entry_id')
       AND (NEW.card_account_id IS NULL OR NEW.card_account_id = OLD.card_account_id)
       AND (NEW.related_entry_id IS NULL OR NEW.related_entry_id = OLD.related_entry_id) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'HH_APPEND_ONLY: % rows are never updated', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
END $f$""")
    op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_pot_entry "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_pot_entry_append_only()")
    op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_deduction_version "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_reject_update()")
    current = "NULLIF(current_setting('app.workspace_id', true), '')::uuid"
    for table in TABLES:
        op.execute(f"ALTER TABLE {s}.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY hh_workspace ON {s}.{table} "
                   f"USING (workspace_id = {current}) WITH CHECK (workspace_id = {current})")


def downgrade() -> None:
    """Development only: the normal rollback is forward-only (proposal 10.2)."""
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'
    op.drop_constraint("ck_hh_commitment_version_pot_named", "hh_commitment_version", type_="check")
    op.drop_constraint("ck_hh_commitment_version_payer_named", "hh_commitment_version", type_="check")
    op.create_check_constraint("ck_hh_commitment_version_payer_named", "hh_commitment_version",
                               "funding = 'pool' OR payer_participant_id IS NOT NULL")
    op.drop_constraint("ck_hh_commitment_version_funding", "hh_commitment_version", type_="check")
    op.create_check_constraint("ck_hh_commitment_version_funding", "hh_commitment_version",
                               "funding IN ('pool', 'direct')")
    op.drop_constraint("fk_hh_commitment_version_funding_pot", "hh_commitment_version", type_="foreignkey")
    op.drop_column("hh_commitment_version", "funding_pot_id")
    op.drop_table("hh_deduction_version")
    op.drop_table("hh_pot_entry")
    for fn in ("hh_pot_entry_claim_limit()", "hh_pot_entry_append_only()"):
        op.execute(f"DROP FUNCTION IF EXISTS {s}.{fn}")
