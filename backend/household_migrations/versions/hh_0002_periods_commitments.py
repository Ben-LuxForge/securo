"""household periods and commitments

Calendar-month periods, commitments (optionally wrapping one Securo recurring
row), their append-only effective-dated versions and one-month overrides.
Extends hh_check_workspace() to recurring rows and hh_audit_securo_loss() to a
deleted recurring row. Never alters a Securo table.

Revision ID: hh_0002
Revises: hh_0001
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "hh_0002"
down_revision: Union[str, None] = "hh_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

requires_securo: str = "135"

TABLES = ("hh_period", "hh_commitment", "hh_commitment_version", "hh_commitment_override")
APPEND_ONLY = ("hh_commitment_version", "hh_commitment_override")


def _row_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
    ]


def _ws_unique(table: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint("workspace_id", "id", name=f"uq_{table}_workspace_id_id")


def _check_workspace_function(s: str) -> str:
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


def _audit_function(s: str, with_commitment: bool) -> str:
    commitment = f"""
    ELSIF TG_TABLE_NAME = 'hh_commitment' THEN
        IF OLD.recurring_transaction_id IS NOT NULL AND NEW.recurring_transaction_id IS NULL
           AND NOT EXISTS (SELECT 1 FROM {s}.recurring_transactions r WHERE r.id = OLD.recurring_transaction_id) THEN
            INSERT INTO {s}.hh_event (id, workspace_id, actor_kind, action, entity_kind, entity_id, before, after)
            VALUES (gen_random_uuid(), OLD.workspace_id, 'securo', 'commitment.recurring_removed_with_recurring',
                    'commitment', OLD.id, jsonb_build_object('recurring_transaction_id', OLD.recurring_transaction_id),
                    jsonb_build_object('recurring_transaction_id', NULL));
        END IF;""" if with_commitment else ""
    return f"""
CREATE OR REPLACE FUNCTION {s}.hh_audit_securo_loss() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $f$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM {s}.workspaces w WHERE w.id = OLD.workspace_id) THEN
        RETURN NULL;
    END IF;
    IF TG_TABLE_NAME = 'hh_ownership' THEN
        IF NOT EXISTS (SELECT 1 FROM {s}.accounts a WHERE a.id = OLD.account_id) THEN
            INSERT INTO {s}.hh_event (id, workspace_id, actor_kind, action, entity_kind, entity_id, before)
            VALUES (gen_random_uuid(), OLD.workspace_id, 'securo', 'ownership.removed_with_account',
                    'ownership', OLD.id, to_jsonb(OLD));
        END IF;
    ELSIF TG_TABLE_NAME = 'hh_participant' THEN
        IF OLD.user_id IS NOT NULL AND NEW.user_id IS NULL
           AND NOT EXISTS (SELECT 1 FROM {s}.users u WHERE u.id = OLD.user_id) THEN
            INSERT INTO {s}.hh_event (id, workspace_id, actor_kind, action, entity_kind, entity_id, before, after)
            VALUES (gen_random_uuid(), OLD.workspace_id, 'securo', 'participant.user_link_removed_with_user',
                    'participant', OLD.id, jsonb_build_object('user_id', OLD.user_id),
                    jsonb_build_object('user_id', NULL));
        END IF;
        IF OLD.group_member_id IS NOT NULL AND NEW.group_member_id IS NULL
           AND NOT EXISTS (SELECT 1 FROM {s}.group_members g WHERE g.id = OLD.group_member_id) THEN
            INSERT INTO {s}.hh_event (id, workspace_id, actor_kind, action, entity_kind, entity_id, before, after)
            VALUES (gen_random_uuid(), OLD.workspace_id, 'securo',
                    'participant.group_member_link_removed_with_group_member',
                    'participant', OLD.id, jsonb_build_object('group_member_id', OLD.group_member_id),
                    jsonb_build_object('group_member_id', NULL));
        END IF;{commitment}
    END IF;
    RETURN NULL;
END $f$"""


def upgrade() -> None:
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'

    op.create_table(
        "hh_period",
        *_row_columns(),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        _ws_unique("hh_period"),
        sa.UniqueConstraint("workspace_id", "month", name="uq_hh_period_workspace_month"),
        sa.CheckConstraint("extract(day FROM month) = 1", name="ck_hh_period_month_start"),
        sa.CheckConstraint("status IN ('draft', 'approved', 'revised', 'closed')", name="ck_hh_period_status"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_period_row_version"),
    )

    op.create_table(
        "hh_commitment",
        *_row_columns(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False, server_default=sa.text("'bill'")),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column(
            "recurring_transaction_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("recurring_transactions.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("pre_adoption_auto_generate", sa.Boolean(), nullable=True),
        sa.Column("mirror", postgresql.JSONB(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _ws_unique("hh_commitment"),
        sa.CheckConstraint("kind IN ('bill', 'allocation', 'debt_payment')", name="ck_hh_commitment_kind"),
        sa.CheckConstraint("source IN ('securo_recurring', 'household')", name="ck_hh_commitment_source"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_hh_commitment_name"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_commitment_row_version"),
    )
    op.create_index(
        "uq_hh_commitment_recurring", "hh_commitment", ["workspace_id", "recurring_transaction_id"], unique=True,
        postgresql_where=sa.text("recurring_transaction_id IS NOT NULL AND archived_at IS NULL"),
    )

    op.create_table(
        "hh_commitment_version",
        *_row_columns(),
        sa.Column("commitment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("amount_pence", sa.BigInteger(), nullable=False),
        sa.Column("frequency", sa.String(20), nullable=False),
        sa.Column("due_day", sa.Integer(), nullable=True),
        sa.Column("anchor_date", sa.Date(), nullable=False),
        sa.Column("responsibility", sa.String(10), nullable=False, server_default=sa.text("'household'")),
        sa.Column("responsible_participant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("funding", sa.String(10), nullable=False, server_default=sa.text("'pool'")),
        sa.Column("payer_participant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        _ws_unique("hh_commitment_version"),
        sa.UniqueConstraint("commitment_id", "effective_from", "revision", name="uq_hh_commitment_version_rev"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "commitment_id"], ["hh_commitment.workspace_id", "hh_commitment.id"],
            name="fk_hh_commitment_version_commitment", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "responsible_participant_id"], ["hh_participant.workspace_id", "hh_participant.id"],
            name="fk_hh_commitment_version_responsible", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "payer_participant_id"], ["hh_participant.workspace_id", "hh_participant.id"],
            name="fk_hh_commitment_version_payer", ondelete="RESTRICT",
        ),
        sa.CheckConstraint("extract(day FROM effective_from) = 1", name="ck_hh_commitment_version_month_start"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_commitment_version_revision"),
        sa.CheckConstraint("kind IN ('start', 'change', 'pause', 'resume', 'cancel')",
                           name="ck_hh_commitment_version_kind"),
        sa.CheckConstraint("source IN ('household', 'adoption', 'securo_edit', 'release')",
                           name="ck_hh_commitment_version_source"),
        sa.CheckConstraint("amount_pence > 0", name="ck_hh_commitment_version_amount"),
        sa.CheckConstraint(
            "frequency IN ('weekly', 'biweekly', 'monthly', 'quarterly', 'semiannual', 'yearly')",
            name="ck_hh_commitment_version_frequency",
        ),
        sa.CheckConstraint("due_day IS NULL OR due_day BETWEEN 1 AND 31", name="ck_hh_commitment_version_due_day"),
        sa.CheckConstraint("responsibility IN ('household', 'personal')",
                           name="ck_hh_commitment_version_responsibility"),
        sa.CheckConstraint("responsibility = 'household' OR responsible_participant_id IS NOT NULL",
                           name="ck_hh_commitment_version_personal_named"),
        sa.CheckConstraint("funding IN ('pool', 'direct')", name="ck_hh_commitment_version_funding"),
        sa.CheckConstraint("funding = 'pool' OR payer_participant_id IS NOT NULL",
                           name="ck_hh_commitment_version_payer_named"),
    )
    op.create_index(
        "ix_hh_commitment_version_commitment", "hh_commitment_version",
        ["workspace_id", "commitment_id", "effective_from"],
    )

    op.create_table(
        "hh_commitment_override",
        *_row_columns(),
        sa.Column("commitment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount_pence", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _ws_unique("hh_commitment_override"),
        sa.UniqueConstraint("commitment_id", "period_id", "revision", name="uq_hh_commitment_override_rev"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "commitment_id"], ["hh_commitment.workspace_id", "hh_commitment.id"],
            name="fk_hh_commitment_override_commitment", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "period_id"], ["hh_period.workspace_id", "hh_period.id"],
            name="fk_hh_commitment_override_period", ondelete="CASCADE",
        ),
        sa.CheckConstraint("kind IN ('skip', 'amount', 'clear')", name="ck_hh_commitment_override_kind"),
        sa.CheckConstraint("(kind = 'amount') = (amount_pence IS NOT NULL)",
                           name="ck_hh_commitment_override_amount"),
        sa.CheckConstraint("amount_pence IS NULL OR amount_pence >= 0",
                           name="ck_hh_commitment_override_amount_sign"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_commitment_override_revision"),
    )

    # Recurring rows join the references checked for workspace (proposal 3.1).
    op.execute(_check_workspace_function(s))
    op.execute(
        f"CREATE CONSTRAINT TRIGGER hh_ws_hh_commitment_recurring_transaction_id "
        f"AFTER INSERT OR UPDATE OF recurring_transaction_id, workspace_id ON {s}.hh_commitment "
        f"DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW "
        f"EXECUTE FUNCTION {s}.hh_check_workspace('recurring_transaction_id', 'recurring')"
    )
    # A recurring row deleted in Securo leaves the commitment and its history;
    # the loss is written to hh_event.
    op.execute(_audit_function(s, with_commitment=True))
    op.execute(
        f"CREATE TRIGGER hh_audit_securo_loss AFTER UPDATE OF recurring_transaction_id ON {s}.hh_commitment "
        f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_audit_securo_loss()"
    )
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER hh_keep_workspace BEFORE UPDATE OF workspace_id ON {s}.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_keep_workspace()"
        )
    for table in APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_reject_update()"
        )
    for signature in ("hh_check_workspace()", "hh_audit_securo_loss()"):
        op.execute(f"REVOKE ALL ON FUNCTION {s}.{signature} FROM PUBLIC")

    current = "NULLIF(current_setting('app.workspace_id', true), '')::uuid"
    for table in TABLES:
        op.execute(f"ALTER TABLE {s}.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY hh_workspace ON {s}.{table} "
            f"USING (workspace_id = {current}) WITH CHECK (workspace_id = {current})"
        )


def downgrade() -> None:
    """Development only: the normal rollback is forward-only (proposal 10.2)."""
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'
    for table in reversed(TABLES):
        op.drop_table(table)
    # Put back the hh_0001 bodies (without the recurring branches).
    op.execute(_check_workspace_function(s).replace(
        "    ELSIF TG_ARGV[1] = 'recurring' THEN\n"
        f"        ok := EXISTS (SELECT 1 FROM {s}.recurring_transactions r\n"
        "                      WHERE r.id = ref AND r.workspace_id = NEW.workspace_id);\n", ""))
    op.execute(_audit_function(s, with_commitment=False))
