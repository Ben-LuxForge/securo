"""household debts: cards and loans, their terms, balance buckets and statements

hh_debt is a card or loan the household tracks, optionally linked to its
Securo account. hh_debt_terms_version holds effective-dated interest terms (the
method is a setting, section 7.4). hh_debt_bucket holds opening balances per
balance type from a statement; only archived_at and row_version ever change.
hh_debt_statement holds what the lender actually charged, for calibration.
Forecasts are never stored. Never alters a Securo table.

Revision ID: hh_0007
Revises: hh_0006
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "hh_0007"
down_revision: Union[str, None] = "hh_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

requires_securo: str = "135"

TABLES = ("hh_debt", "hh_debt_terms_version", "hh_debt_bucket", "hh_debt_statement")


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


def _labels() -> list[sa.Column]:
    return [
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'

    op.create_table(
        "hh_debt",
        *_row_columns(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=True),
        *_labels(),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_debt_workspace_id_id"),
        _composite("hh_debt", "participant_id", "hh_participant"),
        sa.CheckConstraint("kind IN ('card', 'loan')", name="ck_hh_debt_kind"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_hh_debt_name"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_debt_row_version"),
    )

    op.create_table(
        "hh_debt_terms_version",
        *_row_columns(),
        sa.Column("debt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("accrual", sa.String(20), nullable=False),
        sa.Column("posting", sa.String(10), nullable=False),
        sa.Column("balance_basis", sa.String(20), nullable=False),
        sa.Column("rounding", sa.String(10), nullable=False),
        # Per bucket kind: {"rate": "24.9", "promo_end": "2027-03-31" | null, "post_promo_rate": "24.9" | null}.
        sa.Column("rates", postgresql.JSONB(), nullable=False),
        # {"kind": ..., "percent": "1", "percent_b": "0", "floor_pence": 500}
        sa.Column("minimum_rule", postgresql.JSONB(), nullable=False),
        sa.Column("annual_fee_pence", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("annual_fee_month", sa.Integer(), nullable=True),
        sa.Column("fees_bear_interest", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("interest_free", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("payment_day", sa.Integer(), nullable=False, server_default=sa.text("25")),
        sa.Column("loan_payment_pence", sa.BigInteger(), nullable=True),
        sa.Column("loan_term_months", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_debt_terms_version_workspace_id_id"),
        sa.UniqueConstraint("debt_id", "effective_from", "revision", name="uq_hh_debt_terms_version_rev"),
        _composite("hh_debt_terms_version", "debt_id", "hh_debt", "CASCADE"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_debt_terms_version_revision"),
        sa.CheckConstraint("kind IN ('start', 'change', 'stop')", name="ck_hh_debt_terms_version_kind"),
        sa.CheckConstraint("accrual IN ('daily_365', 'daily_actual', 'daily_working', 'daily_effective', "
                           "'monthly_effective', 'monthly_nominal')", name="ck_hh_debt_terms_version_accrual"),
        sa.CheckConstraint("posting IN ('statement', 'daily')", name="ck_hh_debt_terms_version_posting"),
        sa.CheckConstraint("balance_basis IN ('end_of_day', 'average_daily')",
                           name="ck_hh_debt_terms_version_balance_basis"),
        sa.CheckConstraint("rounding IN ('statement', 'daily')", name="ck_hh_debt_terms_version_rounding"),
        sa.CheckConstraint("annual_fee_pence >= 0", name="ck_hh_debt_terms_version_annual_fee"),
        sa.CheckConstraint("annual_fee_month IS NULL OR annual_fee_month BETWEEN 1 AND 12",
                           name="ck_hh_debt_terms_version_fee_month"),
        sa.CheckConstraint("payment_day BETWEEN 1 AND 31", name="ck_hh_debt_terms_version_payment_day"),
        sa.CheckConstraint("loan_payment_pence IS NULL OR loan_payment_pence > 0",
                           name="ck_hh_debt_terms_version_loan_payment"),
        sa.CheckConstraint("loan_term_months IS NULL OR loan_term_months > 0",
                           name="ck_hh_debt_terms_version_loan_term"),
    )

    op.create_table(
        "hh_debt_bucket",
        *_row_columns(),
        sa.Column("debt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("opening_pence", sa.BigInteger(), nullable=False),
        sa.Column("opened_on", sa.Date(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_debt_bucket_workspace_id_id"),
        _composite("hh_debt_bucket", "debt_id", "hh_debt", "CASCADE"),
        sa.CheckConstraint("kind IN ('purchase', 'balance_transfer', 'cash', 'promo')", name="ck_hh_debt_bucket_kind"),
        sa.CheckConstraint("opening_pence >= 0", name="ck_hh_debt_bucket_opening"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_debt_bucket_row_version"),
    )

    op.create_table(
        "hh_debt_statement",
        *_row_columns(),
        sa.Column("debt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("statement_date", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("balance_pence", sa.BigInteger(), nullable=True),
        sa.Column("interest_charged_pence", sa.BigInteger(), nullable=True),
        sa.Column("minimum_due_pence", sa.BigInteger(), nullable=True),
        sa.Column("payment_due_date", sa.Date(), nullable=True),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_debt_statement_workspace_id_id"),
        sa.UniqueConstraint("debt_id", "statement_date", "revision", name="uq_hh_debt_statement_rev"),
        _composite("hh_debt_statement", "debt_id", "hh_debt", "CASCADE"),
        sa.CheckConstraint("kind IN ('statement', 'clear')", name="ck_hh_debt_statement_kind"),
        sa.CheckConstraint("(kind = 'statement') = (balance_pence IS NOT NULL)", name="ck_hh_debt_statement_balance"),
        sa.CheckConstraint("interest_charged_pence IS NULL OR interest_charged_pence >= 0",
                           name="ck_hh_debt_statement_interest"),
        sa.CheckConstraint("minimum_due_pence IS NULL OR minimum_due_pence >= 0", name="ck_hh_debt_statement_minimum"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_debt_statement_revision"),
    )

    for table, column, kind in (("hh_debt", "account_id", "account"),
                                ("hh_debt_statement", "transaction_id", "transaction")):
        op.execute(f"CREATE CONSTRAINT TRIGGER hh_ws_{table}_{column} "
                   f"AFTER INSERT OR UPDATE OF {column}, workspace_id ON {s}.{table} "
                   f"DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW "
                   f"EXECUTE FUNCTION {s}.hh_check_workspace('{column}', '{kind}')")
    op.execute(f"CREATE TRIGGER hh_lost_account_id AFTER UPDATE OF account_id ON {s}.hh_debt "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_audit_link_lost('account_id', 'accounts', 'debt.account_removed')")
    op.execute(f"CREATE TRIGGER hh_lost_transaction_id AFTER UPDATE OF transaction_id ON {s}.hh_debt_statement "
               f"FOR EACH ROW EXECUTE FUNCTION "
               f"{s}.hh_audit_link_lost('transaction_id', 'transactions', 'debt_statement.transaction_removed')")

    for table in TABLES:
        op.execute(f"CREATE TRIGGER hh_keep_workspace BEFORE UPDATE OF workspace_id ON {s}.{table} "
                   f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_keep_workspace()")
    op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_debt_terms_version "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_reject_update()")
    # 8.4: only these columns of a bucket or statement may change.
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_only_columns_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
DECLARE
    allowed text[] := TG_ARGV;
    n jsonb := to_jsonb(NEW);
    o jsonb := to_jsonb(OLD);
    col text;
BEGIN
    FOREACH col IN ARRAY allowed LOOP
        n := n - col;
        o := o - col;
    END LOOP;
    IF n = o THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'HH_APPEND_ONLY: % rows are never updated', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
END $f$""")
    op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_debt_bucket "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_only_columns_change('archived_at', 'row_version')")
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_debt_statement_append_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
BEGIN
    IF (to_jsonb(NEW) - 'transaction_id') = (to_jsonb(OLD) - 'transaction_id') AND NEW.transaction_id IS NULL THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'HH_APPEND_ONLY: % rows are never updated', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
END $f$""")
    op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_debt_statement "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_debt_statement_append_only()")

    current = "NULLIF(current_setting('app.workspace_id', true), '')::uuid"
    for table in TABLES:
        op.execute(f"ALTER TABLE {s}.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY hh_workspace ON {s}.{table} "
                   f"USING (workspace_id = {current}) WITH CHECK (workspace_id = {current})")


def downgrade() -> None:
    """Development only: the normal rollback is forward-only (proposal 10.2)."""
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'
    for table in ("hh_debt_statement", "hh_debt_bucket", "hh_debt_terms_version", "hh_debt"):
        op.drop_table(table)
    for fn in ("hh_only_columns_change()", "hh_debt_statement_append_only()"):
        op.execute(f"DROP FUNCTION IF EXISTS {s}.{fn}")
