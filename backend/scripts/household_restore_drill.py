"""Household restore drill (proposal 10.3).

Compares a source database with a copy restored from its backup, and fails
unless all of these hold:

- every hh_ table has the same number of rows, and the same row ids;
- every plan revision and every event is present (their ids and contents match);
- for each workspace, a sample of months (the first and last closed, and the
  latest month) gives identical agreed, current and actual views;
- the household chain head is the same.

Usage (both URLs are SQLAlchemy async URLs):

    python scripts/household_restore_drill.py SOURCE_URL RESTORED_URL

It only reads. Exit code 0 means the drill passed; the report goes to stdout.
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _tables(session: AsyncSession) -> list[str]:
    rows = await session.execute(text(
        "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename LIKE 'hh\\_%' "
        "AND tablename <> 'hh_alembic_version' ORDER BY tablename"))
    return [r[0] for r in rows]


async def _fingerprint(session: AsyncSession, table: str, full: bool) -> dict[str, Any]:
    """Row count and an md5 of the ordered ids (or, for `full`, of whole rows)."""
    what = f"to_jsonb({table})::text" if full else "id::text"
    row = (await session.execute(text(
        f"SELECT count(*), md5(COALESCE(string_agg({what}, ',' ORDER BY id), '')) FROM {table}"))).one()  # noqa: S608
    return {"rows": row[0], "md5": row[1]}


async def _sample_months(session: AsyncSession) -> list[tuple[Any, date]]:
    rows = await session.execute(text("""
        SELECT workspace_id, min(month) FILTER (WHERE status = 'closed'), max(month) FILTER (WHERE status = 'closed'),
               max(month)
          FROM hh_period GROUP BY workspace_id ORDER BY workspace_id"""))
    out = []
    for ws, first_closed, last_closed, latest in rows:
        for month in {m for m in (first_closed, last_closed, latest) if m is not None}:
            out.append((ws, month))
    return sorted(out, key=lambda x: (str(x[0]), x[1]))


def _views(plan: dict[str, Any]) -> dict[str, Any]:
    """The agreed, current and actual views (8.1) and the totals they rest on."""
    return {
        "status": plan["status"],
        "revisions": [(r["revision"], r["kind"]) for r in plan["revisions"]],
        "people": [{k: p[k] for k in ("id", "agreed", "current", "actual", "outstanding")} for p in plan["people"]],
        "bills": plan["bills"],
        "settlements": plan["settlements"],
        "household_requirement": plan["calculation"]["inputs"]["household_requirement_pence"],
        "target": plan["calculation"]["result"]["target"],
    }


async def drill(source_url: str, restored_url: str) -> dict[str, Any]:
    from app.household.planner import plan_view

    report: dict[str, Any] = {"tables": {}, "months": [], "failures": []}
    engines = [create_async_engine(source_url), create_async_engine(restored_url)]
    try:
        src, dst = (async_sessionmaker(e, expire_on_commit=False) for e in engines)
        async with src() as a, dst() as b:
            heads = [await s.scalar(text("SELECT version_num FROM hh_alembic_version")) for s in (a, b)]
            report["household_head"] = heads[0]
            if heads[0] != heads[1]:
                report["failures"].append(f"household head {heads[0]} restored as {heads[1]}")
            tables = await _tables(a)
            if tables != await _tables(b):
                report["failures"].append("the restored database has a different set of hh_ tables")
            for table in tables:
                full = table in ("hh_plan_revision", "hh_plan_line", "hh_event")
                pair = [await _fingerprint(s, table, full) for s in (a, b)]
                report["tables"][table] = pair[0]["rows"]
                if pair[0] != pair[1]:
                    report["failures"].append(f"{table}: {pair[0]} restored as {pair[1]}")
            months = await _sample_months(a)
        for ws, month in months:
            views = []
            for maker in (src, dst):
                async with maker() as s:
                    views.append(_views(await plan_view(s, ws, month)))
            same = views[0] == views[1]
            report["months"].append({"workspace": str(ws), "month": month.strftime("%Y-%m"), "same": same})
            if not same:
                report["failures"].append(f"month {month:%Y-%m} of {ws} differs after restore")
        if not months:
            report["failures"].append("no household months to compare: the source holds no household data")
    finally:
        for e in engines:
            await e.dispose()
    report["passed"] = not report["failures"]
    return report


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    report = asyncio.run(drill(argv[1], argv[2]))
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
