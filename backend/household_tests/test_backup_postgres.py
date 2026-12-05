"""Hook 5: household data in Securo's in-app workspace backup.

A closed month with transfers, a pot entry on a real transaction and a card
goes into an archive and comes back: into a new workspace (every id new, every
link rewritten) and over the current workspace (exactly as it was). With the
module off the archive is upstream's own. Synthetic data, round amounts."""
from __future__ import annotations

import io
import json
import zipfile

import pytest
from sqlalchemy import func, select, text

from app.core.config import get_settings
from app.household import integrity
from app.household.backup import LEFT_OUT, ORDER
from app.household.models import HouseholdBase, HouseholdParticipant
from app.models.workspace import Workspace
from app.schemas.backup import BackupContent, BackupRestoreMode
from app.services import backup_service
from household_tests.household_helpers import as_
from household_tests.test_contribution_postgres import _post
from household_tests.test_integrity_postgres import THIS, TXT, _closed_month
from household_tests.test_planner_postgres import _txn

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
def module_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "household_enabled", True)


async def _household(api, hh_sessions, side) -> None:
    """A closed month, plus a pot with an allocation on a real transaction and a card."""
    h = as_(side.owner_id, side.workspace_id)
    await _closed_month(api, hh_sessions, side)
    pot = await _post(api, h, "/api/household/pots", {"name": "Holidays", "start_month": TXT(THIS)})
    paid_in = await _txn(hh_sessions, side, "300.00")
    await _post(api, h, f"/api/household/pots/{pot['id']}/entries",
                {"kind": "allocation", "amount_pence": 30000, "transaction_id": paid_in})
    await _post(api, h, "/api/household/debts", {
        "name": "Card", "kind": "card", "account_id": str(side.account2_id), "opened_on": "2025-01-01",
        "terms": {"effective_from": "2025-01-01", "rates": {"purchase": {"rate": "24.9"}}},
        "buckets": [{"kind": "purchase", "balance_pence": 70000}]})


async def _counts(hh_sessions, workspace_id) -> dict[str, int]:
    out = {}
    async with hh_sessions() as session:
        for name in (*ORDER, "hh_txn_claim"):
            table = HouseholdBase.metadata.tables[name]
            out[name] = await session.scalar(select(func.count()).select_from(table)
                                             .where(table.c.workspace_id == workspace_id))
    return out


async def _backup(hh_sessions, side) -> bytes:
    async with hh_sessions() as session:
        workspace = await session.get(Workspace, side.workspace_id)
        return await backup_service.build_backup_zip(session, workspace)


async def _restore(hh_sessions, side, data: bytes, mode: BackupRestoreMode):
    async with hh_sessions() as session:
        workspace = await session.get(Workspace, side.workspace_id)
        return await backup_service.restore_backup_bytes(
            session, data=data, target_user_id=side.owner_id, current_workspace=workspace,
            content=BackupContent.both, mode=mode,
            confirmation="RESTORE" if mode == BackupRestoreMode.current_workspace else None)


def _figures(plan: dict) -> list:
    return [(p["name"], p["current"]["responsibility_pence"], p["current"]["remaining_pence"],
             p["current"]["carry_forward_out_pence"], p["actual"]) for p in plan["people"]]


async def test_the_archive_carries_the_household(api, on, hh_sessions, module_on):
    await _household(api, hh_sessions, on.one)
    data = await _backup(hh_sessions, on.one)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        household = json.loads(zf.read("household.json"))
        metadata = json.loads(zf.read("metadata.json"))
    assert household["format"] == 1 and household["household_head"]
    assert set(household["tables"]) == set(ORDER) and set(household["left_out"]) == set(LEFT_OUT)
    assert metadata["household"]["hh_plan_revision"] == 2 and metadata["household"]["hh_settlement"] == 2


async def test_restore_into_a_new_workspace_rewrites_every_link(api, on, hh_sessions, module_on):
    side = on.one
    await _household(api, hh_sessions, side)
    before = await _counts(hh_sessions, side.workspace_id)
    result = await _restore(hh_sessions, side, await _backup(hh_sessions, side), BackupRestoreMode.new_workspace)
    new_ws = result.workspace_id
    assert new_ws != side.workspace_id and result.restored_counts["household"] > 0
    after = await _counts(hh_sessions, new_ws)
    # Every row back (the claim cache rebuilt to the same rows), plus the one "restored" event.
    assert {k: v for k, v in after.items() if k != "hh_event"} == {k: v for k, v in before.items() if k != "hh_event"}
    assert after["hh_event"] == before["hh_event"] + 1
    async with hh_sessions() as session:
        shared = await session.scalar(text(
            "SELECT count(*) FROM hh_plan_revision a JOIN hh_plan_revision b ON a.id = b.id "
            "WHERE a.workspace_id = :one AND b.workspace_id = :two"), {"one": side.workspace_id, "two": new_ws})
        assert shared == 0  # every household id is new
        # No row of the copy points into the original workspace, and the copy is clean.
        assert await integrity.check_workspace(session, new_ws, deep=True) == []
    # The month reads the same in the copy.
    original = (await api.get(f"/api/household/plan/{TXT(THIS)}", headers=as_(side.owner_id, side.workspace_id))).json()
    copy = (await api.get(f"/api/household/plan/{TXT(THIS)}", headers=as_(side.owner_id, new_ws))).json()
    assert copy["status"] == "closed" and _figures(copy) == _figures(original)
    assert [r["kind"] for r in copy["revisions"]] == ["agreed", "closing"]
    money_one = (await api.get("/api/household/money", headers=as_(side.owner_id, side.workspace_id))).json()
    money_two = (await api.get("/api/household/money", headers=as_(side.owner_id, new_ws))).json()
    assert [p["backing_pence"] for p in money_two["pots"]] == [p["backing_pence"] for p in money_one["pots"]]


async def test_restore_over_the_current_workspace_puts_it_back(api, on, hh_sessions, module_on):
    side = on.one
    h = as_(side.owner_id, side.workspace_id)
    await _household(api, hh_sessions, side)
    data = await _backup(hh_sessions, side)
    async with hh_sessions() as session:
        ids_before = sorted((await session.scalars(select(HouseholdParticipant.id).where(
            HouseholdParticipant.workspace_id == side.workspace_id))).all())
    before = await _counts(hh_sessions, side.workspace_id)
    # Changes made after the backup...
    await _post(api, h, "/api/household/participants", {"name": "Z"})
    await _post(api, h, "/api/household/pots", {"name": "Later", "start_month": TXT(THIS)})
    # ...are gone after restoring it, and everything else is as it was, with the same ids.
    result = await _restore(hh_sessions, side, data, BackupRestoreMode.current_workspace)
    assert result.workspace_id == side.workspace_id
    after = await _counts(hh_sessions, side.workspace_id)
    assert {k: v for k, v in after.items() if k != "hh_event"} == {k: v for k, v in before.items() if k != "hh_event"}
    async with hh_sessions() as session:
        ids_after = sorted((await session.scalars(select(HouseholdParticipant.id).where(
            HouseholdParticipant.workspace_id == side.workspace_id))).all())
        assert ids_after == ids_before
        assert await integrity.check_workspace(session, side.workspace_id, deep=True) == []
    plan = (await api.get(f"/api/household/plan/{TXT(THIS)}", headers=h)).json()
    assert plan["status"] == "closed" and len(plan["settlements"]) == 2


async def test_with_the_module_off_the_archive_is_upstreams(api, on, hh_sessions, monkeypatch):
    side = on.one
    monkeypatch.setattr(get_settings(), "household_enabled", True)
    await _household(api, hh_sessions, side)
    with_household = await _backup(hh_sessions, side)
    monkeypatch.setattr(get_settings(), "household_enabled", False)
    plain = await _backup(hh_sessions, side)
    with zipfile.ZipFile(io.BytesIO(plain)) as zf:
        assert "household.json" not in zf.namelist()
        assert "household" not in json.loads(zf.read("metadata.json"))
    result = await _restore(hh_sessions, side, with_household, BackupRestoreMode.new_workspace)
    assert any("household module is off" in w for w in result.warnings)
    assert "household" not in result.restored_counts


async def test_an_archive_without_household_data_says_what_it_cost(api, on, hh_sessions, monkeypatch):
    side = on.one
    monkeypatch.setattr(get_settings(), "household_enabled", False)
    plain = await _backup(hh_sessions, side)  # taken before any household data
    monkeypatch.setattr(get_settings(), "household_enabled", True)
    await _household(api, hh_sessions, side)
    result = await _restore(hh_sessions, side, plain, BackupRestoreMode.current_workspace)
    assert any("no household data" in w for w in result.warnings)
