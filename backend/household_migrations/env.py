"""Alembic environment for the household chain (LuxForge fork).

A second chain beside Securo's: version table `hh_alembic_version`, revisions
`hh_0001` onwards in one straight line. It only ever touches hh_ objects.

Before upgrading it checks Securo's own chain: each household migration names
the Securo revision it was written against (`requires_securo`), and nothing
runs on an older Securo schema. Deploy order is therefore always Securo first,
household second (app.household.migrate does both).
"""
import asyncio
from logging.config import fileConfig

from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context
from alembic.script import ScriptDirectory

from app.core.config import get_settings
from app.household.models import HouseholdBase

VERSION_TABLE = "hh_alembic_version"

config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = HouseholdBase.metadata


def include_object(obj, name, type_, reflected, compare_to):
    """Only hh_ tables (and what hangs off them) belong to this chain."""
    if type_ == "table":
        return bool(name) and name.startswith("hh_") and name != VERSION_TABLE
    return True


def _required_securo_revision(connection: Connection) -> int:
    """The highest Securo revision any pending household migration needs."""
    script = ScriptDirectory.from_config(config)
    required = 0
    for rev in script.walk_revisions():
        needed = getattr(rev.module, "requires_securo", None)
        if needed is not None:
            required = max(required, int(needed))
    return required


def _check_securo_first(connection: Connection) -> None:
    exists = connection.scalar(text("SELECT to_regclass('alembic_version') IS NOT NULL"))
    current = connection.scalar(text("SELECT version_num FROM alembic_version")) if exists else None
    required = _required_securo_revision(connection)
    if current is None or not str(current).isdigit() or int(current) < required:
        raise RuntimeError(
            f"Securo's schema is at {current!r}, but the household chain needs Securo revision "
            f"{required:03d} or later. Run Securo's migrations first (python -m app.household.migrate upgrade)."
        )


def _configure(connection: Connection | None = None, **kw) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table=VERSION_TABLE,
        include_object=include_object,
        compare_type=True,
        compare_server_default=True,
        **kw,
    )


def run_migrations_offline() -> None:
    _configure(url=config.get_main_option("sqlalchemy.url"), literal_binds=True,
               dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    _check_securo_first(connection)
    # The check's SELECTs opened a transaction; end it, or Alembic would treat
    # the migration as running inside someone else's transaction and never commit.
    connection.commit()
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
