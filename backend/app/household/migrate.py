"""Migrate and start-up check for Securo plus the household chain.

    python -m app.household.migrate upgrade       # Securo to head, then household to head
    python -m app.household.migrate check-heads   # both at head, or exit 1

With HOUSEHOLD_ENABLED off this does exactly what Securo does on its own
(`alembic upgrade head`, `alembic current --check-heads`) and never touches the
household chain, so turning the module off leaves its tables and data alone.
Run from backend/ (the folder holding alembic.ini), as Securo's commands are.
"""
from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

BACKEND = Path(__file__).resolve().parents[2]
SECURO_INI = BACKEND / "alembic.ini"
HOUSEHOLD_INI = BACKEND / "household_alembic.ini"


def _config(ini: Path) -> Config:
    return Config(str(ini))


def household_on() -> bool:
    from app.core.config import get_settings

    return get_settings().household_enabled


def upgrade() -> None:
    command.upgrade(_config(SECURO_INI), "head")
    if household_on():
        command.upgrade(_config(HOUSEHOLD_INI), "head")


def check_heads() -> None:
    """Raise if either chain is behind its head (alembic's own check)."""
    command.current(_config(SECURO_INI), check_heads=True)
    if household_on():
        command.current(_config(HOUSEHOLD_INI), check_heads=True)


def main(argv: list[str]) -> int:
    commands = {"upgrade": upgrade, "check-heads": check_heads}
    if len(argv) != 2 or argv[1] not in commands:
        print("Usage: python -m app.household.migrate upgrade|check-heads", file=sys.stderr)
        return 2
    try:
        commands[argv[1]]()
    except Exception as error:  # alembic raises CommandError (and others) on any failure
        print(f"household migrate {argv[1]} failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
