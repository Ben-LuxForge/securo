"""Household background jobs (proposal 2.3), registered by upstream hook 4
(app/worker.py) only when HOUSEHOLD_ENABLED is on.

- open_months: opens the current month as a draft for every workspace with
  the module on, if it is not open yet. Idempotent; runs hourly, so the month
  is there within the hour of the 1st in the workspace's own time zone.
- integrity_check: the read-only checks (app/household/integrity.py) for every
  workspace with the module on, nightly. What it finds is recorded as one
  hh_event per workspace (`integrity.checked`); it changes nothing else.

Both go one workspace at a time through Securo's row-security session makers
(ADR 0043), so with row security on a job only ever sees one workspace.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.app_clock import app_today, use_timezone
from app.core.config import get_settings
from app.core.row_security import scoped_maker, enabled as row_security_on
from app.household import integrity
from app.household.models import HouseholdEvent
from app.household.schedule import month_start
from app.worker import celery_app

logger = logging.getLogger(__name__)


async def _workspaces(session_maker) -> list[uuid.UUID]:
    async with session_maker() as session:
        return list((await session.execute(text("SELECT hh_enabled_workspaces()"))).scalars().all())


def _maker(session_maker, workspace_id: uuid.UUID):
    return scoped_maker(session_maker, workspace_id) if row_security_on() else session_maker


def _event(session: AsyncSession, workspace_id: uuid.UUID, action: str, entity_id, after: Any) -> None:
    session.add(HouseholdEvent(workspace_id=workspace_id, actor_kind="system", action=action,
                               entity_kind="period" if action == "period.opened" else "workspace",
                               entity_id=entity_id, before=None, after=after))


async def open_month(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    """Open this month for one workspace if it is not open. True when it opened it."""
    month = month_start(app_today())
    row = (await session.execute(text(
        "INSERT INTO hh_period (id, workspace_id, month, status, row_version) "
        "VALUES (:id, :ws, :month, 'draft', 1) ON CONFLICT (workspace_id, month) DO NOTHING RETURNING id"),
        {"id": uuid.uuid4(), "ws": workspace_id, "month": month})).first()
    if row is None:
        return False
    _event(session, workspace_id, "period.opened", row[0], {"month": month.strftime("%Y-%m"), "status": "draft",
                                                           "opened_by": "schedule"})
    return True


async def check(session: AsyncSession, workspace_id: uuid.UUID) -> list[integrity.Finding]:
    findings = await integrity.check_workspace(session, workspace_id, deep=True)
    _event(session, workspace_id, "integrity.checked", workspace_id, {
        "findings": len(findings), "blocking": len(integrity.blocking(findings)),
        "codes": sorted({f.code for f in findings}), "detail": integrity.as_json(findings[:50])})
    return findings


async def _each(job, session_maker) -> dict[str, int]:
    done = failed = 0
    for workspace_id in await _workspaces(session_maker):
        try:
            async with _maker(session_maker, workspace_id)() as session, \
                    use_timezone(session, workspace_id, fresh=True):
                await job(session, workspace_id)
                await session.commit()
            done += 1
        except Exception:
            failed += 1
            logger.exception("Household job %s failed for workspace %s", job.__name__, workspace_id)
    return {"workspaces": done, "failed": failed}


async def _run(job) -> dict[str, int]:
    engine = create_async_engine(get_settings().database_url)
    try:
        return await _each(job, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False))
    finally:
        await engine.dispose()


@celery_app.task(name="app.household.tasks.open_months")
def open_months() -> dict:
    return asyncio.run(_run(open_month))


@celery_app.task(name="app.household.tasks.integrity_check")
def integrity_check() -> dict:
    return asyncio.run(_run(check))
