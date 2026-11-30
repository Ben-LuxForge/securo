"""household foundations: settings, participants, ownership, audit, idempotency

Creates the five Wave 2 tables, the workspace-check trigger function for
references to Securo rows, the append-only rule on hh_event, the ownership
total check, the audit triggers for links Securo deletes, and row-security
policies matching Securo ADR 0043. Never alters a Securo table.

Revision ID: hh_0001
Revises:
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "hh_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The Securo revision this migration was written against (env.py refuses to
# run it on an older Securo schema).
requires_securo: str = "135"

TABLES = ("hh_settings", "hh_participant", "hh_ownership", "hh_event", "hh_idempotency")


def _row_columns() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
    ]


def _ws_unique(table: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint("workspace_id", "id", name=f"uq_{table}_workspace_id_id")


def upgrade() -> None:
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'

    op.create_table(
        "hh_settings",
        *_row_columns(),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("currency", sa.String(3), nullable=False, server_default=sa.text("'GBP'")),
        sa.Column("default_method", sa.String(1), nullable=False, server_default=sa.text("'A'")),
        sa.Column(
            "default_method_params", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("approver_policy", sa.String(20), nullable=False, server_default=sa.text("'managers'")),
        sa.Column("match_tolerance_days", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("match_tolerance_pence", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _ws_unique("hh_settings"),
        sa.UniqueConstraint("workspace_id", name="uq_hh_settings_workspace_id"),
        sa.CheckConstraint(
            "approver_policy IN ('managers', 'all_contributors')", name="ck_hh_settings_approver_policy"
        ),
        sa.CheckConstraint("default_method IN ('A', 'B', 'C', 'D', 'E')", name="ck_hh_settings_default_method"),
        sa.CheckConstraint("match_tolerance_days BETWEEN 0 AND 31", name="ck_hh_settings_tolerance_days"),
        sa.CheckConstraint("match_tolerance_pence >= 0", name="ck_hh_settings_tolerance_pence"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_settings_row_version"),
    )

    op.create_table(
        "hh_participant",
        *_row_columns(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column(
            "user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column(
            "group_member_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("group_members.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("colour", sa.String(7), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        _ws_unique("hh_participant"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_hh_participant_name"),
        sa.CheckConstraint("row_version >= 1", name="ck_hh_participant_row_version"),
    )
    op.create_index(
        "uq_hh_participant_user", "hh_participant", ["workspace_id", "user_id"],
        unique=True, postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_hh_participant_group_member", "hh_participant", ["workspace_id", "group_member_id"],
        unique=True, postgresql_where=sa.text("group_member_id IS NOT NULL"),
    )

    op.create_table(
        "hh_ownership",
        *_row_columns(),
        sa.Column(
            "account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("share_bp", sa.Integer(), nullable=False),
        _ws_unique("hh_ownership"),
        sa.UniqueConstraint(
            "workspace_id", "account_id", "participant_id", name="uq_hh_ownership_account_participant"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "participant_id"],
            ["hh_participant.workspace_id", "hh_participant.id"],
            name="fk_hh_ownership_participant",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("share_bp BETWEEN 1 AND 10000", name="ck_hh_ownership_share_bp"),
    )

    op.create_table(
        "hh_event",
        *_row_columns(),
        sa.Column("actor_kind", sa.String(10), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("entity_kind", sa.String(40), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=True),
        sa.Column("request_id", sa.String(100), nullable=True),
        sa.Column("idempotency_key", sa.String(200), nullable=True),
        _ws_unique("hh_event"),
        sa.CheckConstraint("actor_kind IN ('user', 'system', 'securo')", name="ck_hh_event_actor_kind"),
    )
    op.create_index("ix_hh_event_entity", "hh_event", ["workspace_id", "entity_kind", "entity_id"])
    op.create_index("ix_hh_event_workspace_created", "hh_event", ["workspace_id", "created_at"])

    op.create_table(
        "hh_idempotency",
        *_row_columns(),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response", postgresql.JSONB(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _ws_unique("hh_idempotency"),
        sa.UniqueConstraint("workspace_id", "key", name="uq_hh_idempotency_workspace_key"),
    )
    op.create_index("ix_hh_idempotency_expires_at", "hh_idempotency", ["expires_at"])

    # --- Workspace check for references to Securo rows (proposal 3.1) --------
    # Definer function with a fixed search path, like Securo's own (ADR 0043):
    # it must see the Securo row even when row security hides it.
    op.execute(f"""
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
END $f$""")
    for table, column, kind in (
        ("hh_participant", "user_id", "user"),
        ("hh_participant", "group_member_id", "group_member"),
        ("hh_ownership", "account_id", "account"),
    ):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER hh_ws_{table}_{column} "
            f"AFTER INSERT OR UPDATE OF {column}, workspace_id ON {s}.{table} "
            f"DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW "
            f"EXECUTE FUNCTION {s}.hh_check_workspace('{column}', '{kind}')"
        )

    # --- A row never moves workspace ------------------------------------------
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_keep_workspace() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
BEGIN
    IF NEW.workspace_id IS DISTINCT FROM OLD.workspace_id THEN
        RAISE EXCEPTION 'HH_WORKSPACE_IMMUTABLE: % rows cannot change workspace', TG_TABLE_NAME
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $f$""")
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER hh_keep_workspace BEFORE UPDATE OF workspace_id ON {s}.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_keep_workspace()"
        )

    # --- hh_event is append-only -----------------------------------------------
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_reject_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
BEGIN
    RAISE EXCEPTION 'HH_APPEND_ONLY: % rows are never updated', TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END $f$""")
    op.execute(
        f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_event "
        f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_reject_update()"
    )

    # --- An account's ownership shares total 100% (or it has none) -------------
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_ownership_total() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $f$
DECLARE
    r record;
    total bigint;
BEGIN
    IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
    SELECT COALESCE(SUM(o.share_bp), 0) INTO total FROM {s}.hh_ownership o
     WHERE o.workspace_id = r.workspace_id AND o.account_id = r.account_id;
    IF total <> 0 AND total <> 10000 THEN
        RAISE EXCEPTION 'HH_OWNERSHIP_TOTAL: account % shares total % basis points, not 10000',
            r.account_id, total USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END $f$""")
    op.execute(
        f"CREATE CONSTRAINT TRIGGER hh_ownership_total AFTER INSERT OR UPDATE OR DELETE ON {s}.hh_ownership "
        f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {s}.hh_ownership_total()"
    )

    # --- What a Securo delete took away is written to hh_event -----------------
    # Skipped when the whole workspace is going: there is nobody left to tell,
    # and writing would block Securo's workspace delete.
    op.execute(f"""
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
        END IF;
    END IF;
    RETURN NULL;
END $f$""")
    op.execute(
        f"CREATE TRIGGER hh_audit_securo_loss AFTER DELETE ON {s}.hh_ownership "
        f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_audit_securo_loss()"
    )
    op.execute(
        f"CREATE TRIGGER hh_audit_securo_loss AFTER UPDATE OF user_id, group_member_id ON {s}.hh_participant "
        f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_audit_securo_loss()"
    )

    # --- Which workspaces have the module on (read by the request middleware) --
    op.execute(f"""
CREATE OR REPLACE FUNCTION {s}.hh_enabled_workspaces() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $f$
SELECT workspace_id FROM {s}.hh_settings WHERE enabled $f$""")

    for signature in (
        "hh_check_workspace()", "hh_ownership_total()", "hh_audit_securo_loss()", "hh_enabled_workspaces()",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {s}.{signature} FROM PUBLIC")

    # --- Row security, the same rule as Securo ADR 0043 ------------------------
    # No role is named: the policy binds every role that does not own the
    # tables, so an install that connects as the owner (the default) is
    # unaffected, and a restricted role sees one workspace's rows.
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
    for signature in (
        "hh_check_workspace()", "hh_keep_workspace()", "hh_reject_update()", "hh_ownership_total()",
        "hh_audit_securo_loss()", "hh_enabled_workspaces()",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {s}.{signature}")
