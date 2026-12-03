"""Household error answers: one machine-readable code each (proposal 3)."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import HTTPException


def hh_error(status: int, code: str, message: str, **extra: Any) -> HTTPException:
    detail: dict[str, Any] = {"code": code, "message": message}
    detail.update(extra)
    return HTTPException(status_code=status, detail=detail)


def from_database(error: Exception) -> Optional[HTTPException]:
    """Translate a household trigger's refusal into an answer; None if not ours."""
    text = str(getattr(error, "orig", error))
    for code, status in (
        ("HH_WORKSPACE_MISMATCH", 422),
        ("HH_OWNERSHIP_TOTAL", 422),
        ("HH_WORKSPACE_IMMUTABLE", 422),
        ("HH_APPEND_ONLY", 409),
        ("HH_OVER_CLAIMED", 409),
        ("HH_PERIOD_STATUS", 409),
    ):
        if code in text:
            return hh_error(status, code, text.split(code, 1)[1].lstrip(": ").splitlines()[0])
    return None
