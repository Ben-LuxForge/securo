"""Household checks that need no database: chain, metadata, module opt-in."""
from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

BACKEND = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location(
    "check_household_migration_chain", BACKEND / "scripts" / "check_household_migration_chain.py"
)
assert _spec is not None and _spec.loader is not None
chain = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chain)


# --- chain ----------------------------------------------------------------------

def test_household_chain_is_a_single_line():
    assert chain.check(chain.VERSIONS_DIR) == []


def _write(folder: Path, name: str, revision: str, down: str | None, requires: bool = True) -> None:
    down_src = f'"{down}"' if down else "None"
    req = 'requires_securo = "135"\n' if requires else ""
    (folder / name).write_text(f'revision = "{revision}"\ndown_revision = {down_src}\n{req}')


@pytest.mark.parametrize(
    "files, problem",
    [
        ([("hh_0001_a.py", "hh_0001", None), ("hh_0003_c.py", "hh_0003", "hh_0001")], "without gaps"),
        ([("hh_0001_a.py", "hh_0001", None), ("hh_0002_b.py", "hh_0002", None)], "exactly one base"),
        ([("hh_0001_a.py", "hh_0001", None), ("hh_0002_b.py", "hh_0002", "hh_0001"),
          ("hh_0002_c.py", "hh_0002", "hh_0001")], "claimed by 2 files"),
        ([("x_0001_a.py", "x_0001", None)], "is not hh_NNNN"),
        ([("hh_0001_a.py", "hh_0001", None), ("other_hh_0002.py", "hh_0002", "hh_0001")], "filename must start"),
    ],
)
def test_chain_checker_catches_broken_chains(tmp_path, files, problem):
    for name, revision, down in files:
        _write(tmp_path, name, revision, down)
    assert any(problem in e for e in chain.check(tmp_path)), chain.check(tmp_path)


def test_chain_checker_requires_the_securo_revision(tmp_path):
    _write(tmp_path, "hh_0001_a.py", "hh_0001", None, requires=False)
    assert any("requires_securo" in e for e in chain.check(tmp_path))


# --- metadata -------------------------------------------------------------------

def test_household_tables_are_not_on_securo_metadata():
    import app.models  # noqa: F401
    from app.core.database import Base
    from app.household.models import HouseholdBase

    assert not [t for t in Base.metadata.tables if t.startswith("hh_")]
    assert set(HouseholdBase.metadata.tables) == {
        "hh_settings", "hh_participant", "hh_ownership", "hh_event", "hh_idempotency",
        "hh_period", "hh_commitment", "hh_commitment_version", "hh_commitment_override",
        "hh_income_source", "hh_income_version", "hh_income_actual", "hh_pot", "hh_pot_target_version",
        "hh_txn_claim", "hh_pot_entry", "hh_deduction_version", "hh_method_policy",
        "hh_plan_revision", "hh_plan_line", "hh_settlement", "hh_approval", "hh_exception_resolution",
        "hh_debt", "hh_debt_terms_version", "hh_debt_bucket", "hh_debt_statement",
    }


def test_cross_metadata_foreign_keys_resolve_to_securo_tables():
    """The Wave 2 risk: FKs on the household metadata point at Securo's own
    Table objects without the two metadata objects being merged."""
    import app.models  # noqa: F401
    from app.core.database import Base
    from app.household.models import HouseholdBase

    securo_targets = set()
    for table in HouseholdBase.metadata.sorted_tables:
        for fk in table.foreign_keys:
            target = fk.column.table  # raises if it does not resolve
            if not target.name.startswith("hh_"):
                assert target is Base.metadata.tables[target.name], f"{table.name}.{fk.parent.name}"
                securo_targets.add(f"{table.name}.{fk.parent.name}->{target.name}")
    assert {
        "hh_participant.user_id->users",
        "hh_participant.group_member_id->group_members",
        "hh_ownership.account_id->accounts",
        "hh_commitment.recurring_transaction_id->recurring_transactions",
        "hh_income_source.account_id->accounts",
        "hh_income_actual.transaction_id->transactions",
        "hh_pot.linked_account_id->accounts",
        "hh_pot_entry.card_account_id->accounts",
        "hh_pot_entry.transaction_id->transactions",
        "hh_txn_claim.transaction_id->transactions",
    } <= securo_targets


def test_every_household_table_keeps_the_workspace_rules():
    from app.household.models import HouseholdBase

    for table in HouseholdBase.metadata.sorted_tables:
        uniques = {tuple(c.name for c in u.columns) for u in table.constraints if isinstance(u, UniqueConstraint)}
        assert ("workspace_id", "id") in uniques, table.name
        ws_fk = [fk for fk in table.foreign_keys
                 if fk.parent.name == "workspace_id" and fk.column.table.name == "workspaces"]
        assert ws_fk and ws_fk[0].ondelete == "CASCADE", table.name
        for fk in table.foreign_key_constraints:
            if fk.referred_table.name.startswith("hh_"):
                assert isinstance(fk, ForeignKeyConstraint)
                assert fk.column_keys[0] == "workspace_id", f"{table.name}: hh reference must be composite"


def test_delete_rules_never_block_a_securo_delete():
    from app.household.models import HouseholdBase

    for table in HouseholdBase.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if not fk.column.table.name.startswith("hh_"):
                assert fk.ondelete in ("CASCADE", "SET NULL"), f"{table.name}.{fk.parent.name}"


# --- module opt-in --------------------------------------------------------------

def _Ws(kind: str = "personal"):
    from app.models.workspace import Workspace

    return Workspace(id=uuid.uuid4(), name="Household", kind=kind)


def test_module_is_off_without_the_instance_switch(monkeypatch):
    from app.core.config import get_settings
    from app.household.request_state import reset, set_enabled_workspaces
    from app.services.module_service import resolve_modules

    ws = _Ws()
    monkeypatch.setattr(get_settings(), "household_enabled", False)
    token = set_enabled_workspaces(frozenset({ws.id}))
    try:
        assert "household" not in resolve_modules(ws)
    finally:
        reset(token)


def test_module_is_on_only_for_workspaces_that_opted_in(monkeypatch):
    from app.core.config import get_settings
    from app.household.request_state import reset, set_enabled_workspaces
    from app.services.module_service import resolve_modules

    monkeypatch.setattr(get_settings(), "household_enabled", True)
    on, off = _Ws(), _Ws()
    assert "household" not in resolve_modules(on)  # outside a request nobody has it
    token = set_enabled_workspaces(frozenset({on.id}))
    try:
        assert "household" in resolve_modules(on)
        assert "household" not in resolve_modules(off)
    finally:
        reset(token)
    assert "household" not in resolve_modules(on)
