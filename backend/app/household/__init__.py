"""LuxForge household module (fork addition; see LUXFORGE.md and
docs/luxforge/adr/0001-household-module.md).

Securo imports this package only when HOUSEHOLD_ENABLED is on (hook 1 in
app/main.py). It owns the hh_ tables, their migration chain and the
/api/household routes. It never changes a Securo row.
"""
from __future__ import annotations

from fastapi import FastAPI


def mount(app: FastAPI) -> None:
    """Mount the household routes and the per-request module middleware."""
    import logging

    from app.household.api import router
    from app.household.middleware import HouseholdModuleMiddleware

    # Kept out of the OpenAPI document: Securo's API contract baseline covers
    # Securo's routes only, and the household routes have their own tests.
    app.include_router(router, include_in_schema=False)
    app.add_middleware(HouseholdModuleMiddleware)
    logging.getLogger(__name__).info("Household module enabled: mounted /api/household routes")
