"""The household integrity checks (proposal 3.5). Read-only.

Each check looks for something the database rules cannot stop on their own,
because it is caused by a change on Securo's side or by time:

- HH_LINK_WORKSPACE_DRIFT (blocks): a household row points at a Securo row
  that is now in another workspace (Securo can move an account on bank sync),
  or at a user who is no longer a member.
- HH_OVER_ALLOCATED (blocks): pot entries and settlements claim more of a
  transaction than its amount, because the amount went down in Securo.
- HH_CLAIM_CACHE_DRIFT (blocks): a transaction's claim lock row no longer
  matches the entries that make it up.
- HH_LINK_LOST (warning): a commitment adopted from a Securo recurring bill
  whose bill was deleted, still in the plan.
- HH_CLOSED_PERIOD_CHANGED (warning): a closed month's frozen calculation no
  longer matches a recalculation on today's data.

Nothing here writes. The nightly job (app/household/tasks.py) records what it
found as one hh_event per workspace; the planner refuses to approve a month
while a blocking finding stands, and shows them all on the month.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from typing import Any, Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.household import engine
from app.household.commitments import month_text
from app.household.models import HouseholdPeriod, HouseholdPlanRevision

BLOCKS, WARNING = "blocks", "warning"

# (household table, column, Securo table): every household reference to a Securo row
# that carries a workspace. Users are checked against membership instead.
SECURO_REFERENCES = (
    ("hh_ownership", "account_id", "accounts"),
    ("hh_income_source", "account_id", "accounts"),
    ("hh_pot", "linked_account_id", "accounts"),
    ("hh_pot_entry", "card_account_id", "accounts"),
    ("hh_debt", "account_id", "accounts"),
    ("hh_pot_entry", "transaction_id", "transactions"),
    ("hh_settlement", "transaction_id", "transactions"),
    ("hh_income_actual", "transaction_id", "transactions"),
    ("hh_debt_statement", "transaction_id", "transactions"),
    ("hh_txn_claim", "transaction_id", "transactions"),
    ("hh_commitment", "recurring_transaction_id", "recurring_transactions"),
    ("hh_participant", "group_member_id", "group_members"),
)
USER_REFERENCES = (("hh_participant", "user_id"), ("hh_approval", "user_id"))


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    table: Optional[str] = None
    row_id: Optional[str] = None
    month: Optional[str] = None
    detail: Optional[dict[str, Any]] = None


def as_json(findings: list[Finding]) -> list[dict[str, Any]]:
    return [asdict(f) for f in findings]


async def _drift(session: AsyncSession, ws: uuid.UUID) -> list[Finding]:
    out: list[Finding] = []
    for table, column, target in SECURO_REFERENCES:
        # A LEFT JOIN on "same id, this workspace": with row security on, a row moved to another
        # workspace is invisible here, and without it, it no longer matches. Either way it shows
        # up as missing (a Securo delete clears or removes the household row instead).
        rows = (await session.execute(text(
            f"SELECT h.id FROM {table} h LEFT JOIN {target} s ON s.id = h.{column} AND s.workspace_id = :ws "  # noqa: S608
            f"WHERE h.workspace_id = :ws AND h.{column} IS NOT NULL AND s.id IS NULL"), {"ws": ws})).all()
        out += [Finding("HH_LINK_WORKSPACE_DRIFT", BLOCKS,
                        f"{table}.{column} points at a {target[:-1].replace('_', ' ')} that is no longer in this "
                        "workspace; relink or archive it.", table, str(r[0])) for r in rows]
    for table, column in USER_REFERENCES:
        rows = (await session.execute(text(
            f"SELECT h.id FROM {table} h WHERE h.workspace_id = :ws AND h.{column} IS NOT NULL "  # noqa: S608
            f"AND NOT EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = :ws AND m.user_id = h.{column}) "
            f"AND NOT EXISTS (SELECT 1 FROM workspaces w WHERE w.id = :ws AND w.managed_by_user_id = h.{column})"),
            {"ws": ws})).all()
        out += [Finding("HH_LINK_WORKSPACE_DRIFT", BLOCKS,
                        f"{table}.{column} names someone who is no longer a member of this workspace.",
                        table, str(r[0])) for r in rows]
    return out


async def _claims(session: AsyncSession, ws: uuid.UUID) -> list[Finding]:
    rows = (await session.execute(text("""
        WITH c AS (
            SELECT transaction_id, amount_pence FROM hh_pot_entry
             WHERE workspace_id = :ws AND transaction_id IS NOT NULL AND kind <> 'credit_consumed'
            UNION ALL
            SELECT transaction_id, amount_pence FROM hh_settlement WHERE workspace_id = :ws
        ), totals AS (SELECT transaction_id, SUM(amount_pence) AS claimed FROM c GROUP BY transaction_id)
        SELECT COALESCE(totals.transaction_id, k.transaction_id) AS transaction_id,
               COALESCE(totals.claimed, 0) AS claimed,
               (abs(t.amount) * 100)::bigint AS eligible,
               k.claimed_pence AS cached
          FROM totals
          FULL JOIN (SELECT transaction_id, claimed_pence FROM hh_txn_claim WHERE workspace_id = :ws) k
            ON k.transaction_id = totals.transaction_id
          LEFT JOIN transactions t ON t.id = COALESCE(totals.transaction_id, k.transaction_id) AND t.workspace_id = :ws
    """), {"ws": ws})).all()
    out: list[Finding] = []
    for txn, claimed, eligible, cached in rows:
        if eligible is not None and claimed > eligible:
            out.append(Finding("HH_OVER_ALLOCATED", BLOCKS,
                               "Household entries claim more of this transaction than its amount; it was changed "
                               "in Securo. Undo or correct an entry.", "transactions", str(txn),
                               detail={"claimed_pence": int(claimed), "amount_pence": int(eligible)}))
        if (cached or 0) != claimed:
            out.append(Finding("HH_CLAIM_CACHE_DRIFT", BLOCKS,
                               "The claim record for this transaction does not match its entries.",
                               "hh_txn_claim", str(txn), detail={"claimed_pence": int(claimed),
                                                                 "recorded_pence": cached}))
    return out


async def _lost(session: AsyncSession, ws: uuid.UUID) -> list[Finding]:
    rows = (await session.execute(text(
        "SELECT id, name FROM hh_commitment WHERE workspace_id = :ws AND source = 'securo_recurring' "
        "AND recurring_transaction_id IS NULL AND archived_at IS NULL"), {"ws": ws})).all()
    return [Finding("HH_LINK_LOST", WARNING,
                    f"“{r[1]}” came from a recurring bill that was deleted in Securo. It stays in the plan "
                    "until you archive it.", "hh_commitment", str(r[0])) for r in rows]


def _essence(view: dict[str, Any]) -> dict[str, Any]:
    """What a month's calculation decided, without names (a rename changes no figure)."""
    inputs, result = view["inputs"], view["result"]
    return {
        "policy": {k: view["policy"][k] for k in ("method", "shares", "fixed", "personal_in_basis")},
        "household_requirement": inputs["household_requirement_pence"], "funds": inputs["funds_pence"],
        "lines": sorted((x["kind"], x["id"], x["amount_pence"], x["funding"], x["paid_directly_by"] or "")
                        for x in inputs["lines"]),
        "people": [{k: v for k, v in p.items() if k != "name"} for p in inputs["people"]],
        "result": [(p["id"], p["responsibility"], p["remaining"]) for p in result["people"]],
        "target": result["target"], "difference": result["difference"],
    }


async def _closed_periods(session: AsyncSession, ws: uuid.UUID) -> list[Finding]:
    from app.household.contribution import compute  # the planner imports this module

    out: list[Finding] = []
    rows = (await session.execute(select(HouseholdPlanRevision, HouseholdPeriod.month).join(
        HouseholdPeriod, (HouseholdPeriod.id == HouseholdPlanRevision.period_id)
        & (HouseholdPeriod.workspace_id == HouseholdPlanRevision.workspace_id))
        .where(HouseholdPlanRevision.workspace_id == ws, HouseholdPlanRevision.kind == "closing")
        .order_by(HouseholdPeriod.month))).all()
    for rev, month in rows:
        try:
            now = await compute(session, ws, month, rev.funds_pence, check_unallocated=False)
            # The figures, not the hash: the hash includes record ids, which a restore into a
            # new workspace changes, while the figures and who they belong to do not.
            same = _essence(now.view) == _essence(rev.snapshot)
            detail = None if same else {
                "stored_target_pence": rev.target_pence, "now_target_pence": now.result.target,
                "engine_version": rev.engine_version, "engine_version_now": engine.VERSION}
        except Exception as error:  # an inconsistent month is itself a finding
            same, detail = False, {"error": str(error)}
        if not same:
            out.append(Finding("HH_CLOSED_PERIOD_CHANGED", WARNING,
                               "A closed month no longer recalculates to what was frozen: something it used was "
                               "changed afterwards.", "hh_plan_revision", str(rev.id), month_text(month), detail))
    return out


async def check_workspace(session: AsyncSession, workspace_id: uuid.UUID, deep: bool = True) -> list[Finding]:
    """Every check for one workspace. `deep` adds the closed-month recalculation,
    which the nightly job runs and approval skips."""
    findings = await _drift(session, workspace_id)
    findings += await _claims(session, workspace_id)
    findings += await _lost(session, workspace_id)
    if deep:
        findings += await _closed_periods(session, workspace_id)
    return findings


def blocking(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == BLOCKS]
