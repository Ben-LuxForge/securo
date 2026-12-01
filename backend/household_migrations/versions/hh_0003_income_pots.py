"""household income, pots and transaction claims

Income sources with effective-dated expected pay and monthly actuals, virtual
pots with effective-dated targets, and the per-transaction claim lock row.
Extends hh_check_workspace() to Securo transactions and adds hh_audit_link_lost()
for links a Securo delete clears. Never alters a Securo table.

Revision ID: hh_0003
Revises: hh_0002
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "hh_0003"
down_revision: Union[str, None] = "hh_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

requires_securo: str = "135"

TABLES = ("hh_income_source", "hh_income_version", "hh_income_actual", "hh_pot", "hh_pot_target_version",
          "hh_txn_claim")
APPEND_ONLY = ("hh_income_version", "hh_income_actual", "hh_pot_target_version")


def _row_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
    ]


def _label_columns() -> list[sa.Column]:
    return [
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _ws_unique(table: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint("workspace_id", "id", name=f"uq_{table}_workspace_id_id")


def _composite(table: str, column: str, target: str, ondelete: str | None = None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["workspace_id", column], [f"{target}.workspace_id", f"{target}.id"],
        name=f"fk_{table}_{column.removesuffix('_id')}", ondelete=ondelete,
    )


def _version_checks(table: str) -> list[sa.CheckConstraint]:
    return [
        sa.CheckConstraint("extract(day FROM effective_from) = 1", name=f"ck_{table}_month_start"),
        sa.CheckConstraint("revision >= 1", name=f"ck_{table}_revision"),
        sa.CheckConstraint("kind IN ('start', 'change', 'stop')", name=f"ck_{table}_kind"),
    ]


def check_workspace_function(s: str) -> str:
    """hh_check_workspace() with every Securo reference kind known so far."""
    return f"""
CREATE OR REPLACE FUNCTION {s}.hh_check_workspace() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $f$
DECLARE
    ref uuid := (to_jsonb(NEW) ->> TG_ARGV[0])::uuid;
    ok boolean;
BEGIN
    IF ref IS NULL THEN
        RETURN NULL;
    END IF;
    IF TG_ARGV[1] = 'account' THEN
        ok := EXISTS (SELECT 1 FROM {s}.accounts a WHERE a.id = ref AND a.workspace_id = NEW.workspace_id);
    ELSIF TG_ARGV[1] = 'group_member' THEN
        ok := EXISTS (SELECT 1 FROM {s}.group_members g WHERE g.id = ref AND g.workspace_id = NEW.workspace_id);
    ELSIF TG_ARGV[1] = 'recurring' THEN
        ok := EXISTS (SELECT 1 FROM {s}.recurring_transactions r
                      WHERE r.id = ref AND r.workspace_id = NEW.workspace_id);
    ELSIF TG_ARGV[1] = 'transaction' THEN
        ok := EXISTS (SELECT 1 FROM {s}.transactions t WHERE t.id = ref AND t.workspace_id = NEW.workspace_id);
    ELSIF TG_ARGV[1] = 'user' THEN
        ok := EXISTS (SELECT 1 FROM {s}.workspace_members m
                      WHERE m.user_id = ref AND m.workspace_id = NEW.workspace_id)
           OR EXISTS (SELECT 1 FROM {s}.workspaces w
                      WHERE w.id = NEW.workspace_id AND w.managed_by_user_id = ref);
    ELSE
        RAISE EXCEPTION 'hh_check_workspace: unknown reference kind %', TG_ARGV[1];
    END IF;
    IF NOT ok THEN
        RAISE EXCEPTION 'HH_WORKSPACE_MISMATCH: %.% % is not in workspace %',
            TG_TABLE_NAME, TG_ARGV[0], ref, NEW.workspace_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END $f$"""


def link_lost_function(s: str) -> str:
    """Write to hh_event what a Securo delete took away (a link cleared, or a row
    removed with it). Arguments: the column, the Securo table, the event action.
    Skipped while the workspace itself is going."""
    return f"""
CREATE OR REPLACE FUNCTION {s}.hh_audit_link_lost() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $f$
DECLARE
    old_ref uuid := (to_jsonb(OLD) ->> TG_ARGV[0])::uuid;
    new_ref uuid;
    still boolean;
BEGIN
    IF old_ref IS NULL OR NOT EXISTS (SELECT 1 FROM {s}.workspaces w WHERE w.id = OLD.workspace_id) THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        new_ref := (to_jsonb(NEW) ->> TG_ARGV[0])::uuid;
        IF new_ref IS NOT NULL THEN
            RETURN NULL;
        END IF;
    END IF;
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM {s}.%I WHERE id = $1)', TG_ARGV[1]) INTO still USING old_ref;
    IF still THEN
        RETURN NULL;
    END IF;
    INSERT INTO {s}.hh_event (id, workspace_id, actor_kind, action, entity_kind, entity_id, before, after)
    VALUES (gen_random_uuid(), OLD.workspace_id, 'securo', TG_ARGV[2], TG_TABLE_NAME, OLD.id,
            CASE WHEN TG_OP = 'DELETE' THEN to_jsonb(OLD) ELSE jsonb_build_object(TG_ARGV[0], old_ref) END,
            CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE jsonb_build_object(TG_ARGV[0], NULL) END);
    RETURN NULL;
END $f$"""


def upgrade() -> None:
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'

    op.create_table(
        "hh_income_source",
        *_row_columns(),
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False, server_default=sa.text("'wage'")),
        sa.Column("included", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("accounts.id", ondelete="SET NULL"),
                  nullable=True),
        *_label_columns(),
        _ws_unique("hh_income_source"),
        _composite("hh_income_source", "participant_id", "hh_participant"),
        sa.CheckConstraint("kind IN ('wage', 'benefit', 'pension', 'other')", name="ck_hh_income_source_kind"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_hh_income_source_name"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_income_source_row_version"),
    )

    op.create_table(
        "hh_income_version",
        *_row_columns(),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("expected_net_pence", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        _ws_unique("hh_income_version"),
        sa.UniqueConstraint("source_id", "effective_from", "revision", name="uq_hh_income_version_rev"),
        _composite("hh_income_version", "source_id", "hh_income_source", "CASCADE"),
        *_version_checks("hh_income_version"),
        sa.CheckConstraint("expected_net_pence >= 0", name="ck_hh_income_version_amount"),
    )

    op.create_table(
        "hh_pot",
        *_row_columns(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False, server_default=sa.text("'sinking'")),
        sa.Column("linked_account_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True),
        *_label_columns(),
        _ws_unique("hh_pot"),
        sa.CheckConstraint("kind IN ('spending', 'savings', 'sinking')", name="ck_hh_pot_kind"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_hh_pot_name"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_pot_row_version"),
    )

    op.create_table(
        "hh_pot_target_version",
        *_row_columns(),
        sa.Column("pot_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("target_pence", sa.BigInteger(), nullable=True),
        sa.Column("monthly_allocation_pence", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("note", sa.Text(), nullable=True),
        _ws_unique("hh_pot_target_version"),
        sa.UniqueConstraint("pot_id", "effective_from", "revision", name="uq_hh_pot_target_version_rev"),
        _composite("hh_pot_target_version", "pot_id", "hh_pot", "CASCADE"),
        *_version_checks("hh_pot_target_version"),
        sa.CheckConstraint("target_pence IS NULL OR target_pence >= 0", name="ck_hh_pot_target_version_target"),
        sa.CheckConstraint("monthly_allocation_pence >= 0", name="ck_hh_pot_target_version_monthly"),
    )

    op.create_table(
        "hh_income_actual",
        *_row_columns(),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount_pence", sa.BigInteger(), nullable=True),
        sa.Column("deducted_pence", sa.BigInteger(), nullable=True),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        _ws_unique("hh_income_actual"),
        sa.UniqueConstraint("source_id", "period_id", "revision", name="uq_hh_income_actual_rev"),
        _composite("hh_income_actual", "source_id", "hh_income_source", "CASCADE"),
        _composite("hh_income_actual", "period_id", "hh_period", "CASCADE"),
        sa.CheckConstraint("kind IN ('actual', 'clear')", name="ck_hh_income_actual_kind"),
        sa.CheckConstraint("(kind = 'actual') = (amount_pence IS NOT NULL)", name="ck_hh_income_actual_amount"),
        sa.CheckConstraint("amount_pence IS NULL OR amount_pence >= 0", name="ck_hh_income_actual_amount_sign"),
        sa.CheckConstraint("deducted_pence IS NULL OR deducted_pence >= 0", name="ck_hh_income_actual_deducted"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_income_actual_revision"),
    )

    op.create_table(
        "hh_txn_claim",
        *_row_columns(),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("eligible_pence", sa.BigInteger(), nullable=False),
        sa.Column("claimed_pence", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _ws_unique("hh_txn_claim"),
        sa.UniqueConstraint("workspace_id", "transaction_id", name="uq_hh_txn_claim_transaction"),
        sa.CheckConstraint("claimed_pence >= 0 AND claimed_pence <= eligible_pence", name="ck_hh_txn_claim_range"),
    )

    op.execute(check_workspace_function(s))
    op.execute(link_lost_function(s))
    for table, column, kind, securo_table, action in (
        ("hh_income_source", "account_id", "account", "accounts", "income_source.account_link_removed"),
        ("hh_income_actual", "transaction_id", "transaction", "transactions", "income_actual.transaction_link_removed"),
        ("hh_pot", "linked_account_id", "account", "accounts", "pot.account_link_removed"),
        ("hh_txn_claim", "transaction_id", "transaction", "transactions", None),
    ):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER hh_ws_{table}_{column} "
            f"AFTER INSERT OR UPDATE OF {column}, workspace_id ON {s}.{table} "
            f"DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW "
            f"EXECUTE FUNCTION {s}.hh_check_workspace('{column}', '{kind}')"
        )
        if action:
            op.execute(
                f"CREATE TRIGGER hh_lost_{column} AFTER UPDATE OF {column} ON {s}.{table} "
                f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_audit_link_lost('{column}', '{securo_table}', '{action}')"
            )
    for table in TABLES:
        op.execute(f"CREATE TRIGGER hh_keep_workspace BEFORE UPDATE OF workspace_id ON {s}.{table} "
                   f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_keep_workspace()")
    for table in APPEND_ONLY:
        op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.{table} "
                   f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_reject_update()")
    for signature in ("hh_check_workspace()", "hh_audit_link_lost()"):
        op.execute(f"REVOKE ALL ON FUNCTION {s}.{signature} FROM PUBLIC")
    current = "NULLIF(current_setting('app.workspace_id', true), '')::uuid"
    for table in TABLES:
        op.execute(f"ALTER TABLE {s}.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY hh_workspace ON {s}.{table} "
                   f"USING (workspace_id = {current}) WITH CHECK (workspace_id = {current})")


def downgrade() -> None:
    """Development only: the normal rollback is forward-only (proposal 10.2)."""
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'
    for table in ("hh_txn_claim", "hh_income_actual", "hh_pot_target_version", "hh_pot", "hh_income_version",
                  "hh_income_source"):
        op.drop_table(table)
    op.execute(f"DROP FUNCTION IF EXISTS {s}.hh_audit_link_lost()")
    op.execute(check_workspace_function(s).replace(
        "    ELSIF TG_ARGV[1] = 'transaction' THEN\n"
        f"        ok := EXISTS (SELECT 1 FROM {s}.transactions t WHERE t.id = ref AND t.workspace_id = NEW.workspace_id);\n",
        ""))
