"""Per request: which workspaces have the household module on.

Securo's module resolver is synchronous and has no session, so this reads the
answer once, before the request is handled, and leaves it in a request-scoped
context variable (app.household.request_state). It opens its own short session
through the same dependency the routes use (honouring test overrides), asks a
definer function that row security cannot hide, and closes the session before
the route runs. Any failure (no household tables yet, another database) means
"nobody has it", never a failed request.
"""
from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from starlette.types import ASGIApp, Receive, Scope, Send

from app.household.request_state import reset, set_enabled_workspaces

logger = logging.getLogger(__name__)

_QUERY = text("SELECT hh_enabled_workspaces()")


class HouseholdModuleMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/") or scope["path"] == "/api/health":
            await self.app(scope, receive, send)
            return
        token = set_enabled_workspaces(await self._enabled(scope))
        try:
            await self.app(scope, receive, send)
        finally:
            reset(token)

    async def _enabled(self, scope: Scope) -> frozenset[uuid.UUID]:
        from app.core.database import get_async_session

        app = scope.get("app")
        overrides = getattr(app, "dependency_overrides", {}) if app is not None else {}
        provider = overrides.get(get_async_session, get_async_session)
        sessions = provider()
        try:
            session = await sessions.__anext__()
            if session.get_bind().dialect.name != "postgresql":
                return frozenset()
            rows = await session.execute(_QUERY)
            return frozenset(row[0] for row in rows)
        except Exception:
            logger.warning("Household: could not read which workspaces have the module on", exc_info=True)
            return frozenset()
        finally:
            await sessions.aclose()
