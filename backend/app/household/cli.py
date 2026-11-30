"""Household side of Securo's row security (ADR 0043).

    python -m app.household.cli apply-row-security <role>

Run as the owner of the tables, after `python -m app.cli apply-row-security
<role>` and after every household migration (safe to repeat). The policies
themselves are created by the migration and bind every role that does not own
the tables; this grants the restricted role what it needs to use them.
"""
from __future__ import annotations

import asyncio
import sys


def grant_statements(schema: str, role: str, quote) -> list[str]:
    from app.household.models import HOUSEHOLD_TABLES

    sch, rol = quote(schema), quote(role)
    out = [f"GRANT SELECT, INSERT, UPDATE, DELETE ON {sch}.{quote(t)} TO {rol}" for t in HOUSEHOLD_TABLES]
    out.append(f"GRANT EXECUTE ON FUNCTION {sch}.hh_enabled_workspaces() TO {rol}")
    return out


async def apply_row_security(role: str) -> None:
    from sqlalchemy import text

    from app.core.database import engine

    async with engine.begin() as conn:
        attributes = (await conn.execute(
            text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = :r"), {"r": role}
        )).one_or_none()
        if attributes is None or attributes[0]:
            print(f"Error: '{role}' must be an existing role without SUPERUSER or BYPASSRLS.")
            sys.exit(1)
        schema = await conn.scalar(text("SELECT current_schema()"))
        quote = conn.dialect.identifier_preparer.quote
        for statement in grant_statements(schema, role, quote):
            await conn.exec_driver_sql(statement)
    print(f"Household tables granted to '{role}'.")


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "apply-row-security":
        asyncio.run(apply_row_security(sys.argv[2]))
    else:
        print("Usage: python -m app.household.cli apply-row-security <role>")
        sys.exit(1)


if __name__ == "__main__":
    main()
