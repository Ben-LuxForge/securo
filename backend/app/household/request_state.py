"""Which workspaces have the household module on, for this request only.

The household middleware reads the answer from the database once per request
and puts it here; Securo's module resolver (HouseholdModuleProvider) reads it.
A context variable is request-scoped, so one workspace's answer never leaks
into another request, and outside a request nobody has the module.

This module imports nothing from Securo or the rest of the household package,
so the resolver can import it without a cycle.
"""
from __future__ import annotations

import uuid
from contextvars import ContextVar, Token

_ENABLED: ContextVar[frozenset[uuid.UUID]] = ContextVar("household_enabled_workspaces", default=frozenset())


def household_on_for(workspace_id: uuid.UUID) -> bool:
    return workspace_id in _ENABLED.get()


def set_enabled_workspaces(ids: frozenset[uuid.UUID]) -> Token:
    return _ENABLED.set(ids)


def reset(token: Token) -> None:
    _ENABLED.reset(token)
