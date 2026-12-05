"""Household data in Securo's in-app workspace backup (upstream hook 5).

Securo's backup (app/services/backup_service.py) writes one JSON file per
entity and, on restore, rewrites every id through its own id maps. This module
does the same for the household tables, in a single `household.json`:

- export: every household row of the workspace, table by table, in the order
  the rows were written. hh_idempotency (stored replies, kept 7 days) and
  hh_txn_claim (a cache, rebuilt from the entries) are left out.
- clear: before a restore into the current workspace deletes Securo's rows,
  the household's rows are deleted first, so no household row is cascaded
  or cleared by Securo's deletes half way.
- restore: after Securo's rows are back, every household row is inserted with
  its own id (or a new one for a new workspace), its workspace, and every
  reference rewritten: to other household rows through this module's map, to
  Securo rows through Securo's id maps. A reference to a Securo row the
  backup did not restore is cleared where it may be empty, and the row is
  left out, with a warning, where it may not. Ids inside JSON (snapshots,
  event payloads, method shares) are rewritten the same way. The claim lock
  rows are rebuilt from the restored entries.

A restore never writes through the household services: it inserts rows as
they were, so append-only rows stay exactly as recorded, and records one
`household.restored` event.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.household.models import HouseholdBase, HouseholdEvent, HouseholdTxnClaim

FORMAT = 1

# Parents before children, as the composite foreign keys need.
ORDER: tuple[str, ...] = (
    "hh_settings", "hh_participant", "hh_ownership", "hh_period",
    "hh_commitment", "hh_commitment_version", "hh_commitment_override", "hh_method_policy",
    "hh_income_source", "hh_income_version", "hh_income_actual",
    "hh_pot", "hh_pot_target_version", "hh_pot_entry", "hh_deduction_version",
    "hh_plan_revision", "hh_plan_line", "hh_settlement", "hh_approval", "hh_exception_resolution",
    "hh_debt", "hh_debt_terms_version", "hh_debt_bucket", "hh_debt_statement",
    "hh_event",
)
LEFT_OUT = {
    "hh_idempotency": "stored replies to repeated requests, kept for seven days",
    "hh_txn_claim": "a cache of what each transaction has had claimed; rebuilt from the entries on restore",
}

# Column -> the Securo table whose restored ids it takes.
SECURO_COLUMNS = {
    "account_id": "accounts",
    "linked_account_id": "accounts",
    "card_account_id": "accounts",
    "transaction_id": "transactions",
    "recurring_transaction_id": "recurring_transactions",
    "group_member_id": "group_members",
}
USER_COLUMNS = {"user_id"}
# JSON columns that can carry ids (participant ids as keys, ids in snapshots and payloads).
JSON_COLUMNS = {"default_method_params", "params", "snapshot", "before", "after", "mirror"}


def _tables() -> dict[str, Any]:
    tables = HouseholdBase.metadata.tables
    missing = set(tables) - set(ORDER) - set(LEFT_OUT)
    if missing:  # a new household table must be placed in ORDER or LEFT_OUT
        raise RuntimeError(f"household backup does not cover: {sorted(missing)}")
    return {name: tables[name] for name in ORDER}


def _json(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


async def module_tables_exist(session: AsyncSession) -> bool:
    """True when the household chain has been applied here (PostgreSQL only)."""
    if session.get_bind().dialect.name != "postgresql":
        return False
    return bool(await session.scalar(text("SELECT to_regclass('hh_settings') IS NOT NULL")))


async def has_data(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    if not await module_tables_exist(session):
        return False
    table = HouseholdBase.metadata.tables["hh_settings"]
    return bool(await session.scalar(select(func.count()).select_from(table).where(table.c.workspace_id == workspace_id)))


async def export_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> Optional[dict[str, Any]]:
    """The workspace's household rows, or None when it has never used the module."""
    if not await module_tables_exist(session):
        return None
    tables = _tables()
    has_any = await session.scalar(select(func.count()).select_from(tables["hh_settings"])
                                   .where(tables["hh_settings"].c.workspace_id == workspace_id))
    if not has_any:
        return None
    head = await session.scalar(text("SELECT version_num FROM hh_alembic_version"))
    out: dict[str, list[dict[str, Any]]] = {}
    for name, table in tables.items():
        rows = (await session.execute(select(table).where(table.c.workspace_id == workspace_id)
                                      .order_by(table.c.created_at, table.c.id))).mappings().all()
        out[name] = [{k: _json(v) for k, v in row.items()} for row in rows]
    return {"format": FORMAT, "household_head": head, "left_out": LEFT_OUT, "tables": out}


def counts(payload: dict[str, Any]) -> dict[str, int]:
    return {name: len(rows) for name, rows in payload.get("tables", {}).items()}


async def clear_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Delete every household row of the workspace, children first."""
    tables = HouseholdBase.metadata.tables
    for name in reversed(ORDER):
        await session.execute(delete(tables[name]).where(tables[name].c.workspace_id == workspace_id))
    await session.execute(delete(tables["hh_txn_claim"]).where(tables["hh_txn_claim"].c.workspace_id == workspace_id))
    await session.execute(delete(tables["hh_idempotency"]).where(
        tables["hh_idempotency"].c.workspace_id == workspace_id))
    # Deleting entries tied to transactions writes "removed with transaction" events; drop them too.
    await session.execute(delete(tables["hh_event"]).where(tables["hh_event"].c.workspace_id == workspace_id))
    await session.flush()


def _rewrite(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, str):
        return ids.get(value, value)
    if isinstance(value, list):
        return [_rewrite(v, ids) for v in value]
    if isinstance(value, dict):
        return {ids.get(k, k): _rewrite(v, ids) for k, v in value.items()}
    return value


def _value(column: Any, value: Any) -> Any:
    if value is None:
        return None
    python_type = None
    try:
        python_type = column.type.python_type
    except NotImplementedError:
        pass
    if python_type is uuid.UUID:
        return uuid.UUID(str(value))
    if python_type is datetime and isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    if python_type is date and isinstance(value, str):
        return date.fromisoformat(value[:10])
    return value


async def restore_workspace(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    target_workspace_id: uuid.UUID,
    securo_ids: dict[str, dict[str, str]],
    remap: bool,
    workspace_user_ids: set[str],
) -> tuple[dict[str, int], list[str]]:
    """Insert the household rows from `payload` into the target workspace.

    `securo_ids` is Securo's map of restored ids by table (backup_service's
    `id_map.by_table`). Returns the counts restored and any warnings."""
    warnings: list[str] = []
    if payload.get("format") != FORMAT:
        return {}, [f"Household data in this backup has format {payload.get('format')!r}; it was not restored."]
    tables = _tables()
    source = payload.get("tables") or {}
    # One id map for every household row (uuids do not repeat across tables).
    own: dict[str, str] = {}
    for name in ORDER:
        for row in source.get(name, []):
            if row.get("id"):
                own[str(row["id"])] = str(uuid.uuid4()) if remap else str(row["id"])
    flat = dict(own)
    for mapping in securo_ids.values():
        flat.update(mapping)
    restored: dict[str, int] = {}
    dropped: dict[str, int] = {}
    kept: set[str] = set()  # source ids of rows actually inserted
    for name in ORDER:
        table = tables[name]
        rows = []
        for row in source.get(name, []):
            out: dict[str, Any] = {}
            drop = False
            for column in table.columns:
                key = column.key
                value = row.get(key)
                if key == "id":
                    value = own.get(str(value), value)
                elif key == "workspace_id":
                    value = str(target_workspace_id)
                elif value is not None and key in SECURO_COLUMNS:
                    mapped = securo_ids.get(SECURO_COLUMNS[key], {}).get(str(value))
                    if mapped is None:
                        if not column.nullable:
                            drop = True
                            break
                        value = None
                    else:
                        value = mapped
                elif value is not None and key in USER_COLUMNS:
                    value = value if str(value) in workspace_user_ids else None
                elif value is not None and key.endswith("_id") and key != "created_by" and str(value) in own:
                    if str(value) not in kept:  # its household parent was left out
                        if not column.nullable:
                            drop = True
                            break
                        value = None
                    else:
                        value = own[str(value)]
                elif key == "entity_id" and value is not None:
                    value = flat.get(str(value), value)
                elif key in JSON_COLUMNS and value is not None and remap:
                    value = _rewrite(value, flat)
                out[key] = _value(column, value)
            if drop:
                dropped[name] = dropped.get(name, 0) + 1
                continue
            rows.append(out)
            kept.add(str(row.get("id")))
        if rows:
            await session.execute(table.insert(), rows)
            await session.flush()
        restored[name] = len(rows)
    for name, n in dropped.items():
        warnings.append(f"Household: left out {n} {name.removeprefix('hh_').replace('_', ' ')} row(s) whose "
                        "account, transaction or other Securo record is not in this backup.")
    await _rebuild_claims(session, target_workspace_id)
    session.add(HouseholdEvent(workspace_id=target_workspace_id, actor_kind="system", action="household.restored",
                               entity_kind="workspace", entity_id=target_workspace_id, before=None,
                               after={"counts": restored, "new_ids": remap}))
    await session.flush()
    return restored, warnings


async def _rebuild_claims(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """The claim lock rows, summed again from the restored entries (3.2)."""
    rows = (await session.execute(text("""
        WITH c AS (
            SELECT transaction_id, amount_pence FROM hh_pot_entry
             WHERE workspace_id = :ws AND transaction_id IS NOT NULL AND kind <> 'credit_consumed'
            UNION ALL
            SELECT transaction_id, amount_pence FROM hh_settlement WHERE workspace_id = :ws
        )
        SELECT c.transaction_id, SUM(c.amount_pence), (abs(t.amount) * 100)::bigint
          FROM c JOIN transactions t ON t.id = c.transaction_id
         GROUP BY c.transaction_id, t.amount"""), {"ws": workspace_id})).all()
    for txn, claimed, eligible in rows:
        session.add(HouseholdTxnClaim(workspace_id=workspace_id, transaction_id=txn,
                                      eligible_pence=int(eligible), claimed_pence=int(claimed)))
    await session.flush()
