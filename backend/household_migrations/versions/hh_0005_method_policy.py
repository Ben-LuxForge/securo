"""household method policy per month, and the G4 setting

A month may use its own contribution method instead of the household default
(G3): hh_method_policy is append-only, the highest revision for a month wins
and `clear` goes back to the default. hh_settings.personal_in_basis records the
G4 alternative (personal commitments counted in the basis). Never alters a
Securo table.

Revision ID: hh_0005
Revises: hh_0004
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "hh_0005"
down_revision: Union[str, None] = "hh_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

requires_securo: str = "135"


def upgrade() -> None:
    schema = op.get_bind().scalar(sa.text("SELECT current_schema()"))
    s = f'"{schema}"'

    op.add_column("hh_settings", sa.Column("personal_in_basis", sa.Boolean(), nullable=False,
                                           server_default=sa.text("false")))

    op.create_table(
        "hh_method_policy",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("method", sa.String(1), nullable=True),
        sa.Column("params", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("personal_in_basis", sa.Boolean(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("workspace_id", "id", name="uq_hh_method_policy_workspace_id_id"),
        sa.UniqueConstraint("period_id", "revision", name="uq_hh_method_policy_rev"),
        sa.ForeignKeyConstraint(["workspace_id", "period_id"], ["hh_period.workspace_id", "hh_period.id"],
                                name="fk_hh_method_policy_period", ondelete="CASCADE"),
        sa.CheckConstraint("kind IN ('set', 'clear')", name="ck_hh_method_policy_kind"),
        sa.CheckConstraint("method IS NULL OR method IN ('A', 'B', 'C', 'D', 'E')",
                           name="ck_hh_method_policy_method"),
        sa.CheckConstraint("(kind = 'set') = (method IS NOT NULL)", name="ck_hh_method_policy_set"),
        sa.CheckConstraint("revision >= 1", name="ck_hh_method_policy_revision"),
    )
    op.execute(f"CREATE TRIGGER hh_keep_workspace BEFORE UPDATE OF workspace_id ON {s}.hh_method_policy "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_keep_workspace()")
    op.execute(f"CREATE TRIGGER hh_append_only BEFORE UPDATE ON {s}.hh_method_policy "
               f"FOR EACH ROW EXECUTE FUNCTION {s}.hh_reject_update()")
    current = "NULLIF(current_setting('app.workspace_id', true), '')::uuid"
    op.execute(f"ALTER TABLE {s}.hh_method_policy ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY hh_workspace ON {s}.hh_method_policy "
               f"USING (workspace_id = {current}) WITH CHECK (workspace_id = {current})")


def downgrade() -> None:
    """Development only: the normal rollback is forward-only (proposal 10.2)."""
    op.drop_table("hh_method_policy")
    op.drop_column("hh_settings", "personal_in_basis")
